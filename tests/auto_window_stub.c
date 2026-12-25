/* Exercise the allocation arithmetic with odd devices and partial tiles. */
#include <assert.h>
#include <stdint.h>
#include "../experiment/auto_window_policy.h"

int main(void) {
    const uint64_t mib = 1ull << 20;
    assert(window_mib(0)==0 && window_mib(mib-1)==1 && window_mib(mib)==1);
    assert(window_mib(mib+1)==2 && window_mib(UINT64_MAX)==(1ull<<44));
    assert(!window_limit(UINT64_MAX) && !window_limit(auto_window_floor * mib));
    for (uint64_t total=1; total<=auto_window_max; ++total) {
        uint64_t keep = window_keep_limit(total);
        assert(keep == total*7/8 && total-keep == (total+7)/8);
        uint64_t limit = window_limit(total*mib + mib-1);
        assert(limit <= total);
        if (!limit) continue;
        assert(total-limit >= auto_window_floor && 10 * limit <= 9 * total);
        assert(!window_room(limit,limit,limit-1));
        assert(!window_request(limit,limit/3));
        assert(!window_request(limit,limit));
        uint64_t peak = limit/3 + 1, request = window_request(limit,peak);
        if (peak >= limit) { assert(!request); continue; }
        assert(peak<=request && request<=limit);
        assert(!window_room(limit,limit/2,request));
        if (limit < 8) continue;
        assert(window_large(limit,request));
        uint64_t own = limit - 1;
        uint64_t x = window_room(limit,own,request);
        uint64_t y = window_room(limit,request,own);
        assert(x<own && y<request && x+y<=limit);
        assert(x+request==limit && y+own==limit);
        assert(window_keep_limit(x) + request + (x+7)/8 == limit);
        assert(window_keep_limit(x) + window_keep_limit(y) <= limit);
        assert(window_fits(request,peak-1,request-peak+1));
        assert(!window_fits(request,peak,request-peak+1));
    }
    assert(!window_keep_limit(0) && !window_keep_limit(UINT64_MAX));
    assert(!window_request(UINT64_MAX,UINT64_MAX));
    assert(!window_fits(0,0,0));
    assert(!window_fits(30,40,1));
    assert(!window_fits(10,1,UINT64_MAX));
    assert(window_fits(UINT64_MAX,UINT64_MAX-1,1));
    assert(window_credit(UINT64_MAX,UINT64_MAX)==auto_window_pin);
    assert(!window_credit(0,UINT64_MAX) && !window_credit(UINT64_MAX,0));
    for (uint64_t ms=0; ms<=8000; ++ms) {
        assert(window_turn(1,4000,ms) == 4000 + (ms<1000 ? 2*ms : 2000));
        assert(window_turn(0,4000,ms)==4000 && window_turn(1,2000,ms)==2000);
    }
    assert(window_turn(1,4000,UINT64_MAX)==6000);
    assert(!window_quiet(1,113,92,1));
    assert(window_quiet(0,113,92,1));
    assert(!window_quiet(1,auto_window_start,149,1));
    assert(window_quiet(1,auto_window_start,150,1));
    return 0;
}
