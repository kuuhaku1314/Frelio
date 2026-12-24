// Standalone CUDA Driver / D3D11 interoperability probe. Creates no windows.
#include <windows.h>
#include <d3d11.h>
#include <d3dcompiler.h>
#include <wrl/client.h>
#include <cuda.h>
#include <cudaD3D11.h>
#include <algorithm>
#include <chrono>
#include <cstring>
#include <cstdio>
#include <vector>

using Microsoft::WRL::ComPtr;
using Clock = std::chrono::steady_clock;

static void check(CUresult r) {
    if (r != CUDA_SUCCESS) throw r;
}

static double elapsed(Clock::time_point start) {
    return std::chrono::duration<double, std::micro>(Clock::now()-start).count();
}

static void dx(HRESULT hr) {
    if (FAILED(hr)) throw hr;
}

// D3D11 integer plane views -> tightly packed, CUDA-mappable bytes. Compare
// against copying the same texture through staging memory and a pinned host buffer.
static void packed(ID3D11Device *device, ID3D11Texture2D *input, const D3D11_TEXTURE2D_DESC &tex,
                   const std::vector<unsigned char>& raw, CUstream stream) {
    const bool ten = tex.Format == DXGI_FORMAT_P010;
    const unsigned pitch = tex.Width * (ten ? 2u : 1u);
    ComPtr<ID3D11DeviceContext> dc;
    device->GetImmediateContext(&dc);
    ComPtr<ID3D11ShaderResourceView> luma, chroma;
    D3D11_SHADER_RESOURCE_VIEW_DESC view{};
    view.ViewDimension = D3D11_SRV_DIMENSION_TEXTURE2D;
    view.Texture2D.MipLevels = 1;
    view.Format = ten ? DXGI_FORMAT_R16_UINT : DXGI_FORMAT_R8_UINT;
    dx(device->CreateShaderResourceView(input, &view, &luma));
    view.Format = ten ? DXGI_FORMAT_R16G16_UINT : DXGI_FORMAT_R8G8_UINT;
    dx(device->CreateShaderResourceView(input, &view, &chroma));
    D3D11_BUFFER_DESC outDesc{};
    outDesc.ByteWidth = static_cast<UINT>(raw.size());
    outDesc.BindFlags = D3D11_BIND_UNORDERED_ACCESS;
    outDesc.MiscFlags = D3D11_RESOURCE_MISC_BUFFER_ALLOW_RAW_VIEWS;
    ComPtr<ID3D11Buffer> output;
    dx(device->CreateBuffer(&outDesc,nullptr,&output));
    D3D11_UNORDERED_ACCESS_VIEW_DESC uav{};
    uav.Format = DXGI_FORMAT_R32_TYPELESS;
    uav.ViewDimension = D3D11_UAV_DIMENSION_BUFFER;
    uav.Buffer.NumElements = outDesc.ByteWidth/4;
    uav.Buffer.Flags = D3D11_BUFFER_UAV_FLAG_RAW;
    ComPtr<ID3D11UnorderedAccessView> target;
    dx(device->CreateUnorderedAccessView(output.Get(),&uav,&target));
    constexpr char shader[] = R"(
        Texture2D<uint> y : register(t0);
        Texture2D<uint2> uv : register(t1);
        RWByteAddressBuffer result : register(u0);
        [numthreads(32,8,1)]
        void main(uint3 pos: SV_DispatchThreadID) {
            uint w,h;
            y.GetDimensions(w,h);
            uint x = pos.x * (4/B), j = pos.y;
            if (x>=w || j>=h+h/2) return;
            uint word;
            if (j < h) {
                word = y[uint2(x,j)] | (y[uint2(x+1,j)] << (8*B));
                #if B==1
                word |= (y[uint2(x+2,j)]<<16) | (y[uint2(x+3,j)]<<24);
                #endif
            } else {
                uint2 pair = uv[uint2(x/2,j-h)];
                word = pair.x | (pair.y << (8*B));
                #if B==1
                pair = uv[uint2(x/2+1,j-h)];
                word |= (pair.x<<16) | (pair.y<<24);
                #endif
            }
            result.Store((j*w+x)*B,word);
        })";
    D3D_SHADER_MACRO defs[]={{"B", ten ? "2" : "1"},{nullptr,nullptr}};
    ComPtr<ID3DBlob> blob,errors;
    auto hr=D3DCompile(shader, sizeof(shader)-1,nullptr,defs,nullptr,"main","cs_5_0",
                       D3DCOMPILE_OPTIMIZATION_LEVEL3,0,&blob,&errors);
    if (FAILED(hr) && errors) std::fprintf(stderr,"%s\n",(const char*)errors->GetBufferPointer());
    dx(hr);
    ComPtr<ID3D11ComputeShader> pack;
    dx(device->CreateComputeShader(blob->GetBufferPointer(),blob->GetBufferSize(),nullptr,&pack));
    ID3D11ShaderResourceView* views[]{luma.Get(),chroma.Get()};
    dc->CSSetShaderResources(0,2,views);
    dc->CSSetShader(pack.Get(),nullptr,0);
    auto stagingDesc=tex;
    stagingDesc.Usage=D3D11_USAGE_STAGING;
    stagingDesc.BindFlags=0;
    stagingDesc.CPUAccessFlags=D3D11_CPU_ACCESS_READ;
    ComPtr<ID3D11Texture2D> staging;
    dx(device->CreateTexture2D(&stagingDesc,nullptr,&staging));
    CUgraphicsResource resource{};
    check(cuGraphicsD3D11RegisterResource(&resource,output.Get(),CU_GRAPHICS_REGISTER_FLAGS_NONE));
    CUdeviceptr dst{};
    check(cuMemAlloc(&dst,raw.size()));
    void *host = nullptr;
    check(cuMemAllocHost(&host,raw.size()));
    for (bool interop : {false,true}) {
        std::vector<double> times;
        std::vector<unsigned char> out(raw.size());
        for (int i=0; i<108; ++i) {
            auto t=Clock::now();
            if (interop) {
                dc->CSSetUnorderedAccessViews(0,1,target.GetAddressOf(),nullptr);
                dc->Dispatch((pitch/4+31)/32,(tex.Height*3/2+7)/8,1);
                ID3D11UnorderedAccessView* empty=nullptr;
                dc->CSSetUnorderedAccessViews(0,1,&empty,nullptr);
                check(cuGraphicsMapResources(1,&resource,stream));
                CUdeviceptr ptr{};
                size_t count=0;
                check(cuGraphicsResourceGetMappedPointer(&ptr,&count,resource));
                if (count < raw.size()) throw E_FAIL;
                // Copy to the same persistent CUDA inference buffer as the host path.
                check(cuMemcpyDtoDAsync(dst,ptr,raw.size(),stream));
                check(cuGraphicsUnmapResources(1,&resource,stream));
            } else {
                dc->CopyResource(staging.Get(),input);
                D3D11_MAPPED_SUBRESOURCE m{};
                dx(dc->Map(staging.Get(),0,D3D11_MAP_READ,0,&m));
                for (unsigned j=0;j<tex.Height*3/2;++j)
                    std::memcpy(static_cast<char*>(host)+j*pitch,static_cast<char*>(m.pData)+j*m.RowPitch,pitch);
                dc->Unmap(staging.Get(),0);
                check(cuMemcpyHtoDAsync(dst,host,raw.size(),stream));
            }
            check(cuStreamSynchronize(stream));
            if (i >= 8) times.push_back(elapsed(t));
            if (i==0 || i==107) {
                check(cuMemcpyDtoH(out.data(),dst,raw.size()));
                if (raw!=out) throw E_FAIL;
            }
        }
        std::sort(times.begin(),times.end());
        std::printf("  %s => CUDA linear buffer: match=yes P50/P95/P99 %.1f/%.1f/%.1f us\n",
                    interop ? "HLSL pack + CUDA map/D2D/unmap" : "staging + pinned host + upload",
                    times[49],times[94],times[98]);
    }
    check(cuGraphicsUnregisterResource(resource));
    check(cuMemFreeHost(host));
    check(cuMemFree(dst));
    dc->ClearState();
}

