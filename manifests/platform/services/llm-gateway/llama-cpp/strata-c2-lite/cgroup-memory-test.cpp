#include "ncx_cgroup_memory.hpp"

#include <cstdio>

static int check(const char* name, uint64_t expected, uint64_t actual) {
    if (expected == actual) return 0;
    std::fprintf(stderr, "%s: expected %llu, got %llu\n", name,
                 (unsigned long long)expected, (unsigned long long)actual);
    return 1;
}

int main() {
    int failed = 0;
    ncx::CgroupMemoryStat mixed{280, 180, 70, true, true, true};
    failed += check("exclude shmem without double-counting inactive_file", 100,
                    ncx::cgroup_reclaimable_file_bytes(mixed));
    failed += check("available from mixed stats", 110,
                    ncx::cgroup_available_bytes(320, 310, mixed));

    ncx::CgroupMemoryStat active_file{100, 40, 30, true, true, true};
    failed += check("file minus shmem includes reclaimable active file pages", 60,
                    ncx::cgroup_reclaimable_file_bytes(active_file));

    ncx::CgroupMemoryStat shmem_dominates{40, 60, 30, true, true, true};
    failed += check("shmem larger than file clamps to zero", 0,
                    ncx::cgroup_reclaimable_file_bytes(shmem_dominates));

    ncx::CgroupMemoryStat fallback{0, 0, 30, false, false, true};
    failed += check("inactive_file fallback", 50,
                    ncx::cgroup_available_bytes(100, 80, fallback));

    ncx::CgroupMemoryStat empty{};
    failed += check("no stat fields use no reclaim credit", 20,
                    ncx::cgroup_available_bytes(100, 80, empty));

    ncx::CgroupMemoryStat overreported{100, 0, 0, true, true, false};
    failed += check("reclaimable cannot exceed current usage", 100,
                    ncx::cgroup_available_bytes(100, 10, overreported));

    if (failed) return 1;
    std::puts("cgroup memory estimate: 6 cases passed");
    return 0;
}
