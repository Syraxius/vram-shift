/* Deterministic lock conflicts for the production Windows ledger.
 * Model each open as a distinct handle, with one locked range per handle. */
#include <assert.h>
#include <stdint.h>
#include <stddef.h>
#include <string.h>
typedef uint64_t U64;
typedef uint32_t DWORD;
typedef struct { DWORD Offset; } OVERLAPPED;
typedef int AutoFile;
#define INVALID_HANDLE_VALUE 0
#define FILE_OK(f) ((f)>0)
#define LOCKFILE_EXCLUSIVE_LOCK 1
#define LOCKFILE_FAIL_IMMEDIATELY 2
#define ERROR_LOCK_VIOLATION 33
#define CAP (24564ull<<20)
static struct { int kind; DWORD start, end; } files[64];
static struct { int proven; } warm;
static int turns, seat, solo, automatic=1;
static size_t charge;
static int error, fail_query, opens, signal, ack, pulses;
static int AUTO_OPEN(const char *name) {
    int fd=++opens;
    assert(fd<64);
    files[fd].kind=!strcmp(name,"return-size")?1:!strcmp(name,"return-space")?2:3;
    return fd;
}
static void AUTO_CLOSE(int fd) {
    assert(files[fd].kind);
    memset(&files[fd],0,sizeof files[fd]);
    if (fd==signal) signal=0;
}
static int LockFileEx(int fd,int flags,int unused,DWORD n,int hi,OVERLAPPED *o) {
    assert(flags==3 && !hi && !unused && n && !files[fd].end);
    if (fail_query) { error=5; return 0; }
    for (int i=1;i<=opens;++i) {
        if (files[i].kind==files[fd].kind && files[i].end>o->Offset &&
            files[i].start<o->Offset+n) { error=ERROR_LOCK_VIOLATION; return 0; }
    }
    files[fd].start=o->Offset;
    files[fd].end=o->Offset+n;
    return 1;
}
static int UnlockFileEx(int fd,int unused,DWORD n,int hi,OVERLAPPED *o) {
    assert(!unused && !hi && files[fd].start==o->Offset && files[fd].end==o->Offset+n);
    files[fd].end=0;
    return 1;
}
static int GetLastError(void) { return error; }
static int acquire(int fd,int exclusive,int wait) {
    assert(!signal && files[fd].kind==3 && exclusive && wait);
    signal=fd;
    return 1;
}
static void Sleep(int ms) {
    assert(signal && ms==5);
    ++pulses;
    if (ack) {
        AUTO_CLOSE(ack);
        ack=0;
    }
}
#include "../experiment/auto_window.h"

int main(void) {
    U64 limit=window_limit(CAP);
    assert(!window_since);
    assert(window_lock(0,0,1,0)<0 && !window_edge(0,limit,1,1));
    window_announce();
    assert(!window_hint);
    turns=1;
    charge=16000ull<<20;
    window_observe();
    window_announce();
    assert(window_hint && window_peer(limit)==16000);
    fail_query=1;
    assert(!window_peer(limit));
    fail_query=0;
    /* Enough room, but only at the opposite edge. */
    int left=AUTO_OPEN("return-space");
    assert(window_edge(left,limit,limit-16000,1));
    window_admit(0);
    assert(window_fast && !window_hint && window_allowance==charge && !pulses);
    /* A one-byte overshoot must recall before ordinary growth. */
    ack=left;
    window_growth(1);
    assert(!window_allowance && !ack && !signal && pulses==1);
    /* The previous hint was valid, but somebody else won the race.
     * A timeout or an I/O error must not give a reservation to this writer. */
    left=AUTO_OPEN("return-space");
    assert(window_edge(left,limit,limit-15999,1));
    window_announce();
    window_admit(0);
    assert(!window_allowance && !window_fast && !signal && pulses==1501);
    fail_query=1;
    assert(!window_recall(16000));
    fail_query=0;
    ack=left;
    window_admit(1);
    assert(!window_allowance && !window_fast && !ack && !signal);
    /* A shared seat cancels even a valid announcement. */
    window_announce();
    seat=1;
    window_admit(0);
    assert(!window_hint && !window_allowance && !window_fast);
    for (int fd=1;fd<=opens;++fd) assert(!files[fd].kind);
    return 0;
}
