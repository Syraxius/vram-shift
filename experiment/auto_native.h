/* CUDA loads us at initialization in an opted-in user session. No process
 * discovery, commands from other processes or external shutdown dependency.
 * Exclusive and bounded reader grants last until parking completes, even on retries.
 * A shared lock on demand advertises a waiter without a stale queue on exit. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include "automatic.h"
#if defined(_WIN32) || defined(VRAMSHIFT_LIVE)
#include "auto_pair.h"
#endif

static char program[1024], priority[8] = "normal";
static unsigned quantum, turns;
static int automatic;

#ifdef _WIN32
#include <shlobj.h>
typedef HANDLE AutoFile;
static wchar_t directory[1024];
static AutoFile open_auto_file(const wchar_t *leaf, int mode) {
    wchar_t path[1200];
    if (swprintf(path, 1200, L"%ls\\vramshift-auto\\%ls", directory, leaf) < 0) return INVALID_HANDLE_VALUE;
    return CreateFileW(path, mode ? GENERIC_READ | GENERIC_WRITE : GENERIC_READ,
        FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, NULL,
        mode == 2 ? CREATE_NEW : mode ? OPEN_ALWAYS : OPEN_EXISTING,
        mode == 2 ? FILE_FLAG_DELETE_ON_CLOSE : FILE_ATTRIBUTE_NORMAL, NULL);
}
#define FILE_OK(f) ((f) && (f) != INVALID_HANDLE_VALUE)
#define AUTO_CLOSE CloseHandle
#define AUTO_OPEN(s) open_auto_file(L##s, 1)
static int acquire(AutoFile f, int exclusive, int wait) {
    OVERLAPPED offset = {0};
    return LockFileEx(f, (exclusive ? LOCKFILE_EXCLUSIVE_LOCK : 0) |
        (wait ? 0 : LOCKFILE_FAIL_IMMEDIATELY), 0, 1, 0, &offset) != 0;
}
static int release_file(AutoFile f) {
    OVERLAPPED offset = {0};
    return UnlockFileEx(f, 0, 1, 0, &offset) != 0;
}
static int read_setting(const wchar_t *leaf, char *buf, DWORD cap) {
    AutoFile f = open_auto_file(leaf, 0);
    if (!FILE_OK(f)) return 0;
    DWORD size = 0;
    int ok = ReadFile(f, buf, cap, &size, NULL) && size < cap;
    CloseHandle(f);
    if (ok) buf[size] = 0;
    return ok;
}
#define SETTING(leaf,buf) read_setting(L##leaf, buf, sizeof(buf))
static int identity(char *library) {
    wchar_t exe[1024], path[1024], inherited[1024];
    HMODULE self;
    DWORD n = GetEnvironmentVariableW(L"LOCALAPPDATA", directory, 1024);
    if (!n || n >= 1024 || IsUserAnAdmin() ||
        !GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS |
            GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT, (LPCWSTR)(void *)identity, &self)) return 0;
    n = GetModuleFileNameW(self, path, 1024);
    if (!n || n >= 1024 || GetEnvironmentVariableW(L"CUDA_INJECTION64_PATH", inherited, 1024) != n ||
        _wcsicmp(inherited, path) ||
        !WideCharToMultiByte(CP_UTF8, 0, inherited, -1, library, 4096, NULL, NULL)) return 0;
    n = GetModuleFileNameW(NULL, exe, 1024);
    if (!n || n >= 1024) return 0;
    wchar_t *base = wcsrchr(exe, L'\\');
    return base && WideCharToMultiByte(CP_UTF8, 0, base+1, -1, program, sizeof program, NULL, NULL);
}
#else
typedef int AutoFile;
static int directory_fd = -1;
static AutoFile open_auto_file(const char *leaf, int mode) {
    return openat(directory_fd, leaf, O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK |
        (mode ? O_RDWR | O_CREAT : O_RDONLY), 0600);
}
#define FILE_OK(f) ((f) >= 0)
#define AUTO_CLOSE close
#define AUTO_OPEN(s) open_auto_file(s, 1)
static int acquire(AutoFile f, int exclusive, int wait) {
    int rc;
    do rc = flock(f, (exclusive ? LOCK_EX : LOCK_SH) | (wait ? 0 : LOCK_NB));
    while (rc && errno == EINTR);
    return !rc;
}
static int release_file(AutoFile f) { return !flock(f, LOCK_UN); }
static int read_setting(const char *leaf, char *buf, size_t cap) {
    int fd = open_auto_file(leaf, 0);
    if (fd < 0) return 0;
    ssize_t n = read(fd, buf, cap);
    close(fd);
    if (n < 0 || (size_t)n >= cap) return 0;
    buf[n] = 0;
    return 1;
}
#define SETTING(leaf,buf) read_setting(leaf, buf, sizeof(buf))
static int identity(char *library) {
    const char *base = getenv("XDG_CONFIG_HOME"), *tail = "/vramshift-auto";
    if (!base || !*base) { base = getenv("HOME"); tail = "/.config/vramshift-auto"; }
    char path[4096];
    Dl_info info;
    const char *loader = getenv("CUDA_INJECTION64_PATH");
    if (getuid() != geteuid() || !getuid() || getgid() != getegid() ||
        !loader || !dladdr((void *)identity, &info) || strcmp(loader, info.dli_fname) ||
        strlen(loader) >= 4096 || !base || base[0] != '/' ||
        snprintf(path, sizeof path, "%s%s", base, tail) >= (int)sizeof path) return 0;
    strcpy(library, loader);
    struct stat st;
    directory_fd = open(path, O_DIRECTORY | O_CLOEXEC | O_NOFOLLOW | O_RDONLY);
    if (directory_fd < 0 || fstat(directory_fd, &st) || st.st_uid != getuid() || (st.st_mode & 0077)) return 0;
    ssize_t len = readlink("/proc/self/exe", path, sizeof path);
    if (len <= 0 || (size_t)len >= sizeof path) return 0;
    path[len] = 0;
    char *name = strrchr(path, '/');
    if (!name || strlen(++name) >= sizeof program) return 0;
    strcpy(program, name);
    return 1;
}
#endif

#ifdef _WIN32
static AutoFile lease, demand, row;
#define MATCH _stricmp
#else
static AutoFile lease = -1, demand = -1, row = -1, waiters = -1;
#define MATCH strcmp
#endif

#if defined(_WIN32) || defined(VRAMSHIFT_LIVE)
/* Queue holders use a shared signal lock. Another scheduler may briefly
 * hold the exclusive probe lock. A failed exclusive probe alone cannot
 * distinguish those two cases. Never block while observing a peer. */