static void run(ID3D11Device *device, DXGI_FORMAT format, const char *name, CUstream stream) {
    D3D11_TEXTURE2D_DESC params{};
    params.Width = 3840; params.Height = 2160;
    params.MipLevels = params.ArraySize = params.SampleDesc.Count = 1;
    params.Format = format;
    params.Usage = D3D11_USAGE_DEFAULT;
    params.BindFlags = D3D11_BIND_SHADER_RESOURCE;
    ComPtr<ID3D11Texture2D> surface;
    const bool yuv = format == DXGI_FORMAT_NV12 || format == DXGI_FORMAT_P010;
    const unsigned pitch = params.Width*(format == DXGI_FORMAT_NV12 ? 1 : 2);
    std::vector<unsigned char> raw;
    D3D11_SUBRESOURCE_DATA init{};
    if (yuv) {
        raw.resize(size_t(pitch)*params.Height*3/2);
        for (size_t i=0; i<raw.size(); ++i) raw[i] = static_cast<unsigned char>((i*73+(i/pitch)*19)%251);
        if (format == DXGI_FORMAT_P010)
            for (size_t i=0;i<raw.size();i+=2) raw[i]&=0xc0;
        init.pSysMem=raw.data();
        init.SysMemPitch=pitch;
    }
    HRESULT hr = device->CreateTexture2D(&params, yuv ? &init : nullptr, &surface);
    if (FAILED(hr)) {
        std::printf("%s CreateTexture2D failed HRESULT %08lx\n", name, hr);
        return;
    }
    auto start = Clock::now();
    CUgraphicsResource resource{};
    auto code = cuGraphicsD3D11RegisterResource(&resource, surface.Get(), CU_GRAPHICS_REGISTER_FLAGS_NONE);
    if (code != CUDA_SUCCESS) {
        const char *message = nullptr;
        cuGetErrorName(code, &message);
        std::printf("%s register failed: %d %s\n", name, int(code), message ? message : "");
        return;
    }
    std::printf("%s registered in %.1f us ", name, elapsed(start));
    std::vector<double> us;
    for (int i = 0; i < 108; ++i) {
        auto t = Clock::now();
        check(cuGraphicsMapResources(1, &resource, stream));
        CUarray array{};
        check(cuGraphicsSubResourceGetMappedArray(&array,resource,0,0));
        if (!i) {
            CUDA_ARRAY_DESCRIPTOR info{};
            check(cuArrayGetDescriptor(&info, array));
            std::printf("width=%zu height=%zu fmt=%d channels=%u ",info.Width,info.Height,int(info.Format),info.NumChannels);
            if (yuv) {
                CUarray plane{}, second{}, mip{};
                auto p=cuArrayGetPlane(&plane,array,1);
                auto s=cuGraphicsSubResourceGetMappedArray(&second,resource,1,0);
                auto m=cuGraphicsSubResourceGetMappedArray(&mip,resource,0,1);
                std::printf("plane1=%d subresource1=%d mip1=%d ",int(p),int(s),int(m));
                auto verify=[&](CUarray a, bool chroma){
                    CUDA_ARRAY_DESCRIPTOR desc{};
                    if (!a || cuArrayGetDescriptor(&desc,a) != CUDA_SUCCESS) return false;
                    const auto h = chroma ? params.Height/2 : params.Height;
                    if (desc.Height != h) return false;
                    std::vector<unsigned char> target(pitch*h);
                    CUDA_MEMCPY2D copy{};
                    copy.srcMemoryType=CU_MEMORYTYPE_ARRAY; copy.srcArray=a;
                    copy.dstMemoryType=CU_MEMORYTYPE_HOST; copy.dstHost=target.data(); copy.dstPitch=pitch;
                    copy.WidthInBytes=pitch; copy.Height=h;
                    return cuMemcpy2D(&copy)==CUDA_SUCCESS &&
                        !std::memcmp(target.data(),raw.data()+(chroma ? pitch*params.Height : 0),target.size());
                };
                std::printf("Y_match=%d UV_match=%d ",verify(array,false),
                            verify(plane,true)||verify(second,true)||verify(mip,true));
            }
        }
        check(cuGraphicsUnmapResources(1, &resource, stream));
        check(cuStreamSynchronize(stream));
        if (i >= 8) us.push_back(elapsed(t));
    }
    std::sort(us.begin(),us.end());
    std::printf("empty map/get/unmap/sync P50/P95/P99 %.1f/%.1f/%.1f us\n",us[49],us[94],us[98]);
    check(cuGraphicsUnregisterResource(resource));
    if (yuv) packed(device,surface.Get(),params,raw,stream);
}

