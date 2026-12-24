// Standalone CPU-only ownership and pitch tests. No DLL loading, CUDA launch or player.
#ifdef NDEBUG
#error Compile this self-test with assertions enabled.
#endif
#define NOMINMAX
#include <windows.h>
#include <algorithm>
#include <atomic>
#include <cassert>
#include <cstdint>
#include <cstring>
#include <limits>
#include <map>
#include <memory>
#include <mutex>
#include <stdexcept>
#include <thread>
#include <vector>
#include <cuda.h>

namespace {
constexpr int AJI_FMT_P010 = 2;
constexpr int maReplace = 0;
struct Surface {
    int width, height, format;
    size_t size() const { return size_t(width) * height * 3 / 2 * (format == AJI_FMT_P010 ? 2 : 1); }
};
struct VSCore {};
struct VSFrame { int64_t token = 0; };
struct VSAPI {
    bool reject = false;
    VSFrame* getFramePropertiesRW(VSFrame *f) const { return f; }
    int mapDeleteKey(VSFrame *f, const char*) const { f->token = 0; return 0; }
    int mapSetInt(VSFrame *f, const char*, int64_t t, int) const {
        if (reject) return 1;
        f->token = t;
        return 0;
    }
};

int contexts = 0, allocations = 0;
bool failAllocation = false;
std::atomic<bool> blockDownload = false, copying = false;
CUresult CUDAAPI copy2D(const CUDA_MEMCPY2D *cp) {
    if (blockDownload) {
        copying = true;
        while (blockDownload) std::this_thread::yield();
    }
    for (size_t i = 0; i < cp->Height; ++i)
        std::memcpy(static_cast<uint8_t*>(cp->dstHost) + i * cp->dstPitch,
                    reinterpret_cast<uint8_t*>(cp->srcDevice) + i * cp->srcPitch, cp->WidthInBytes);
    return CUDA_SUCCESS;
}
CUresult CUDAAPI copyDevice(CUdeviceptr out, CUdeviceptr in, size_t size, CUstream) {
    std::memcpy(reinterpret_cast<void*>(out), reinterpret_cast<void*>(in), size);
    return CUDA_SUCCESS;
}
struct Cuda {
    struct Api {
        template<class T> T bind(const char *name) {
            if constexpr (std::is_same_v<T, decltype(&cuMemcpy2D)>) {
                assert(!std::strcmp(name, "cuMemcpy2D_v2"));
                return &copy2D;
            } else {
                assert(!std::strcmp(name, "cuMemcpyDtoDAsync_v2"));
                return &copyDevice;
            }
        }
    } library;

