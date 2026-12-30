// Include inside libaji_bridge.cpp's private namespace, after Surface.
// Include <map> with the other standard headers, outside the namespace.
#pragma once

#define FRELIO_GPU_EXCHANGE 1
#include "Submission.h"

struct SampleProgress {
    Submission scheduler;
    HANDLE event = CreateEventW(nullptr, FALSE, FALSE, nullptr);
    ~SampleProgress() { if (event) CloseHandle(event); }
};

// Consumption reported by the renderer, separate from the producer's pool counts.
struct DeliveryCounts {
    std::atomic<uint64_t> gpu{0}, cpu{0};
};

// A slot retains the CUDA primary context and driver, and can outlive its VS graph.
struct GpuRecord {
    std::shared_ptr<DeliveryCounts> delivery;
    // A sample may still be in the renderer after its DeviceQueue has closed.
    std::shared_ptr<SampleProgress> progress;
    Cuda driver;
    CUdeviceptr ptr = 0;
    CUcontext context = nullptr;
    CUdevice device;
    int width, height, bits;

    GpuRecord(CUdevice dev, const Surface& shape) :
        device(dev), width(shape.width), height(shape.height), bits(shape.format == AJI_FMT_P010 ? 10 : 8) {
        driver.open();
        check(driver.cuDevicePrimaryCtxRetain(&context, dev), "Retaining the output context");
        if (driver.cuMemAlloc(&ptr, shape.size()) != CUDA_SUCCESS) {
            driver.cuDevicePrimaryCtxRelease(device);
            throw std::runtime_error("CUDA output pool allocation failed");
        }
    }

    ~GpuRecord() {
        if (driver.cuCtxPushCurrent(context) == CUDA_SUCCESS) {
            driver.cuMemFree(ptr);
            CUcontext unused;
            driver.cuCtxPopCurrent(&unused);
        }
        driver.cuDevicePrimaryCtxRelease(device);
    }
};

struct DeviceQueue;
struct Ticket {
    std::shared_ptr<GpuRecord> record;
    uint64_t sequence; // Local to this terminal, unlike the process-wide ticket ID.
    const DeviceQueue *producer; // null after a delivery sample acquires this ticket
};

static std::mutex ticketMutex;
static std::map<int64_t, Ticket> tickets;
static int64_t nextTicket = 1;

// This C ABI is the entire bridge/filter boundary. Neither object pointers nor
// C++ library types cross the MinGW / MSVC boundary.
// Optional FVR extension. Older renderers can still report consumption,
// but never trigger scheduling based on a guessed display period.
extern "C" __declspec(dllexport) int __stdcall FrelioGpuTiming(
        int64_t token, int frameUs, int refreshUs) noexcept {
    std::unique_lock guard(ticketMutex, std::try_to_lock);
    if (!guard.owns_lock()) return 0;
    const auto it = tickets.find(token);
    if (it == tickets.end() || it->second.producer) return 0;
    const auto &state = it->second.record->progress;
    return state && state->scheduler.begin(token, frameUs, refreshUs, it->second.sequence);
}

// The lease may forward a missed consumption report on final release.
// Both paths are serialized by ticketMutex. Never wait in a timing callback.
static void consumed(const GpuRecord &record, int64_t token, int stage) noexcept {
    if (stage == 5 && record.progress) record.progress->scheduler.fallback(token);
    (stage == 4 ? record.delivery->gpu : record.delivery->cpu).fetch_add(1, std::memory_order_relaxed);
}

extern "C" __declspec(dllexport) int __stdcall FrelioGpuPulse(int64_t token, int stage) noexcept {
    // Called under the DirectShow renderer locks. Lost feedback is harmless.
    std::unique_lock guard(ticketMutex, std::try_to_lock);
    if (!guard.owns_lock()) return 0;
    const auto it = tickets.find(token);
    if (it == tickets.end() || it->second.producer) return 0;
    // Report actual D3D11 consumption independently of presentation pacing.
    // No file I/O, waits or allocations on the renderer thread.
    if (stage == 4 || stage == 5) {
        consumed(*it->second.record, token, stage);
        return 1;
    }
    auto &state = it->second.record->progress;
    return state && state->scheduler.notify(token, stage);
}

extern "C" __declspec(dllexport) int __stdcall FrelioGpuAcquire(
        int64_t token, uint64_t *context, uint64_t *device, int width, int height, int bits) noexcept {
    if (!context || !device) return 0;
    std::scoped_lock lock(ticketMutex);
    const auto it = tickets.find(token);
    if (it == tickets.end() || !it->second.producer) return 0;
    const auto &slot = *it->second.record;
    if (slot.width != width || slot.height != height || slot.bits != bits) return 0;
    *context = reinterpret_cast<uint64_t>(slot.context);
    *device = slot.ptr;
    it->second.producer = nullptr;
    return 1;
}