static unsigned probe_lock(AutoFile file, int exclusive) {
    if (acquire(file, exclusive, 0)) return release_file(file) ? 0 : 2;
#ifdef _WIN32
    return GetLastError() == ERROR_LOCK_VIOLATION ? 1 : 2;
#else
    return errno == EWOULDBLOCK || errno == EAGAIN ? 1 : 2;
#endif
}

static int demand_present(AutoFile file) {
    unsigned first = probe_lock(file, 1);
    unsigned shared = first == 1 ? probe_lock(file, 0) : 0;
    /* A successful shared probe may also mean that the original owner
       has already left. Release our probe before testing this again. */
    unsigned retry = first == 1 && !shared ? probe_lock(file, 1) : 0;
    return auto_poll[first + 3 * shared + 9 * retry];
}

static WarmSample warm;
static IdleProbe initial_idle;
static ActiveProbe active_probe;
static int seat, solo, both;
static uint64_t scratch_left;
/* Once a shared working set grows, require two fresh writer grants
 * with no growth. Allocator churn must not oscillate into sharing. */
static int after_growth, writer_grew;
static int may_sample(void) {
    return auto_sample[((seat == 0 || both) && !solo) + 2 * after_growth + 4 * writer_grew];
}
/* The two fresh writer grants after shared growth are never shortened. */
static int first_writer(void) {
    return turns == 1 && !warm.peak && !after_growth && may_sample();
}
#ifdef _WIN32
static AutoFile seats[2], pressure, restoring, capture_file, offer, join_signal;
#else
static AutoFile seats[2] = {-1, -1}, pressure = -1, restoring = -1, capture_file = -1;
static AutoFile offer = -1, join_signal = -1;
#endif
static AutoFile interest = (AutoFile)-1;
/* Announce actual waiting separately from interest while asleep. Both
 * handles are closed on fork and detach as well as ordinary cancellation. */
static AutoFile pulse = (AutoFile)-1, request_signal = (AutoFile)-1;
static int capture_held;
#ifdef _WIN32
static int restore_fits(void);
#endif

static void finish_admission(void) {
    if (FILE_OK(restoring)) AUTO_CLOSE(restoring);
    restoring = (AutoFile)-1;
}

static int ordinary_waiter(void) {
#ifdef _WIN32
    return demand_present(demand);
#else
    return demand_present(waiters);
#endif
}

#ifdef VRAMSHIFT_GRAPH_PACING
#include "auto_pacing.h"
#endif

/* An offer is only an invitation to try. It never authorizes a CUDA
 * submission. The joiner must still obtain the lease and a free slot. */
