#include "ncx_mtp_resume.hpp"
#include <cassert>
#include <cstdint>

int main() {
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
