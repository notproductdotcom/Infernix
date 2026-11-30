#pragma once

// Predicted-miss warming for the CPU expert team (Flash-Next design §10.4, option H2;
// INFERNIX_TMP_CPU_WARM). Before each decode or verification round the engine thread publishes the
// host records of the experts a routing predictor expects the round to compute and VRAM does not hold,
// in layer order. While they wait for a miss request, the team's idle workers pull those records into
// the CPU's caches one chunk at a time, so a miss the prediction named computes from cache instead of
// DRAM. The service thread reports each request's layer: chunks of layers the round has reached are
// skipped, and no chunk more than `ahead` layers past it is taken, so the warmed records are those of
// the next few layers and the cache is not flooded with records it would evict before their use.
//
// Prefetches are hints: no output bit depends on them, and a record address that went stale (a tier slot
// refilled meanwhile) only wastes the chunk's bandwidth. Every field a worker reads is an atomic, so a
// publish while workers read the previous list is a benign race: a chunk claimed from a superseded list
// fails its claim and is dropped.

#include <atomic>
#include <cstddef>
#include <cstdint>
#include <memory>
#include <span>

namespace infernix::ops::offloaded_moe {

struct CpuWarmRecord {
    std::int32_t layer          = 0;
    const std::uint8_t* record  = nullptr; // its first byte (a tag bit is ignored)
};

class CpuWarmQueue {
public:
    static constexpr std::uint32_t kChunkBytes = 16384; // one claim: 256 cache lines
    static constexpr std::uint32_t kLineBytes  = 64;

    // `capacity`: the records one list holds (more are dropped, the last layers first); `ahead`: how many layers
    // past the reached one a chunk may belong to (>= 1).
    CpuWarmQueue(std::size_t capacity, int ahead);

    // Engine thread: the next round's records, in ascending layer order, each `record_bytes` long; replaces the
    // earlier list, and the reached layer restarts below layer 0.
    void publish(std::span<const CpuWarmRecord> records, std::uint32_t record_bytes) noexcept;
    // Service thread: a miss request of `layer` arrived (the round has reached it).
    void reached(std::int32_t layer) noexcept;
    // A worker: claims and prefetches one chunk of the next record within the window. False when none is
    // available (the list is done, or its next record lies past the window): the caller spins instead.
    bool step() noexcept;

    [[nodiscard]] int ahead() const noexcept { return ahead_; }
    [[nodiscard]] std::size_t capacity() const noexcept { return capacity_; }
    // Chunks prefetched, records published and lists published since construction (the startup and statistics
    // lines).
    [[nodiscard]] std::uint64_t chunks() const noexcept { return chunks_.load(std::memory_order_relaxed); }
    [[nodiscard]] std::uint64_t records() const noexcept { return published_records_.load(std::memory_order_relaxed); }
    [[nodiscard]] std::uint64_t lists() const noexcept { return lists_.load(std::memory_order_relaxed); }

private:
    struct Slot {
        std::atomic<std::uintptr_t> record{0};
        std::atomic<std::int32_t> layer{0};
    };
    struct List {
        std::unique_ptr<Slot[]> slots;
        std::atomic<std::uint32_t> count{0};
        std::atomic<std::uint32_t> chunks_per_record{1};
    };

    std::size_t capacity_;
    int ahead_;
    List lists2_[2];
    // generation << 32 | the next chunk's index into the current list (list generation & 1).
    alignas(64) std::atomic<std::uint64_t> cursor_{0};
    alignas(64) std::atomic<std::int32_t> reached_{-1};
    alignas(64) std::atomic<std::uint64_t> chunks_{0};
    std::atomic<std::uint64_t> published_records_{0};
    std::atomic<std::uint64_t> lists_{0};
};

} // namespace infernix::ops::offloaded_moe
