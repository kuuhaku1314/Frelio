#pragma once
#include "SurfaceAbi.h"

namespace SynthFilter {
// A terminal frame is a private transport. The advertised DirectShow sample and
// the auxiliary probe remain ordinary NV12/P010, with their original timestamps.
class Terminal {
    static HMODULE bridge() noexcept {
        // A player may have multiple installations in one process. Resolve only
        // this filter's already loaded bridge. Never search the DLL path.
        static const auto path = []() -> std::wstring {
            std::wstring file(32768, L'\0');
            const auto n = GetModuleFileNameW(g_hInst, file.data(), static_cast<DWORD>(file.size()));
            if (!n || n >= file.size()) return {};
            file.resize(n);
            return (std::filesystem::path(file).parent_path().parent_path() / L"frelio_libaji.dll").native();
        }();
        HMODULE mod = nullptr;
        if (!path.empty()) GetModuleHandleExW(0, path.c_str(), &mod);
        return mod;
    }

public:
    static bool connects(IPin *output) {
        if (!output || frelio::enabled(L"FRELIO_MPCVR_STOCK")) return false;
        ATL::CComPtr<IPin> peer;
        return output->ConnectedTo(&peer) == S_OK &&
               ATL::CComQIPtr<frelio::IInput>(peer) != nullptr;
    }

    static void release(const VSFrame *frame) noexcept {
        if (!frame) return;
        int err = 0;
        const auto id = AVSF_VPS_API->mapGetInt(AVSF_VPS_API->getFramePropertiesRO(frame), "_FrelioGpuOutput", 0, &err);
        if (err || id <= 0) return;
        if (auto module = bridge()) {
            auto done = reinterpret_cast<frelio::ReleaseFn>(GetProcAddress(module, "FrelioGpuRelease"));
            if (done) done(id, 0); // Only unclaimed tickets are released by this call.
            FreeLibrary(module);
        }
    }

    static bool write(const VSFrame *frame, IMediaSample *sample, IPin *output, int index, int bits,
                      BYTE *buffer, int pitch) {
        const auto width = AVSF_VPS_API->getFrameWidth(frame, 0);
        const auto rows = AVSF_VPS_API->getFrameHeight(frame, 0);
        const auto height = rows / 3 * 2;
        const auto *props = AVSF_VPS_API->getFramePropertiesRO(frame);
        if (AVSF_VPS_API->mapNumElements(props, "_FrelioGpuOutput") < 0) {
            // Source frames, cuts and exhausted device pools use packed CPU storage.
            const auto bytes = width * (bits == 10 ? 2 : 1);
            const auto *src = AVSF_VPS_API->getReadPtr(frame, 0);
            const auto stride = AVSF_VPS_API->getStride(frame, 0);
            if (!src || stride < bytes) return false;
            vsh::bitblt(buffer, pitch, src, stride, bytes, rows);
            return true;
        }
        int err = 0;
        const auto id = AVSF_VPS_API->mapGetInt(props, "_FrelioGpuOutput", 0, &err);
        if (err || id <= 0) return false;
        auto module = bridge();
        if (!module) return false;
        bool sent = false;
        if (connects(output)) {
            ATL::CComQIPtr<frelio::ISample> gpu(sample);
            sent = gpu && gpu->Attach(module, id, width, height, bits, pitch) == S_OK;
        }
        bool ok = sent;
        if (!sent) {
            frelio::Lease cpu(module, id, width, height, bits, pitch);
            ok = cpu.Read(buffer, sample->GetSize()) == S_OK;
        }
        FreeLibrary(module);
        if (index < 10 || index % 239 == 0 || !ok)
            Environment::GetInstance().Log(L"BENCH GPU send n=%d sent=%d w=%d h=%d ok=%d",
                                           index, int(sent), width, height, int(ok));
        return ok;
    }
};
} // namespace SynthFilter
