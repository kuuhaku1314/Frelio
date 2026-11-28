#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <cuda.h>
#include <VapourSynth4.h>
#include "aji.h"

#include <array>
#include <cstring>
#include <emmintrin.h>
#include <filesystem>
#include <fstream>
#include <limits>
#include <memory>
#include <numeric>
#include <stdexcept>
#include <string>

namespace {

class Library {
    HMODULE handle_ = nullptr;

public:
    ~Library() { if (handle_) FreeLibrary(handle_); }

    void open(const std::filesystem::path &path, DWORD flags) {
        handle_ = LoadLibraryExW(path.c_str(), nullptr, flags);
        if (!handle_)
            throw std::runtime_error("Loading " + path.u8string() + " failed: " +
                                     std::to_string(GetLastError()));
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
    X(cuDevicePrimaryCtxRetain, "cuDevicePrimaryCtxRetain") \
    X(cuDevicePrimaryCtxRelease, "cuDevicePrimaryCtxRelease_v2") \
    X(cuCtxPushCurrent, "cuCtxPushCurrent_v2") \
    X(cuCtxPopCurrent, "cuCtxPopCurrent_v2") \
    X(cuStreamCreate, "cuStreamCreate") \
    X(cuStreamDestroy, "cuStreamDestroy_v2") \
    X(cuStreamSynchronize, "cuStreamSynchronize") \
    X(cuMemAlloc, "cuMemAlloc_v2") \
    X(cuMemFree, "cuMemFree_v2") \
    X(cuMemAllocHost, "cuMemAllocHost_v2") \
    X(cuMemFreeHost, "cuMemFreeHost") \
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
    X(aji_last_error, "aji_last_error") \
    X(aji_destroy, "aji_destroy")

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

struct Aji {
    Library library;
    AJI_FUNCTIONS(DECLARE)

    void open(const std::string &path) {
        library.open(std::filesystem::u8path(path),
                     LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_DEFAULT_DIRS);
        AJI_FUNCTIONS(BIND)
    }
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
    for (int row = 0; row < surface.height; ++row)
        std::memcpy(surface.host + static_cast<size_t>(row) * w, y + row * ys, w);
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
    for (int row = 0; row < surface.height; ++row)
        std::memcpy(y + row * ys, surface.host + static_cast<size_t>(row) * w, w);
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

struct Upload {
    Surface image;
    const VSFrame *frame = nullptr;
    int64_t id = -1;
};

struct Filter {
    const VSAPI *vs;
    VSNode *source = nullptr;
    VSVideoInfo input{}, output{};
    int ratioNum = 1;
    int ratioDen = 1;
    std::string library, config, models, rife, rifeModel, upscale, stats;
    Cuda cuda;
    Aji aji;
    CUdevice device = 0;
    CUcontext context = nullptr;
    CUstream stream = nullptr;
    aji_ctx *session = nullptr;
    std::array<Upload, 4> uploads;
    size_t nextUpload = 0;
    int64_t nextId = 0;
    Surface midpoint, result;
    bool ready = false;
    std::string startupError;

    explicit Filter(const VSAPI *api) : vs(api) {}

    ~Filter() {
        for (const auto &upload : uploads)
            if (upload.frame) vs->freeFrame(upload.frame);
        if (source) vs->freeNode(source);
        if (!context)
            return;
        if (cuda.cuCtxPushCurrent(context) == CUDA_SUCCESS) {
            if (stream) cuda.cuStreamSynchronize(stream);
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

    void open() {
        cuda.open();
        aji.open(library);
        check(cuda.cuInit(0), "Initializing CUDA");
        check(cuda.cuDeviceGet(&device, 0), "Selecting CUDA device 0");
        check(cuda.cuDevicePrimaryCtxRetain(&context, device), "Retaining the CUDA context");
        CurrentContext current(cuda, context);
        check(cuda.cuStreamCreate(&stream, CU_STREAM_NON_BLOCKING), "Creating the inference stream");
        aji_create_params params{};
        params.api_version = AJI_API_VERSION;
        params.cuda_context = context;
        params.conf_path = config.c_str();
        params.model_dir = models.c_str();
        params.rife_model_dir = rife.c_str();
        params.slot = 1;
        params.async_build = 2; // Use native kernels and verify every stage before rendering.
        session = aji.aji_create(&params);
        if (!session)
            throw std::runtime_error("libaji rejected the configuration");
        int width = 0, height = 0;
        const double fps = static_cast<double>(input.fpsNum) / input.fpsDen;
        // A RIFE-only chain returns 0 because there is no spatial processing.
        if (aji.aji_configure(session, input.width, input.height, fps, &width, &height) < 0)
            throw std::runtime_error("Configuring libaji: " + lastError());
        int numerator = 0, denominator = 0;
        const bool hasRife = aji.aji_rife_factor(session, &numerator, &denominator) == 1;
        if (hasRife != !rifeModel.empty() || width != output.width || height != output.height ||
            (hasRife && (denominator <= 0 ||
             static_cast<int64_t>(numerator) * ratioDen != static_cast<int64_t>(denominator) * ratioNum ||
             (!upscale.empty() && aji.aji_rife_before_upscale(session) != 1))))
            throw std::runtime_error("Unexpected libaji output size or interpolation rate");
        const char *log = aji.aji_current_log(session);
        const std::string evidence = log ? log : "";
        for (const auto *model : {&rifeModel, &upscale})
            if (!model->empty() && evidence.find("Native kernels: " + *model + " (") == std::string::npos)
                throw std::runtime_error("Native CUDA kernel unavailable for " + *model);
        const int pixelFormat = input.format.bitsPerSample == 10 ? AJI_FMT_P010 : AJI_FMT_NV12;
        for (auto &upload : uploads)
            upload.image.create(cuda, input.width, input.height, pixelFormat, true);
        if (hasRife)
            midpoint.create(cuda, input.width, input.height, pixelFormat, upscale.empty());
        if (!upscale.empty())
            result.create(cuda, output.width, output.height, pixelFormat, true);
        writeStats(evidence);
        ready = true;
    }

    void writeStats(const std::string &text) const {
        if (!stats.empty()) {
            std::ofstream file(std::filesystem::u8path(stats), std::ios::trunc);
            file << text;
        }
    }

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

    Upload &upload(const VSFrame *frame, const Upload *keep = nullptr) {
        for (auto &entry : uploads)
            if (entry.frame == frame)
                return entry;
        if (&uploads[nextUpload] == keep)
            nextUpload = (nextUpload + 1) % uploads.size();
        auto &entry = uploads[nextUpload];
        nextUpload = (nextUpload + 1) % uploads.size();
        if (entry.image.format == AJI_FMT_P010)
            packP010(vs, frame, entry.image);
        else
            pack(vs, frame, entry.image);
        check(cuda.cuMemcpyHtoDAsync(entry.image.device, entry.image.host, entry.image.size(), stream),
              "Uploading source frame");
        if (entry.frame) vs->freeFrame(entry.frame);
        entry.frame = vs->addFrameRef(frame);
        entry.id = nextId++;
        return entry;
    }

    void render(const VSFrame *a, const VSFrame *b, double time, VSFrame *destination) {
        CurrentContext current(cuda, context);
        const auto *properties = vs->getFramePropertiesRO(a);
        const auto matrixValue = property(vs, properties, "_Matrix", 1);
        const int matrix = matrixValue == 9 ? AJI_MATRIX_BT2020 :
                           (matrixValue == 5 || matrixValue == 6 ? AJI_MATRIX_BT601 : AJI_MATRIX_BT709);
        const auto rangeValue = property(vs, properties, "_Range", -1);
        const bool fullRange = rangeValue >= 0 ? rangeValue == 1 : property(vs, properties, "_ColorRange", 1) == 0;
        const int range = fullRange ? AJI_RANGE_FULL : AJI_RANGE_LIMITED;
        const auto chroma = property(vs, properties, "_ChromaLocation", 0);
        const int siting = chroma == 1 ? AJI_SITING_CENTER :
                           (chroma == 2 ? AJI_SITING_TOPLEFT : AJI_SITING_LEFT);
        auto outputChroma = chroma;
        try {
            const auto &left = upload(a);
            CUdeviceptr download = left.image.device;
            auto work = left.image.describe(matrix, range, siting);
            if (b) {
                const auto &right = upload(b, &left);
                const auto next = right.image.describe(matrix, range, siting);
                const auto interpolated = midpoint.describe(matrix, range, AJI_SITING_LEFT);
                const int code = aji.aji_infer_rife_ids(session, &work, left.id, &next, right.id,
                                                       time, &interpolated, stream, 0);
                if (code == AJI_OK) {
                    work = interpolated;
                    download = midpoint.device;
                    outputChroma = 0;
                } else if (code != AJI_SCENE) {
                    throw std::runtime_error("RIFE: " + lastError());
                }
            }
            if (!upscale.empty()) {
                const auto out = result.describe(matrix, range, AJI_SITING_LEFT);
                if (aji.aji_infer(session, &work, &out, stream) != AJI_OK)
                    throw std::runtime_error("AnimeJaNai: " + lastError());
                download = result.device;
                outputChroma = 0;
            }
            auto &target = upscale.empty() ? midpoint : result;
            check(cuda.cuMemcpyDtoHAsync(target.host, download, target.size(), stream),
                  "Downloading output frame");
            check(cuda.cuStreamSynchronize(stream), "Completing the output frame");
            if (target.format == AJI_FMT_P010)
                unpackP010(vs, target, destination);
            else
                unpack(vs, target, destination);
        } catch (...) {
            cuda.cuStreamSynchronize(stream);
            throw;
        }
        vs->mapSetInt(vs->getFramePropertiesRW(destination), "_ChromaLocation", outputChroma, maReplace);
    }

    void setDuration(VSFrame *destination) const {
        auto *props = vs->getFramePropertiesRW(destination);
        vs->mapSetInt(props, "_DurationNum", output.fpsDen, maReplace);
        vs->mapSetInt(props, "_DurationDen", output.fpsNum, maReplace);
    }
};

const VSFrame *VS_CC getFrame(int n, int reason, void *data, void **, VSFrameContext *frame,
                             VSCore *core, const VSAPI *vs) {
    auto &filter = *static_cast<Filter *>(data);
    const int64_t position = static_cast<int64_t>(n) * filter.ratioDen;
    const int index = static_cast<int>(position / filter.ratioNum);
    const int phase = static_cast<int>(position % filter.ratioNum);
    const bool hasNext = phase && index + 1 < filter.input.numFrames;
    if (reason == arInitial) {
        vs->requestFrameFilter(index, filter.source, frame);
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
        const bool interpolate = hasNext &&
            property(vs, vs->getFramePropertiesRO(a.get()), "_SceneChangeNext", 0) != 1;
        std::unique_ptr<const VSFrame, decltype(free)> b(
            interpolate ? vs->getFrameFilter(index + 1, filter.source, frame) : nullptr, free);
        const bool copy = filter.upscale.empty() && !interpolate;
        std::unique_ptr<VSFrame, decltype(free)> out(copy ? vs->copyFrame(a.get(), core) :
            vs->newVideoFrame(&filter.output.format, filter.output.width, filter.output.height, a.get(), core), free);
        if (!copy)
            filter.render(a.get(), b.get(), static_cast<double>(phase) / filter.ratioNum, out.get());
        filter.setDuration(out.get());
        return out.release();
    } catch (const std::exception &error) {
        filter.writeStats(std::string("Native CUDA failed: ") + error.what());
        vs->setFilterError(error.what(), frame);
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
        auto getText = [&](const char *key) {
            int error = 0;
            const char *value = vs->mapGetData(in, key, 0, &error);
            return error ? std::string() : std::string(value);
        };
        filter->rifeModel = getText("rife_model");
        filter->upscale = getText("upscale");
        if (filter->rifeModel.empty() && filter->upscale.empty())
            throw std::runtime_error("libaji needs a RIFE or an upscale model");
        const auto num = property(vs, in, "ratio_num", 1);
        const auto den = property(vs, in, "ratio_den", 1);
        if (den <= 0 || den > 1001 || num < den || num > 8 * den ||
            (filter->rifeModel.empty() ? num != den : num == den))
            throw std::runtime_error("Invalid RIFE fps ratio");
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
        if (!filter->upscale.empty()) {
            filter->output.width *= 2;
            filter->output.height *= 2;
        }
        filter->library = getText("library");
        filter->config = getText("config");
        filter->models = getText("models");
        filter->rife = getText("rife");
        filter->stats = getText("stats");
        const VSFilterDependency dependency{filter->source, rpGeneral};
        vs->createVideoFilter(out, "LibAji", &filter->output, getFrame, freeFilter, fmParallelRequests,
                              &dependency, 1, filter.get(), core);
        filter.release();
    } catch (const std::exception &error) {
        vs->mapSetError(out, error.what());
    }
}

} // namespace

VS_EXTERNAL_API(void) VapourSynthPluginInit2(VSPlugin *plugin, const VSPLUGINAPI *api) {
    api->configPlugin("org.frelio.libaji", "frelio_aji", "Frelio AnimeJaNai",
                      VS_MAKE_VERSION(1, 1), VAPOURSYNTH_API_VERSION, 0, plugin);
    api->registerFunction("Native", "clip:vnode;library:data;config:data;models:data;rife:data;"
                          "upscale:data:opt;rife_model:data:opt;stats:data:opt;ratio_num:int:opt;ratio_den:int:opt;",
                          "clip:vnode;", create, nullptr, plugin);
}
