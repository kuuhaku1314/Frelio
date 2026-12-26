#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <cuda.h>
#include <VapourSynth4.h>
#include "aji.h"

#include <algorithm>
#include <atomic>
#include <cmath>
#include <cstring>
#include <emmintrin.h>
#include <filesystem>
#include <fstream>
#include <iterator>
#include <limits>
#include <memory>
#include <map>
#include <mutex>
#include <numeric>
#include <sstream>
#include <stdexcept>
#include <string>
#include <thread>
#include <utility>
#include <vector>

namespace {

class Library {
    HMODULE handle_ = nullptr;

public:
    ~Library() { if (handle_) FreeLibrary(handle_); }

    void open(const std::filesystem::path &path, DWORD flags) {
        handle_ = LoadLibraryExW(path.c_str(), nullptr, flags);
        if (!handle_) {
            const auto code = GetLastError();
            throw std::runtime_error("Loading " + path.u8string() + " failed: " +
                                     std::to_string(code));
        }
    }

    template<class Function>
    Function bind(const char *name) const {
        auto symbol = GetProcAddress(handle_, name);
        if (!symbol)
            throw std::runtime_error(std::string("Missing export: ") + name);
        static_assert(sizeof(Function) == sizeof(symbol));
        Function function;
        std::memcpy(&function, &symbol, sizeof(function));
        return function;
    }
};

#define CUDA_FUNCTIONS(X) \
    X(cuInit, "cuInit") \
    X(cuDeviceGet, "cuDeviceGet") \
    X(cuDeviceGetAttribute, "cuDeviceGetAttribute") \
    X(cuDeviceGetName, "cuDeviceGetName") \
    X(cuDevicePrimaryCtxRetain, "cuDevicePrimaryCtxRetain") \
    X(cuDevicePrimaryCtxRelease, "cuDevicePrimaryCtxRelease_v2") \
    X(cuCtxPushCurrent, "cuCtxPushCurrent_v2") \
    X(cuCtxPopCurrent, "cuCtxPopCurrent_v2") \
    X(cuStreamCreate, "cuStreamCreate") \
    X(cuStreamDestroy, "cuStreamDestroy_v2") \
    X(cuStreamSynchronize, "cuStreamSynchronize") \
    X(cuEventCreate, "cuEventCreate") \
    X(cuEventRecord, "cuEventRecord") \
    X(cuEventSynchronize, "cuEventSynchronize") \
    X(cuEventDestroy, "cuEventDestroy_v2") \
    X(cuMemAlloc, "cuMemAlloc_v2") \
    X(cuMemGetInfo, "cuMemGetInfo_v2") \
    X(cuMemFree, "cuMemFree_v2") \
    X(cuMemAllocHost, "cuMemAllocHost_v2") \
    X(cuMemFreeHost, "cuMemFreeHost") \
    X(cuModuleLoadData, "cuModuleLoadData") \
    X(cuModuleUnload, "cuModuleUnload") \
    X(cuModuleGetFunction, "cuModuleGetFunction") \
    X(cuLaunchKernel, "cuLaunchKernel") \
    X(cuMemcpyHtoDAsync, "cuMemcpyHtoDAsync_v2") \
    X(cuMemcpyDtoHAsync, "cuMemcpyDtoHAsync_v2")

#define AJI_FUNCTIONS(X) \
    X(aji_create, "aji_create") \
    X(aji_configure, "aji_configure") \
    X(aji_current_log, "aji_current_log") \
    X(aji_rife_factor, "aji_rife_factor") \
    X(aji_rife_before_upscale, "aji_rife_before_upscale") \
    X(aji_infer_rife_ids, "aji_infer_rife_ids") \
    X(aji_infer, "aji_infer") \
    X(aji_temporal_radius, "aji_temporal_radius") \
    X(aji_temporal_reset, "aji_temporal_reset") \
    X(aji_ingest, "aji_ingest") \
    X(aji_infer_seq, "aji_infer_seq") \
    X(aji_last_error, "aji_last_error") \
    X(aji_destroy, "aji_destroy")

#define AJI_HELD_FUNCTIONS(X) \
    X(aji_held_create, "aji_held_create") \
    X(aji_held_decide, "aji_held_decide") \
    X(aji_held_set_anchor, "aji_held_set_anchor") \
    X(aji_held_reset, "aji_held_reset") \
    X(aji_held_destroy, "aji_held_destroy")

#define DECLARE(fn, symbol) decltype(&::fn) fn = nullptr;
#define BIND(fn, symbol) fn = library.bind<decltype(fn)>(symbol);

struct Cuda {
    Library library;
    CUDA_FUNCTIONS(DECLARE)

    void open() {
        library.open(L"nvcuda.dll", LOAD_LIBRARY_SEARCH_SYSTEM32);
        CUDA_FUNCTIONS(BIND)
    }
};

// aji_create can fail before there is a context for aji_last_error(). The
// backend retains log_opaque, so keep this buffer alive until it unloads.
struct AjiCreateLog {
    std::atomic<bool> active{true};
    std::mutex mutex;
    std::string errors;

    static void receive(void *opaque, int level, const char *message) noexcept {
        auto &log = *static_cast<AjiCreateLog *>(opaque);
        if (!message || !*message || !log.active.load()) return;
        // With the CUDA-only package the dispatcher logs the real loader error
        // at INFO, then reports the intentionally absent TensorRT backend.
        if (level > 1 && !std::strstr(message, "backend CUDA (aji_cuda):") &&
            !std::strstr(message, "backend: CUDA (aji_cuda)")) return;
        if (std::strstr(message, "(aji_trt):") || std::strstr(message, "TensorRT isn't available;")) return;
        try {
            std::lock_guard lock(log.mutex);
            constexpr size_t limit = 2048;
            if (log.errors.size() >= limit) return;
            if (!log.errors.empty()) log.errors += '\n';
            log.errors.append(message, strnlen(message, limit - log.errors.size()));
        } catch (...) {
            // Diagnostics must never propagate exceptions through the C callback.
        }
    }

    std::string finish() {
        active.store(false);
        std::lock_guard lock(mutex);
        return std::move(errors);
    }
};

struct Aji {
    AjiCreateLog createLog;
    Library library;
    AJI_FUNCTIONS(DECLARE)
    AJI_HELD_FUNCTIONS(DECLARE)

    void open(const std::string &path) {
        library.open(std::filesystem::u8path(path),
                     LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_DEFAULT_DIRS);
        AJI_FUNCTIONS(BIND)
    }

    void bindHeld() { AJI_HELD_FUNCTIONS(BIND) }
};

#undef DECLARE
#undef BIND

void check(CUresult result, const char *action) {
    if (result != CUDA_SUCCESS)
        throw std::runtime_error(std::string(action) + " (CUDA " + std::to_string(result) + ")");
}

int64_t property(const VSAPI *vs, const VSMap *props, const char *name, int64_t fallback) {
    int error = 0;
    const auto value = vs->mapGetInt(props, name, 0, &error);
    return error ? fallback : value;
}

class CurrentContext {
    Cuda &cuda_;

public:
    CurrentContext(Cuda &cuda, CUcontext context) : cuda_(cuda) {
        check(cuda_.cuCtxPushCurrent(context), "Making the CUDA context current");
    }
    ~CurrentContext() {
        CUcontext unused;
        cuda_.cuCtxPopCurrent(&unused);
    }
};

struct Surface {
    CUdeviceptr device = 0;
    uint8_t *host = nullptr;
    int width = 0;
    int height = 0;
    int format = AJI_FMT_NV12;

