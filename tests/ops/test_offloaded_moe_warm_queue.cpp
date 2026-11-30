// Predicted-miss warming (ops/offloaded_sparse_moe/cpu/warm_queue.h, INFERNIX_TMP_CPU_WARM): the queue hands out each
// published record's chunks once, never past `ahead` layers beyond the reached one, skips reached layers, and a new
// list replaces the old one at once; a team whose idle workers drain the queue computes expert_forward's bits.
// Host-only: needs no GPU.

#include "ops/op_family.h"
#include "ops/offloaded_sparse_moe/cpu/expert_team.h"
#include "ops/offloaded_sparse_moe/cpu/warm_queue.h"
#include "ops/offloaded_moe_fixtures.h"

#include <chrono>
#include <cstdint>
#include <cstdio>
#include <random>
#include <thread>
#include <vector>

namespace moe      = infernix::ops::offloaded_moe;
namespace fixtures = infernix::test::offloaded_moe;

namespace {

int g_failures = 0;

void check(bool ok, const char* what) {
    if (!ok) {
        std::fprintf(stderr, "FAIL: %s\n", what);
        ++g_failures;
    }
}

constexpr std::uint32_t kChunk = moe::CpuWarmQueue::kChunkBytes;

// Steps until the queue has nothing to give; the chunks taken.
int drain(moe::CpuWarmQueue& queue) {
    int taken = 0;
    while (queue.step()) { ++taken; }
    return taken;
}

void test_window_and_skips() {
    // Two records a layer for layers 0-5, each three chunks and a little.
    const std::uint32_t bytes = 3 * kChunk + 100;
    std::vector<std::uint8_t> memory(static_cast<std::size_t>(12) * 4 * kChunk);
    std::vector<moe::CpuWarmRecord> records;
    for (int layer = 0; layer < 6; ++layer) {
        for (int i = 0; i < 2; ++i) {
            records.push_back({.layer = layer, .record = memory.data() + static_cast<std::size_t>(records.size()) * 4 * kChunk});
        }
    }
    moe::CpuWarmQueue queue(64, 2);
    check(!queue.step(), "an empty queue gives nothing");
    queue.publish(records, bytes);
    // Nothing reached yet (-1): layers 0 and 1 are in the window, 2 records each of 4 chunks.
    check(drain(queue) == 2 * 2 * 4, "the window before any request: layers 0-1");
    queue.reached(0); // layer 2 joins; layer 0 is done already
    check(drain(queue) == 2 * 4, "layer 0 reached: layer 2's records");
    queue.reached(4); // layers 3 and 4 are skipped, 5 and 6 are in the window (6 has none)
    check(drain(queue) == 2 * 4, "layer 4 reached: layers 3-4 skipped, layer 5 warmed");
    check(queue.chunks() == 4 * 2 * 4, "every chunk taken was counted");
    queue.reached(2);
    check(!queue.step(), "an earlier layer does not move the window back");

    // A new list replaces the old one: its records restart below layer 0.
    std::vector<moe::CpuWarmRecord> next(records.begin(), records.begin() + 4); // layers 0-1
    queue.publish(next, kChunk);
    check(drain(queue) == 4, "a new list: one chunk a record, from layer 0 again");
    check(queue.lists() == 2 && queue.records() == 16, "lists and records counted");

    // More records than the capacity: the last layers are dropped.
    moe::CpuWarmQueue small(3, 8);
    small.publish(records, kChunk);
    check(drain(small) == 3, "a list past the capacity keeps its first records");
}

// Workers claim each chunk once, whatever their number.
void test_concurrent_claims() {
    std::vector<std::uint8_t> memory(static_cast<std::size_t>(48) * kChunk);
    std::vector<moe::CpuWarmRecord> records;
    for (int layer = 0; layer < 48; ++layer) {
        records.push_back({.layer = layer, .record = memory.data() + static_cast<std::size_t>(layer) * kChunk});
    }
    moe::CpuWarmQueue queue(64, 8);
    queue.publish(records, kChunk);
    std::vector<int> taken(4, 0);
    std::vector<std::thread> threads;
    for (int t = 0; t < 4; ++t) {
        threads.emplace_back([&, t] { taken[static_cast<std::size_t>(t)] = drain(queue); });
    }
    for (auto& thread : threads) { thread.join(); }
    check(taken[0] + taken[1] + taken[2] + taken[3] == 8, "four workers claim the window's 8 chunks once");
    for (int layer = 7; layer < 47; layer += 8) { queue.reached(layer); }
    queue.reached(47);
    check(!queue.step(), "every layer reached: nothing left");
}

// A team with a warm queue: its idle workers drain the window, and its rounds keep expert_forward's bits.
void test_team() {
    std::mt19937 rng(11);
    std::vector<fixtures::Expert> pool;
    for (int i = 0; i < 3; ++i) { pool.push_back(fixtures::random_expert(rng, i == 1)); }
    const std::uint32_t bytes = static_cast<std::uint32_t>(pool.front().record.size());
    std::vector<moe::CpuWarmRecord> records;
    for (int layer = 0; layer < 4; ++layer) {
        for (const auto& expert : pool) { records.push_back({.layer = layer, .record = expert.record.data()}); }
    }
    moe::CpuWarmQueue queue(64, 2);
    moe::CpuExpertTeam team({.workers = 3, .spin_iterations = 1 << 20, .cpus = {}, .warm = &queue});
    const std::uint64_t expected = 2ULL * pool.size() * ((bytes + kChunk - 1) / kChunk); // layers 0-1
    for (int round = 0; round < 3; ++round) {
        const std::uint64_t before = queue.chunks(); // before the list: spinning workers start on it at once
        queue.publish(records, bytes);
        // Wake the workers with a round, then let them spin and warm.
        const int n = 1 + static_cast<int>(rng() % moe::kMaxColumns);
        const fixtures::Expert& expert = pool[rng() % pool.size()];
        const auto x                   = fixtures::random_activations(rng, n, moe::kFlashNextShape.hidden);
        std::vector<std::uint16_t> y(static_cast<std::size_t>(n) * moe::kFlashNextShape.hidden, 0xFFFF), ref(y.size());
        moe::CpuExpertJob job;
        job.record = expert.record.data();
        job.scales = expert.scales;
        job.ncols  = n;
        const std::uint16_t* xr[moe::kMaxColumns];
        std::uint16_t* yr[moe::kMaxColumns];
        for (int c = 0; c < n; ++c) {
            job.x[c] = xr[c] = &x[static_cast<std::size_t>(c) * moe::kFlashNextShape.hidden];
            job.y[c] = &y[static_cast<std::size_t>(c) * moe::kFlashNextShape.hidden];
            yr[c]    = &ref[static_cast<std::size_t>(c) * moe::kFlashNextShape.hidden];
        }
        moe::expert_forward(moe::CpuIsa::kScalar, job.record, job.scales, job.ncols, xr, yr);
        team.run({&job, 1});
        check(y == ref, "a warming team's round equals expert_forward");
        const auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(5);
        while (queue.chunks() - before < expected && std::chrono::steady_clock::now() < deadline) {
            std::this_thread::sleep_for(std::chrono::milliseconds(1));
        }
        check(queue.chunks() - before == expected, "idle workers warm the window's chunks, and no more");
    }
}

} // namespace

INFERNIX_OP_TEST(offloaded_moe_warm_queue) {
    test_window_and_skips();
    test_concurrent_claims();
    test_team();
    if (g_failures != 0) {
        std::fprintf(stderr, "%d check(s) failed\n", g_failures);
        return 1;
    }
    std::printf("all offloaded_moe warm queue checks passed\n");
    return 0;
}
