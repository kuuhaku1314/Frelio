#pragma once
#include "SurfaceAbi.h"
#include <d3dcompiler.h>
#include <cuda.h>
#include <cudaD3D11.h>
#pragma comment(lib, "d3dcompiler.lib")
#pragma comment(lib, "cuda.lib")
#pragma comment(lib, "delayimp.lib")

namespace frelio {
struct Context {
    const CUresult status;
    explicit Context(CUcontext ctx) : status(cuCtxPushCurrent(ctx)) {}
    ~Context() {
        CUcontext previous;
        if (status == CUDA_SUCCESS) cuCtxPopCurrent(&previous);
    }
};

// One shared resource per slot, with explicit fences on both sides. The CUDA
// event protects the producer. The D3D query protects the texture from reuse.
class Textures {
    struct Slot {
        CComPtr<ID3D11Texture2D> input;
        CComPtr<ID3D11ShaderResourceView> source;
        CUexternalMemory memory = nullptr;
        CUmipmappedArray image = nullptr;
        CUarray raw = nullptr;
        CComPtr<ID3D11Query> done;
        bool pending = false;
        CComPtr<IFrame> owner;
        CUevent copied = nullptr;
    };
    Slot slots_[3];
    Slot *prepared_ = nullptr;
    CComPtr<ID3D11Texture2D> read_;
    CComPtr<ID3D11UnorderedAccessView> planes_[2];
    CComPtr<ID3D11ComputeShader> cs_[2];
    CUstream stream_ = nullptr;
    CUdevice adapter_{};
    CUcontext held_ = nullptr;
    ID3D11Device *device_ = nullptr; // Lifetime bounded by ReleaseVP
    UINT w_ = 0, h_ = 0, pitch_ = 0, rows_ = 0;
    unsigned next_ = 0, count_ = 0, matches_ = 0, bad_ = 0, misses_ = 0;
    bool disabled_ = false;
    const bool verify_ = enabled(L"FRELIO_VERIFY");
    const bool checkAll_ = enabled(L"FRELIO_VERIFY_ALL");

    void log(unsigned code) const {
        wchar_t path[1024]{};
        const auto len = GetEnvironmentVariableW(L"FRELIO_MPC_TRACE", path, 1024);
        if (!len || len >= 1000) return;
        wcscat_s(path, L".gpu");
        FILE *fp = nullptr;
        if (!_wfopen_s(&fp, path, L"ab")) {
            fprintf(fp, "id=%u verified=%u bad=%u code=%u fallback=%u\n", count_, matches_, bad_, code, misses_);
            fclose(fp);
        }
    }

    // One CUDA stream reads every outstanding lease. Even if recording the
    // completion event failed, draining that stream proves the source is safe
    // to reuse. Never trust a possibly stale event or touch the D3D queries.
    bool releaseOwners(bool wait) {
        prepared_ = nullptr;
        for (auto &slot : slots_) {
            if (!slot.owner) continue;
            if (!held_ || !stream_) return false;
            Context context(held_);
            if (context.status != CUDA_SUCCESS) return false;
            const auto status = wait ? cuStreamSynchronize(stream_) : cuStreamQuery(stream_);
            if (status != CUDA_SUCCESS) return false;
            for (auto &previous : slots_) previous.owner.Release();
            break;
        }
        return true;
    }

    bool fail(unsigned code) {
        disabled_ = true;
        releaseOwners(true);
        log(code);
        return false;
    }