    int rowBytes() const { return width * (format == AJI_FMT_P010 ? 2 : 1); }
    size_t lumaSize() const { return static_cast<size_t>(rowBytes()) * height; }
    size_t size() const { return lumaSize() * 3 / 2; }

    void create(Cuda &cuda, int w, int h, int pixelFormat, bool staging) {
        width = w;
        height = h;
        format = pixelFormat;
        check(cuda.cuMemAlloc(&device, size()), "Allocating a CUDA device surface");
        if (staging) {
            void *memory = nullptr;
            check(cuda.cuMemAllocHost(&memory, size()), "Allocating pinned frame staging");
            host = static_cast<uint8_t *>(memory);
        }
    }

    void release(Cuda &cuda) {
        if (device) cuda.cuMemFree(device);
        if (host) cuda.cuMemFreeHost(host);
    }

    aji_frame describe(int matrix, int range, int siting) const {
        aji_frame frame{};
        frame.width = width;
        frame.height = height;
        frame.format = format;
        frame.matrix = matrix;
        frame.range = range;
        frame.siting = siting;
        frame.plane[0] = reinterpret_cast<void *>(device);
        frame.plane[1] = reinterpret_cast<void *>(device + lumaSize());
        frame.stride[0] = frame.stride[1] = rowBytes();
        return frame;
    }
};

void pack(const VSAPI *vs, const VSFrame *frame, Surface &surface) {
    const auto *y = vs->getReadPtr(frame, 0);
    const auto *u = vs->getReadPtr(frame, 1);
    const auto *v = vs->getReadPtr(frame, 2);
    const auto ys = vs->getStride(frame, 0), us = vs->getStride(frame, 1), vs_ = vs->getStride(frame, 2);
    const int w = surface.width;
    if (ys == w) {
        std::memcpy(surface.host, y, surface.lumaSize());
    } else {
        for (int row = 0; row < surface.height; ++row)
            std::memcpy(surface.host + static_cast<size_t>(row) * w, y + row * ys, w);
    }
    auto *uv = surface.host + surface.lumaSize();
    for (int row = 0; row < surface.height / 2; ++row, u += us, v += vs_, uv += w) {
        int x = 0;
        for (; x + 16 <= w / 2; x += 16) {
            const auto uu = _mm_loadu_si128(reinterpret_cast<const __m128i *>(u + x));
            const auto vv = _mm_loadu_si128(reinterpret_cast<const __m128i *>(v + x));
            _mm_storeu_si128(reinterpret_cast<__m128i *>(uv + 2 * x), _mm_unpacklo_epi8(uu, vv));
            _mm_storeu_si128(reinterpret_cast<__m128i *>(uv + 2 * x + 16), _mm_unpackhi_epi8(uu, vv));
        }
        for (; x < w / 2; ++x) {
            uv[2 * x] = u[x];
            uv[2 * x + 1] = v[x];
        }
    }
}

void unpack(const VSAPI *vs, const Surface &surface, VSFrame *frame) {
    auto *y = vs->getWritePtr(frame, 0);
    auto *u = vs->getWritePtr(frame, 1);
    auto *v = vs->getWritePtr(frame, 2);
    const auto ys = vs->getStride(frame, 0), us = vs->getStride(frame, 1), vs_ = vs->getStride(frame, 2);
    const int w = surface.width;
    if (ys == w) {
        std::memcpy(y, surface.host, surface.lumaSize());
    } else {
        for (int row = 0; row < surface.height; ++row)
            std::memcpy(y + row * ys, surface.host + static_cast<size_t>(row) * w, w);
    }
    const auto *uv = surface.host + surface.lumaSize();
    const auto mask = _mm_set1_epi16(255);
    for (int row = 0; row < surface.height / 2; ++row, u += us, v += vs_, uv += w) {
        int x = 0;
        for (; x + 16 <= w / 2; x += 16) {
            const auto lo = _mm_loadu_si128(reinterpret_cast<const __m128i *>(uv + 2 * x));
            const auto hi = _mm_loadu_si128(reinterpret_cast<const __m128i *>(uv + 2 * x + 16));
            _mm_storeu_si128(reinterpret_cast<__m128i *>(u + x),
                             _mm_packus_epi16(_mm_and_si128(lo, mask), _mm_and_si128(hi, mask)));
            _mm_storeu_si128(reinterpret_cast<__m128i *>(v + x),
                             _mm_packus_epi16(_mm_srli_epi16(lo, 8), _mm_srli_epi16(hi, 8)));
        }
        for (; x < w / 2; ++x) {
            u[x] = uv[2 * x];
            v[x] = uv[2 * x + 1];
        }
    }
}

// VapourSynth uses the low ten bits of each word; P010 uses the high ten.
template<bool ToP010>
void copyLuma10(const uint8_t *source, ptrdiff_t sourceStride, uint8_t *target,
                ptrdiff_t targetStride, int width, int height) {
    for (int row = 0; row < height; ++row, source += sourceStride, target += targetStride) {
        const auto *src = reinterpret_cast<const uint16_t *>(source);
        auto *dst = reinterpret_cast<uint16_t *>(target);
        int x = 0;
        for (; x + 8 <= width; x += 8) {
            const auto values = _mm_loadu_si128(reinterpret_cast<const __m128i *>(src + x));
            const auto shifted = ToP010 ? _mm_slli_epi16(values, 6) : _mm_srli_epi16(values, 6);
            _mm_storeu_si128(reinterpret_cast<__m128i *>(dst + x), shifted);
        }
        for (; x < width; ++x)
            dst[x] = static_cast<uint16_t>(ToP010 ? src[x] << 6 : src[x] >> 6);
    }
}

void packP010(const VSAPI *vs, const VSFrame *frame, Surface &surface) {
    const int stride = surface.rowBytes();
    copyLuma10<true>(vs->getReadPtr(frame, 0), vs->getStride(frame, 0), surface.host, stride,
                     surface.width, surface.height);
    const auto *u = vs->getReadPtr(frame, 1);
    const auto *v = vs->getReadPtr(frame, 2);
    const auto us = vs->getStride(frame, 1), vs_ = vs->getStride(frame, 2);
    auto *uv = surface.host + surface.lumaSize();
    const int width = surface.width / 2;
    for (int row = 0; row < surface.height / 2; ++row, u += us, v += vs_, uv += stride) {
        const auto *srcU = reinterpret_cast<const uint16_t *>(u);
        const auto *srcV = reinterpret_cast<const uint16_t *>(v);
        auto *dst = reinterpret_cast<uint16_t *>(uv);
        int x = 0;
        for (; x + 8 <= width; x += 8) {
            const auto uu = _mm_slli_epi16(_mm_loadu_si128(reinterpret_cast<const __m128i *>(srcU + x)), 6);
            const auto vv = _mm_slli_epi16(_mm_loadu_si128(reinterpret_cast<const __m128i *>(srcV + x)), 6);
            _mm_storeu_si128(reinterpret_cast<__m128i *>(dst + 2 * x), _mm_unpacklo_epi16(uu, vv));
            _mm_storeu_si128(reinterpret_cast<__m128i *>(dst + 2 * x + 8), _mm_unpackhi_epi16(uu, vv));
        }
        for (; x < width; ++x) {
            dst[2 * x] = static_cast<uint16_t>(srcU[x] << 6);
            dst[2 * x + 1] = static_cast<uint16_t>(srcV[x] << 6);
        }
    }
}

void unpackP010(const VSAPI *vs, const Surface &surface, VSFrame *frame) {
    const int stride = surface.rowBytes();
    copyLuma10<false>(surface.host, stride, vs->getWritePtr(frame, 0), vs->getStride(frame, 0),
                      surface.width, surface.height);
    auto *u = vs->getWritePtr(frame, 1);
    auto *v = vs->getWritePtr(frame, 2);
    const auto us = vs->getStride(frame, 1), vs_ = vs->getStride(frame, 2);
    const auto *uv = surface.host + surface.lumaSize();
    const auto chromaMask = _mm_set1_epi32(1023);
    const int width = surface.width / 2;
    for (int row = 0; row < surface.height / 2; ++row, u += us, v += vs_, uv += stride) {
        auto *dstU = reinterpret_cast<uint16_t *>(u);
        auto *dstV = reinterpret_cast<uint16_t *>(v);
        const auto *src = reinterpret_cast<const uint16_t *>(uv);
        int x = 0;
        for (; x + 8 <= width; x += 8) {
            const auto lo = _mm_loadu_si128(reinterpret_cast<const __m128i *>(src + 2 * x));
            const auto hi = _mm_loadu_si128(reinterpret_cast<const __m128i *>(src + 2 * x + 8));
            const auto ulo = _mm_and_si128(_mm_srli_epi32(lo, 6), chromaMask);
            const auto uhi = _mm_and_si128(_mm_srli_epi32(hi, 6), chromaMask);
            _mm_storeu_si128(reinterpret_cast<__m128i *>(dstU + x), _mm_packs_epi32(ulo, uhi));
            _mm_storeu_si128(reinterpret_cast<__m128i *>(dstV + x),
                             _mm_packs_epi32(_mm_srli_epi32(lo, 22), _mm_srli_epi32(hi, 22)));
        }
        for (; x < width; ++x) {
            dstU[x] = src[2 * x] >> 6;
            dstV[x] = src[2 * x + 1] >> 6;
        }
    }
}

#include "vfg_backend.h"
#include "vfg_budget.h"

struct Upload {
    Surface image;
    const VSFrame *frame = nullptr;
    int64_t id = -1;
    int index = -1; // Source position when this slot is used for held-frame lookahead.
};

struct ColorInfo {
    int matrix, range, siting;
    int64_t chroma;
};

ColorInfo frameColor(const VSAPI *vs, const VSFrame *frame) {
    const auto *props = vs->getFramePropertiesRO(frame);
    const auto matrix = property(vs, props, "_Matrix", 1);
    const auto range = property(vs, props, "_Range", -1);
    const bool full = range >= 0 ? range == 1 : property(vs, props, "_ColorRange", 1) == 0;
    const auto chroma = property(vs, props, "_ChromaLocation", 0);
    return {matrix == 9 ? AJI_MATRIX_BT2020 : (matrix == 5 || matrix == 6 ? AJI_MATRIX_BT601 : AJI_MATRIX_BT709),
            full ? AJI_RANGE_FULL : AJI_RANGE_LIMITED,
            chroma == 1 ? AJI_SITING_CENTER : (chroma == 2 ? AJI_SITING_TOPLEFT : AJI_SITING_LEFT), chroma};
}

#include "frame_reuse.h"
#include "vsr_backend.h"
#include "phase_queue.h"
#include "surface_cache.h"
#ifdef FRELIO_DIRECT
#include "Ledger.h"
#endif

static bool flag(const wchar_t *key, bool fallback = false) {
    wchar_t value[2]{};
    const auto len = GetEnvironmentVariableW(key, value, 2);
    return len == 1 ? value[0] == L'1' : fallback;
}

struct Filter {
    const VSAPI *vs;
    VSNode *source = nullptr;
    VSVideoInfo input{}, output{};
    int ratioNum = 1;
    int ratioDen = 1;
    std::string library, config, models, rife, stats, vfgPath, evidence;
    int64_t rifeCode = 0;
    std::vector<std::string> spatialModels;
    Cuda cuda;
    Aji aji;
    int deviceOrdinal = 0;
    CUdevice device = 0;
    CUcontext context = nullptr;
    CUstream stream = nullptr;
    aji_ctx *session = nullptr;
    std::unique_ptr<NvidiaVideoEffect> vfg;
    unsigned vfgMode = 1;
    enum class Parallel { Auto, Single, Dual };
    Parallel vfgParallel = Parallel::Auto;
    bool vfgConfirmed = false;
    std::string graphStatus;
    PhaseQueue phases;
    SurfaceCache cache;
    bool shareOutput = false, surfaceConfirmed = false;
#ifdef FRELIO_DIRECT
    DeviceQueue gpu;
    bool packed = false, pulseNoted = false;
    unsigned deliveryNoted = 0;
    bool exchangeOutput = false, directOriginal = false;
    VSVideoFormat transport{};
#endif
    std::vector<Upload> uploads;
    int temporalRadius = 0;
    int lastCenter = -1, lastIngested = -1;
    size_t nextUpload = 0;
    int64_t nextId = 0;
    Surface midpoint, result;
    bool reuseDuplicates = true;
    RetainedFrames comparedPair;
    enum class PairAction { interpolate, hold, duplicate };
    PairAction pairAction = PairAction::interpolate;
    SpatialFrameCache spatialCache;
    bool notedMotionReuse = false, notedSpatialReuse = false;
    bool requestHeld = false;
    aji_held *held = nullptr;
    int heldLast = -1;
    double heldLastPts = std::numeric_limits<double>::quiet_NaN();
    double heldExpectedPts = std::numeric_limits<double>::quiet_NaN();
    bool cutAfterLast = false;
    uint64_t heldSeen = 0, heldReused = 0;
    bool ready = false;
    std::string startupError;

