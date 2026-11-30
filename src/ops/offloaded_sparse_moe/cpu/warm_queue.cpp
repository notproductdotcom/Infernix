#include "ops/offloaded_sparse_moe/cpu/warm_queue.h"

#include <algorithm>
#include <stdexcept>

#if defined(__x86_64__) || defined(_M_X64)
#    include <immintrin.h>
#endif

namespace infernix::ops::offloaded_moe {
namespace {

// One cache line toward the core's L2 (on Zen, lines evicted from L2 fill the CCD's L3, which then holds the
// warmed records the team computes from).
inline void prefetch_line(const std::uint8_t* p) noexcept {
#if defined(__x86_64__) || defined(_M_X64)
    _mm_prefetch(reinterpret_cast<const char*>(p), _MM_HINT_T1);
#else
    __builtin_prefetch(p, 0, 2);
#endif
}

} // namespace

CpuWarmQueue::CpuWarmQueue(std::size_t capacity, int ahead) : capacity_(capacity), ahead_(ahead) {
    if (capacity == 0 || ahead < 1) { throw std::invalid_argument("CpuWarmQueue: capacity and ahead must be positive"); }
    for (List& list : lists2_) { list.slots = std::make_unique<Slot[]>(capacity); }
}

void CpuWarmQueue::publish(std::span<const CpuWarmRecord> records, std::uint32_t record_bytes) noexcept {
    const std::uint64_t generation = (cursor_.load(std::memory_order_relaxed) >> 32) + 1;
    List& list                     = lists2_[generation & 1U];
    const auto count               = static_cast<std::uint32_t>(std::min(records.size(), capacity_));
    for (std::uint32_t i = 0; i < count; ++i) {
        list.slots[i].record.store(reinterpret_cast<std::uintptr_t>(records[i].record) & ~std::uintptr_t{1},
                                   std::memory_order_relaxed);
        list.slots[i].layer.store(records[i].layer, std::memory_order_relaxed);
    }
    list.count.store(count, std::memory_order_relaxed);
    list.chunks_per_record.store(std::max<std::uint32_t>(1, (record_bytes + kChunkBytes - 1) / kChunkBytes),
                                 std::memory_order_relaxed);
    reached_.store(-1, std::memory_order_relaxed);
    cursor_.store((generation & 0xFFFFFFFFULL) << 32, std::memory_order_release);
    published_records_.fetch_add(count, std::memory_order_relaxed);
    lists_.fetch_add(1, std::memory_order_relaxed);
}

void CpuWarmQueue::reached(std::int32_t layer) noexcept {
    // Rounds call their layers in order; a later request of an earlier layer (another call of the round) keeps the
    // furthest one.
    std::int32_t seen = reached_.load(std::memory_order_relaxed);
    while (layer > seen && !reached_.compare_exchange_weak(seen, layer, std::memory_order_relaxed)) {}
}

bool CpuWarmQueue::step() noexcept {
    std::uint64_t cursor = cursor_.load(std::memory_order_acquire);
    for (;;) {
        const std::uint64_t generation = cursor >> 32;
        const auto index               = static_cast<std::uint32_t>(cursor);
        List& list                     = lists2_[generation & 1U];
        const std::uint32_t per        = list.chunks_per_record.load(std::memory_order_relaxed);
        const std::uint32_t record     = index / per;
        if (record >= list.count.load(std::memory_order_relaxed)) { return false; }
        const std::int32_t layer = list.slots[record].layer.load(std::memory_order_relaxed);
        const std::int32_t at    = reached_.load(std::memory_order_relaxed);
        if (layer > at + ahead_) { return false; } // past the window: wait for the round to advance
        std::uint64_t next = cursor + 1;
        if (layer <= at) { next = (generation << 32) | static_cast<std::uint64_t>((record + 1) * per); } // reached: skip
        const std::uintptr_t base = list.slots[record].record.load(std::memory_order_relaxed);
        if (!cursor_.compare_exchange_weak(cursor, next, std::memory_order_acq_rel, std::memory_order_acquire)) {
            continue; // another worker claimed it, or a new list came: `cursor` holds the current value
        }
        if (layer <= at || base == 0) {
            cursor = next;
            continue;
        }
        const auto* chunk = reinterpret_cast<const std::uint8_t*>(base) +
                            static_cast<std::size_t>(index % per) * kChunkBytes;
        for (std::uint32_t at_byte = 0; at_byte < kChunkBytes; at_byte += kLineBytes) { prefetch_line(chunk + at_byte); }
        chunks_.fetch_add(1, std::memory_order_relaxed);
        return true;
    }
}

} // namespace infernix::ops::offloaded_moe
