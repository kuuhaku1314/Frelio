// Standalone CPU-only ownership and pitch tests. No DLL loading, CUDA launch or player.
#ifdef NDEBUG
#error Compile this self-test with assertions enabled.
#endif
#define NOMINMAX
#include <windows.h>
#include <algorithm>
#include <atomic>
#include <cassert>
#include <cmath>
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
#include "../../../potplayer/vfg_budget.h"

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

void memoryBudget() {
    for (unsigned mode : {0u, 1u, 2u}) for (bool ten : {false, true}) {
        size_t last = 0;
        for (int w : {1280,1920,2560,3840,7680}) {
            const int h = w * 9 / 16;
            size_t mib = vfgBudgetMiB(w,h,mode,ten,false);
            assert(mib >= last && mib == vfgBudgetMiB(h,w,mode,ten,false));
            assert(mib >= vfgBudgetMiB(w,h,mode,false,false));
            assert(mib <= vfgBudgetMiB(w,h*3/4,mode,ten,false));
            size_t automatic = vfgBudgetMiB(w,h,mode,ten,true);
            assert(automatic == mib + 1536);
            assert(!vfgFits((mib << 20)-1,mib) && vfgFits(mib << 20,mib));
            assert(!vfgFits(mib << 20,automatic) && vfgFits(automatic << 20,automatic));
            last = mib;
        }
    }
    assert(vfgBudgetMiB(1920,1080,1,false,false) == 1792);
    assert(vfgBudgetMiB(1920,1080,2,false,false) == 3328);
    assert(vfgBudgetMiB(3840,2160,2,true,false) == 4864);
    assert(!vfgFits(size_t(-1),vfgBudgetMiB(0,1080,2,true,true)));
    assert(!vfgFits(size_t(-1),vfgBudgetMiB(3840,2160,3,true,true)));
}

void displayCadence() {
    using Mode = Submission::Mode;
    struct Rate { double fps; int hz; };
    // Quantize absolute timestamps, never the frame duration. A healthy
    // display alternates between n and n+1 scan periods at fractional ratios.
    for (Rate rate : {Rate{60,144}, {60000./1001,144}, {120,165}, {120000./1001,165},
                      {100,144}, {100,240}, {75,180}, {50,120}, {80,120}, {60,150}}) {
        const int frame = int(std::lround(1e6/rate.fps));
        const int refresh = int(std::lround(1e6/rate.hz));
        for (int jitter : {0, 100}) {
            Submission::Pulse p;
            for (int i = 1; i <= 400; ++i) {
                auto flip = 100000 + std::llround(std::ceil(i*rate.hz/rate.fps)*1e6/rate.hz)
                            + (i%2 ? jitter : -jitter);
                assert(p.begin(i,frame,refresh,flip-800,i));
                assert(!Submission::plan(Mode::Split,p,12,flip-800,0,true,0).delay);
                assert(p.advance(i,Submission::Flushed,flip-700));
                assert(p.advance(i,Submission::Presented,flip));
                assert(!p.pressure && !Submission::plan(Mode::Align,p,12,flip,0,true,0).delay);
            }
        }
    }
    for (Rate rate : {Rate{240,240}, {165,165}, {180,180}, {120,60}, {240,60}}) {
        const int f = int(std::lround(1e6/rate.fps)), r = int(std::lround(1e6/rate.hz));
        Submission::Pulse p;
        for (int n = 1; n <= 3; ++n) {
            const int64_t t = p.stamp + 100;
            assert(p.begin(n,f,r,t,n));
            assert(p.advance(n,Submission::Flushed,t+100));
            // An 8 ms preroll plus a display wait is legal, but not a
            // reason for more speculative waits on an old Flush.
            assert(!Submission::plan(Mode::Split,p,12,t+100+2*f,0,true,f).delay);
            assert(p.advance(n,Submission::Presented,t+100+8000+r));
            assert(p.presented && p.count == uint64_t(3*n));
        }
        assert(p.begin(4,f,r,p.stamp+100,4));
        assert(!p.advance(4,Submission::Flushed,p.stamp+2*f+1));
        assert(p.advance(4,Submission::Flushed,p.stamp+100));
        assert(!p.advance(4,Submission::Presented,p.stamp+1000000));
    }
    // A genuinely late Present must still accumulate pressure.
    Submission::Pulse p;
    for (int i = 1; i <= 4; ++i) {
        int64_t t = 20000*i;
        assert(p.begin(i,8333,6667,t,i));
        assert(p.advance(i,Submission::Flushed,t+100));
        assert(p.advance(i,Submission::Presented,t+5000));
    }
    assert(p.pressure >= 5);
    p.nextCopyUs = 4000;
    auto plan = Submission::plan(Mode::Align,p,8,p.stamp+3000,0,false,0);
    assert(plan.interrupt && plan.delay > 1000 && plan.delay <= 2083);
    // Missing Begin and missing Flush cannot skew the next-copy estimate.
    assert(p.begin(7,8333,6667,p.stamp+12000,6));
    assert(!p.presented && p.nextCopyUs == 4000);
    assert(!p.advance(7,Submission::Presented,p.stamp+1000));
    assert(p.begin(9,8333,6667,p.stamp+8333,7));
    assert(!p.presented && p.nextCopyUs == 4000 && p.pressure > 0);
    assert(!Submission::plan(Mode::Split,p,8,p.stamp,0,true,8000).delay);
}