    explicit Filter(const VSAPI *api) : vs(api), phases(api), comparedPair(api), spatialCache(api) {}

    PairAction classifyPair(const VSFrame *a, const VSFrame *b, bool anotherPhase) {
        if (a != comparedPair.first || b != comparedPair.second) {
            // Both backends use one color description for the entire pair. A
            // change (e.g. VSR leaving its fallback) must start a fresh pair.
            if (!samePictureProperties(vs, a, b))
                pairAction = PairAction::hold;
            else if (reuseDuplicates && samePixels(vs, a, b))
                pairAction = PairAction::duplicate;
            else
                pairAction = PairAction::interpolate;
            if (anotherPhase) comparedPair.store(a, b);
        }
        if (!anotherPhase) comparedPair.clear();
        return pairAction;
    }

    void noteReuse(bool &noted, const char *message) {
        if (noted) return;
        noted = true;
        evidence += message;
        writeStats(evidence);
    }

    ~Filter() {
        phases.finishLoad();
        for (const auto &upload : uploads)
            if (upload.frame) vs->freeFrame(upload.frame);
        if (source) vs->freeNode(source);
        if (!context)
            return;
        if (cuda.cuCtxPushCurrent(context) == CUDA_SUCCESS) {
            phases.drain(cuda, stream);
            phases.close(cuda);
            cache.close(cuda);
#ifdef FRELIO_DIRECT
            gpu.clear();
#endif
            if (held) {
                if (heldSeen) writeHeldStats();
                aji.aji_held_destroy(&held);
            }
            vfg.reset();
            if (session) aji.aji_destroy(&session);
            for (auto &upload : uploads) upload.image.release(cuda);
            midpoint.release(cuda);
            result.release(cuda);
            if (stream) cuda.cuStreamDestroy(stream);
            CUcontext unused;
            cuda.cuCtxPopCurrent(&unused);
        }
        cuda.cuDevicePrimaryCtxRelease(device);
    }

