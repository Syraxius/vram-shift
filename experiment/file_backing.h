/* Optional local read-only backing. Only the control thread changes offsets
 * or ownership. A positive offset encodes file position + 1. An entry with
 * an offset is authoritative even if private address space is recommitted. */
#define ANCHOR_STEP 131072u
#define INDEX_SIZE (1u << 19)
typedef struct { U64 word; unsigned ordinal; } Anchor;
static struct {
    HANDLE file;
    U64 size;
    Anchor *index;
    unsigned char *window;
    unsigned threshold;
    int disabled, attempted;
    volatile LONG failed, cancel;
    volatile LONG64 released;
    HANDLE thread;
    U64 indexed;
} backing;

static void backing_options(void) {
    if (!adaptive || !GetEnvironmentVariableW(L"NVSB_BACKING_FILE", NULL, 0)) return;
    const char *limit = getenv("NVSB_BACKING_FREE_MIB");
    backing.threshold = limit ? (unsigned)strtoul(limit, NULL, 10) : 8192;
    chunk_bytes = TILE_BYTES;
}

static int read_window(U64 offset, void *target) {
    if (!backing.file || offset > backing.size || backing.size - offset < TILE_BYTES) return 0;
    /* No shared cursor. The event, offset and buffer outlive the I/O. */
    OVERLAPPED io = { .Offset = (DWORD)offset, .OffsetHigh = (DWORD)(offset >> 32) };
    io.hEvent = CreateEventW(NULL, TRUE, FALSE, NULL);
    if (!io.hEvent) return 0;
    DWORD got = 0;
    BOOL ok = ReadFile(backing.file, target, TILE_BYTES, &got, &io);
    if (!ok && GetLastError() == ERROR_IO_PENDING)
        ok = GetOverlappedResult(backing.file, &io, &got, TRUE);
    CloseHandle(io.hEvent);
    return ok && got == TILE_BYTES;
}

/* Sparse anchors only propose offsets. A collision or unaligned tensor
 * can lose a match, never authorize dropping a single byte. */
static unsigned anchor_slot(U64 word) {
    return (unsigned)((word * 11400714819323198485ull) >> 45);
}

static U64 anchor_word(const unsigned char *p) {
    /* Quantized blocks can repeat short headers thousands of times.
       Probe independent offsets inside the same anchor interval. */
    U64 a, b, c, d;
    memcpy(&a, p, 8);
    memcpy(&b, p+79, 8);
    memcpy(&c, p+341, 8);
    memcpy(&d, p+811, 8);
    if (a == b && b == c && c == d) return 0;
    return a ^ (b * 2654435761u) ^ (c * 2246822519u) ^ (d * 3266489917u);
}

static int build_index(void) {
    if (backing.disabled) return 0;
    if (backing.file) goto resume;
    backing.disabled = 1;
    wchar_t path[32768];
    DWORD n = GetEnvironmentVariableW(L"NVSB_BACKING_FILE", path, 32768);
    if (n < 4 || n >= 32768 || path[1] != L':' || path[2] != L'\\' || wcschr(path+2,L':')) return 0;
    wchar_t drive[] = {path[0], L':', L'\\', 0};
    if (GetDriveTypeW(drive) != DRIVE_FIXED) return 0;
    HANDLE h = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING,
                           FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_OVERLAPPED, NULL);
    if (h == INVALID_HANDLE_VALUE) return 0;
    BY_HANDLE_FILE_INFORMATION info;
    LARGE_INTEGER size;
    n = GetFinalPathNameByHandleW(h, path, 32768, FILE_NAME_NORMALIZED | VOLUME_NAME_DOS);
    if (n < 7 || n >= 32768 || wcsncmp(path,L"\\\\?\\",4) ||
        _wcsnicmp(path+4, drive, 3) || GetFileType(h) != FILE_TYPE_DISK ||
        !GetFileInformationByHandle(h, &info) ||
        (info.dwFileAttributes & (FILE_ATTRIBUTE_REPARSE_POINT | FILE_ATTRIBUTE_OFFLINE)) ||
        !GetFileSizeEx(h, &size) || size.QuadPart < TILE_BYTES || size.QuadPart > (64ll << 30)) {
        CloseHandle(h);
        return 0;
    }
    backing.file = h;
    backing.size = (U64)size.QuadPart;
    backing.window = malloc(TILE_BYTES);
    backing.index = calloc(INDEX_SIZE, sizeof(Anchor));
    if (!backing.window || !backing.index) goto fail;
    backing.disabled = 0;
resume:
    for (; backing.indexed + TILE_BYTES <= backing.size; backing.indexed += TILE_BYTES) {
        if (InterlockedCompareExchange(&backing.cancel, 0, 0)) return 0;
        U64 start = backing.indexed;
        if (!read_window(start, backing.window)) goto fail;
        for (unsigned j = 0; j < TILE_BYTES; j += ANCHOR_STEP) {
            U64 word = anchor_word(backing.window+j);
            if (!word || word == ~(U64)0) continue;
            Anchor *a = backing.index + anchor_slot(word);
            if (!a->word) *a = (Anchor){word, (unsigned)((start+j)/ANCHOR_STEP)};
        }
    }
    backing.disabled = 0;
    return 1;