extern "C" __declspec(dllexport) void __stdcall FrelioGpuRelease(int64_t token, int acquired) noexcept {
    std::shared_ptr<GpuRecord> gone;
    {
        std::scoped_lock lock(ticketMutex);
        const auto it = tickets.find(token);
        if (it == tickets.end() || (it->second.producer == nullptr) != bool(acquired)) return;
        // 0 = unused ticket, 1 = acquired, 4/5 = acquired with pending GPU/CPU report.
        if (acquired == 4 || acquired == 5) consumed(*it->second.record, token, acquired);
        gone = std::move(it->second.record);
        tickets.erase(it);
    }
    if (acquired && gone->progress && gone->progress->scheduler.mode == Submission::Mode::Off) SetEvent(gone->progress->event);
    // Destroy the final reference outside the lock. Context teardown can block.
}

extern "C" __declspec(dllexport) int __stdcall FrelioGpuDownload(
        int64_t token, void *output, int pitch, int64_t maxBytes) noexcept {
    try {
        std::shared_ptr<GpuRecord> record;
        {
            std::scoped_lock lock(ticketMutex);
            const auto it = tickets.find(token);
            if (it == tickets.end() || it->second.producer) return 0;
            record = it->second.record;
        }
        const int bytes = record->width * (record->bits == 10 ? 2 : 1);
        const int rows = record->height + record->height / 2;
        if (!output || pitch < bytes || int64_t(pitch) * rows > maxBytes) return 0;
        CurrentContext current(record->driver, record->context);
        auto copy = record->driver.library.bind<decltype(&cuMemcpy2D)>("cuMemcpy2D_v2");
        CUDA_MEMCPY2D desc{};
        desc.srcDevice = record->ptr;
        desc.srcMemoryType = CU_MEMORYTYPE_DEVICE;
        desc.srcPitch = desc.WidthInBytes = bytes;
        desc.Height = rows;
        desc.dstHost = output;
        desc.dstMemoryType = CU_MEMORYTYPE_HOST;
        desc.dstPitch = pitch;
        return copy(&desc) == CUDA_SUCCESS;
    } catch (...) {
        return 0;
    }
}

// One queue per terminal node. The producer is serialized by fmParallelRequests.
// Each lease pins its slot until the last CPU download or renderer event completes.
struct DeviceQueue {
    std::vector<std::shared_ptr<GpuRecord>> entries;
    CUdeviceptr selected = 0;
    uint64_t hits = 0, misses = 0;
    std::shared_ptr<DeliveryCounts> delivery;
    uint64_t consumedGpu() const { return delivery ? delivery->gpu.load(std::memory_order_relaxed) : 0; }
    uint64_t consumedCpu() const { return delivery ? delivery->cpu.load(std::memory_order_relaxed) : 0; }
    decltype(&cuMemcpyDtoDAsync) copy = nullptr;
    bool disabled = false;

    std::shared_ptr<SampleProgress> progress;
    uint64_t yields = 0;

    // The renderer releases an acquired sample after consuming its surface.
    // Yield only with a backlog. Never wait with a lock, for a missing source
    // frame, or indefinitely for renderer progress (pause, stop, seek).
    void enableFeedback(Submission::Mode mode) {
        auto state = std::make_shared<SampleProgress>();
        if (state->scheduler.enable(mode)) progress = std::move(state);
    }

    void beforeMotion(int n, bool first, bool interpolated) {
        if (!progress || progress->scheduler.mode == Submission::Mode::Off) return;
        auto &sched = progress->scheduler;
        if (n != sched.lastIndex + 1) {
            sched.reset();
            std::scoped_lock lock(ticketMutex);
            sched.pulse = {};
            // Tickets already issued before this seek may still be on the
            // renderer thread. They must not steer the new segment.
            sched.cutoff = nextTicket;
            sched.lastIndex = n;
            return;
        }
        sched.lastIndex = n;
        sched.breakPair = false;
        if (!interpolated) { sched.lastLaunch = sched.workStart = 0; return; }
        unsigned queued = 0;
        Submission::Pulse snapshot;
        {
            std::scoped_lock lock(ticketMutex);
            snapshot = sched.pulse;
            if (sched.seenCutoff != sched.cutoff) {
                sched.workUs = 0;
                sched.seenCutoff = sched.cutoff;
            }
            if (!snapshot.count) {
                sched.reset();
                sched.lastIndex = n;
                return;
            }
            for (const auto &kv : tickets) if (kv.second.producer == this) ++queued;
            ResetEvent(sched.signal);
        }
        if (std::abs(snapshot.frameUs - sched.frameUs) > snapshot.frameUs / 20)
            sched.workUs = 0;
        sched.pulses = snapshot.count;
        sched.frameUs = snapshot.frameUs;
        sched.refreshUs = snapshot.refreshUs;
        sched.pressure = snapshot.pressure;
        const auto t = Submission::now();
        const auto plan = Submission::plan(sched.mode, snapshot, queued, t, sched.lastLaunch, first, sched.workUs);
        if (sched.mode == Submission::Mode::Split && plan.delay && queued > snapshot.reserve() && first) {
            sched.breakPair = true;
        } else {
            sched.wait(plan);
        }
        sched.workStart = sched.lastLaunch = Submission::now();
    }

