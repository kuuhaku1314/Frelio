// Built only in the disposable AX observer. No code here ships in the player.
#include <evr.h>
#include <mfidl.h>
#pragma comment(lib, "mfuuid.lib")
#pragma comment(lib, "strmiids.lib")

namespace SynthFilter {
inline long long probeMicros() {
    return std::chrono::duration_cast<std::chrono::microseconds>(
        std::chrono::steady_clock::now().time_since_epoch()).count();
}

inline void probeSample(IMediaSample* sample, const wchar_t* side) {
    // LAVFilters/include/ID3DVideoMemoryConfiguration.h (IMediaSampleD3D11).
    static const GUID lavSample = {0xbc8753f5,0x0ac8,0x4806,{0x8e,0x5f,0xa1,0x2b,0x2a,0xfe,0x15,0x3e}};
    ATL::CComPtr<IUnknown> tex;
    ATL::CComQIPtr<IMFDXGIBuffer> dxgi(sample);
    ATL::CComQIPtr<IMFSample> mf(sample);
    BYTE* data = nullptr;
    auto lav = sample->QueryInterface(lavSample, reinterpret_cast<void**>(&tex));
    auto cpu = sample->GetPointer(&data);
    Environment::GetInstance().Log(L"BENCH sample %ls cpu=%d lavD3D11=%d dxgi=%d mf=%d",
        side, SUCCEEDED(cpu) && data != nullptr, SUCCEEDED(lav), dxgi != nullptr, mf != nullptr);
}

inline void probeRenderer(IPin* out, int frame) {
    ATL::CComPtr<IPin> target;
    PIN_INFO info{};
    if (FAILED(out->ConnectedTo(&target)) || FAILED(target->QueryPinInfo(&info))) return;
    ATL::CComPtr<IBaseFilter> renderer;
    renderer.Attach(info.pFilter);
    ATL::CComPtr<IQualProp> stats;
    renderer->QueryInterface(IID_IQualProp, reinterpret_cast<void**>(&stats));
    if (!stats) {
        ATL::CComQIPtr<IMFGetService> services(renderer);
        if (services)
            services->GetService(MR_VIDEO_RENDER_SERVICE, IID_IQualProp, reinterpret_cast<void**>(&stats));
    }
    int dropped = -1, drawn = -1, jitter = -1, offset = INT_MIN, deviation = -1;
    if (stats && SUCCEEDED(stats->get_FramesDroppedInRenderer(&dropped))
        && SUCCEEDED(stats->get_FramesDrawn(&drawn))) {
        if (FAILED(stats->get_AvgSyncOffset(&offset))) offset = INT_MIN;
        if (FAILED(stats->get_DevSyncOffset(&deviation))) deviation = -1;
        if (FAILED(stats->get_Jitter(&jitter))) jitter = -1;
        LARGE_INTEGER ticks{};
        QueryPerformanceCounter(&ticks);
        Environment::GetInstance().Log(L"BENCH render %d %d %d %d %d %d %lld",
                                       frame, drawn, dropped, jitter, offset, deviation, ticks.QuadPart);
    }
}
}
