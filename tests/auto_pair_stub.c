/* Use the production Linux lock implementation with independent kernel
 * file descriptions. No GPU, CUDA library or privileged operations. */
#define VRAMSHIFT_LIVE
#include "../experiment/auto_linux.c"
#include <assert.h>

static void sizes(void) {
    WarmSample s = {0};
    const uint64_t g = 1ull << 30;
    for (uint64_t i = 0; i < 8; ++i) {
        observe_warm(&s, 8*g, 8*g - i*g, 0);
        assert(!s.proven);
        observe_warm(&s, 8*g, 8*g - i*g, 0);
        assert(s.proven == (i > 0 && i <= 3));
    }
    observe_warm(&s, 8*g, 5*g, 0);
    observe_warm(&s, 8*g, 5*g, 0);
    assert(warm_fits(&s, 8*g, 3*g + g/2));
    assert(!warm_fits(&s, 8*g, 3*g + g/2 - 1));
    assert(!warm_fits(&s, 7*g, 7*g) && !warm_fits(&s, 8*g, 9*g));
    observe_warm(&s, 8*g, 5*g - auto_drift, 0);
    assert(s.proven);
    observe_warm(&s, 8*g, 5*g + 1, 0);
    assert(!s.proven);
    observe_warm(&s, 8*g, 5*g, 5*g);
    observe_warm(&s, 8*g, 5*g, 5*g);
    assert(!s.proven);
    observe_warm(&s, 0, 0, 0);
    assert(!s.proven && !s.peak);
    observe_warm(&s, 8*g, 9*g, 0);
    assert(!s.proven && !s.peak);
    observe_warm(&s, UINT64_MAX, 0, 0);
    observe_warm(&s, UINT64_MAX, 0, 0);
    assert(!s.proven);
}

static void idle_samples(void) {
    const uint64_t g = 1ull << 30;
    WarmSample none = {0}, good = {8*g, 3*g, 0};
    IdleProbe p = {0};
    assert(!begin_idle_probe(&p, none, 1, 1, 7, 50));
    assert(!begin_idle_probe(&p, good, 1, 1, 7, 80)); /* never retry */
    for (unsigned i = 0; i < 16; ++i) {
        p = (IdleProbe){ .tried = !(i & 2) };
        WarmSample sample = good;
        sample.peak = (sample.total - auto_margin) / 2 + !(i & 8);
        assert(begin_idle_probe(&p, sample, i & 1, i & 4, 7, 50) == (i == 15));
    }
    for (unsigned i = 0; i < 16; ++i) {
        p = (IdleProbe){0};
        if (i & 2) assert(begin_idle_probe(&p, good, 1, 1, 7, 50));
        WarmSample s = idle_prior(&p, none, i & 1, (i & 4) ? 7 : 8, (i & 8) ? 82 : 81);
        observe_warm(&s, 8*g, 5*g, 0);
        assert(s.proven == (i == 15));
        assert(!idle_prior(&p, none, 1, 7, 100).peak); /* failed checkpoint */
    }
    p = (IdleProbe){0};
    assert(begin_idle_probe(&p, good, 1, 1, 7, UINT64_MAX - 5));
    assert(!idle_prior(&p, none, 1, 7, 50).peak);
    p = (IdleProbe){0};
    assert(begin_idle_probe(&p, good, 1, 1, 7, 50));
    WarmSample s = idle_prior(&p, none, 1, 7, 82);
    observe_warm(&s, 8*g, 5*g - auto_drift - 1, 0);
    assert(!s.proven);
}

static void scratch_bounds(void) {
    const uint64_t g = 1ull << 30, q = auto_scratch_quantum;
    WarmSample s = {8*g, 3*g, 0};
    assert(!scratch_limit(&s));
    s.proven = 1;
    assert(scratch_limit(&s) == 64ull << 20);
    s.peak = (s.total - auto_margin)/2;
    assert(!scratch_limit(&s));
    --s.peak;
    assert(scratch_limit(&s) == 1);
    s.total = auto_margin-1;
    assert(!scratch_limit(&s));
    uint64_t left = auto_scratch_cap;
    assert(!debit_scratch(&left, 0, q) && !debit_scratch(&left, 1, 0));
    assert(!debit_scratch(&left, UINT64_MAX, q) && !debit_scratch(&left, 1, UINT64_MAX));
    assert(left == auto_scratch_cap);
    for (uint64_t unit = 0; unit <= 17; ++unit)
        for (uint64_t initial = 0; initial <= 65; ++initial)
            for (uint64_t n = 0; n <= 67; ++n) {
                left = initial;
                uint64_t rounded = unit;
                if (unit) while (rounded < n) rounded += unit;
                int accepted = unit && n && rounded <= initial;
                assert(debit_scratch(&left, n, unit) == accepted);
                assert(left == (accepted ? initial - rounded : initial));
            }
    MemoryV2 v = {0, 8*g, g/2, 4*g, 4*g};
    assert(usable_memory(v).total == 8*g - g/2);
    v.used -= g/2;
    assert(usable_memory(v).used == v.used && usable_memory(v).free == v.free);
    ++v.used;
    assert(!usable_memory(v).total);
    v.reserved = UINT64_MAX;
    assert(!usable_memory(v).total);
    v.reserved = g/2;
    v.free = 8*g;
    assert(!usable_memory(v).total);
}

