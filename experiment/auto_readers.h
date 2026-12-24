/* Linux Driver API calls that do not change admission state. A cache
 * line belongs to a stripe, not to a particular thread or a CUDA stream.
 * Sharing a stripe is always legal, including after thread ID reuse. */
#pragma once
#include <stdatomic.h>
#include "automatic.h"

enum { STRIPES = auto_stripes };
#define FENCED (1u << 31)
#define TOUCHED auto_reader_limit
_Static_assert(2 * TOUCHED == FENCED && sizeof(unsigned) == 4, "atomic reader encoding");
#define COUNT_MASK (TOUCHED - 1)
typedef struct { _Alignas(64) _Atomic unsigned word; } ReaderStripe;
static ReaderStripe readers[STRIPES] = { [0 ... STRIPES-1] = { FENCED } };
static _Atomic unsigned next_reader;
static _Thread_local ReaderStripe *local_reader;
static _Thread_local int admitted_reader;
static int readers_fenced = 1; /* protected by gate */

static int try_reader(void) {
    if (!local_reader)
        local_reader = &readers[atomic_fetch_add(&next_reader, 1) % STRIPES];
    unsigned w = atomic_load(&local_reader->word);
    while (!(w & FENCED) && (w & COUNT_MASK) != COUNT_MASK) {
        if (atomic_compare_exchange_weak(&local_reader->word, &w, (w + 1) | TOUCHED)) {
            admitted_reader = 1;
            return 1;
        }
    }
    return 0;
}

/* Only the last returning reader of a fenced stripe needs to wake the
 * control path. It must recheck the gate after taking the mutex. */
static int finish_reader(void) {
    admitted_reader = 0;
    unsigned w = atomic_fetch_sub(&local_reader->word, 1);
    return (w & (FENCED | COUNT_MASK)) == (FENCED | 1);
}

/* Both transitions require gate. Freezing a stripe and reading its count
 * is one operation. A reader before the fence must drain. A later caller
 * takes the mutex. Even an incomplete drain leaves every stripe fenced. */
static int fence_readers(void) {
    int empty = 1;
    for (unsigned i = 0; i < STRIPES; ++i) {
        unsigned w = readers_fenced ? atomic_load(&readers[i].word) :
            atomic_fetch_or(&readers[i].word, FENCED);
        if (w & COUNT_MASK) empty = 0;
    }
    readers_fenced = 1;
    return empty;
}

static void open_readers(void) {
    if (!readers_fenced) return;
    for (unsigned i = 0; i < STRIPES; ++i)
        atomic_fetch_and(&readers[i].word, ~FENCED);
    readers_fenced = 0;
}

/* Only the scheduler consumes activity. Retain TOUCHED through a long
 * call and clear it only with a successful quiescent compare/exchange.
 * The timestamp is sampled after this scan. */
static int reader_activity(void) {
    int active = 0;
    for (unsigned i = 0; i < STRIPES; ++i) {
        unsigned w = atomic_load(&readers[i].word);
        if (!(w & TOUCHED)) continue;
        active = 1;
        if (!(w & COUNT_MASK))
            atomic_compare_exchange_strong(&readers[i].word, &w, w & ~TOUCHED);
    }
    return active;
}
