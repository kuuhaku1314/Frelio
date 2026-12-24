// CUDA linear NV12/P010 -> D3D11 video texture. Standalone parity and transfer probe.
// Uses two dispatches because the D3D11 runtime aliases the two planes of one resource.
#include <windows.h>
#include <d3d11.h>
#include <d3dcompiler.h>
#include <wrl/client.h>
#include <cuda.h>
#include <cudaD3D11.h>
#include <algorithm>
#include <chrono>
#include <cstdio>
#include <cstring>
#include <vector>

using Microsoft::WRL::ComPtr;
using Clock = std::chrono::steady_clock;
static void check(CUresult r) { if (r != CUDA_SUCCESS) throw r; }
static void dx(HRESULT hr) { if (FAILED(hr)) throw hr; }

static void run(ID3D11Device *device, bool ten, CUstream stream) {
    constexpr unsigned w=3840, h=2160;
    const unsigned pitch=w*(ten?2:1), rows=h*3/2, bytes=pitch*rows;
    std::vector<unsigned char> pattern(bytes);
    for(unsigned i=0;i<bytes;++i) pattern[i]=static_cast<unsigned char>((i*17+i/107+i/5003)%251);
    CUdeviceptr raw{};
    check(cuMemAlloc(&raw,bytes));
    void *host=nullptr;
    check(cuMemAllocHost(&host,bytes));
    check(cuMemcpyHtoD(raw,pattern.data(),bytes));
    ComPtr<ID3D11DeviceContext> dc;
    device->GetImmediateContext(&dc);
    D3D11_TEXTURE2D_DESC desc{};
    desc.Format=ten?DXGI_FORMAT_P010:DXGI_FORMAT_NV12;
    desc.Width=w; desc.Height=h; desc.ArraySize=desc.MipLevels=desc.SampleDesc.Count=1;
    desc.BindFlags=D3D11_BIND_UNORDERED_ACCESS|D3D11_BIND_SHADER_RESOURCE;
    ComPtr<ID3D11Texture2D> output,verify,upload;
    dx(device->CreateTexture2D(&desc,nullptr,&output));
    desc.BindFlags=0;
    desc.Usage=D3D11_USAGE_STAGING;
    desc.CPUAccessFlags=D3D11_CPU_ACCESS_READ;
    dx(device->CreateTexture2D(&desc,nullptr,&verify));
    desc.CPUAccessFlags=D3D11_CPU_ACCESS_WRITE;
    dx(device->CreateTexture2D(&desc,nullptr,&upload));
    desc.Format=DXGI_FORMAT_R32_UINT; desc.Width=pitch/4; desc.Height=rows;
    desc.Usage=D3D11_USAGE_DEFAULT; desc.BindFlags=D3D11_BIND_SHADER_RESOURCE; desc.CPUAccessFlags=0;
    ComPtr<ID3D11Texture2D> input;
    dx(device->CreateTexture2D(&desc,nullptr,&input));
    ComPtr<ID3D11ShaderResourceView> src;
    dx(device->CreateShaderResourceView(input.Get(),nullptr,&src));
    ComPtr<ID3D11UnorderedAccessView> views[2];
    ComPtr<ID3D11ComputeShader> ops[2];
    constexpr char shader[]=R"(
        Texture2D<uint> packedImage : register(t0);
        #if UV
        RWTexture2D<uint2> outputPlane : register(u0);
        #else
        RWTexture2D<uint> outputPlane : register(u0);
        #endif
        [numthreads(32,8,1)]
        void main(uint3 pos : SV_DispatchThreadID) {
            uint w,h;
            packedImage.GetDimensions(w,h);
            uint x=pos.x, y=pos.y;
            if (x >= w || y >= (UV?h/3:h*2/3)) return;
            uint word=packedImage[uint2(x,y+(UV?h*2/3:0))];
            #if B == 4
            outputPlane[uint2(x,y)] = uint2(word & 0xffff,word >> 16);
            #elif B == 2 && UV
            outputPlane[uint2(x*2,y)] = uint2(word & 0xff,(word >> 8) & 0xff);
            outputPlane[uint2(x*2+1,y)] = uint2((word >> 16) & 0xff,word >> 24);
            #elif B == 2
            outputPlane[uint2(x*2,y)] = word & 0xffff;
            outputPlane[uint2(x*2+1,y)] = word >> 16;
            #else
            [unroll] for (uint i=0;i<4;i++) outputPlane[uint2(x*4+i,y)] = (word >> (i*8)) & 0xff;
            #endif
        })";
    for (int uv:{0,1}) {
        D3D11_UNORDERED_ACCESS_VIEW_DESC uav{};
        uav.ViewDimension=D3D11_UAV_DIMENSION_TEXTURE2D;
        uav.Format=uv ? (ten?DXGI_FORMAT_R16G16_UINT:DXGI_FORMAT_R8G8_UINT) :
                         (ten?DXGI_FORMAT_R16_UINT:DXGI_FORMAT_R8_UINT);
        // NV12 UV needs a two-component view, even though its byte width is two.
        dx(device->CreateUnorderedAccessView(output.Get(),&uav,&views[uv]));
        D3D_SHADER_MACRO macros[]={{"B",uv?(ten?"4":"2"):(ten?"2":"1")},{"UV",uv?"1":"0"},{nullptr,nullptr}};
        ComPtr<ID3DBlob> blob,err;
        auto hr=D3DCompile(shader,sizeof(shader)-1,nullptr,macros,nullptr,"main","cs_5_0",
                D3DCOMPILE_OPTIMIZATION_LEVEL3,0,&blob,&err);
        if (FAILED(hr)&&err) std::fprintf(stderr,"%s\n",(char*)err->GetBufferPointer());
        dx(hr);
        dx(device->CreateComputeShader(blob->GetBufferPointer(),blob->GetBufferSize(),nullptr,&ops[uv]));
    }
    CUgraphicsResource resource{};
    check(cuGraphicsD3D11RegisterResource(&resource,input.Get(),CU_GRAPHICS_REGISTER_FLAGS_NONE));
    check(cuGraphicsResourceSetMapFlags(resource,CU_GRAPHICS_MAP_RESOURCE_FLAGS_WRITE_DISCARD));
    D3D11_QUERY_DESC qd{D3D11_QUERY_EVENT,0};
    ComPtr<ID3D11Query> query;
    dx(device->CreateQuery(&qd,&query));
    auto submit=[&](bool gpu){
        if(gpu) {
            check(cuGraphicsMapResources(1,&resource,stream));
            CUarray image{};
            check(cuGraphicsSubResourceGetMappedArray(&image,resource,0,0));
            CUDA_MEMCPY2D cp{};
            cp.srcMemoryType=CU_MEMORYTYPE_DEVICE; cp.srcDevice=raw; cp.srcPitch=pitch;
            cp.dstMemoryType=CU_MEMORYTYPE_ARRAY; cp.dstArray=image; cp.WidthInBytes=pitch; cp.Height=rows;
            check(cuMemcpy2DAsync(&cp,stream)); check(cuGraphicsUnmapResources(1,&resource,stream));
            dc->CSSetShaderResources(0,1,src.GetAddressOf());
            for (int uv:{0,1}) {
                dc->CSSetShader(ops[uv].Get(),nullptr,0);
                dc->CSSetUnorderedAccessViews(0,1,views[uv].GetAddressOf(),nullptr);
                dc->Dispatch((pitch/4+31)/32,((uv?h/2:h)+7)/8,1);
            }
            ID3D11ShaderResourceView *s=nullptr;
            ID3D11UnorderedAccessView *v=nullptr;
            dc->CSSetShaderResources(0,1,&s); dc->CSSetUnorderedAccessViews(0,1,&v,nullptr);
        } else {
            check(cuMemcpyDtoHAsync(host,raw,bytes,stream));
            check(cuStreamSynchronize(stream));
            D3D11_MAPPED_SUBRESOURCE m{};
            dx(dc->Map(upload.Get(),0,D3D11_MAP_WRITE,0,&m));
            if(m.RowPitch==pitch) std::memcpy(m.pData,host,bytes);
            else for(unsigned j=0;j<rows;++j)
                std::memcpy((char*)m.pData+j*m.RowPitch,(char*)host+j*pitch,pitch);
            dc->Unmap(upload.Get(),0);
            dc->CopyResource(output.Get(),upload.Get());
        }
        dc->End(query.Get()); dc->Flush();
        HRESULT status{};
        auto limit=Clock::now()+std::chrono::seconds(3);
        while((status=dc->GetData(query.Get(),nullptr,0,D3D11_ASYNC_GETDATA_DONOTFLUSH))==S_FALSE) {
            if(Clock::now()>limit) throw E_ABORT;
            YieldProcessor();
        }
        dx(status);
    };
    for(bool gpu:{true,false,true}) {
        std::vector<double> ms;
        for(unsigned i=0;i<136;++i) {
            // Change both planes so stale textures cannot pass the parity check.
            if(i%8==0 || i==135) {
                pattern[i+1]^=127;
                pattern[bytes-i-2]^=255;
                check(cuMemcpyHtoD(raw,pattern.data(),bytes));
            }
            auto t=Clock::now();
            submit(gpu);
            if(i>=8) ms.push_back(std::chrono::duration<double,std::milli>(Clock::now()-t).count());
            if(i%8==0 || i==135) {
                dc->CopyResource(verify.Get(),output.Get());
                D3D11_MAPPED_SUBRESOURCE m{};
                dx(dc->Map(verify.Get(),0,D3D11_MAP_READ,0,&m));
                for(unsigned j=0;j<rows;++j) {
                    if(std::memcmp(pattern.data()+j*pitch,(char*)m.pData+j*m.RowPitch,pitch)){
                        std::fprintf(stderr,"mismatch %d row %u\n",gpu,j);
                        throw E_FAIL;
                    }
                }
                dc->Unmap(verify.Get(),0);
            }
        }
        std::sort(ms.begin(),ms.end());
        std::printf("%s %s bitwise=OK times(ms) %.3f %.3f %.3f\n",ten?"P010":"NV12",gpu?"GPU":"CPU",ms[63],ms[121],ms[126]);
    }
    check(cuGraphicsUnregisterResource(resource)); check(cuMemFreeHost(host)); check(cuMemFree(raw));
    dc->ClearState();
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
            run(device.Get(),false,stream);
            run(device.Get(),true,stream);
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