int main() {
    try {
        check(cuInit(0));
        ComPtr<IDXGIFactory1> factory;
        if (FAILED(CreateDXGIFactory1(IID_PPV_ARGS(&factory)))) return 1;
        ComPtr<IDXGIAdapter1> adapter;
        for (UINT i=0; factory->EnumAdapters1(i,adapter.ReleaseAndGetAddressOf())==S_OK; ++i) {
            CUdevice id{};
            if (cuD3D11GetDevice(&id, adapter.Get()) != CUDA_SUCCESS) continue;
            char name[256]{};
            check(cuDeviceGetName(name, sizeof(name), id));
            std::printf("adapter %u CUDA %d %s, 3840x2160, default usage\n",i,id,name);
            ComPtr<ID3D11Device> device;
            if (FAILED(D3D11CreateDevice(adapter.Get(),D3D_DRIVER_TYPE_UNKNOWN,nullptr,0,nullptr,0,
                        D3D11_SDK_VERSION,&device,nullptr,nullptr))) return 2;
            CUcontext context{};
            check(cuDevicePrimaryCtxRetain(&context,id));
            check(cuCtxPushCurrent(context));
            CUstream stream{};
            check(cuStreamCreate(&stream, CU_STREAM_NON_BLOCKING));
            run(device.Get(),DXGI_FORMAT_NV12,"NV12", stream);
            run(device.Get(),DXGI_FORMAT_P010,"P010", stream);
            run(device.Get(),DXGI_FORMAT_R8G8B8A8_UNORM,"RGBA8", stream);
            run(device.Get(),DXGI_FORMAT_R10G10B10A2_UNORM,"RGB10A2", stream);
            run(device.Get(),DXGI_FORMAT_R8_UNORM,"R8", stream);
            run(device.Get(),DXGI_FORMAT_R16_UNORM,"R16", stream);
            check(cuStreamDestroy(stream));
            check(cuCtxPopCurrent(&context));
            check(cuDevicePrimaryCtxRelease(id));
            return 0;
        }
        return 3;
    } catch (CUresult r) {
        std::fprintf(stderr, "CUDA error %d\n",int(r));
        return 4;
    } catch (HRESULT hr) {
        std::fprintf(stderr,"D3D or parity error: %08lx\n",hr);
        return 5;
    }
}
