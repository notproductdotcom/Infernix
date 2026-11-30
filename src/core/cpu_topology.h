#pragma once

// The host CPU's physical cores and the logical CPUs of each (SMT siblings), with each core's
// efficiency class and last-level cache domain, so a placement can give threads one physical core each,
// keep a core apart, or spread threads over (or gather them on) a multi-CCD CPU's L3 domains.
// Logical CPUs are bits of a 64-bit mask (bit i: logical CPU i of the process's processor group);
// machines with more than 64 logical CPUs report no topology.

#include <cstddef>
#include <cstdint>
#include <filesystem>
#include <vector>

namespace infernix {

struct PhysicalCore {
    std::uint64_t cpus      = 0; // the core's logical CPUs (two with SMT); the lowest bit is its first thread
    std::uint8_t efficiency = 0; // the OS's efficiency class: higher is a faster core (hybrid CPUs: P-cores)
    // The core's L3 domain: the index, in the order the cores first name them, of the L3 cache it shares (one per CCD on
    // a Ryzen with two; 0 on a CPU with one L3, or when the platform does not tell), and that cache's size in bytes
    // (0: unknown; a 9950X3D's V-cache CCD reads 96 MiB, its other CCD 32 MiB). Linux only; Windows reports 0 and 0.
    std::uint32_t l3       = 0;
    std::uint64_t l3_bytes = 0;
};

// The physical cores in the OS's order (Windows: GetLogicalProcessorInformationEx; Linux: sysfs
// core ids and, on hybrid Intel CPUs, /sys/devices/cpu_core/cpus). Empty when the platform does not
// tell or the machine has more than 64 logical CPUs.
[[nodiscard]] std::vector<PhysicalCore> physical_cores();
// The cores' order for an L3-aware placement (the CPU expert team's ccd and vcache placements): indexes into `cores`,
// the domains taken largest L3 first (ties: the lower domain), the OS's order within a domain. `fill` takes a domain's
// cores before the next one's (vcache); otherwise the domains alternate, one core each in turn (ccd), so any prefix
// of the order splits its threads over the domains as evenly as the cores allow.
[[nodiscard]] std::vector<std::size_t> l3_core_order(const std::vector<PhysicalCore>& cores, bool fill);
// Linux: physical_cores() read from the sysfs tree at `sysfs` (physical_cores() reads "/sys"; tests read a fixture
// tree). Elsewhere empty.
[[nodiscard]] std::vector<PhysicalCore> physical_cores_from_sysfs(const std::filesystem::path& sysfs);

// The logical CPUs this process may run on: its affinity (Windows: the process mask, else every
// active CPU; Linux: sched_getaffinity, so a taskset or a container's cpuset counts), not the
// machine's. 0 when unknown.
[[nodiscard]] std::uint32_t process_logical_cpus() noexcept;

// The lowest logical CPU of a non-empty mask.
[[nodiscard]] int first_cpu(std::uint64_t cpus) noexcept;

// Restricts the calling thread to the logical CPUs of `cpus` (0: no change) and returns its previous
// mask (0 when unknown or when the change failed).
std::uint64_t set_current_thread_cpus(std::uint64_t cpus) noexcept;

// set_current_thread_cpus(cpus) for a scope: the thread's previous CPUs come back when it ends, on every way out (a
// probe that throws part-way would otherwise leave the calling thread pinned to one CPU).
class ScopedThreadCpus {
public:
    explicit ScopedThreadCpus(std::uint64_t cpus) noexcept : previous_(set_current_thread_cpus(cpus)) {}
    ~ScopedThreadCpus() { restore(); }
    ScopedThreadCpus(const ScopedThreadCpus&)            = delete;
    ScopedThreadCpus& operator=(const ScopedThreadCpus&) = delete;
    // The previous CPUs now (once).
    void restore() noexcept {
        if (!restored_) { (void)set_current_thread_cpus(previous_); }
        restored_ = true;
    }

private:
    std::uint64_t previous_;
    bool restored_ = false;
};

// The logical CPUs of a hybrid CPU's slowest cores (its E-cores): where background threads run,
// leaving the fast cores to the threads serving requests. 0 on a CPU of one class or without a
// topology (set_current_thread_cpus then changes nothing).
[[nodiscard]] std::uint64_t slow_core_cpus();

} // namespace infernix