    std::string lastError() const {
        const char *message = aji.aji_last_error(session);
        return message ? message : "libaji returned no details";
    }

    void openAji() {
        aji.open(library);
        aji_create_params params{};
        params.api_version = AJI_API_VERSION;
        params.cuda_context = context;
        params.conf_path = config.c_str();
        params.model_dir = models.c_str();
        params.rife_model_dir = rife.c_str();
        params.slot = 1;
        // aji_cuda has no engine builder. Cached-engine mode (2) disables it.
        params.async_build = 0;
        params.log = AjiCreateLog::receive;
        params.log_opaque = &aji.createLog;
        session = aji.aji_create(&params);
        auto details = aji.createLog.finish();
        if (!session) {
            if (details.empty())
                details = "aji_create returned null without details (API " + std::to_string(AJI_API_VERSION) + ")";
            throw std::runtime_error("Initializing libaji: " + details);
        }
        int width = 0, height = 0;
        const double fps = static_cast<double>(input.fpsNum) / input.fpsDen;
        // A RIFE-only chain returns 0 because there is no spatial processing.
        if (aji.aji_configure(session, input.width, input.height, fps, &width, &height) < 0)
            throw std::runtime_error("Configuring libaji: " + lastError());
        if (aji.aji_temporal_radius(session) != temporalRadius)
            throw std::runtime_error("The model's temporal window does not match the configured node");
        int numerator = 0, denominator = 0;
        const bool hasRife = aji.aji_rife_factor(session, &numerator, &denominator) == 1;
        if (hasRife != (rifeCode != 0) || width != output.width || height != output.height ||
            (hasRife && (denominator <= 0 ||
             static_cast<int64_t>(numerator) * ratioDen != static_cast<int64_t>(denominator) * ratioNum ||
             (!spatialModels.empty() && aji.aji_rife_before_upscale(session) != 1))))
            throw std::runtime_error("Unexpected libaji output size or interpolation rate");
        const char *log = aji.aji_current_log(session);
        evidence = log ? log : "";
        if (details.find("backend: CUDA (aji_cuda)") != std::string::npos)
            evidence += "\nbackend: CUDA (aji_cuda)\n";
        // Each native detail belongs to the preceding step. Verify every
        // occurrence in order, including repeated uses of the same model.
        std::istringstream lines(evidence);
        auto requireKernel = [&](const std::string &step, const std::string &temporal = {}) {
            std::string line;
            while (std::getline(lines, line)) {
                if (line.find(step) == std::string::npos &&
                    (temporal.empty() || line.find(temporal) == std::string::npos)) continue;
                if (std::getline(lines, line)) {
                    const auto start = line.find_first_not_of(" \t");
                    if (start != std::string::npos && line.find("native kernels: ") == start) return;
                }
                break;
            }
            throw std::runtime_error("Native CUDA kernel unavailable for " + step);
        };
        if (rifeCode) requireKernel("RIFE v" + std::to_string(rifeCode) + " Interpolation ");
        for (const auto &model : spatialModels)
            requireKernel("Applied Model: " + model + ";", "Applied Temporal Model: " + model + " (");
    }

    void open() {
        cuda.open();
        check(cuda.cuInit(0), "Initializing CUDA");
        check(cuda.cuDeviceGet(&device, deviceOrdinal), "Selecting the requested CUDA device");
        check(cuda.cuDevicePrimaryCtxRetain(&context, device), "Retaining the CUDA context");
        CurrentContext current(cuda, context);
        check(cuda.cuStreamCreate(&stream, CU_STREAM_NON_BLOCKING), "Creating the inference stream");
        if (rifeCode || !spatialModels.empty())
            openAji();
        const bool tenBit = input.format.bitsPerSample == 10;
        // The lab launcher explicitly sets FRELIO_PACKED and controls every
        // optimization separately. Ordinary playback opts in via the AX handshake.
        bool paired = false;
#ifdef FRELIO_DIRECT
        paired = packed && !GetEnvironmentVariableW(L"FRELIO_PACKED", nullptr, 0);
#endif
        if (!vfgPath.empty()) {
            vfg = std::make_unique<NvidiaVideoEffect>(cuda, stream);
            vfg->openVfg(std::filesystem::u8path(vfgPath), device, input.width, input.height, tenBit, vfgMode, paired);
            if (evidence.empty()) {
                char name[256]{};
                check(cuda.cuDeviceGetName(name, sizeof(name), device), "Reading the NVIDIA VFG device name");
                evidence = std::string("GPU: ") + name + "\n";
            }
        }
        const int pixelFormat = tenBit ? AJI_FMT_P010 : AJI_FMT_NV12;
        uploads.resize(temporalRadius ? 2 * temporalRadius + 1 : (ratioNum == ratioDen ? 1 : 4));
        for (auto &upload : uploads)
            upload.image.create(cuda, input.width, input.height, pixelFormat, true);
        if (ratioNum != ratioDen)
            midpoint.create(cuda, input.width, input.height, pixelFormat, spatialModels.empty());
        if (!spatialModels.empty())
            result.create(cuda, output.width, output.height, pixelFormat, true);
        if (requestHeld) openHeld(pixelFormat);
        const bool motionOnly = spatialModels.empty() && ratioNum != ratioDen;
        if (flag(L"FRELIO_SURFACES", paired || shareOutput) && (motionOnly || shareOutput)) {
            try {
                cache.open(cuda, vs, context, shareOutput ? result : midpoint, shareOutput);
                evidence += shareOutput ? "\nCaching GPU upscale surfaces" : "\nGPU surface lookup enabled";
            } catch (const std::exception &error) {
                cache.close(cuda);
                evidence += std::string("\nSurface cache unavailable: ") + error.what();
            }
        }
        if (motionOnly && ratioNum > 2LL * ratioDen && flag(L"FRELIO_PHASE_AHEAD", paired)) {
            try {
                // Reserve headroom for the upstream upscaler, decoder and renderer.
                // Failure to load an optional worker leaves the first VFG instance usable.
                size_t available = 0, total = 0;
                const bool automatic = vfgParallel == Parallel::Auto &&
                    double(output.fpsNum) / output.fpsDen >= 100;
                const bool requested = vfg && flag(L"FRELIO_VFG_DUAL",
                    paired && (vfgParallel == Parallel::Dual || automatic));
                bool dual = false;
                if (requested) {
                    const auto budget = vfgBudgetMiB(midpoint.width, midpoint.height, vfgMode, tenBit, automatic);
                    if (budget && cuda.cuMemGetInfo(&available, &total) == CUDA_SUCCESS) {
                        dual = vfgFits(available, budget);
                        evidence += "\nVFG memory: free " + std::to_string(available >> 20) +
                                    " MiB, budget " + std::to_string(budget) + " MiB";
                        if (!dual) evidence += "\nSingle VFG: insufficient free memory";
                    } else {
                        evidence += "\nSingle VFG: memory budget unavailable";
                    }
                }
                phases.open(cuda, context, device, midpoint, flag(L"FRELIO_COPY_STREAM", paired),
                            dual, flag(L"FRELIO_VFG_LAZY"), vfgPath, vfgMode, paired);
                evidence += "\nInterpolation: phase lookahead";
                if (phases.copy) evidence += "\nAsync copy stream";
                if (phases.second) evidence += "\nDual VFG";
                if (phases.loader.joinable()) evidence += "\nVFG worker loading";
            } catch (const std::exception &error) {
                phases.drain(cuda, stream);
                phases.close(cuda);
                evidence += std::string("\nLookahead unavailable: ") + error.what();
            }
        }
#ifdef FRELIO_DIRECT
        if (packed) {
            exchangeOutput = flag(L"FRELIO_GPU_EXCHANGE", true);
            directOriginal = flag(L"FRELIO_GPU_ORIGINAL", paired);
            if (directOriginal && phases.worker && vfg) {
                wchar_t choice[2]{};
                using Mode = Submission::Mode;
                const auto len = GetEnvironmentVariableW(L"FRELIO_SCHEDULE", choice, 2);
                if (!len && paired) choice[0] = L'3';
                if (flag(L"FRELIO_MPC_PULSE", paired) && len <= 1 && choice[0] >= L'1' && choice[0] <= L'3') {
                    gpu.enableFeedback(choice[0] == L'1' ? Mode::Align : choice[0] == L'2' ? Mode::Spread : Mode::Split);
                    if (gpu.progress) evidence += "\nRenderer feedback " + std::to_string(choice[0]-L'0');
                } else if (flag(L"FRELIO_VFG_PACE")) {
                    gpu.enablePacing();
                    if (gpu.progress) evidence += "\nBounded VFG delivery pacing";
                }
            }
            evidence += "\nDirectShow GPU handoff requested";
        }
#endif
        if (!temporalRadius) writeStats(evidence);
        ready = true;
    }