static int joining(void) {
    return both && FILE_OK(join_signal) && probe_lock(join_signal, 0) == 1;
}

/* A measured, successfully parked writer can signal interest during
 * its entire sleep. A stale signal cannot request a checkpoint. */
static void withdraw_interest(void) {
    if (FILE_OK(pulse)) AUTO_CLOSE(pulse);
    pulse = (AutoFile)-1;
    if (FILE_OK(interest)) AUTO_CLOSE(interest);
    interest = (AutoFile)-1;
}

static void signal_interest(const WarmSample *sample) {
    if (FILE_OK(interest)) return;
    if (sample->proven && turns == 1 && !seat && !solo && !after_growth) {
        interest = AUTO_OPEN("joining");
        if (FILE_OK(interest) && !acquire(interest, 1, 0)) withdraw_interest();
    }
}

static int active_request(int regular, int interested) {
    if (regular || !interested || !both || !FILE_OK(request_signal)) return 0;
    int live = probe_lock(request_signal, 0) == 1;
    return auto_active_request[!!regular + 2 * (seat == 3 && first_writer() && !capture_held) +
                               4 * !!interested + 8 * live];
}

/* Only the submission gate can consume the measurement or mark growth.
 * A vanished requester must not leave a sample for a future attempt. */
static int active_due(int regular, int interested, int idle, uint64_t now) {
    if (!active_request(regular, interested)) {
        active_probe = (ActiveProbe){0};
        return 0;
    }
    return active_probe.sample.peak ? active_spaced(&active_probe, now) : !idle;
}

static int still_requested(void) {
    return active_request(ordinary_waiter(), joining());
}

enum { STAY, INVITE, PARK };
static unsigned standby_action(int eligible) {
    return auto_standby[ordinary_waiter() + 2 * joining() + 4 * !!eligible];
}

static void decline_offer(void) {
    if (FILE_OK(offer)) AUTO_CLOSE(offer);
    if (FILE_OK(join_signal)) AUTO_CLOSE(join_signal);
    if (FILE_OK(request_signal)) AUTO_CLOSE(request_signal);
    offer = join_signal = request_signal = (AutoFile)-1;
    active_probe = (ActiveProbe){0};
}

static void end_offer(void) {
    decline_offer();
    both = 0;
}

/* The caller holds the closed submission gate at a verified safe point.
 * A failed unlock leaves the original owner responsible for both slots. */
static int share_here(const WarmSample *sample) {
    if (!both || !sample->proven) return 0;
    int dual = seat == 3 && first_writer() && !capture_held;
    if (!auto_share_here[dual + 2 * !!sample->proven + 4 * joining() + 8 * !ordinary_waiter()])
        return 0;
    if (!release_file(seats[1])) return 0;
    seat = 1;
    scratch_left = scratch_limit(sample);
    end_offer();
    return 1;
}

static void reserve_seat(int cold) {
    if (solo || (!cold && !warm.proven)) return;
    /* Only one warm restore can spend the current free-memory sample.
       A concurrent applicant falls back to the ordinary exclusive queue. */
    restoring = AUTO_OPEN("restoring");
    if (!FILE_OK(restoring) || !acquire(restoring, 1, 0)) return;
    if (!cold && turns == 1 && !after_growth) scratch_left = scratch_limit(&warm);
#ifdef _WIN32
    if (!cold && !restore_fits()) return;
#endif
    capture_file = AUTO_OPEN("capture");
    if (!FILE_OK(capture_file)) return;
    if (!FILE_OK(seats[0])) seats[0] = AUTO_OPEN("resident-a");
    if (!FILE_OK(seats[1])) seats[1] = AUTO_OPEN("resident-b");
    if (!FILE_OK(seats[0]) || !FILE_OK(seats[1])) return;
    if (cold) {
        if (!acquire(seats[0], 1, 0) || !acquire(seats[1], 1, 0)) return;
        join_signal = AUTO_OPEN("joining");
        request_signal = AUTO_OPEN("pair-request");
        offer = AUTO_OPEN("pair-offer");
        if (!FILE_OK(join_signal) || !FILE_OK(offer) || !acquire(offer, 1, 0)) return;
        both = 1;
        seat = 3;
        finish_admission();
        return;
    }
    for (int i = 0; i < 2; ++i) {
        if (FILE_OK(seats[i]) && acquire(seats[i], 1, 0)) {
            seat = i+1;
            return;
        }
    }
}
static void clear_pressure(void) {
    if (FILE_OK(pressure)) AUTO_CLOSE(pressure);
    pressure = (AutoFile)-1;
}
/* Two simultaneous capture regions could both refuse to park when
 * their allocators need room. Serialize only those regions. A waiter
 * has not entered CUDA and can be parked by the ordinary controller. */