    bool deferPrediction() noexcept {
        if (!progress || !progress->scheduler.breakPair) return false;
        ++progress->scheduler.skips;
        return true;
    }

    void enablePacing() {
        auto signal = std::make_shared<SampleProgress>();
        if (signal->event) progress = std::move(signal);
    }

    void pace() {
        if (!progress || progress->scheduler.mode != Submission::Mode::Off) return;
        {
            std::scoped_lock lock(ticketMutex);
            unsigned pending = 0;
            for (const auto &kv : tickets) if (kv.second.producer == this) ++pending;
            if (pending < 7) return;
            ResetEvent(progress->event);
        }
        ++yields;
        WaitForSingleObject(progress->event, 2);
    }

    // Exactly one unpublished frame per fmParallelRequests terminal. The AX
    // assumes responsibility only after getFrame returns the completed frame.
    void publish() noexcept {
        reserved = 0;
        if (progress && progress->scheduler.workStart)
            progress->scheduler.sampleWork(Submission::now());
    }

    void cancel() noexcept {
        if (reserved) {
            FrelioGpuRelease(reserved, 0);
            reserved = 0;
            selected = 0;
            current = nullptr;
        }
    }

    DeviceQueue() = default;
    DeviceQueue(const DeviceQueue&) = delete;
    DeviceQueue& operator=(const DeviceQueue&) = delete;
    ~DeviceQueue() { clear(); }

    void clear() {
        {
            std::scoped_lock lock(ticketMutex);
            for (auto i = tickets.begin(); i != tickets.end(); ) {
                if (i->second.producer == this) i = tickets.erase(i);
                else ++i;
            }
        }
        current = nullptr;
        selected = 0;
        reserved = 0;
        entries.clear();
    }

    void prepare(Cuda &cuda, CUdevice dev, const VSAPI *vs, VSFrame *out, const Surface &shape, VSCore *) {
        current = nullptr;
        selected = 0;
        auto *props = vs->getFramePropertiesRW(out);
        vs->mapDeleteKey(props, "_FrelioGpuOutput");
        // Never block an upstream callback on a downstream sample. Fall back to
        // the normal packed CPU output when the bounded pool is full.
        constexpr size_t limit = 20;
        constexpr size_t budget = 512ull << 20;
        try {
            if (!copy && !disabled)
                copy = cuda.library.bind<decltype(copy)>("cuMemcpyDtoDAsync_v2");
            const auto n = std::min(limit, budget / shape.size());
            for (size_t i = 0; i < n; ++i) {
                if (i == entries.size()) {
                    if (disabled) break;
                    if (!delivery) delivery = std::make_shared<DeliveryCounts>();
                    entries.emplace_back(std::make_shared<GpuRecord>(dev, shape));
                    entries.back()->delivery = delivery;
                    entries.back()->progress = progress;
                }
                auto &slot = entries[i];
                std::scoped_lock lock(ticketMutex);
                if (slot.use_count() != 1 || nextTicket == std::numeric_limits<int64_t>::max()) continue;
                const int64_t token = nextTicket++;
                tickets.emplace(token, Ticket{slot, hits + 1, this});
                if (vs->mapSetInt(props, "_FrelioGpuOutput", token, maReplace)) {
                    tickets.erase(token);
                    break;
                }
                reserved = token;
                current = slot.get();
                selected = slot->ptr;
                ++hits;
                return;
            }
        } catch (const std::exception &) {
            disabled = true;
        }
        ++misses;
    }

    // An alternative to copy() for interchangeable, equally sized allocations.
    // The caller must wait for the producer event before publishing the VSFrame.
    void exchange(CUdeviceptr &output) noexcept {
        if (!current || !selected || !output) return;
        std::swap(current->ptr, output);
        selected = current->ptr;
        current = nullptr;
    }

private:
    int64_t reserved = 0;
    GpuRecord *current = nullptr;
};