    void open() {}
    CUresult cuDevicePrimaryCtxRetain(CUcontext *ctx, CUdevice) {
        ++contexts;
        *ctx = reinterpret_cast<CUcontext>(0x12345678);
        return CUDA_SUCCESS;
    }
    CUresult cuDevicePrimaryCtxRelease(CUdevice) { --contexts; return CUDA_SUCCESS; }
    CUresult cuMemAlloc(CUdeviceptr *ptr, size_t size) {
        if (failAllocation) return CUDA_ERROR_OUT_OF_MEMORY;
        *ptr = reinterpret_cast<uint64_t>(new uint8_t[size]);
        ++allocations;
        return CUDA_SUCCESS;
    }
    CUresult cuMemFree(CUdeviceptr ptr) {
        delete[] reinterpret_cast<uint8_t*>(ptr);
        --allocations;
        return CUDA_SUCCESS;
    }
    CUresult cuCtxPushCurrent(CUcontext) { return CUDA_SUCCESS; }
    CUresult cuCtxPopCurrent(CUcontext*) { return CUDA_SUCCESS; }
};
struct CurrentContext { CurrentContext(Cuda&, CUcontext) {} };
void check(CUresult status, const char*) { assert(status == CUDA_SUCCESS); }
#include "Ledger.h"

void exercise(bool tenBit, bool exchange) {
    VSAPI vs;
    Cuda cuda;
    DeviceQueue queue;
    VSFrame pending, first;
    const int bits = tenBit ? 10 : 8;
    const Surface shape{16, 8, tenBit ? AJI_FMT_P010 : 1};
    const int pitch = shape.width * (tenBit ? 2 : 1), rows = shape.height * 3 / 2;
    CUdeviceptr ptr = 0;
    check(cuda.cuMemAlloc(&ptr, shape.size()), "dummy");
    auto *raw = reinterpret_cast<uint8_t*>(ptr);
    for (size_t i=0; i<shape.size(); ++i) raw[i] = uint8_t(i);
    queue.prepare(cuda, 0, &vs, &first, shape, nullptr);
    assert(first.token > 0 && queue.selected && queue.selected != ptr);
    if (exchange) queue.exchange(ptr);
    else check(queue.copy(queue.selected, ptr, shape.size(), nullptr), "dummy copy");
    assert(queue.selected != ptr);
    uint64_t ctx = 0, device = 0;
    assert(!FrelioGpuAcquire(first.token, &ctx, &device, shape.width + 2, shape.height, bits));
    assert(FrelioGpuAcquire(first.token, &ctx, &device, shape.width, shape.height, bits));
    assert(device == queue.selected && ctx == 0x12345678);
    assert(!FrelioGpuAcquire(first.token, &ctx, &device, shape.width, shape.height, bits));
    FrelioGpuRelease(first.token, 0); // AX erases the delivered entry, lease still held
    for (int i=0; i<19; ++i) {
        queue.prepare(cuda, 0, &vs, &pending, shape, nullptr);
        assert(queue.selected && queue.selected != device);
    }
    auto last = pending.token;
    queue.prepare(cuda, 0, &vs, &pending, shape, nullptr);
    assert(!queue.selected && !pending.token && queue.misses == 1);
    FrelioGpuRelease(last, 0);
    queue.prepare(cuda, 0, &vs, &pending, shape, nullptr);
    assert(queue.selected && queue.selected != device && pending.token != last);
    queue.clear();
    assert(!FrelioGpuAcquire(pending.token, &ctx, &device, shape.width, shape.height, bits));
    std::vector<uint8_t> dst((pitch + 4) * rows, 255);
    assert(!FrelioGpuDownload(first.token, dst.data(), pitch-1, dst.size()));
    assert(!FrelioGpuDownload(first.token, dst.data(), pitch+4, dst.size()-1));
    assert(FrelioGpuDownload(first.token, dst.data(), pitch+4, dst.size()));
    for (int y=0; y<rows; ++y)
        for (int x=0; x<pitch+4; ++x)
            assert(dst[y*(pitch+4)+x] == (x < pitch ? uint8_t(y*pitch+x) : 255));
    FrelioGpuRelease(first.token, 1);
    FrelioGpuRelease(first.token, 1);
    assert(!FrelioGpuDownload(first.token, dst.data(), pitch+4, dst.size()));
    cuda.cuMemFree(ptr);
    vs.reject = true;
    queue.prepare(cuda, 0, &vs, &pending, shape, nullptr);
    assert(!pending.token && !queue.selected);
    queue.clear();
    failAllocation = true;
    queue.prepare(cuda, 0, &vs, &pending, shape, nullptr);
    failAllocation = false;
    assert(!pending.token && !queue.selected && queue.disabled);
    assert(tickets.empty() && !contexts && !allocations);
}

void rollback() {
    VSAPI vs;
    Cuda cuda;
    DeviceQueue queue;
    const Surface shape{16, 8, AJI_FMT_P010};
    VSFrame published;
    queue.prepare(cuda, 0, &vs, &published, shape, nullptr);
    queue.publish();
    const auto prior = queue.selected;
    for (int i=0; i<80; ++i) {
        VSFrame failed;
        queue.prepare(cuda, 0, &vs, &failed, shape, nullptr);
        assert(failed.token && prior != queue.selected);
        queue.cancel();
        queue.cancel();
        assert(!queue.selected && tickets.size()==1 && queue.entries.size()==2);
    }
    uint64_t ctx = 0, ptr = 0;
    assert(FrelioGpuAcquire(published.token, &ctx, &ptr, 16, 8, 10) && ptr == prior);
    FrelioGpuRelease(published.token, 1);
    queue.clear();
    assert(tickets.empty() && !contexts && !allocations);
}

void feedback() {
    using Mode = Submission::Mode;
    Submission::Pulse p{10000, Submission::Copy, 2, 1};
    assert(!Submission::plan(Mode::Align, p, 3, 10100, 0, true).delay);
    assert(!Submission::plan(Mode::Align, p, 7, 36000, 0, true).delay);
    assert(Submission::plan(Mode::Align, p, 7, 10100, 0, true).delay == 1500);
    p.stage = Submission::Flushed;
    assert(Submission::plan(Mode::Spread, p, 7, 11300, 10900, false).delay == 2200);
    VSAPI vs;
    Cuda cuda;
    DeviceQueue first, other;
    first.enableFeedback(Mode::Align);
    other.enableFeedback(Mode::Spread);
    assert(first.progress && other.progress);
    VSFrame f;
    Surface shape{16, 8, AJI_FMT_P010};
    first.prepare(cuda, 0, &vs, &f, shape, nullptr);
    first.publish();
    assert(!FrelioGpuPulse(f.token, 1));
    uint64_t ctx=0, device=0;
    assert(FrelioGpuAcquire(f.token, &ctx, &device,16,8,10));
    assert(FrelioGpuPulse(f.token,1));
    assert(!FrelioGpuPulse(f.token,1));
    assert(FrelioGpuPulse(f.token,2));
    assert(!FrelioGpuPulse(f.token,1));
    assert(!FrelioGpuPulse(f.token,6));
    assert(other.progress->scheduler.pulse.count==0);
    first.beforeMotion(0, true, true);
    assert(!first.progress->scheduler.waits);
    first.beforeMotion(45, false, false);
    assert(!first.progress->scheduler.pulse.count);
    assert(!FrelioGpuPulse(f.token,3));
    first.clear();
    assert(!FrelioGpuPulse(f.token,3));
    FrelioGpuRelease(f.token,1);
    assert(!FrelioGpuPulse(f.token,3));
    assert(tickets.empty() && !contexts && !allocations);
}

void consumption(bool feedbackEnabled) {
    VSAPI vs;
    Cuda cuda;
    DeviceQueue queue;
    if (feedbackEnabled) queue.enableFeedback(Submission::Mode::Align);
    assert(bool(queue.progress) == feedbackEnabled);
    const Surface shape{16, 8, AJI_FMT_P010};
    uint64_t ctx = 0, device = 0;
    // CopySample reports one outcome per acquired ticket, even without pacing.
    for (int stage : {4, 5}) {
        VSFrame f;
        queue.prepare(cuda, 0, &vs, &f, shape, nullptr);
        queue.publish();
        assert(!FrelioGpuPulse(f.token, stage));
        assert(FrelioGpuAcquire(f.token, &ctx, &device, 16, 8, 10));
        for (int invalid : {-1, 0, 6}) assert(!FrelioGpuPulse(f.token, invalid));
        assert(bool(FrelioGpuPulse(f.token, Submission::Copy)) == feedbackEnabled);
        const auto before = feedbackEnabled ? queue.progress->scheduler.pulse.count : 0;
        assert(FrelioGpuPulse(f.token, stage));
        assert(queue.consumedGpu() == 1 && queue.consumedCpu() == (stage == 5 ? 1u : 0u));
        if (feedbackEnabled) {
            const auto &pulse = queue.progress->scheduler.pulse;
            assert(pulse.stage == Submission::Copy && pulse.ticket == f.token);
            assert(pulse.count == before);
        }
        // Only a GPU output with feedback enabled proceeds to timing pulses.
        if (stage == 4) {
            assert(bool(FrelioGpuPulse(f.token, Submission::Flushed)) == feedbackEnabled);
            assert(bool(FrelioGpuPulse(f.token, Submission::Presented)) == feedbackEnabled);
        }
        FrelioGpuRelease(f.token, 1);
        assert(!FrelioGpuPulse(f.token, stage));
    }
    assert(queue.hits == 2 && queue.misses == 0);
    assert(queue.consumedGpu() == 1 && queue.consumedCpu() == 1);
    queue.clear();
    assert(tickets.empty() && !contexts && !allocations);
}

void pacing() {
    VSAPI vs;
    Cuda cuda;
    DeviceQueue queue;
    queue.enablePacing();
    assert(queue.progress);
    VSFrame frames[8];
    const Surface shape{16, 8, AJI_FMT_P010};
    for (int i=0; i<8; ++i) {
        queue.pace();
        assert(queue.yields == (i == 7 ? 1 : 0));
        queue.prepare(cuda, 0, &vs, &frames[i], shape, nullptr);
    }
    uint64_t ctx = 0, ptr = 0;
    assert(FrelioGpuAcquire(frames[0].token, &ctx, &ptr, 16, 8, 10));
    assert(FrelioGpuAcquire(frames[1].token, &ctx, &ptr, 16, 8, 10));
    FrelioGpuRelease(frames[0].token, 1);
    assert(WaitForSingleObject(queue.progress->event, 0) == WAIT_OBJECT_0);
    queue.clear();
    std::weak_ptr<SampleProgress> ref = queue.progress;
    queue.progress.reset();
    assert(!ref.expired());
    FrelioGpuRelease(frames[1].token, 1);
    assert(ref.expired() && tickets.empty() && !contexts && !allocations);
}

void releaseDuringDownload() {
    VSAPI vs;
    Cuda cuda;
    DeviceQueue queue;
    VSFrame inFlight, next;
    const Surface shape{16, 8, 1};
    queue.prepare(cuda, 0, &vs, &inFlight, shape, nullptr);
    uint64_t context = 0, ptr = 0;
    assert(FrelioGpuAcquire(inFlight.token, &context, &ptr, 16, 8, 8));
    std::memset(reinterpret_cast<void*>(ptr), 0xab, shape.size());
    std::vector<uint8_t> cpu(shape.size(), 0);
    copying = false;
    blockDownload = true;
    std::thread transfer([&] {
        const int ok = FrelioGpuDownload(inFlight.token, cpu.data(), 16, cpu.size());
        assert(ok);
    });
    while (!copying) std::this_thread::yield();
    // Release the sample and tear down the graph while the copy holds a local ref.
    FrelioGpuRelease(inFlight.token, 1);
    queue.prepare(cuda, 0, &vs, &next, shape, nullptr);
    assert(queue.selected && queue.selected != ptr);
    queue.clear();
    assert(tickets.empty() && allocations == 1 && contexts == 1);
    blockDownload = false;
    transfer.join();
    for (auto b : cpu) assert(b == 0xab);
    assert(!allocations && !contexts);
}
}
int main() {
    feedback();
    consumption(false);
    consumption(true);
    pacing();
    rollback();
    for (int trial=0; trial<64; ++trial) {
        for (bool ten : {false,true}) for (bool swap : {false,true}) exercise(ten, swap);
        releaseDuringDownload();
    }
}