static void busy_samples(void) {
    const uint64_t g = 1ull << 30;
    WarmSample one = {8*g, 3*g, 0}, two = {8*g, 3*g, 1};
    ActiveProbe probe = {0};
    assert(active_step(&probe, one, 0, 0) == REFUSE_ACTIVE);
    assert(active_step(&probe, one, 1, 11) == RETRY_ACTIVE);
    assert(!active_spaced(&probe, 42) && active_spaced(&probe, 43));
    assert(active_step(&probe, two, 1, 42) == REFUSE_ACTIVE);
    assert(!probe.sample.peak);
    assert(active_step(&probe, one, 1, 99) == RETRY_ACTIVE);
    assert(active_step(&probe, two, 1, 1) == REFUSE_ACTIVE);
    assert(active_step(&probe, one, 1, 99) == RETRY_ACTIVE);
    assert(active_step(&probe, two, 0, 148) == REFUSE_ACTIVE);
    assert(active_step(&probe, one, 1, 0) == RETRY_ACTIVE);
    WarmSample changed = active_prior(&probe);
    observe_warm(&changed, 8*g, 5*g - auto_drift - 1, 0);
    assert(active_step(&probe, changed, 1, 50) == REFUSE_ACTIVE);
    assert(active_step(&probe, one, 1, 0) == RETRY_ACTIVE);
    probe.changed = 1;
    assert(!active_prior(&probe).peak);
    assert(active_step(&probe, one, 1, 40) == RETRY_ACTIVE);
    assert(probe.restarted && !probe.changed);
    assert(active_step(&probe, two, 1, 72) == VALIDATE_ACTIVE);
    assert(!probe.sample.peak);
    assert(active_step(&probe, one, 1, 0) == RETRY_ACTIVE);
    probe.changed = 1;
    assert(active_step(&probe, one, 1, 40) == RETRY_ACTIVE);
    probe.changed = 1;
    assert(active_step(&probe, one, 1, 80) == REFUSE_ACTIVE);
}