static int can_capture(void) {
    if (!seat || seat == 3 || capture_held) return 1;
    capture_held = acquire(capture_file, 1, 0);
    return capture_held;
}
static void release_capture(void) {
    if (capture_held && release_file(capture_file)) capture_held = 0;
}

static void drop_seat(void) {
#ifdef VRAMSHIFT_GRAPH_PACING
    pace_close();
#endif
    scratch_left = 0;
    finish_admission();
    end_offer();
    if (FILE_OK(capture_file)) AUTO_CLOSE(capture_file);
    capture_file = (AutoFile)-1;
    capture_held = 0;
    for (int i = 0; i < 2; ++i) {
        if (FILE_OK(seats[i])) AUTO_CLOSE(seats[i]);
        seats[i] = (AutoFile)-1;
    }
    clear_pressure();
    seat = 0;
}

/* Only a known-size ordinary allocation can consume a reservation.
 * Admission changes and debits are serialized by the submission gate. */
static inline int use_scratch(uint64_t n, uint64_t quantum) {
    return scratch_left && (seat == 1 || seat == 2) && !capture_held && !solo &&
        debit_scratch(&scratch_left, n, quantum);
}

/* Called under the submission gate when active, or by its sole owner
 * during a failed restore. No lock conversion. A grower must acquire BOTH
 * slots or be parked and re-enter as a writer. A second requester can
 * independently park, even if both applications ask at the same time. */
static int room_for_growth(void) {
    if (!seat) {
        if (after_growth) writer_grew = 1;
        return 1;
    }
    if (seat == 3) {
        if (active_probe.sample.peak) active_probe.changed = 1;
        return 1;
    }
#ifdef VRAMSHIFT_GRAPH_PACING
    pace_close();
#endif
    scratch_left = 0;
    solo = 1;
    AutoFile other = seats[2-seat];
    if (FILE_OK(other) && acquire(other, 1, 0)) {
        seat = 3;
        clear_pressure();
        return 1;
    }
    if (!FILE_OK(pressure)) {
#ifdef _WIN32
        pressure = AUTO_OPEN("demand");
#else
        pressure = AUTO_OPEN("waiters");
#endif
        if (FILE_OK(pressure) && !acquire(pressure, 0, 0)) clear_pressure();
    }
    return 0;
}
#endif

static void detach_files(void) {
#if defined(_WIN32) || defined(VRAMSHIFT_LIVE)
    withdraw_interest();
    drop_seat();
#endif
    if (FILE_OK(lease)) AUTO_CLOSE(lease);
    if (FILE_OK(demand)) AUTO_CLOSE(demand);
    if (FILE_OK(row)) AUTO_CLOSE(row);
#ifndef _WIN32
    if (directory_fd >= 0) close(directory_fd);
    if (FILE_OK(waiters)) close(waiters);
    directory_fd = lease = demand = row = waiters = -1;
#else
    lease = demand = row = NULL;
#endif
}

static void show_state(const char *state, size_t mib) {
    char text[1280];
    int size = snprintf(text, sizeof text, "%s\t%s\t%u\t%zu\t%s\n",
        state, priority, turns, mib, program);
    if (size < 1 || size >= (int)sizeof text) return;
#ifdef _WIN32
    DWORD n;
    SetFilePointer(row, 0, NULL, FILE_BEGIN);
    if (WriteFile(row, text, size, &n, NULL) && n == (DWORD)size) SetEndOfFile(row);
#else
    if (pwrite(row, text, size, 0) == size && ftruncate(row, size)) return;
#endif
}
static int registration(void) {
    char enabled[4096], path[4096], rules[16384];
    if (!identity(path) || !SETTING("enabled", enabled) || strcmp(enabled, path) ||
        !program[0] || strpbrk(program, "\r\n\t") || !SETTING("rules", rules)) return 0;
    for (char *p = rules, *next; *p; p = next+1) {
        next = strchr(p, '\n');
        if (!next) return 0;
        *next = 0;
        char *name = strchr(p, '\t');
        if (!name) return 0;
        *name++ = 0;
        if (!MATCH(name, program)) {
            if (strcmp(p, "low") && strcmp(p, "normal") && strcmp(p, "high")) return 0;
            strcpy(priority, p);
            break;
        }
    }
    quantum = auto_quantum[!strcmp(priority,"low") ? 0 : !strcmp(priority,"high") ? 2 : 1];
    lease = AUTO_OPEN("lease");
#ifdef _WIN32
    demand = AUTO_OPEN("demand");
    wchar_t file[64];
    swprintf(file, 64, L"app-%lu", GetCurrentProcessId());
    row = open_auto_file(file, 2);
#else
    demand = AUTO_OPEN("high-demand");
    waiters = AUTO_OPEN("waiters");
    if (!FILE_OK(waiters)) return 0;
    char file[64];
    snprintf(file, sizeof file, "app-%d", getpid());
    row = open_auto_file(file, 1);
    if (!FILE_OK(row) || !acquire(row, 1, 0)) return 0;
#endif
    if (!FILE_OK(lease) || !FILE_OK(demand) || !FILE_OK(row)) return 0;
    automatic = 1;
    return 1;
}

