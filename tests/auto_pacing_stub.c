/* Use actual open-file-description locks in a private temporary directory. */
#define VRAMSHIFT_LIVE
#define VRAMSHIFT_GRAPH_PACING
#include "../experiment/auto_linux.c"
#include <assert.h>

static void rate_limits(void) {
    assert(pace_faster(10, 21, 256, 512));
    assert(!pace_faster(10, 20, 256, 512));
    assert(!pace_faster(5, 100, 256, 512));
    assert(!pace_faster(10, 1024, 256, 512));
    assert(!pace_faster(10, 40, 256, 511));
    assert(!pace_faster(10, 100, 256, UINT64_MAX));
    assert(!pace_faster(UINT32_MAX, 12, 1, 512));
    for (unsigned i = 0; i < 16; ++i) assert(pace_candidate[i] == (i == 15));
    Pace p = {0};
    assert(!pace_poll(&p, UINT64_MAX));
    assert(!pace_poll(&p, 0));
    assert(pace_measure(&p, 1000, 1) && p.mode == PACE_REFERENCE);
    p.count = 10;
    p.seen = 1240;
    assert(pace_measure(&p, 1256, 1) && p.mode == PACE_TRIAL);
    p.count = 21;
    p.seen = 1750;
    assert(pace_measure(&p, 1768, 1) && p.mode == PACE_TRIAL);
    p.count = 20;
    p.seen = 2200;
    assert(!pace_measure(&p, 2280, 1) && p.mode == PACE_IDLE);
    assert(p.cooldown == 4280 && !pace_poll(&p, 2270));
    p = (Pace){.mode=PACE_TRIAL, .seen=1000, .start=1000};
    assert(pace_measure(&p, 1129, 0) && p.mode == PACE_IDLE);
    p = (Pace){.mode=PACE_TRIAL, .seen=1000, .start=1000, .last=1000};
    assert(!pace_poll(&p, 1090) && p.mode == PACE_IDLE);
}

static void paired(int peer, int queued, unsigned expected) {
    int waiter = AUTO_OPEN("waiters");
    assert(waiter >= 0);
    if (queued) assert(acquire(waiter, 0, 0));
    unsigned delay = 0;
    for (uint64_t now = 912; now <= 1216; now += 16) {
        uint64_t index = pace_side + now/pace_tick;
        assert(!pace_lock(peer, index, 1, PACE_CLAIM));
        delay = pace_delay(now);
        if (now < 1216) assert(!delay);
        assert(!pace_lock(peer, index, 1, PACE_RELEASE));
        assert(seat == 1 && !solo);
    }
    assert(delay == expected);
    assert(pace_lock(peer, mark, 1, PACE_PROBE) == (expected != 0 || queued));
    if (expected) {
        /* The marker is visible up to the next window, then expires
           even while this owner keeps the reservation. */
        assert(mark == (1216 + 64)/pace_tick);
        assert(pace_lock(peer, 1216/pace_tick - 2, 7, PACE_PROBE) == 1);
        assert(!pace_lock(peer, 1328/pace_tick - 2, 7, PACE_PROBE));
        assert(!pace_delay(1217));
    }
    uint64_t old = mark;
    pace_close();
    assert(!FILE_OK(hints) && !pace_lock(peer, old, 1, PACE_PROBE));
    close(waiter);
}

int main(void) {
    rate_limits();
    directory_fd = open(".", O_DIRECTORY | O_CLOEXEC | O_RDONLY);
    assert(directory_fd >= 0);
    waiters = AUTO_OPEN("waiters");
    int normal = AUTO_OPEN("graphs-normal"), low = AUTO_OPEN("graphs-low");
    assert(normal >= 0 && low >= 0 && waiters >= 0);
    quantum = auto_quantum[1];
    for (unsigned i = 0; i < 100; ++i) {
        seat = i%2 ? 0 : 3;
        assert(!pace_delay(500+i));
    }
    assert(!FILE_OK(hints));
    seat = 1;
    paired(normal, 0, 64);
    paired(low, 0, 0);
    paired(normal, 1, 0);
    /* A marker failure disables hints for this grant only. */
    assert(pace_lock(-1, 0, 1, PACE_PROBE) == 2);
    assert(pace_lock(normal, 70, 1, PACE_CLAIM) == 0);
    for (unsigned i = 0; i < 8; ++i) assert(!pace_delay(1120));
    assert(disabled && seat == 1 && !FILE_OK(hints));
    close(normal);
    close(low);
    detach_files();
    assert(!disabled && !seat && !FILE_OK(hints));
    return 0;
}
