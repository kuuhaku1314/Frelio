// Isolated DirectShow test graph. Load the test AX directly, without registering it.
#include <windows.h>
#include <dshow.h>
#include <wrl/client.h>
#include <cstdio>

using Microsoft::WRL::ComPtr;

static void check(HRESULT hr) {
    if (FAILED(hr)) throw hr;
}

static ComPtr<IPin> pin(IBaseFilter *filter, PIN_DIRECTION direction) {
    ComPtr<IEnumPins> pins;
    check(filter->EnumPins(&pins));
    ComPtr<IPin> p;
    while (pins->Next(1, p.ReleaseAndGetAddressOf(), nullptr) == S_OK) {
        PIN_DIRECTION actual;
        check(p->QueryDirection(&actual));
        if (actual == direction) return p;
    }
    throw static_cast<HRESULT>(VFW_E_NOT_FOUND);
}

static ComPtr<IBaseFilter> add(IGraphBuilder *graph, const wchar_t *id, const wchar_t *name) {
    CLSID cls;
    check(CLSIDFromString(id, &cls));
    ComPtr<IBaseFilter> filter;
    check(CoCreateInstance(cls, nullptr, CLSCTX_INPROC_SERVER, IID_PPV_ARGS(&filter)));
    check(graph->AddFilter(filter.Get(), name));
    return filter;
}

static void run(const wchar_t *ax, const wchar_t *id, const wchar_t *video) {
    ComPtr<IGraphBuilder> graph;
    check(CoCreateInstance(CLSID_FilterGraph, nullptr, CLSCTX_INPROC_SERVER, IID_PPV_ARGS(&graph)));
    auto connect = [&](IBaseFilter *a, IBaseFilter *b) {
        check(graph->ConnectDirect(pin(a, PINDIR_OUTPUT).Get(), pin(b, PINDIR_INPUT).Get(), nullptr));
    };
    auto source = add(graph.Get(), L"{B98D13E7-55DB-4385-A33D-09FD1BA26338}", L"LAV Source");
    ComPtr<IFileSourceFilter> loader;
    check(source.As(&loader));
    check(loader->Load(video, nullptr));
    auto decoder = add(graph.Get(), L"{EE30215D-164F-4A92-A4EB-9D4C13390F9F}", L"LAV Video");
    connect(source.Get(), decoder.Get());

    CLSID cls;
    check(CLSIDFromString(id, &cls));
    auto module = LoadLibraryW(ax);
    if (!module) throw HRESULT_FROM_WIN32(GetLastError());
    using Factory = HRESULT(WINAPI *)(REFCLSID, REFIID, void **);
    auto getClass = reinterpret_cast<Factory>(GetProcAddress(module, "DllGetClassObject"));
    if (!getClass) throw HRESULT_FROM_WIN32(GetLastError());
    ComPtr<IClassFactory> factory;
    check(getClass(cls, IID_PPV_ARGS(&factory)));
    ComPtr<IBaseFilter> filter;
    check(factory->CreateInstance(nullptr, IID_PPV_ARGS(&filter)));
    check(graph->AddFilter(filter.Get(), L"Frelio"));
    auto sink = add(graph.Get(), L"{C1F400A4-3F08-11D3-9F0B-006008039E37}", L"Null Renderer");
    connect(decoder.Get(), filter.Get());
    connect(filter.Get(), sink.Get());

    ComPtr<IMediaControl> control;
    ComPtr<IMediaEvent> events;
    check(graph.As(&control));
    check(graph->QueryInterface(IID_IMediaEvent, reinterpret_cast<void **>(events.GetAddressOf())));
    check(control->Run());
    long code = 0;
    HRESULT result = events->WaitForCompletion(10000, &code);
    check(control->Stop());
    check(result);
    std::printf("event=%ld\n", code);
}

int wmain(int argc, wchar_t **argv) {
    if (argc != 4) return 1;
    try {
        check(CoInitializeEx(nullptr, COINIT_MULTITHREADED));
        run(argv[1], argv[2], argv[3]);
        CoUninitialize();
        return 0;
    } catch (HRESULT hr) {
        std::fprintf(stderr, "DirectShow graph failed: %08lx\n", hr);
        return 1;
    }
}