    void writeStats(const std::string &text) const {
        if (stats.empty()) return;
        std::ofstream file(std::filesystem::u8path(stats), std::ios::trunc);
        file << text;
#ifdef FRELIO_DIRECT
        // Kernel confirmation and graph warm-up can replace the log after the
        // first output. Preserve the transport counters across those updates.
        if (packed && (gpu.hits || gpu.misses) && text.rfind("Native CUDA failed:", 0) != 0) {
            file << "\nGPU terminal " << gpu.hits << " CPU fallback " << gpu.misses << " slots " << gpu.entries.size();
            if (gpu.progress) file << " yields " << gpu.yields << gpu.progress->scheduler.stats();
            if (vfg) {
                file << "\nVFG workers " << (phases.second ? 2 : 1)
                     << " predicted " << phases.submitted << " used " << phases.used
                     << " secondary " << phases.secondaryUsed;
            }
            file << "\nRenderer input GPU " << gpu.consumedGpu() << " CPU " << gpu.consumedCpu();
        }
#endif
    }

#ifdef FRELIO_DIRECT
    void publishOutput() {
        gpu.publish();
        const bool pulse = gpu.progress && gpu.progress->scheduler.pulses;
        // Publish first observations immediately, then snapshot periodically.
        const unsigned seen = (gpu.hits ? 1u : 0u) | (gpu.misses ? 2u : 0u) |
                              (gpu.consumedGpu() ? 4u : 0u) | (gpu.consumedCpu() ? 8u : 0u) |
                              (phases.secondaryUsed ? 16u : 0u);
        if (seen != deliveryNoted || (pulse && !pulseNoted) || (gpu.hits + gpu.misses) % 240 == 0) {
            deliveryNoted = seen;
            pulseNoted = pulse;
            writeStats(evidence);
        }
    }
#endif

    void ensureOpen() {
        if (!startupError.empty())
            throw std::runtime_error(startupError);
        if (!ready) {
            try {
                open();
            } catch (const std::exception &error) {
                startupError = error.what();
                writeStats("Native CUDA failed: " + startupError);
                throw;
            }
        }
    }

    void stageUpload(Upload &entry, const VSFrame *frame) {
        if (!cache.reuse(cuda, stream, entry.image, frame)) {
            if (entry.image.format == AJI_FMT_P010)
                packP010(vs, frame, entry.image);
            else
                pack(vs, frame, entry.image);
            check(cuda.cuMemcpyHtoDAsync(entry.image.device, entry.image.host, entry.image.size(), stream),
                  "Uploading source frame");
        } else if (!surfaceConfirmed) {
            noteReuse(surfaceConfirmed, "\nReused GPU upscale surface");
        }
        if (entry.frame) vs->freeFrame(entry.frame);
        entry.frame = vs->addFrameRef(frame);
        entry.id = nextId++;
    }

    Upload &upload(const VSFrame *frame, const Upload *keep = nullptr) {
        for (auto &entry : uploads)
            if (entry.frame == frame)
                return entry;
        if (&uploads[nextUpload] == keep)
            nextUpload = (nextUpload + 1) % uploads.size();
        auto &entry = uploads[nextUpload];
        nextUpload = (nextUpload + 1) % uploads.size();
        stageUpload(entry, frame);
        return entry;
    }

    void openHeld(int pixelFormat);
    void disableHeld(const std::string &reason);
    void writeHeldStats() const;
    VSFrame *heldUpscale(int index, const VSFrame *sourceFrame, VSFrameContext *requests, VSCore *core);

    int windowEnd(int n) const { return n + std::min(temporalRadius, input.numFrames - n - 1); }

    void inferSequence(int n, VSFrameContext *requests, const aji_frame &out) {
        if (n != lastCenter + 1) {
            aji.aji_temporal_reset(session);
            lastIngested = -1;
        }
        const int last = windowEnd(n);
        const auto free = [this](const VSFrame *f) { vs->freeFrame(f); };
        for (int i = std::max(n - temporalRadius, lastIngested + 1); i <= last; ++i) {
            std::unique_ptr<const VSFrame, decltype(free)> frame(vs->getFrameFilter(i, source, requests), free);
            const auto color = frameColor(vs, frame.get());
            const auto image = upload(frame.get()).image.describe(color.matrix, color.range, color.siting);
            if (aji.aji_ingest(session, &image, i, stream) != AJI_OK)
                throw std::runtime_error("Ingesting temporal frame: " + lastError());
        }
        if (aji.aji_infer_seq(session, n, &out, stream) != AJI_OK)
            throw std::runtime_error("Temporal inference: " + lastError());
        lastCenter = n;
        lastIngested = last;
    }

    bool interpolate(const Upload &left, const Upload &right, double time, const ColorInfo &color,
                     Surface &target, NvidiaVideoEffect *effect) {
        const auto [matrix, range, siting, chroma] = color;
        if (effect) {
            effect->interpolate(left.image, left.id, right.image, right.id, target,
                             static_cast<float>(time), matrix, range, chroma);
            return true;
        }
        const auto a = left.image.describe(matrix, range, siting);
        const auto b = right.image.describe(matrix, range, siting);
        const auto out = target.describe(matrix, range, AJI_SITING_LEFT);
        const int code = aji.aji_infer_rife_ids(session, &a, left.id, &b, right.id, time, &out, stream, 0);
        if (code == AJI_SCENE) return false;
        if (code != AJI_OK) throw std::runtime_error("RIFE: " + lastError());
        return true;
    }

    VSFrame *allocate(const VSFrame *src, VSCore *core) const {
#ifdef FRELIO_DIRECT
        if (packed) {
            auto *f = vs->newVideoFrame(&transport, output.width, output.height * 3 / 2, src, core);
            vs->mapDeleteKey(vs->getFramePropertiesRW(f), "_FrelioGpuOutput");
            return f;
        }
#endif
        return vs->newVideoFrame(&output.format, output.width, output.height, src, core);
    }

#ifdef FRELIO_DIRECT
    // A private, terminal surface negotiated with the matching AX. Queue
    // overflow always carries a full NV12/P010 CPU image.
    void copyPacked(const uint8_t *inputData, VSFrame *dst) const {
        const auto pitch = vs->getStride(dst, 0);
        const int bytes = midpoint.rowBytes();
        auto *out = vs->getWritePtr(dst, 0);
        for (int y = 0; y < output.height * 3 / 2; ++y, out += pitch, inputData += bytes)
            std::memcpy(out, inputData, bytes);
    }