#ifdef VRAMSHIFT_RETURN_WINDOW
static int window_queue(AutoFile file, int exclusive);
#endif
#ifdef _WIN32
static int queued_turn(int exclusive) {
    if (!acquire(demand, 0, 1)) return 0;
#ifdef VRAMSHIFT_RETURN_WINDOW
    int ok = window_queue(lease, exclusive);
#else
    int ok = acquire(lease, exclusive, 1);
#endif
    release_file(demand);
    return ok;
}
#else
/* Prefer high-priority starters. Other waiters join the blocking OS queue
 * after a bounded grace period to prevent indefinite priority deferral. */
static int queued_turn(int exclusive) {
    int high = quantum == auto_quantum[2];
    if (!acquire(waiters, 0, 1)) return 0;
    if (high && !acquire(demand, 0, 1)) {
        release_file(waiters);
        return 0;
    }
    int owns = 0;
    if (!high) {
        for (unsigned waited = 0; waited < 8; ++waited) {
            if (acquire(demand, 1, 0)) {
                owns = acquire(lease, exclusive, 0);
                release_file(demand);
                break;
            }
            usleep(quantum == auto_quantum[0] ? 60000 : 30000);
        }
    }
    if (!owns) owns = acquire(lease, exclusive, 1);
    if (high) release_file(demand);
    release_file(waiters);
    return owns;
}
#endif

#if defined(_WIN32) || defined(VRAMSHIFT_LIVE)
/* We hold a shared lease but no slot, capture or restore lock. Bound
 * the invitation, and abandon it immediately for a regular queue. */
static void request_slot(void) {
    AutoFile owner = AUTO_OPEN("pair-offer");
    if (!FILE_OK(owner)) return;
    if (probe_lock(owner, 0) == 1) {
        signal_interest(&warm);
        if (FILE_OK(interest)) {
            pulse = AUTO_OPEN("pair-request");
            if (FILE_OK(pulse) && !acquire(pulse, 1, 0)) {
                AUTO_CLOSE(pulse);
                pulse = (AutoFile)-1;
            }
        }
        for (unsigned n = 0; FILE_OK(interest) && n < 72; ++n) {
            if (probe_lock(owner, 0) != 1 || ordinary_waiter()) break;
#ifdef _WIN32
            Sleep(5);
#else
            usleep(5000);
#endif
        }
    }
    AUTO_CLOSE(owner);
}
#endif

static int take_turn(void) {
#if defined(_WIN32) || defined(VRAMSHIFT_LIVE)
    /* Never wait for a lease while occupying a slot. A writer queued
       ahead of that reader might be waiting for the slot to drain. */
    /* Only a cold start behind an existing writer can use this route.
       The shared lease excludes writers and owning BOTH slots excludes
       readers. No lock is converted while any mapping is live. */
    int cold = !turns && !warm.proven && probe_lock(lease, 0) == 1;
    if (cold || (warm.proven && !solo)) {
        if (cold) {
            if (!queued_turn(0)) return 0;
        } else {
            if (!acquire(lease, 0, 0) && !queued_turn(0)) return 0;
            if (turns == 1) {
                request_slot();
                withdraw_interest();
            }
        }
        reserve_seat(cold);
        if (seat) return 1;
        drop_seat();
        if (!release_file(lease)) return 0;
    }
#endif
    if (!queued_turn(1)) return 0;
#if defined(_WIN32) || defined(VRAMSHIFT_LIVE)
    if (solo) {
        /* Discard both historical observations only after reacquiring
           the writer lock. Every later growth restarts qualification. */
        warm = (WarmSample){0};
        after_growth = 1;
        solo = 0;
    }
    writer_grew = 0;
#endif
    return 1;
}

static inline int end_turn(void) {
    if (!release_file(lease)) return 0;
#if defined(_WIN32) || defined(VRAMSHIFT_LIVE)
    drop_seat();
#endif
    return 1;
}
