#include "core/cpu_topology.h"

#if defined(_WIN32)
#    ifndef WIN32_LEAN_AND_MEAN
#        define WIN32_LEAN_AND_MEAN
#    endif
#    ifndef NOMINMAX
#        define NOMINMAX
#    endif
#    include <windows.h>
#elif defined(__linux__)
#    include <pthread.h>
#    include <sched.h>

#    include <fstream>
#    include <map>
#    include <sstream>
#    include <string>
#    include <utility>
#endif

#include <algorithm>
#include <bit>

namespace infernix {
namespace {

#if defined(__linux__)
// A sysfs CPU list ("0-7,16,18-19") as a mask; CPUs past 63 make the list unusable (returns false).
bool parse_cpu_list(const std::string& text, std::uint64_t& out) {
    out = 0;
    std::stringstream in(text);
    std::string part;
    while (std::getline(in, part, ',')) {
        if (part.empty() || part == "\n") { continue; }
        const auto dash = part.find('-');
        const int lo    = std::stoi(part.substr(0, dash));
        const int hi    = dash == std::string::npos ? lo : std::stoi(part.substr(dash + 1));
        if (lo < 0 || hi > 63 || lo > hi) { return false; }
        for (int c = lo; c <= hi; ++c) { out |= std::uint64_t{1} << c; }
    }
    return true;
}

bool read_text(const std::filesystem::path& path, std::string& out) {
    std::ifstream file(path);
    if (!file) { return false; }
    std::getline(file, out);
    return true;
}

// A sysfs cache size ("32768K", "96M", "1024"): bytes, 0 when unreadable.
std::uint64_t parse_cache_size(const std::string& text) {
    std::uint64_t value = 0;
    std::size_t at      = 0;
    while (at < text.size() && text[at] >= '0' && text[at] <= '9') {
        value = value * 10 + static_cast<std::uint64_t>(text[at] - '0');
        ++at;
    }
    if (at == 0) { return 0; }
    const char unit = at < text.size() ? text[at] : '\0';
    if (unit == 'K' || unit == 'k') { return value << 10; }
    if (unit == 'M' || unit == 'm') { return value << 20; }
    if (unit == 'G' || unit == 'g') { return value << 30; }
    return value;
}

// A logical CPU's level-3 cache: its id (or, without one, its first shared CPU) and its size. False when the CPU
// lists no level-3 cache.
bool level3_cache(const std::filesystem::path& cpu, std::uint64_t& key, std::uint64_t& bytes) {
    for (int index = 0; index < 8; ++index) {
        const std::filesystem::path cache = cpu / "cache" / ("index" + std::to_string(index));
        std::string level;
        if (!read_text(cache / "level", level)) { continue; }
        if (std::stoi(level) != 3) { continue; }
        std::string text;
        bytes = read_text(cache / "size", text) ? parse_cache_size(text) : 0;
        if (read_text(cache / "id", text) && !text.empty()) {
            key = std::stoull(text);
            return true;
        }
        std::uint64_t shared = 0;
        if (read_text(cache / "shared_cpu_list", text) && parse_cpu_list(text, shared) && shared != 0) {
            key = (std::uint64_t{1} << 63) | static_cast<std::uint64_t>(std::countr_zero(shared));
            return true;
        }
        return false;
    }
    return false;
}
#endif

} // namespace

std::vector<PhysicalCore> physical_cores() {
    std::vector<PhysicalCore> cores;
#if defined(_WIN32)
    if (GetActiveProcessorCount(ALL_PROCESSOR_GROUPS) > 64) { return cores; }
    DWORD bytes = 0;
    (void)GetLogicalProcessorInformationEx(RelationProcessorCore, nullptr, &bytes);
    if (bytes == 0) { return cores; }
    std::vector<std::uint8_t> buffer(bytes);
    auto* info = reinterpret_cast<SYSTEM_LOGICAL_PROCESSOR_INFORMATION_EX*>(buffer.data());
    if (!GetLogicalProcessorInformationEx(RelationProcessorCore, info, &bytes)) { return cores; }
    for (DWORD at = 0; at < bytes;) {
        const auto* entry = reinterpret_cast<const SYSTEM_LOGICAL_PROCESSOR_INFORMATION_EX*>(buffer.data() + at);
        if (entry->Relationship == RelationProcessorCore && entry->Processor.GroupCount == 1 &&
            entry->Processor.GroupMask[0].Group == 0) {
            cores.push_back({static_cast<std::uint64_t>(entry->Processor.GroupMask[0].Mask), entry->Processor.EfficiencyClass});
        }
        at += entry->Size;
    }
#elif defined(__linux__)
    cores = physical_cores_from_sysfs("/sys");
#endif
    return cores;
}

std::vector<PhysicalCore> physical_cores_from_sysfs(const std::filesystem::path& sysfs) {
    std::vector<PhysicalCore> cores;
#if defined(__linux__)
    const std::filesystem::path root = sysfs / "devices" / "system" / "cpu";
    std::uint64_t online = 0, performance = 0;
    std::string text;
    if (!read_text(root / "online", text) || !parse_cpu_list(text, online)) { return cores; }
    // Hybrid Intel CPUs list their P-cores here; elsewhere every core has the same class.
    const bool hybrid = read_text(sysfs / "devices" / "cpu_core" / "cpus", text) && parse_cpu_list(text, performance);
    std::map<std::pair<int, int>, std::size_t> index; // (package, core id) -> cores[i]
    std::map<std::uint64_t, std::uint32_t> domains;   // L3 key -> domain, in the order the cores name them
    for (int cpu = 0; cpu < 64; ++cpu) {
        if (((online >> cpu) & 1U) == 0) { continue; }
        const std::filesystem::path base = root / ("cpu" + std::to_string(cpu));
        std::string package, core;
        if (!read_text(base / "topology" / "physical_package_id", package) ||
            !read_text(base / "topology" / "core_id", core)) {
            return {};
        }
        const auto key = std::make_pair(std::stoi(package), std::stoi(core));
        const auto [it, added] = index.emplace(key, cores.size());
        if (added) {
            PhysicalCore entry{0, static_cast<std::uint8_t>(hybrid && ((performance >> cpu) & 1U) != 0 ? 1 : 0)};
            std::uint64_t l3_key = 0, l3_bytes = 0;
            if (level3_cache(base, l3_key, l3_bytes)) {
                const auto [domain, fresh] = domains.emplace(l3_key, static_cast<std::uint32_t>(domains.size()));
                entry.l3       = domain->second;
                entry.l3_bytes = l3_bytes;
            }
            cores.push_back(entry);
        }
        cores[it->second].cpus |= std::uint64_t{1} << cpu;
    }
#else
    (void)sysfs;
#endif
    return cores;
}

std::vector<std::size_t> l3_core_order(const std::vector<PhysicalCore>& cores, bool fill) {
    // The domains, largest L3 first, and each one's cores in the OS's order.
    std::vector<std::vector<std::size_t>> domains;
    std::vector<std::uint64_t> bytes;
    for (std::size_t i = 0; i < cores.size(); ++i) {
        const std::uint32_t d = cores[i].l3;
        if (d >= domains.size()) {
            domains.resize(d + 1U);
            bytes.resize(d + 1U, 0);
        }
        domains[d].push_back(i);
        bytes[d] = std::max(bytes[d], cores[i].l3_bytes);
    }
    std::vector<std::size_t> rank(domains.size());
    for (std::size_t d = 0; d < rank.size(); ++d) { rank[d] = d; }
    std::stable_sort(rank.begin(), rank.end(), [&](std::size_t a, std::size_t b) { return bytes[a] > bytes[b]; });
    std::vector<std::size_t> order;
    order.reserve(cores.size());
    if (fill) {
        for (const std::size_t d : rank) { order.insert(order.end(), domains[d].begin(), domains[d].end()); }
        return order;
    }
    for (std::size_t turn = 0; order.size() < cores.size(); ++turn) {
        for (const std::size_t d : rank) {
            if (turn < domains[d].size()) { order.push_back(domains[d][turn]); }
        }
    }
    return order;
}

std::uint32_t process_logical_cpus() noexcept {
#if defined(_WIN32)
    DWORD_PTR process = 0, system = 0;
    if (GetProcessAffinityMask(GetCurrentProcess(), &process, &system) && process != 0) {
        return static_cast<std::uint32_t>(std::popcount(static_cast<std::uint64_t>(process)));
    }
    return static_cast<std::uint32_t>(GetActiveProcessorCount(ALL_PROCESSOR_GROUPS));
#elif defined(__linux__)
    cpu_set_t set;
    CPU_ZERO(&set);
    if (sched_getaffinity(0, sizeof(set), &set) != 0) { return 0; }
    return static_cast<std::uint32_t>(CPU_COUNT(&set));
#else
    return 0;
#endif
}

int first_cpu(std::uint64_t cpus) noexcept { return cpus == 0 ? -1 : std::countr_zero(cpus); }

std::uint64_t set_current_thread_cpus(std::uint64_t cpus) noexcept {
    if (cpus == 0) { return 0; }
#if defined(_WIN32)
    return static_cast<std::uint64_t>(SetThreadAffinityMask(GetCurrentThread(), static_cast<DWORD_PTR>(cpus)));
#elif defined(__linux__)
    cpu_set_t before;
    CPU_ZERO(&before);
    std::uint64_t previous = 0;
    if (pthread_getaffinity_np(pthread_self(), sizeof(before), &before) == 0) {
        for (int c = 0; c < 64; ++c) {
            if (CPU_ISSET(c, &before)) { previous |= std::uint64_t{1} << c; }
        }
    }
    cpu_set_t set;
    CPU_ZERO(&set);
    for (int c = 0; c < 64; ++c) {
        if (((cpus >> c) & 1U) != 0) { CPU_SET(c, &set); }
    }
    return pthread_setaffinity_np(pthread_self(), sizeof(set), &set) == 0 ? previous : 0;
#else
    return 0;
#endif
}

std::uint64_t slow_core_cpus() {
    static const std::uint64_t slow = [] {
        const std::vector<PhysicalCore> cores = physical_cores();
        if (cores.empty()) { return std::uint64_t{0}; }
        std::uint8_t lowest = 255, highest = 0;
        for (const PhysicalCore& core : cores) {
            lowest  = std::min(lowest, core.efficiency);
            highest = std::max(highest, core.efficiency);
        }
        std::uint64_t mask = 0;
        if (lowest != highest) {
            for (const PhysicalCore& core : cores) { mask |= core.efficiency == lowest ? core.cpus : 0; }
        }
        return mask;
    }();
    return slow;
}

} // namespace infernix
