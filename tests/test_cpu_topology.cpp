// The host's physical cores (core/cpu_topology.h), which the temporary CPU placement switches
// (runtime/expert_offload/placement.h) give one expert worker each: every logical CPU belongs
// to exactly one core, a core's first thread is in it, and a thread restricted to one core's CPU runs
// there and gets its old mask back. Also the process's logical CPUs and the default CPU expert team they
// allow (GitHub issue #48: 16 workers on 16 vCPUs starved the engine thread), and the rule that settles
// the team's measured rates.

#include "core/cpu_topology.h"
#include "runtime/expert_offload/placement.h"

#include <bit>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <filesystem>
#include <fstream>
#include <optional>
#include <string>
#include <thread>
#include <vector>

namespace {

int g_failures = 0;

void check(bool ok, const char* what) {
    if (!ok) {
        std::fprintf(stderr, "FAIL: %s\n", what);
        ++g_failures;
    }
}

} // namespace

int main() {
    // The default team leaves four logical CPUs, keeps at least one worker and never grows.
    using infernix::runtime::expert_offload::default_workers;
    check(default_workers(16, 16) == 12, "16 GGUF workers on 16 logical CPUs become 12");
    check(default_workers(16, 32) == 16, "a 32-CPU host keeps 16 workers");
    check(default_workers(6, 8) == 4, "6 NVFP4 workers on 8 logical CPUs become 4");
    check(default_workers(6, 4) == 1 && default_workers(16, 2) == 1, "a tiny host keeps one worker");
    check(default_workers(16, 0) == 16, "an unknown CPU count keeps the configured team");
    check(default_workers(0, 16) == 0, "a disabled team stays off");

    // The 122B's decode split: 256 / (1 + 1.46 C t), C t = C x record / link.
    using infernix::runtime::expert_offload::decode_link_share_256;
    check(decode_link_share_256(27.5e9, 10'650.0, 5'308'416.0) == 64, "Ornith on this machine keeps 64/256 on the link");
    check(decode_link_share_256(55.0e9, 10'650.0, 5'308'416.0) > 64, "a faster link takes a larger share");
    check(decode_link_share_256(27.5e9, 21'300.0, 5'308'416.0) < 64, "a faster CPU team takes the larger part");
    check(decode_link_share_256(0.0, 10'650.0, 5'308'416.0) == 0 && decode_link_share_256(27.5e9, 0.0, 1.0) == 0,
          "no measured link or CPU rate gives no share");
    check(decode_link_share_256(1.0e15, 1.0, 1.0) == 256, "a link far faster than the CPU takes every miss");

    // A two-CCD Ryzen's topology from sysfs (a 9950X3D: cores 0-7 on the V-cache CCD with a 96 MiB L3, 8-15 on the
    // other with 32 MiB, SMT siblings n and n + 16), and the L3-aware placements' core orders over it.
    {
        namespace fs = std::filesystem;
        const fs::path sysfs = fs::temp_directory_path() / "infernix_cpu_topology_x3d";
        fs::remove_all(sysfs);
        const auto write = [](const fs::path& path, const std::string& text) {
            fs::create_directories(path.parent_path());
            std::ofstream(path) << text << '\n';
        };
        const fs::path root = sysfs / "devices" / "system" / "cpu";
        write(root / "online", "0-31");
        for (int cpu = 0; cpu < 32; ++cpu) {
            const int core     = cpu % 16;
            const fs::path dir = root / ("cpu" + std::to_string(cpu));
            write(dir / "topology" / "physical_package_id", "0");
            write(dir / "topology" / "core_id", std::to_string(core));
            write(dir / "cache" / "index0" / "level", "1");
            write(dir / "cache" / "index2" / "level", "2");
            write(dir / "cache" / "index3" / "level", "3");
            write(dir / "cache" / "index3" / "id", core < 8 ? "0" : "1");
            write(dir / "cache" / "index3" / "size", core < 8 ? "98304K" : "32768K");
        }
        using infernix::PhysicalCore;
        const std::vector<PhysicalCore> cores = infernix::physical_cores_from_sysfs(sysfs);
        check(cores.size() == 16, "x3d: sixteen physical cores");
        bool siblings = cores.size() == 16, domains = siblings;
        for (std::size_t i = 0; i < cores.size(); ++i) {
            siblings = siblings && cores[i].cpus == ((std::uint64_t{1} << i) | (std::uint64_t{1} << (i + 16)));
            domains  = domains && cores[i].l3 == (i < 8 ? 0U : 1U) &&
                      cores[i].l3_bytes == (i < 8 ? std::uint64_t{96} << 20 : std::uint64_t{32} << 20);
        }
        check(siblings, "x3d: each core holds CPUs n and n + 16");
        check(domains, "x3d: cores 0-7 share the 96 MiB L3, 8-15 the 32 MiB one");

        using infernix::l3_core_order;
        const std::vector<std::size_t> ccd    = l3_core_order(cores, false);
        const std::vector<std::size_t> vcache = l3_core_order(cores, true);
        check(ccd.size() == 16 && vcache.size() == 16, "x3d: the orders cover every core");
        check(ccd.size() == 16 && ccd[0] == 0 && ccd[1] == 8 && ccd[2] == 1 && ccd[3] == 9 && ccd[15] == 15,
              "ccd: the domains alternate, the V-cache CCD first");
        check(vcache.size() == 16 && vcache[0] == 0 && vcache[7] == 7 && vcache[8] == 8,
              "vcache: the V-cache CCD's cores, then the other's");
        // The larger L3 leads even when the OS names it second.
        std::vector<PhysicalCore> swapped = cores;
        for (PhysicalCore& core : swapped) { core.l3 = 1U - core.l3; }
        const std::vector<std::size_t> led = l3_core_order(swapped, true);
        check(led.size() == 16 && led[0] == 0 && led[8] == 8, "vcache: the largest L3 first, whatever its index");
        // One L3 (a 9950X): both orders are the OS's.
        std::vector<PhysicalCore> single = cores;
        for (PhysicalCore& core : single) { core.l3 = 0; core.l3_bytes = std::uint64_t{64} << 20; }
        const std::vector<std::size_t> flat = l3_core_order(single, false);
        bool os_order = flat.size() == 16;
        for (std::size_t i = 0; os_order && i < flat.size(); ++i) { os_order = flat[i] == i; }
        check(os_order, "one L3: the OS's order");

        // Without cache directories (a VM) every core is domain 0 of unknown size.
        for (int cpu = 0; cpu < 32; ++cpu) { fs::remove_all(root / ("cpu" + std::to_string(cpu)) / "cache"); }
        const std::vector<PhysicalCore> bare = infernix::physical_cores_from_sysfs(sysfs);
        bool unknown = bare.size() == 16;
        for (const PhysicalCore& core : bare) { unknown = unknown && core.l3 == 0 && core.l3_bytes == 0; }
        check(unknown, "no cache directories: one domain of unknown size");
        fs::remove_all(sysfs);
    }

    // The settled CPU rates: a second reading after a pause, more while one beats the best experts/s by over 10 %,
    // at most three; the best of each rate stands.
    using infernix::runtime::expert_offload::CpuRateReading;
    using infernix::runtime::expert_offload::settle_cpu_rates;
    using infernix::runtime::expert_offload::SettledCpuRates;
    const auto settle = [](std::vector<CpuRateReading> readings, int* pauses) {
        std::size_t next = 0;
        *pauses          = 0;
        return settle_cpu_rates(
            [&]() -> std::optional<CpuRateReading> {
                if (next == readings.size()) { return std::nullopt; }
                return readings[next++];
            },
            [&] { ++*pauses; });
    };
    int pauses = 0;
    SettledCpuRates rates = settle({{10'000.0, 80'000.0, -1.0, "a"}, {10'500.0, 78'000.0, -1.0, "b"}}, &pauses);
    check(rates.readings.size() == 2 && pauses == 1, "a quiet start takes two readings");
    check(rates.experts == 10'500.0 && rates.columns == 80'000.0, "each rate keeps its best reading");
    check(rates.note == "b" && rates.busy_share < 0.0, "the report takes the last reading's note");
    check(rates.readings_text() == "; the best of 2 readings (10000, 10500 experts/s)", "the report lists the readings");
    rates = settle({{12'000.0, 1.0, -1.0, ""}, {9'000.0, 1.0, -1.0, ""}}, &pauses);
    check(rates.readings.size() == 2 && rates.experts == 12'000.0, "a lower second reading leaves the first");
    // The 122B after a peer's large run (2026-10-30): 4,923 experts/s, then the settled 9,515-12,805.
    rates = settle({{4'923.0, 1.0, -1.0, ""}, {9'515.0, 1.0, -1.0, ""}, {12'805.0, 1.0, -1.0, ""}, {20'000.0, 1.0, -1.0, ""}},
                   &pauses);
    check(rates.readings.size() == 3 && pauses == 2 && rates.experts == 12'805.0,
          "a recovering memory reads at most three times");
    rates = settle({{5'000.0, 1.0, -1.0, ""}, {5'400.0, 1.0, -1.0, ""}, {20'000.0, 1.0, -1.0, ""}}, &pauses);
    check(rates.readings.size() == 2 && rates.experts == 5'400.0, "a gain of 10 % or less ends the readings");
    rates = settle({}, &pauses);
    check(rates.readings.empty() && pauses == 0 && rates.experts == 0.0 && rates.readings_text().empty(),
          "no expert record in RAM: no reading, no pause");
    rates = settle({{9'000.0, 1.0, 0.40, ""}, {10'000.0, 1.0, -1.0, ""}}, &pauses);
    check(rates.busy_share < 0.0, "a quiet reading clears the busy warning");
    rates = settle({{9'000.0, 1.0, -1.0, ""}, {10'000.0, 1.0, 0.40, ""}, {9'500.0, 1.0, 0.50, ""}}, &pauses);
    check(rates.busy_share < 0.0, "a busy reading after a quiet one does not warn");
    rates = settle({{5'000.0, 1.0, 0.40, ""}, {9'000.0, 1.0, 0.50, ""}, {9'500.0, 1.0, 0.45, ""}}, &pauses);
    check(rates.busy_share == 0.45, "every reading busy: the warning gives the last one's share");

    // With an earlier start's settled reading as the reference: two readings back to back; their best within 10 % of
    // the reference either way ends the readings without a pause, else they settle as without one, the pause first.
    using infernix::runtime::expert_offload::CpuRateReference;
    const auto settle_ref = [](std::vector<CpuRateReading> readings, int* pauses, const CpuRateReference& reference) {
        std::size_t next = 0;
        *pauses          = 0;
        return settle_cpu_rates(
            [&]() -> std::optional<CpuRateReading> {
                if (next == readings.size()) { return std::nullopt; }
                return readings[next++];
            },
            [&] { ++*pauses; }, &reference);
    };
    const CpuRateReference reference{.experts = 20'000.0, .columns = 50'000.0, .when = "2026-11-16"};
    rates = settle_ref({{19'000.0, 49'000.0, -1.0, ""}, {20'300.0, 50'500.0, -1.0, ""}, {30'000.0, 1.0, -1.0, ""}}, &pauses,
                       reference);
    check(rates.confirmed && pauses == 0 && rates.readings.size() == 2 && rates.experts == 20'300.0 &&
              rates.columns == 50'500.0,
          "readings that agree with the reference end at two, with no pause, and keep this start's rates");
    check(rates.readings_text() == "; the best of 2 readings (19000, 20300 experts/s), confirmed against 20000 from 2026-11-16",
          "the report names the reference a start was confirmed against");
    // Memory still slow after the bulk reads (two of 2026-11-16/17's Flash-Next starts read about half at first).
    rates = settle_ref({{10'700.0, 1.0, -1.0, ""}, {11'200.0, 1.0, -1.0, ""}, {19'900.0, 1.0, -1.0, ""}, {20'100.0, 1.0, -1.0, ""}},
                       &pauses, reference);
    check(!rates.confirmed && pauses == 2 && rates.readings.size() == 4 && rates.experts == 20'100.0,
          "low readings settle as without a reference: a pause, then more while they rise");
    // A faster machine than the reference was taken on: the readings settle in full and stand.
    rates = settle_ref({{26'000.0, 1.0, -1.0, ""}, {26'500.0, 1.0, -1.0, ""}, {26'700.0, 1.0, -1.0, ""}}, &pauses, reference);
    check(!rates.confirmed && pauses == 1 && rates.readings.size() == 3 && rates.experts == 26'700.0,
          "readings above the reference's band settle in full");
    rates = settle_ref({}, &pauses, reference);
    check(rates.readings.empty() && pauses == 0, "a reference without expert records: no reading");

    // The reference file: a full quiet settle is recorded under its key, other keys' lines kept; a confirmed start, a
    // busy one and a reading-less one record nothing (a confirmed start rewriting its reference would ratchet it
    // down by up to 10 % a start).
    {
        using infernix::runtime::expert_offload::load_cpu_rate_reference;
        using infernix::runtime::expert_offload::save_cpu_rate_reference;
        const std::filesystem::path file = std::filesystem::temp_directory_path() / "infernix_cpu_rates_test.cpu-rates";
        std::filesystem::remove(file);
        check(!load_cpu_rate_reference(file, "a"), "no file: no reference");
        SettledCpuRates settled;
        settled.experts  = 19'500.0;
        settled.columns  = 48'000.0;
        settled.readings = {19'000.0, 19'500.0};
        save_cpu_rate_reference(file, "a", settled);
        settled.experts = 9'000.0;
        save_cpu_rate_reference(file, "b", settled);
        auto loaded = load_cpu_rate_reference(file, "a");
        check(loaded && loaded->experts == 19'500.0 && loaded->columns == 48'000.0 && loaded->when.size() == 10,
              "a full quiet settle is recorded, dated");
        SettledCpuRates confirmed = settled;
        confirmed.experts         = 18'000.0;
        confirmed.confirmed       = CpuRateReference{.experts = 19'500.0, .columns = 48'000.0, .when = "x"};
        save_cpu_rate_reference(file, "a", confirmed);
        SettledCpuRates busy = settled;
        busy.experts         = 10'000.0;
        busy.busy_share      = 0.5;
        save_cpu_rate_reference(file, "a", busy);
        save_cpu_rate_reference(file, "a", SettledCpuRates{});
        loaded = load_cpu_rate_reference(file, "a");
        check(loaded && loaded->experts == 19'500.0, "a confirmed, a busy or a reading-less start records nothing");
        settled.experts = 21'000.0;
        save_cpu_rate_reference(file, "a", settled);
        loaded               = load_cpu_rate_reference(file, "a");
        const auto other_key = load_cpu_rate_reference(file, "b");
        check(loaded && loaded->experts == 21'000.0 && other_key && other_key->experts == 9'000.0,
              "a later full settle replaces its key's reference and keeps the others");
        std::filesystem::remove(file);
    }
    check(!infernix::runtime::expert_offload::cpu_rate_machine_key().empty(), "the machine key names the machine");

    const std::uint32_t process = infernix::process_logical_cpus();
    const unsigned machine      = std::thread::hardware_concurrency();
    check(process >= 1, "the process may run on at least one logical CPU");
    check(machine == 0 || process <= machine, "the process's logical CPUs are at most the machine's");

    const auto cores = infernix::physical_cores();
    if (cores.empty()) {
        std::printf("no CPU topology on this platform or machine; no core to check\n");
        return g_failures == 0 ? 0 : 1;
    }
    std::uint64_t seen = 0;
    bool disjoint = true, nonempty = true;
    for (const auto& core : cores) {
        nonempty &= core.cpus != 0;
        disjoint &= (seen & core.cpus) == 0;
        seen |= core.cpus;
    }
    check(nonempty, "every physical core has a logical CPU");
    check(disjoint, "no logical CPU belongs to two physical cores");
    const unsigned logical = std::thread::hardware_concurrency();
    check(logical == 0 || static_cast<unsigned>(std::popcount(seen)) <= logical,
          "the cores hold at most the machine's logical CPUs");
    check(infernix::first_cpu(cores.front().cpus) >= 0 &&
              ((cores.front().cpus >> infernix::first_cpu(cores.front().cpus)) & 1U) != 0,
          "a core's first CPU is one of its own");
    check(infernix::first_cpu(0) == -1, "an empty mask has no first CPU");

    // Pin to the last core's first thread and back.
    const std::uint64_t one = std::uint64_t{1} << infernix::first_cpu(cores.back().cpus);
    const std::uint64_t before = infernix::set_current_thread_cpus(one);
    check(before != 0, "the thread's previous mask is reported");
    check(infernix::set_current_thread_cpus(before) == one, "the pinned mask is reported when restoring");
    check(infernix::set_current_thread_cpus(0) == 0, "an empty mask changes nothing");

    std::printf("%zu physical cores, %d logical CPUs\n", cores.size(), std::popcount(seen));
    if (g_failures) {
        std::fprintf(stderr, "%d check(s) failed\n", g_failures);
        return 1;
    }
    std::printf("all CPU topology checks passed\n");
    return 0;
}