    bool init(ID3D11Device *device, CUcontext ctx, UINT w, UINT h, DXGI_FORMAT fmt) {
        const bool ten = fmt == DXGI_FORMAT_P010;
        w_ = w;
        h_ = h;
        pitch_ = w * (ten ? 2 : 1);
        rows_ = h + h / 2;
        if (pitch_ % 4 || h % 2 || rows_ > D3D11_REQ_TEXTURE2D_U_OR_V_DIMENSION) return false;
        if (cuCtxGetDevice(&adapter_) || cuDevicePrimaryCtxRetain(&held_, adapter_) || ctx != held_) return false;
        auto priority = enabled(L"FRELIO_GPU_PRIO") ? -1 : 0;
        if (cuStreamCreateWithPriority(&stream_, CU_STREAM_NON_BLOCKING, priority)) return false;

        D3D11_TEXTURE2D_DESC desc{};
        desc.Format = fmt;
        desc.Width = w;
        desc.Height = h;
        desc.ArraySize = desc.MipLevels = desc.SampleDesc.Count = 1;
        desc.BindFlags = D3D11_BIND_UNORDERED_ACCESS | D3D11_BIND_SHADER_RESOURCE;
        if (FAILED(device->CreateTexture2D(&desc, nullptr, &output))) return false;
        if (verify_) {
            desc.BindFlags = 0;
            desc.CPUAccessFlags = D3D11_CPU_ACCESS_READ;
            desc.Usage = D3D11_USAGE_STAGING;
            if (FAILED(device->CreateTexture2D(&desc, nullptr, &read_))) return false;
        }

        // An interleaved R32 texture exposes both NV12/P010 planes to CUDA.
        // Registering a native planar video texture would only expose Y.
        desc.MiscFlags = D3D11_RESOURCE_MISC_SHARED;
        desc.Format = DXGI_FORMAT_R32_UINT;
        desc.Width = pitch_ / 4;
        desc.Height = rows_;
        desc.Usage = D3D11_USAGE_DEFAULT;
        desc.BindFlags = D3D11_BIND_SHADER_RESOURCE;
        desc.CPUAccessFlags = 0;
        for (auto &slot : slots_) {
            if (cuEventCreate(&slot.copied, CU_EVENT_DISABLE_TIMING)) return false;
            if (FAILED(device->CreateTexture2D(&desc, nullptr, &slot.input)) ||
                FAILED(device->CreateShaderResourceView(slot.input, nullptr, &slot.source))) return false;
            CComQIPtr<IDXGIResource> resource(slot.input);
            HANDLE handle = nullptr; // KMT handle owned by the D3D texture
            if (!resource || FAILED(resource->GetSharedHandle(&handle))) return false;
            CUDA_EXTERNAL_MEMORY_HANDLE_DESC ext{};
            ext.type = CU_EXTERNAL_MEMORY_HANDLE_TYPE_D3D11_RESOURCE_KMT;
            ext.flags = CUDA_EXTERNAL_MEMORY_DEDICATED;
            ext.handle.win32.handle = handle;
            ext.size = UINT64(pitch_) * rows_;
            if (cuImportExternalMemory(&slot.memory, &ext)) return false;
            CUDA_EXTERNAL_MEMORY_MIPMAPPED_ARRAY_DESC a{};
            a.arrayDesc.Width = desc.Width;
            a.arrayDesc.Height = desc.Height;
            a.arrayDesc.NumChannels = 1;
            a.arrayDesc.Format = CU_AD_FORMAT_UNSIGNED_INT32;
            a.numLevels = 1;
            if (cuExternalMemoryGetMappedMipmappedArray(&slot.image, slot.memory, &a) ||
                cuMipmappedArrayGetLevel(&slot.raw, slot.image, 0)) return false;
            D3D11_QUERY_DESC qd{D3D11_QUERY_EVENT, 0};
            if (FAILED(device->CreateQuery(&qd, &slot.done))) return false;
        }
        #include "GpuUnpack.h"
        for (int uv : {0, 1}) {
            D3D11_UNORDERED_ACCESS_VIEW_DESC uav{};
            uav.ViewDimension = D3D11_UAV_DIMENSION_TEXTURE2D;
            uav.Format = uv ? (ten ? DXGI_FORMAT_R16G16_UINT : DXGI_FORMAT_R8G8_UINT)
                            : (ten ? DXGI_FORMAT_R16_UINT : DXGI_FORMAT_R8_UINT);
            if (FAILED(device->CreateUnorderedAccessView(output, &uav, &planes_[uv]))) return false;
            D3D_SHADER_MACRO macros[] = {{"B",uv ? (ten ? "4":"2") : (ten ? "2":"1")}, {"UV",uv ? "1":"0"}, {nullptr,nullptr}};
            CComPtr<ID3DBlob> blob;
            if (FAILED(D3DCompile(shader, sizeof(shader)-1, nullptr, macros, nullptr, "main","cs_5_0",
                    D3DCOMPILE_OPTIMIZATION_LEVEL3, 0, &blob, nullptr))) return false;
            if (FAILED(device->CreateComputeShader(blob->GetBufferPointer(), blob->GetBufferSize(), nullptr, &cs_[uv]))) return false;
        }
        device_ = device;
        return true;
    }