void droppedCallback() {
    VSAPI vs;
    Cuda cuda;
    DeviceQueue queue;
    queue.enableFeedback(Submission::Mode::Split);
    auto &sched = queue.progress->scheduler;
    uint64_t ctx = 0, device = 0;
    VSFrame f;
    for (int stage : {4,5}) {
        queue.prepare(cuda,0,&vs,&f,Surface{16,8,AJI_FMT_P010},nullptr);
        queue.publish();
        assert(FrelioGpuAcquire(f.token,&ctx,&device,16,8,10));
        assert(FrelioGpuTiming(f.token,8333,6667));
        {
            std::scoped_lock guard(ticketMutex);
            std::thread renderer([&] {
                assert(!FrelioGpuPulse(f.token,stage));
                assert(!FrelioGpuPulse(f.token,Submission::Flushed));
            });
            renderer.join();
        }
        assert(!FrelioGpuPulse(f.token,Submission::Presented));
        // Release carries the one missed consumption report.
        FrelioGpuRelease(f.token,stage);
        FrelioGpuRelease(f.token,stage);
        assert(queue.consumedGpu()==1 && queue.consumedCpu()==(stage == 5 ? 1u : 0u));
        sched.frameUs = 8333;
        sched.workUs = 5400;
        queue.beforeMotion(stage-4,false,true);
        assert(sched.workUs == (stage == 4 ? 5400 : 0));
        assert(!sched.waits);
        if (stage == 5) assert(!sched.pulse.count);
    }
    queue.clear();
    assert(tickets.empty() && !contexts && !allocations);
}

void feedback() {
    using Mode = Submission::Mode;
    for (int frame : {20833,16667,10417,8342,8333,6944,4167}) {
        for (int refresh : {16667,8333,6944,6667,4167,3333}) {
            Submission::Pulse p;
            int64_t t = 10000;
            assert(!p.begin(1,0,refresh,t,1) && !p.begin(1,frame,0,t,1));
            for (int n = 1; n <= 18; ++n, t += frame) {
                assert(p.begin(n,frame + n % 2,refresh,t,n));
                assert(!p.begin(n,frame,refresh,t,n) && !p.advance(n,Submission::Presented,t));
                if (n == 8) {
                    const unsigned reserve = p.reserve();
                    assert(!Submission::plan(Mode::Off,p,10,t,0,true,0).delay);
                    assert(!Submission::plan(Mode::Split,p,reserve-1,t,0,true,0).delay);
                    assert(!Submission::plan(Mode::Split,p,10,t+2*frame,0,true,0).delay);
                    auto a = Submission::plan(Mode::Split,p,reserve,t,0,true,0);
                    assert(a.interrupt && a.delay > 0 && a.delay <= std::min({2200,frame/4,refresh/3}));
                }
                if (n <= 6 || n == 18) assert(!Submission::plan(Mode::Split,p,10,t,0,true,0).delay);
                const int cost = n == 5 || n == 6 ? std::min(frame,refresh)/2 : 100;
                assert(p.advance(n,Submission::Flushed,t+cost));
                assert(p.advance(n,Submission::Presented,t+frame*3/4));
            }
            assert(!p.pressure);
            Submission load;
            load.frameUs = frame;
            load.workStart = t;
            load.sampleWork(t+100*frame);
            assert(load.workUs == frame/4);
            load.sampleWork(t+100*frame); // No new launch, including after secondary failure.
            assert(load.workUs == frame/4);
            for (int k = 0; k < 16; ++k) {
                load.workStart = t;
                load.sampleWork(t+frame);
            }
            assert(load.workUs > frame*3/5);
            auto busy = p;
            assert(busy.begin(19,frame,refresh,t,19));
            assert(Submission::plan(Mode::Split,busy,10,t,0,true,load.workUs).delay);
            assert(!Submission::plan(Mode::Split,busy,1,t,0,true,load.workUs).delay);
            load.reset();
            assert(!load.workUs);
            p.pressure = 10;
            assert(p.begin(19,frame,refresh*2,t,19) && !p.pressure);
            p.pressure = 10;
            assert(p.begin(20,frame,refresh*2,t+frame,20) && p.pressure == 9 && !p.presented);
            assert(!p.advance(20,Submission::Flushed,t+4*frame));
        }
    }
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
    assert(!FrelioGpuPulse(f.token,1)); // no unclocked feedback
    assert(FrelioGpuTiming(f.token,8333,6667));
    assert(!FrelioGpuTiming(f.token,8333,6667));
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
    assert(!FrelioGpuTiming(f.token,8333,6667));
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
        assert(bool(FrelioGpuTiming(f.token,16667,8333)) == feedbackEnabled);
        const auto before = feedbackEnabled ? queue.progress->scheduler.pulse.count : 0;
        assert(FrelioGpuPulse(f.token, stage));
        assert(queue.consumedGpu() == 1 && queue.consumedCpu() == (stage == 5 ? 1u : 0u));
        if (feedbackEnabled) {
            const auto &pulse = queue.progress->scheduler.pulse;
            if (stage == 4) {
                assert(pulse.stage == Submission::Copy && pulse.ticket == f.token);
                assert(pulse.count == before);
            } else {
                assert(!pulse.count && !FrelioGpuTiming(f.token,16667,8333));
            }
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
    memoryBudget();
    displayCadence();
    droppedCallback();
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