    void packOriginal(const VSFrame *src, VSFrame *dst) {
        if (directOriginal) {
            CurrentContext current(cuda, context);
            gpu.prepare(cuda, device, vs, dst, midpoint, nullptr);
            if (gpu.selected) {
                // Reuse retained input pixels, without changing ownership of
                // the input slots. Adjacent held frames keep the same bytes.
                const auto &image = upload(src).image;
                check(gpu.copy(gpu.selected, image.device, image.size(), stream), "Sending a held GPU frame");
                check(cuda.cuStreamSynchronize(stream), "Completing a held GPU frame");
                return;
            }
        }
        Surface tmp = midpoint;
        if (vs->getStride(dst, 0) == tmp.rowBytes()) tmp.host = vs->getWritePtr(dst, 0);
        if (tmp.format == AJI_FMT_P010) packP010(vs, src, tmp);
        else pack(vs, src, tmp);
        if (tmp.host == midpoint.host) copyPacked(tmp.host, dst);
    }
#endif

    void render(const VSFrame *a, const VSFrame *b, int phase, int index, VSFrameContext *requests,
                VSFrame *destination, const Upload *inputUpload = nullptr, int outputIndex = -1) {
        CurrentContext current(cuda, context);
        const auto color = frameColor(vs, a);
        const auto [matrix, range, siting, chroma] = color;
        auto outputChroma = chroma;
        const bool firstTemporal = temporalRadius && lastCenter < 0;
        try {
            const bool hit = phases.take(cuda, stream, midpoint, a, b, outputIndex);
            const bool worker = hit && phases.onWorker;
            const CUstream active = worker ? phases.worker : stream;
            const auto &left = inputUpload ? *inputUpload : upload(a);
            CUdeviceptr download = left.image.device;
            auto work = left.image.describe(matrix, range, siting);
            const auto *right = b ? &upload(b, &left) : nullptr;
            if (right && !hit) {
                if (phases.activate()) {
                    evidence += phases.second ? "\nDual VFG" : "\nSingle VFG: " + phases.loadError;
                    writeStats(evidence);
                }
                phases.shareInputs(cuda, stream);
            }
            if (right && (hit || interpolate(left, *right, double(phase) / ratioNum, color, midpoint, vfg.get()))) {
                work = midpoint.describe(matrix, range, vfg ? AJI_SITING_CENTER : AJI_SITING_LEFT);
                download = midpoint.device;
                outputChroma = vfg ? 1 : 0;
            }
            if (!spatialModels.empty()) {
                const auto out = result.describe(matrix, range, AJI_SITING_LEFT);
                if (temporalRadius)
                    inferSequence(index, requests, out);
                else if (aji.aji_infer(session, &work, &out, stream) != AJI_OK)
                    throw std::runtime_error("AnimeJaNai: " + lastError());
                download = result.device;
                outputChroma = 0;
            }
            auto &target = spatialModels.empty() ? midpoint : result;
            bool predict = phases.downloaded && right && phase + ratioDen < ratioNum &&
                           outputIndex + 1 < output.numFrames;
#ifdef FRELIO_DIRECT
            if (predict && packed && phases.second && gpu.deferPrediction()) predict = false;
            bool onDevice = false;
#endif
            auto dma = active;
#ifdef FRELIO_DIRECT
            gpu.selected = 0;
            if (packed && right && download == midpoint.device) {
                gpu.prepare(cuda, device, vs, destination, target, nullptr);
                onDevice = gpu.selected != 0;
            }
            // A terminal slot replaces the output allocation. Both RIFE's post
            // conversion and VFG's writeYuv bind the output on every call.
            if (onDevice && exchangeOutput) {
                gpu.exchange(midpoint.device);
            } else
#endif
            {
                dma = phases.outputStream(cuda, active, predict);
#ifdef FRELIO_DIRECT
                if (onDevice)
                    check(gpu.copy(gpu.selected, download, target.size(), dma), "Sending a device frame");
                else
#endif
                    check(cuda.cuMemcpyDtoHAsync(target.host, download, target.size(), dma), "Downloading output frame");
            }
            if (predict) {
                check(cuda.cuEventRecord(phases.downloaded, dma), "Recording the output boundary");
                phases.onWorker = phases.second && !worker;
                auto *effect = phases.onWorker ? phases.second.get() : vfg.get();
                auto &out = phases.spare.device ? phases.spare : midpoint;
                const double time = double(phase + ratioDen) / ratioNum;
                try {
                    if (interpolate(left, *right, time, color, out, effect)) {
                        phases.pair.store(a, b);
                        phases.pending = outputIndex + 1;
                        ++phases.submitted;
                    }
                } catch (const std::exception &error) {
                    // Only the optional second instance can be discarded safely.
                    // Recompute its unpublished request normally on the next call.
                    if (!phases.onWorker || !phases.drain(cuda, stream)) throw;
                    phases.second.reset();
#ifdef FRELIO_DIRECT
                    if (gpu.progress) gpu.progress->scheduler.reset();
#endif
                    phases.onWorker = false;
                    evidence += std::string("\nSingle VFG: worker disabled: ") + error.what();
                    writeStats(evidence);
                }
                check(cuda.cuEventSynchronize(phases.downloaded), "Waiting for the current output");
            } else {
                check(cuda.cuStreamSynchronize(dma), "Completing the output frame");
            }
            if (firstTemporal) writeStats(evidence);
            if (b && vfg && !vfgConfirmed) {
                vfgConfirmed = true;
                evidence += "\nNative kernels: nvidia_vfg (NVIDIA VFX SDK, ";
                evidence += vfg->vfgModeName();
                evidence += ", ";
                evidence += input.format.bitsPerSample == 10 ? "RGB10A2)\n" : "RGBA8)\n";
                writeStats(evidence);
            }
            if (vfg && b && vfg->vfgGraphStatus() && graphStatus != vfg->vfgGraphStatus()) {
                graphStatus = vfg->vfgGraphStatus();
                evidence += "\nVFG graph: " + graphStatus;
                writeStats(evidence);
            }
#ifdef FRELIO_DIRECT
            if (packed) {
                if (!onDevice) copyPacked(target.host, destination);
            } else
#endif
            {
                if (target.format == AJI_FMT_P010) unpackP010(vs, target, destination);
                else unpack(vs, target, destination);
                cache.remember(target, destination);
            }
        } catch (...) {
            phases.drain(cuda, stream);
            if (temporalRadius) {
                aji.aji_temporal_reset(session);
                lastCenter = lastIngested = -1;
            }
            throw;
        }
        vs->mapSetInt(vs->getFramePropertiesRW(destination), "_ChromaLocation", outputChroma, maReplace);
    }

    static constexpr int64_t clockRate = 10'000'000; // DirectShow reference time, in 100 ns ticks.

    int64_t durationTicks(const VSFrame *frame) const {
        const auto *props = vs->getFramePropertiesRO(frame);
        const auto num = property(vs, props, "_DurationNum", 0);
        const auto den = property(vs, props, "_DurationDen", 0);
        const long double seconds = num > 0 && den > 0 ? static_cast<long double>(num) / den
                                                      : static_cast<long double>(input.fpsDen) / input.fpsNum;
        const auto ticks = seconds * clockRate;
        if (ticks >= std::numeric_limits<int64_t>::max() / 2)
            throw std::runtime_error("Source frame duration exceeds the supported timestamp range");
        return std::max<int64_t>(1, std::llround(ticks));
    }