    bool compare(ID3D11DeviceContext *dc, IMediaSample *sample, int pitch) {
        BYTE *host = nullptr;
        if (pitch < int(pitch_) || int64_t(pitch) * rows_ > sample->GetSize() ||
            sample->GetPointer(&host) != S_OK || !host) return false;
        dc->CopyResource(read_, output);
        D3D11_MAPPED_SUBRESOURCE mapped{};
        if (FAILED(dc->Map(read_, 0, D3D11_MAP_READ, 0, &mapped))) return false;
        bool same = true;
        for (UINT y = 0; y < rows_; ++y) {
            if (memcmp(host + y*pitch, static_cast<const BYTE*>(mapped.pData) + y*mapped.RowPitch, pitch_)) {
                same = false;
                break;
            }
        }
        dc->Unmap(read_, 0);
        return same;
    }

public:
    CComPtr<ID3D11Texture2D> output;
    ~Textures() { close(); }

    void close() {
        prepared_ = nullptr;
        if (count_ || misses_) log(0);
        if (held_) {
            {
                Context scope(held_);
                if (scope.status == CUDA_SUCCESS) {
                    if (stream_) cuStreamSynchronize(stream_);
                    for (auto &slot : slots_) {
                        if (slot.copied) cuEventDestroy(slot.copied);
                        if (slot.image) cuMipmappedArrayDestroy(slot.image);
                        if (slot.memory) cuDestroyExternalMemory(slot.memory);
                    }
                    if (stream_) cuStreamDestroy(stream_);
                }
            }
            cuDevicePrimaryCtxRelease(adapter_);
        }
        for (auto &slot : slots_) slot = Slot{};
        held_ = nullptr;
        stream_ = nullptr;
        device_ = nullptr;
        for (auto &plane : planes_) plane.Release();
        for (auto &shader : cs_) shader.Release();
        output.Release();
        read_.Release();
        next_ = count_ = bad_ = matches_ = misses_ = 0;
        disabled_ = false;
    }

    // EndFlush and Stop are serialized by the renderer lock. A seek may
    // discard an accepted sample before it reaches CopySample. Release the
    // leases once our own transfer stream is done. Keep each D3D query in
    // force until completion, even when the playback clock restarts at zero.
    void flush() {
        if (!releaseOwners(true)) {
            disabled_ = true;
            log(9);
        }
    }

    void fallback() {
        if (++misses_ == 1 || misses_ % 120 == 0) log(1005);
    }

