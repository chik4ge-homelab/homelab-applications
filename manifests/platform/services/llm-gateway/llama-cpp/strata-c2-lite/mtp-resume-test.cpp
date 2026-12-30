#include "ncx_mtp_resume.hpp"
#include <cassert>
#include <cstdint>

#include "ncx_save_policy.hpp"
static void test_save_policy() {
    ncx::SavePolicy p{5};
    assert(!p.finish(false));
    for (int i = 1; i <= 4; ++i) {
        assert(!p.finish(true));
        assert(!p.switching({1, 2}, {1, 2, 3}, true));
    }
    assert(p.switching({1, 2}, {1, 3}, true));
    assert(p.switching({1, 2}, {1}, true));
    assert(p.switching({1, 2}, {1, 2, 3}, false));
    assert(!p.switching({1, 4, 34, 35, 500}, {1, 4, 500, 2, 3, 9, 4}, true));
    assert(p.switching({1, 4, 34, 35, 500}, {1, 4, 500, 501, 2, 3, 4}, true));
    assert(p.finish(true));
    assert(p.finish(true));  // failed commit retries
    p.committed();
    assert(!p.switching({1}, {2}, true));
    assert(!p.finish(true));
    assert(!p.finish(false) && !p.dirty);
}

int main() {
    test_save_policy();
    int64_t lo = -1;
    // A complete ring and a rewind into its retained suffix.
    assert(ncx::mtp_resume_bounds(100, 200, 100, 200, 1000, lo) && lo == 100);
    assert(ncx::mtp_resume_bounds(100, 200, 100, 150, 1000, lo) && lo == 100);
    // A high-water mark can be ahead of the checkpoint after speculative writes.
    assert(ncx::mtp_resume_bounds(100, 220, 100, 150, 1000, lo) && lo == 120);
    assert(!ncx::mtp_resume_bounds(100, 220, 100, 119, 1000, lo));
    assert(!ncx::mtp_resume_bounds(100, 220, 100, 221, 1000, lo));
    assert(!ncx::mtp_resume_bounds(-1, 200, 100, 150, 1000, lo));
    assert(!ncx::mtp_resume_bounds(200, 100, 100, 150, 1000, lo));
    assert(!ncx::mtp_resume_bounds(0, 2000, 100, 150, 1000, lo));
    assert(!ncx::mtp_resume_bounds(0, 0, 0, 0, 1000, lo));
    assert(ncx::mtp_resume_bounds(0, 0, 100, 0, 1000, lo) && lo == 0);
    // Cold recovery starts with an empty ring at the restored position.
    assert(ncx::mtp_resume_bounds(500, 500, 100, 500, 1000, lo) && lo == 500);
}
