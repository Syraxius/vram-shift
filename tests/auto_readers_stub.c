/* Exercise the real Linux reader operations with more threads than
 * stripes, a concurrent drain, abandoned handoff and counter saturation. */
#include <assert.h>
#include <pthread.h>
#include <sched.h>
#include "../experiment/auto_readers.h"

enum { THREADS = 2 * STRIPES + 1 };
static pthread_barrier_t sync_point;
static _Atomic unsigned wakes, running, writer, stop, completed;

static void *hold(void *unused) {
    (void)unused;
    assert(try_reader() && admitted_reader);
    pthread_barrier_wait(&sync_point);
    pthread_barrier_wait(&sync_point);
    if (finish_reader()) atomic_fetch_add(&wakes, 1);
    assert(!admitted_reader && !try_reader());
    return NULL;
}

static void *hammer(void *unused) {
    (void)unused;
    while (!stop) {
        if (!try_reader()) {
            sched_yield();
            continue;
        }
        atomic_fetch_add(&running, 1);
        assert(!writer);
        atomic_fetch_sub(&running, 1);
        finish_reader();
        atomic_fetch_add(&completed, 1);
    }
    return NULL;
}

int main(void) {
    assert(!try_reader() && !reader_activity());
    open_readers();
    atomic_store(&local_reader->word, COUNT_MASK | TOUCHED);
    assert(!try_reader() && !admitted_reader);
    atomic_store(&local_reader->word, 0);
    assert(try_reader() && reader_activity() && reader_activity());
    assert(!fence_readers());
    open_readers(); /* A canceled drain must retain the outstanding call. */
    assert(!finish_reader() && reader_activity() && !reader_activity());
    assert(!pthread_barrier_init(&sync_point, NULL, THREADS + 1));
    pthread_t t[THREADS];
    for (int i = 0; i < THREADS; ++i) assert(!pthread_create(&t[i], NULL, hold, NULL));
    pthread_barrier_wait(&sync_point);
    assert(!fence_readers() && !try_reader() && reader_activity());
    for (int i = 0; i < STRIPES; ++i)
        assert((atomic_load(&readers[i].word) & COUNT_MASK) >= 2);
    pthread_barrier_wait(&sync_point);
    for (int i = 0; i < THREADS; ++i) assert(!pthread_join(t[i], NULL));
    assert(!pthread_barrier_destroy(&sync_point));
    assert(wakes == STRIPES && fence_readers() && reader_activity() && !reader_activity());
    open_readers();
    for (int i = 0; i < 4; ++i) assert(!pthread_create(&t[i], NULL, hammer, NULL));
    while (completed < 1000) sched_yield();
    for (int round = 0; round < 4096; ++round) {
        reader_activity();
        while (!fence_readers()) sched_yield();
        writer = 1;
        assert(!running && !try_reader());
        writer = 0;
        open_readers();
    }
    stop = 1;
    for (int i = 0; i < 4; ++i) assert(!pthread_join(t[i], NULL));
    assert(fence_readers() && !running);
}