int main(void) {
    busy_samples();
    sizes();
    scratch_bounds();
    idle_samples();
    directory_fd = open(".", O_DIRECTORY | O_CLOEXEC | O_RDONLY);
    assert(directory_fd >= 0);
    lease = AUTO_OPEN("lease");
    waiters = AUTO_OPEN("waiters");
    demand = AUTO_OPEN("high-demand");
    /* Independent descriptions reproduce the scheduler poll collision.
       No probe may keep a lock after returning. A real shared request
       remains visible after another waiter leaves. */
    int poller = AUTO_OPEN("waiters"), second = AUTO_OPEN("waiters");
    assert(!waiting() && demand_present(-1));
    assert(acquire(poller, 1, 0) && !waiting() && release_file(poller));
    assert(!waiting() && acquire(poller, 0, 0) && waiting());
    assert(acquire(second, 0, 0) && waiting());
    assert(release_file(poller) && waiting());
    assert(release_file(second) && !waiting());
    assert(acquire(poller, 1, 0) && release_file(poller));
    close(poller);
    close(second);

    int reader = AUTO_OPEN("lease"), writer = AUTO_OPEN("lease");
    int a = AUTO_OPEN("resident-a"), b = AUTO_OPEN("resident-b");
    int transition = AUTO_OPEN("restoring"), guard = AUTO_OPEN("capture");
    assert(take_turn() && !seat && !acquire(reader, 0, 0));
    assert(end_turn());

    /* A cold owner with two slots excludes readers as well as writers.
       A late queue, drift or a departed joiner must leave both locked. */
    assert(acquire(lease, 0, 0));
    assert(acquire(b, 1, 0));
    reserve_seat(1);
    assert(!seat && !both);
    assert(end_turn() && acquire(a, 1, 0));
    assert(release_file(a) && release_file(b));
    assert(acquire(lease, 0, 0));
    reserve_seat(1);
    assert(both && seat == 3 && may_sample());
    turns = 1;
    assert(acquire(reader, 0, 0) && !acquire(writer, 1, 0));
    assert(!acquire(a, 1, 0) && !acquire(b, 1, 0));
    int ask = AUTO_OPEN("joining"), observer = AUTO_OPEN("pair-offer");
    int competing = AUTO_OPEN("waiters");
    WarmSample measured = {8ull << 30, 3ull << 30, 1};
    assert(!acquire(observer, 0, 0) && !joining() && !share_here(&measured));
    assert(standby_action(1) == STAY);
    signal_interest(&measured);
    assert(!FILE_OK(interest)); /* A cold dual owner cannot invite itself. */
    assert(acquire(ask, 1, 0) && joining() && waiting());
    assert(standby_action(0) == STAY && standby_action(1) == INVITE);
    int pulse_test = AUTO_OPEN("pair-request");
    assert(!still_requested() && !active_due(0, 1, 0, 45));
    assert(acquire(pulse_test, 1, 0) && still_requested());
    assert(active_due(0, 1, 0, 46) && !active_due(0, 1, 1, 47));
    assert(active_step(&active_probe, measured, 1, 48) == RETRY_ACTIVE);
    assert(!active_due(0, 1, 0, 79) && active_due(0, 1, 1, 80));
    assert(room_for_growth() && active_probe.changed);
    assert(!active_due(1, 1, 0, 81) && !active_probe.sample.peak);
    assert(release_file(pulse_test) && !still_requested());
    close(pulse_test);
    assert(!share_here(&warm) && !acquire(b, 1, 0));
    assert(acquire(competing, 0, 0) && !share_here(&measured));
    assert(standby_action(0) == PARK && standby_action(1) == PARK);
    assert(release_file(competing) && release_file(ask) && !share_here(&measured));
    assert(!acquire(a, 1, 0) && !acquire(b, 1, 0));
    assert(acquire(ask, 1, 0) && share_here(&measured));
    assert(seat == 1 && !both && !may_sample());
    assert(scratch_left == auto_scratch_cap);
    assert(can_capture() && !use_scratch(1, 1));
    release_capture();
    assert(use_scratch(1, 2) && scratch_left == auto_scratch_cap - 2);
    assert(!use_scratch(auto_scratch_cap, 1));
    assert(acquire(observer, 0, 0) && !waiting());
    assert(!acquire(a, 1, 0) && acquire(b, 1, 0));
    assert(!acquire(writer, 1, 0));
    assert(release_file(b) && release_file(reader) && end_turn());
    assert(release_file(ask));
    signal_interest(&warm);
    assert(!FILE_OK(interest));
    signal_interest(&measured);
    assert(FILE_OK(interest) && !acquire(ask, 0, 0) && !ordinary_waiter());
    withdraw_interest();
    assert(acquire(ask, 0, 0));
    close(competing);
    close(ask);
    close(observer);
    turns = 0;

    /* A missing slot or simultaneous restore cannot admit another reader. */
    warm.proven = 1;
    assert(acquire(transition, 1, 0));
    assert(take_turn() && !seat && !acquire(reader, 0, 0));
    assert(end_turn() && release_file(transition));
    assert(acquire(a, 1, 0) && acquire(b, 1, 0));
    assert(take_turn() && !seat && !acquire(reader, 0, 0));
    assert(end_turn() && release_file(a) && release_file(b));

    assert(take_turn() && seat == 1 && acquire(reader, 0, 0));
    assert(!acquire(writer, 1, 0) && !acquire(transition, 1, 0));
    assert(!acquire(a, 1, 0) && acquire(b, 1, 0));
    finish_admission();
    assert(acquire(transition, 1, 0) && release_file(transition));
    assert(can_capture() && can_capture() && !acquire(guard, 1, 0));
    release_capture();
    assert(acquire(guard, 1, 0) && !can_capture());
    assert(release_file(guard) && can_capture());
    release_capture();

    /* A concurrent allocator either obtains both slots or waits. */
    assert(!room_for_growth() && waiting() && solo);
    assert(!scratch_left && !use_scratch(1, 1));
    assert(release_file(b) && release_file(reader));
    assert(room_for_growth() && !waiting() && seat == 3);
    assert(!acquire(a, 1, 0) && !acquire(b, 1, 0));
    assert(end_turn() && acquire(writer, 1, 0) && release_file(writer));
    assert(take_turn() && !seat && !acquire(reader, 0, 0));
    assert(after_growth && !solo && !warm.proven && !warm.peak);
    for (unsigned round = 0; round < 5; ++round) {
        assert(may_sample());
        assert(room_for_growth() && !may_sample());
        assert(end_turn() && take_turn() && !seat);
    }
    const uint64_t g = 1ull << 30;
    for (int round = 0; round < 2; ++round) {
        assert(!seat && may_sample());
        observe_warm(&warm, 8*g, 5*g, 0);
        assert(warm.proven == round);
        assert(end_turn() && take_turn());
    }
    assert(seat && !may_sample() && !solo && !scratch_left);
    assert(end_turn());
    close(reader); close(writer); close(a); close(b); close(transition); close(guard);
    detach_files();
    return 0;
}
