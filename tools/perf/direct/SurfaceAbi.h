#pragma once
#include <unknwn.h>
#include <atomic>
#include <cstdint>

namespace frelio {
// x64 COM boundary between the two private DirectShow filters. A matching
// allocator alone is insufficient: delivery must go straight to the consumer.
struct __declspec(uuid("753365ce-3864-459e-ac34-43d0eeb59db6")) IInput : IUnknown {};
struct __declspec(uuid("70560c95-f106-4626-9d45-29e87e1ecfea")) IFrame : IUnknown {
    virtual HRESULT STDMETHODCALLTYPE Describe(UINT64 *ctx, UINT64 *device, UINT w, UINT h, UINT bits) = 0;
    virtual HRESULT STDMETHODCALLTYPE Read(BYTE *dst, LONG size) = 0;
};
struct __declspec(uuid("39b3693a-6b87-4b33-8aee-ab8c2d286364")) ISample : IUnknown {
    virtual HRESULT STDMETHODCALLTYPE Attach(HMODULE bridge, INT64 ticket, int w, int h, int bits, int pitch) = 0;
    virtual HRESULT STDMETHODCALLTYPE Frame(IFrame **out) = 0;
};

using AcquireFn = int (__stdcall *)(INT64, UINT64*, UINT64*, int, int, int);
using ReleaseFn = void (__stdcall *)(INT64, int);
using ReadFn = int (__stdcall *)(INT64, void*, int, INT64);

inline bool enabled(const wchar_t *key) {
    wchar_t value[2]{};
    return GetEnvironmentVariableW(key, value, 2) == 1 && value[0] == L'1';
}

class Module {
    HMODULE handle_ = nullptr;
public:
    explicit Module(HMODULE bridge) {
        // Use the already resolved module in this graph. Do not load by basename.
        if (bridge) GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS,
                                       reinterpret_cast<LPCWSTR>(bridge), &handle_);
    }
    Module(const Module&) = delete;
    Module& operator=(const Module&) = delete;
    ~Module() { if (handle_) FreeLibrary(handle_); }
    HMODULE get() const { return handle_; }
    template<typename T> T function(const char *name) const {
        return handle_ ? reinterpret_cast<T>(GetProcAddress(handle_, name)) : nullptr;
    }
};

// Constructed in the consumer module. The renderer never calls into the AX
// after Deliver() returns. Only the CUDA bridge must outlive this lease.
class Lease final : public IFrame {
    std::atomic<ULONG> count_{1};
    Module bridge_;
    ReleaseFn release_ = nullptr;
    ReadFn read_ = nullptr;
    const INT64 token_;
    int releaseStatus_ = 1;
    UINT64 ctx_ = 0, ptr_ = 0;
    const int width_,height_,bits_,pitch_;
public:
    Lease(HMODULE bridge, INT64 token, int width, int height, int bits, int pitch) :
        bridge_(bridge), token_(token), width_(width), height_(height), bits_(bits), pitch_(pitch) {
        if (token <= 0 || width <= 0 || height <= 0 || (width|height)&1 ||
            (bits != 8 && bits != 10) || pitch < INT64(width) * (bits == 8 ? 1 : 2)) return;
        auto acquire = bridge_.function<AcquireFn>("FrelioGpuAcquire");
        release_ = bridge_.function<ReleaseFn>("FrelioGpuRelease");
        read_ = bridge_.function<ReadFn>("FrelioGpuDownload");
        if (acquire && release_ && read_ && !acquire(token_, &ctx_, &ptr_, width, height, bits))
            ptr_ = 0;
    }
    // Only the sample owner writes this while holding a strong reference.
    // A pending GPU (4) or CPU (5) report is delivered with the normal release.
    void deferConsumption(int stage) noexcept { releaseStatus_ = stage; }
    ~Lease() { if (ptr_) release_(token_, releaseStatus_); }
    bool valid() const { return ptr_ && ctx_; }
    STDMETHODIMP QueryInterface(REFIID iid, void **out) override {
        if (!out) return E_POINTER;
        *out = nullptr;
        if (iid != IID_IUnknown && iid != __uuidof(IFrame)) return E_NOINTERFACE;
        *out = static_cast<IFrame*>(this);
        AddRef();
        return S_OK;
    }
    STDMETHODIMP_(ULONG) AddRef() override { return ++count_; }
    STDMETHODIMP_(ULONG) Release() override {
        const auto n = --count_;
        if (!n) delete this;
        return n;
    }
    STDMETHODIMP Describe(UINT64 *ctx, UINT64 *ptr, UINT w, UINT h, UINT bits) override {
        if (!ctx || !ptr) return E_POINTER;
        if (!valid() || w != UINT(width_) || h != UINT(height_) || bits != UINT(bits_)) return E_INVALIDARG;
        *ctx = ctx_;
        *ptr = ptr_;
        return S_OK;
    }
    STDMETHODIMP Read(BYTE *dst, LONG size) override {
        return valid() && read_(token_, dst, pitch_, size) ? S_OK : E_FAIL;
    }
};
} // namespace frelio