    bool prepare(ID3D11Device *device, ID3D11DeviceContext *dc, IFrame *frame, UINT w, UINT h, DXGI_FORMAT fmt) {
        prepared_ = nullptr;
        if (disabled_) {
            // If even the error-path drain failed, keep the source alive until
            // the stream reports completion. Never block a subsequent fallback.
            releaseOwners(false);
            return false;
        }
        if (!device || !dc) return false;
        const bool ten = fmt == DXGI_FORMAT_P010;
        UINT64 ctx = 0, pixels = 0;
        if (frame->Describe(&ctx, &pixels, w, h, ten ? 10 : 8) != S_OK) return false;
        const auto context = reinterpret_cast<CUcontext>(ctx);
        if (held_ && (device_ != device || held_ != context || w_ != w || h_ != h || pitch_ != w * (ten ? 2 : 1)))
            close();
        Context active(context);
        if (active.status != CUDA_SUCCESS) return fail(2);
        if (!held_ && !init(device, context, w, h, fmt)) {
            close();
            return fail(1);
        }
        // Never block the renderer on reuse. If all three slots are in flight,
        // the caller will read the same frame via the CPU fallback.
        for (unsigned i = 0; i < 3; ++i) {
            auto &slot = slots_[next_++ % 3];
            if (slot.owner) {
                const auto status = cuEventQuery(slot.copied);
                if (status == CUDA_ERROR_NOT_READY) continue;
                if (status != CUDA_SUCCESS) return fail(3);
                slot.owner.Release();
            }
            if (slot.pending) {
                const auto status = dc->GetData(slot.done, nullptr, 0, D3D11_ASYNC_GETDATA_DONOTFLUSH);
                if (status == S_FALSE) continue;
                if (FAILED(status)) return fail(4);
                slot.pending = false;
            }
            CUDA_MEMCPY2D cp{};
            cp.srcMemoryType = CU_MEMORYTYPE_DEVICE;
            cp.srcDevice = pixels;
            cp.srcPitch = cp.WidthInBytes = pitch_;
            cp.dstMemoryType = CU_MEMORYTYPE_ARRAY;
            cp.dstArray = slot.raw;
            cp.Height = rows_;
            slot.owner = frame;
            if (cuMemcpy2DAsync(&cp, stream_) || cuEventRecord(slot.copied, stream_)) return fail(5);
            prepared_ = &slot;
            return true;
        }
        return false;
    }

    bool send(ID3D11Device *device, ID3D11DeviceContext *dc, IFrame *frame, IMediaSample *sample,
              UINT width, UINT height, DXGI_FORMAT fmt, int stride) {
        // A retained COM identity makes a recycled pointer, flush or redisplay
        // unable to consume a stale transfer from a different sample.
        if (!prepared_ || prepared_->owner.p != frame || device != device_ || width != w_ || height != h_ ||
            pitch_ != width * (fmt == DXGI_FORMAT_P010 ? 2 : 1)) {
            if (!prepare(device, dc, frame, width, height, fmt)) return false;
        }
        auto &slot = *prepared_;
        prepared_ = nullptr;
        {
            Context context(held_);
            if (context.status != CUDA_SUCCESS || cuEventSynchronize(slot.copied)) return fail(6);
            slot.owner.Release();
        }
        if (enabled(L"FRELIO_TEST_FALLBACK")) return false;
        ID3D11ShaderResourceView *source = slot.source;
        dc->CSSetShaderResources(0, 1, &source);
        for (int uv : {0, 1}) {
            ID3D11UnorderedAccessView *view = planes_[uv];
            dc->CSSetShader(cs_[uv], nullptr, 0);
            dc->CSSetUnorderedAccessViews(0, 1, &view, nullptr);
            dc->Dispatch((pitch_ / 4 + 31) / 32, ((uv ? h_/2 : h_) + 7) / 8, 1);
        }
        ID3D11ShaderResourceView *empty = nullptr;
        ID3D11UnorderedAccessView *none = nullptr;
        dc->CSSetShaderResources(0, 1, &empty);
        dc->CSSetUnorderedAccessViews(0, 1, &none, nullptr);
        dc->CSSetShader(nullptr, nullptr, 0);
        dc->End(slot.done);
        slot.pending = true;
        ++count_;
        if (verify_ && (count_ <= 12 || count_ % 37 == 0 || checkAll_)) {
            if (!compare(dc, sample, stride)) {
                ++bad_;
                return fail(1002);
            }
            ++matches_;
            log(0);
        } else if (count_ < 4 || count_ % 100 == 0) {
            log(0);
        }
        return true;
    }
};
} // namespace frelio