fail:
    backing.disabled = 1;
    free(backing.window);
    free(backing.index);
    CloseHandle(backing.file);
    backing.file = NULL;
    return 0;
}

static U64 find_window(const unsigned char *p, U64 previous) {
    if (previous) {
        U64 next = previous-1 + TILE_BYTES;
        if (read_window(next, backing.window) && equal_bytes(p, backing.window, TILE_BYTES))
            return next+1;
    }
    /* Model tensors often start inside a file record. Probe every 8-byte
       alignment across two index intervals. Bound wasted reads on repeats. */
    unsigned hits = 0;
    for (unsigned j = 0; j < 2*ANCHOR_STEP; j += 8) {
        U64 word = anchor_word(p+j);
        if (!word || word == ~(U64)0) continue;
        Anchor a = backing.index[anchor_slot(word)];
        U64 source = (U64)a.ordinal * ANCHOR_STEP;
        if (a.word != word || source < j) continue;
        U64 off = source - j;
        if (read_window(off, backing.window) && equal_bytes(p, backing.window, TILE_BYTES))
            return off+1;
        if (++hits >= 3) break;
    }
    return 0;
}

static size_t file_bytes(void) {
    if (backing.thread) return (size_t)InterlockedCompareExchange64(&backing.released, 0, 0);
    size_t bytes = 0;
    for (size_t i = 0; i < count; ++i) {
        Block *b = blocks+i;
        if (b->disk) for (size_t k = 0; k < b->request / TILE_BYTES; k++)
            if (b->disk[k]) bytes += TILE_BYTES;
    }
    return bytes;
}

/* No CUDA calls here. Until the join only this worker may touch disk
 * offsets or snapshot pages. The broker reads an atomic progress count. */
static DWORD WINAPI match_parked(void *unused) {
    (void)unused;
    for (size_t i = 0; i < count; ++i) {
        Block *b = blocks+i;
        if (!b->disk || !b->valid) continue;
        if (!build_index()) return 0;
        for (size_t k = 0; k < b->request / TILE_BYTES; k++) {
            if (InterlockedCompareExchange(&backing.cancel, 0, 0)) return 0;
            size_t off = k*TILE_BYTES;
            if (zero_fill(b, off)) continue;
            unsigned char *p = b->snapshot+off;
            U64 source = b->disk[k], *hint = &b->disk[b->request / TILE_BYTES + k];
            if (!source && *hint == ~(U64)0) {
                *hint = 0; /* skip one expensive miss, then try again */
                continue;
            }
            if (!source && *hint && read_window(*hint-1, backing.window) &&
                equal_bytes(p, backing.window, TILE_BYTES)) source = *hint;
            if (!source) source = find_window(p, k ? b->disk[k-1] : 0);
            *hint = source ? source : ~(U64)0;
            unsigned state = !!b->valid + 2u * !!backing.file + 4u * !!source;
            if (file_gate[state] && VirtualFree(p, TILE_BYTES, MEM_DECOMMIT)) {
                if (!b->disk[k]) InterlockedAdd64(&backing.released, TILE_BYTES);
                b->disk[k] = source;
            }
        }
    }
    return 0;
}

static void join_matcher(void) {
    if (!backing.thread) return;
    InterlockedExchange(&backing.cancel, 1);
    if (WaitForSingleObject(backing.thread, INFINITE) != WAIT_OBJECT_0)
        fault("file-join", -1);
    CloseHandle(backing.thread);
    backing.thread = NULL;
}

static void reclaim_host(int parked) {
    if (!backing.threshold || backing.attempted || backing.disabled || !count) return;
    MEMORYSTATUSEX m = {.dwLength = sizeof(m)};
    if (!GlobalMemoryStatusEx(&m) || (m.ullAvailPhys >> 20) >= backing.threshold) return;
    int background = double_buffer && m.ullAvailPhys >= (1ull << 30);
    if (background && !parked) return;
    backing.attempted = 1;
    /* A later pressure probe can arrive after trim has popped the
       worker context, before this worker has ever needed a copy pool. */
    if (!pool.chunk) {
        CUcontext popped;
        CUDA(real_CtxPushCurrent(context));
        int ok = pool_init();
        CUDA(real_CtxPopCurrent(&popped));
        if (!ok) return;
    }
    backing.cancel = 0;
    backing.released = file_bytes();
    if (background) {
        /* A failed launch leaves all private copies intact. */
        backing.thread = CreateThread(NULL, 0, match_parked, NULL, 0, NULL);
    } else match_parked(NULL);
}

static U64 disk_source(const Block *b, size_t off) {
    return b->disk && off / TILE_BYTES < b->request / TILE_BYTES ? b->disk[off / TILE_BYTES] : 0;
}

/* An active app can dirty every tile before it yields again. Reserve the
 * commit charge before reopening. No file-backed page is touched here. */
static int commit_for_next_save(void) {
    for (size_t i = 0; i < count; i++) {
        Block *b = blocks+i;
        if (b->disk && !VirtualAlloc(b->snapshot, b->request, MEM_COMMIT, PAGE_READWRITE)) return 0;
    }
    return 1;
}

static void invalidate_written_tiles(Block *b) {
    if (!b->disk || b->skip) return;
    for (size_t k = 0; k < b->request / TILE_BYTES; ++k)
        if (!b->actions || b->actions[k] != 2) b->disk[k] = 0;
}