    int64_t fractionOf(int64_t ticks, int phase) const {
        return ticks / ratioNum * phase + ((ticks % ratioNum) * phase + ratioNum / 2) / ratioNum;
    }

    void setTiming(VSFrame *destination, const VSFrame *a, const VSFrame *b, int phase, int endPhase) const {
        const auto interval = durationTicks(a);
        const auto offset = fractionOf(interval, phase);
        // A non-integer FPS ratio can put the next output boundary in the following source interval.
        const auto end = endPhase <= ratioNum ? fractionOf(interval, endPhase)
                                             : interval + fractionOf(durationTicks(b), endPhase - ratioNum);
        const auto duration = std::max<int64_t>(1, end - offset);
        const auto divisor = std::gcd(duration, clockRate);
        auto *props = vs->getFramePropertiesRW(destination);
        vs->mapSetInt(props, "_DurationNum", duration / divisor, maReplace);
        vs->mapSetInt(props, "_DurationDen", clockRate / divisor, maReplace);
        int error = 0;
        const auto start = vs->mapGetFloat(vs->getFramePropertiesRO(a), "_AbsoluteTime", 0, &error);
        if (!error && std::isfinite(start))
            vs->mapSetFloat(props, "_AbsoluteTime", start + static_cast<double>(offset) / clockRate, maReplace);
    }
};

#include "held_upscale.h"

const VSFrame *VS_CC getFrame(int n, int reason, void *data, void **, VSFrameContext *frame,
                             VSCore *core, const VSAPI *vs) {
    auto &filter = *static_cast<Filter *>(data);
    const int64_t position = static_cast<int64_t>(n) * filter.ratioDen;
    const int index = static_cast<int>(position / filter.ratioNum);
    const int phase = static_cast<int>(position % filter.ratioNum);
    const bool hasNext = phase && index + 1 < filter.input.numFrames;
    const int endPhase = n == filter.output.numFrames - 1 ? (filter.input.numFrames - index) * filter.ratioNum
                                                         : phase + filter.ratioDen;
    if (reason == arInitial) {
        for (int i = std::max(0, index - filter.temporalRadius); i <= filter.windowEnd(index); ++i)
            vs->requestFrameFilter(i, filter.source, frame);
        if (filter.requestHeld && filter.input.numFrames - index > 2) {
            vs->requestFrameFilter(index + 1, filter.source, frame);
            vs->requestFrameFilter(index + 2, filter.source, frame);
        }
        if (hasNext)
            vs->requestFrameFilter(index + 1, filter.source, frame);
        return nullptr;
    }
    if (reason != arAllFramesReady)
        return nullptr;
    const auto free = [vs](const VSFrame *f) { vs->freeFrame(f); };
    std::unique_ptr<const VSFrame, decltype(free)> a(vs->getFrameFilter(index, filter.source, frame), free);
    try {
        filter.ensureOpen();
#ifdef FRELIO_DIRECT
        if (filter.packed) filter.gpu.pace();
#endif
        if (filter.held) {
            if (auto *out = filter.heldUpscale(index, a.get(), frame, core)) return out;
        }
        const bool spatialMotion = !filter.spatialModels.empty() && !filter.temporalRadius && filter.ratioNum != filter.ratioDen;
        const bool cut = (hasNext || spatialMotion) &&
            property(vs, vs->getFramePropertiesRO(a.get()), "_SceneChangeNext", 0) == 1;
        std::unique_ptr<const VSFrame, decltype(free)> b(
            hasNext && (!cut || endPhase > filter.ratioNum)
                ? vs->getFrameFilter(index + 1, filter.source, frame) : nullptr, free);
        const bool anotherPhase = phase + filter.ratioDen < filter.ratioNum;
        const auto action = hasNext && !cut ? filter.classifyPair(a.get(), b.get(), anotherPhase)
                                            : Filter::PairAction::hold;
        const bool duplicate = action == Filter::PairAction::duplicate;
        const bool interpolate = action == Filter::PairAction::interpolate;
#ifdef FRELIO_DIRECT
        if (filter.packed && filter.phases.second)
            filter.gpu.beforeMotion(n, phase <= filter.ratioDen, interpolate);
#endif
        const bool cutOrTail = spatialMotion && (cut || index + 1 == filter.input.numFrames);
        const bool cacheSpatial = !filter.spatialModels.empty() && !filter.temporalRadius && !interpolate &&
                                  (filter.reuseDuplicates || cutOrTail);
        std::unique_ptr<VSFrame, decltype(free)> out(nullptr, free);
        if (cacheSpatial) {
            out.reset(filter.spatialCache.reuse(index, a.get(), filter.reuseDuplicates, core));
            if (out && filter.reuseDuplicates && (duplicate || index != filter.spatialCache.index))
                filter.noteReuse(filter.notedSpatialReuse, "\nExact duplicate: reused spatial output");
        } else if (filter.spatialModels.empty() && !interpolate) {
            // A seek to a source frame or cut bypasses render() and take().
            // Wait only for the discarded prediction and release its inputs.
            if (filter.phases.pending >= 0) {
                CurrentContext current(filter.cuda, filter.context);
                filter.phases.discard(filter.cuda, filter.stream);
                filter.comparedPair.clear();
            }
#ifdef FRELIO_DIRECT
            if (filter.packed) {
                out.reset(filter.allocate(a.get(), core));
                filter.packOriginal(a.get(), out.get());
            } else
#endif
                out.reset(vs->copyFrame(a.get(), core));
        }
        if (!out) {
            filter.spatialCache.frames.clear();
            out.reset(filter.allocate(a.get(), core));
            filter.render(a.get(), interpolate ? b.get() : nullptr, phase, index, frame, out.get(), nullptr, n);
        }
        // Spatial-only processing inherits each source frame's timing.
        if (filter.ratioNum != filter.ratioDen)
            filter.setTiming(out.get(), a.get(), b.get(), phase, endPhase);
        if (duplicate) filter.noteReuse(filter.notedMotionReuse, "\nExact duplicate: skipped interpolation");
        if (cacheSpatial && n + 1 < filter.output.numFrames &&
            (filter.reuseDuplicates || anotherPhase))
            filter.spatialCache.remember(index, a.get(), out.get());
        else
            filter.spatialCache.frames.clear();
#ifdef FRELIO_DIRECT
        if (filter.packed) filter.publishOutput();
#endif
        return out.release();
    } catch (const std::exception &error) {
        std::string message = error.what();
#ifdef FRELIO_DIRECT
        if (filter.packed && filter.ready) {
            // packOriginal can fail after reservation and setTiming can
            // fail after a queued prediction. If the device is unhealthy,
            // do not reuse its allocations until the graph is rebuilt.
            bool drained = false;
            if (filter.cuda.cuCtxPushCurrent(filter.context) == CUDA_SUCCESS) {
                drained = filter.phases.drain(filter.cuda, filter.stream);
                CUcontext previous;
                filter.cuda.cuCtxPopCurrent(&previous);
            }
            filter.gpu.cancel();
            if (!drained && filter.startupError.empty()) {
                message += "; CUDA stream failed while reclaiming an output frame";
                filter.startupError = message;
            }
        }
#endif
        filter.heldSeen = 0; // Preserve the error log when this graph is destroyed.
        filter.writeStats("Native CUDA failed: " + message);
        vs->setFilterError(message.c_str(), frame);
        return nullptr;
    }
}

void VS_CC freeFilter(void *data, VSCore *, const VSAPI *) {
    delete static_cast<Filter *>(data);
}

void VS_CC create(const VSMap *in, VSMap *out, void *, VSCore *core, const VSAPI *vs) {
    try {
        auto filter = std::make_unique<Filter>(vs);
        filter->source = vs->mapGetNode(in, "clip", 0, nullptr);
        filter->input = filter->output = *vs->getVideoInfo(filter->source);
        const auto &info = filter->input;
        const auto &f = info.format;
        if (f.colorFamily != cfYUV || f.sampleType != stInteger ||
            (f.bitsPerSample != 8 && f.bitsPerSample != 10) ||
            f.subSamplingW != 1 || f.subSamplingH != 1 || info.width <= 0 || info.height <= 0 ||
            info.width % 2 || info.height % 2 || info.fpsNum <= 0 || info.fpsDen <= 0)
            throw std::runtime_error("libaji requires constant-size 8-bit or 10-bit YUV420 with a known source FPS");
        auto getText = [&](const char *key, int index = 0) {
            int error = 0;
            const char *value = vs->mapGetData(in, key, index, &error);
            return error ? std::string() : std::string(value);
        };
        filter->rifeCode = property(vs, in, "rife_code", 0);
        const int spatialCount = vs->mapNumElements(in, "upscale");
        if (spatialCount > 4)
            throw std::runtime_error("A native slot accepts up to four spatial models");
        for (int i = 0; i < spatialCount; ++i)
            filter->spatialModels.push_back(getText("upscale", i));
        filter->vfgPath = getText("vfg");
        const auto mode = property(vs, in, "vfg_mode", 1);
        if (mode < 0 || mode > 2)
            throw std::runtime_error("NVIDIA VFG mode must be Low (0), Medium (1) or High (2)");
        filter->vfgMode = static_cast<unsigned>(mode);
        const auto parallel = property(vs, in, "vfg_parallel", 0);
        if (parallel < 0 || parallel > 2)
            throw std::runtime_error("Invalid NVIDIA VFG parallel mode");
        filter->vfgParallel = static_cast<Filter::Parallel>(parallel);
        filter->reuseDuplicates = property(vs, in, "reuse_duplicates", 1) != 0;
        const auto ordinal = property(vs, in, "device", 0);
        if (ordinal < 0 || ordinal > std::numeric_limits<int>::max())
            throw std::runtime_error("Invalid CUDA device ordinal");
        filter->deviceOrdinal = static_cast<int>(ordinal);
        const bool motion = filter->rifeCode || !filter->vfgPath.empty();
        const auto radius = property(vs, in, "temporal_radius", 0);
        if (radius < 0 || radius > 3 * static_cast<int>(filter->spatialModels.size()) || (motion && radius))
            throw std::runtime_error("Invalid native temporal window");
        filter->temporalRadius = static_cast<int>(radius);
        if ((!motion && filter->spatialModels.empty()) || (filter->rifeCode && !filter->vfgPath.empty()))
            throw std::runtime_error("Choose one interpolation backend, spatial models, or both");
        const auto num = property(vs, in, "ratio_num", 1);
        const auto den = property(vs, in, "ratio_den", 1);
        if (den <= 0 || den > 1001 || num < den || num > 8 * den ||
            (motion ? num == den : num != den))
            throw std::runtime_error("Invalid interpolation FPS ratio");
        const auto frames = (static_cast<int64_t>(info.numFrames) * num + den / 2) / den;
        if (frames > std::numeric_limits<int>::max() ||
            info.fpsNum > std::numeric_limits<int64_t>::max() / num ||
            info.fpsDen > std::numeric_limits<int64_t>::max() / den)
            throw std::runtime_error("Clip is too long or its FPS cannot be multiplied");
        filter->ratioNum = static_cast<int>(num);
        filter->ratioDen = static_cast<int>(den);
        filter->output.numFrames = static_cast<int>(frames);
        filter->output.fpsNum *= num;
        filter->output.fpsDen *= den;
        const auto common = std::gcd(filter->output.fpsNum, filter->output.fpsDen);
        filter->output.fpsNum /= common;
        filter->output.fpsDen /= common;
        const auto scale = property(vs, in, "spatial_scale", filter->spatialModels.empty() ? 1 : 2);
        if (scale < 1 || scale > (1 << filter->spatialModels.size()) || (scale & (scale - 1)) ||
            info.width > std::numeric_limits<int>::max() / scale ||
            info.height > std::numeric_limits<int>::max() / scale)
            throw std::runtime_error("Invalid spatial output scale");
        filter->output.width *= static_cast<int>(scale);
        filter->output.height *= static_cast<int>(scale);
        filter->requestHeld = filter->reuseDuplicates && scale > 1 && !motion && !radius;
        filter->shareOutput = !motion && scale > 1 && property(vs, in, "share_output", 0);
        auto vi = filter->output;
        if (property(vs, in, "packed", 0)) {
#ifdef FRELIO_DIRECT
            if (!motion || !filter->spatialModels.empty() || vi.height > INT_MAX / 3 ||
                !vs->getVideoFormatByID(&filter->transport, f.bitsPerSample == 10 ? pfGray16 : pfGray8, core))
                throw std::runtime_error("Invalid terminal surface");
            filter->packed = true;
            vi.format = filter->transport;
            vi.height = vi.height * 3 / 2;
#else
            throw std::runtime_error("This build has no DirectShow GPU transport");
#endif
        }
        filter->library = getText("library");
        filter->config = getText("config");
        filter->models = getText("models");
        filter->rife = getText("rife");
        filter->stats = getText("stats");
        if ((!filter->vfgPath.empty() || filter->temporalRadius) && !property(vs, in, "probe", 0))
            filter->ensureOpen();
        const VSFilterDependency dependency{filter->source, rpGeneral};
        auto *node = vs->createVideoFilter2("LibAji", &vi, getFrame, freeFilter, fmParallelRequests,
                                           &dependency, 1, filter.get(), core);
        if (!node) throw std::runtime_error("Creating interpolation node failed");
#ifdef FRELIO_DIRECT
        if (filter->packed) vs->setCacheMode(node, cmForceDisable);
#endif
        filter.release();
        vs->mapConsumeNode(out, "clip", node, maReplace);
    } catch (const std::exception &error) {
        vs->mapSetError(out, error.what());
    }
}

} // namespace

VS_EXTERNAL_API(void) VapourSynthPluginInit2(VSPlugin *plugin, const VSPLUGINAPI *api) {
    api->configPlugin("org.frelio.libaji", "frelio_aji", "Frelio AnimeJaNai",
                      VS_MAKE_VERSION(1, 6), VAPOURSYNTH_API_VERSION, 0, plugin);
    api->registerFunction("VideoSuperRes", "clip:vnode;fallback:vnode;runtime:data;quality:int:opt;device:int:opt;stats:data:opt;reuse_duplicates:int:opt;",
                      "clip:vnode;", createVsr, nullptr, plugin);
    api->registerFunction("Native", "clip:vnode;library:data;config:data;models:data;rife:data;"
                          "upscale:data[]:opt;spatial_scale:int:opt;temporal_radius:int:opt;share_output:int:opt;packed:int:opt;rife_code:int:opt;vfg:data:opt;vfg_mode:int:opt;vfg_parallel:int:opt;device:int:opt;probe:int:opt;stats:data:opt;ratio_num:int:opt;ratio_den:int:opt;reuse_duplicates:int:opt;",
                          "clip:vnode;", create, nullptr, plugin);
}
