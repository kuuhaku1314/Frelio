// Included after Surface in libaji_bridge.cpp. NvCVImage descriptors are allocated
// by the VFX runtime so the bridge does not depend on the SDK's struct layout.
struct NvCVImage;
#include "vfg_graph.h"

class NvidiaVideoEffect {
    using Effect = void *;
    using Status = int;
    static constexpr int rgba = 6, rgb10a2 = 13, u8 = 1, p32 = 11;
    static constexpr unsigned chunky = 0, cpu = 0, gpu = 1;
    static constexpr int blockWidth = 32, blockHeight = 8;

    struct Rgb {
        CUdeviceptr pixels = 0;
        NvCVImage *image = nullptr;
        int64_t id = -1;
        int matrix = 0, range = 0, siting = 0;
        int width = 0, height = 0, pitch = 0;
    };

    struct Color {
        float kr, kb;
        float lumaOffset, lumaScale, chromaScale;
    };

    Cuda &cuda_;
    CUstream stream_;
    Library images_, effects_, ngxRuntime_, ngxVsr_, vsrFeature_;
    CUmodule module_ = nullptr;
    CUfunction toRgb_ = nullptr, fromRgb_ = nullptr;
    Effect effect_ = nullptr;
    Rgb left_, right_, output_;
    bool tenBit_ = false;
    unsigned loadedMode_ = 1;
    VfgGraphs graphs_;

    Status (*createImage_)(unsigned, unsigned, int, int, unsigned, unsigned, unsigned, NvCVImage **) = nullptr;
    void (*deallocImage_)(NvCVImage *) = nullptr;
    void (*destroyImage_)(NvCVImage *) = nullptr;
    Status (*initImage_)(NvCVImage *, unsigned, unsigned, int, void *, int, int, unsigned, unsigned) = nullptr;
    const char *(*errorString_)(Status) = nullptr;
    Status (*createEffect_)(const char *, Effect *) = nullptr;
    void (*destroyEffect_)(Effect) = nullptr;
    Status (*setStream_)(Effect, const char *, CUstream) = nullptr;
    Status (*setU32_)(Effect, const char *, unsigned) = nullptr;
    Status (*getU32_)(Effect, const char *, unsigned *) = nullptr;
    Status (*setF32_)(Effect, const char *, float) = nullptr;
    Status (*setImage_)(Effect, const char *, NvCVImage *) = nullptr;
    Status (*loadEffect_)(Effect) = nullptr;
    Status (*runEffect_)(Effect, int) = nullptr;

    void verify(Status status, const char *operation) const {
        if (status != 0) {
            const char *detail = errorString_ ? errorString_(status) : nullptr;
            throw std::runtime_error(std::string("NVIDIA VFX: ") + operation + " (" +
                                     (detail ? detail : "VFX error") + ", " + std::to_string(status) + ")");
        }
    }

    void makeImage(Rgb &image, int width, int height) {
        image.width = width;
        image.height = height;
        image.pitch = (width + 7) / 8 * 8;
        check(cuda_.cuMemAlloc(&image.pixels, static_cast<size_t>(image.pitch) * sizeof(uint32_t) * height),
              "Allocating an NVIDIA VFX RGB surface");
        const int format = tenBit_ ? rgb10a2 : rgba, type = tenBit_ ? p32 : u8;
        verify(createImage_(1, 1, format, type, chunky, cpu, 1, &image.image), "creating an image descriptor");
        deallocImage_(image.image);
        verify(initImage_(image.image, width, height, image.pitch * sizeof(uint32_t),
                          reinterpret_cast<void *>(image.pixels), format, type, chunky, gpu),
               "binding a CUDA image buffer");
    }

    void launch(CUfunction op, int width, int height, void **args) {
        check(cuda_.cuLaunchKernel(op, (width + blockWidth - 1) / blockWidth, (height + blockHeight - 1) / blockHeight,
                                   1, blockWidth, blockHeight, 1, 0, stream_, args, nullptr),
              "Converting the NVIDIA VFX frame on CUDA");
    }

    void convert(const Surface &input, Rgb &rgb, int64_t id, int matrix, int range, int siting) {
        if (id >= 0 && rgb.id == id && rgb.matrix == matrix && rgb.range == range && rgb.siting == siting)
            return;
        auto color = colorParams(matrix, range);
        CUdeviceptr y = input.device, uv = y + input.lumaSize();
        void *args[] = {&y, &uv, &rgb.pixels, &rgb.pitch, &rgb.width, &rgb.height, &color, &siting};
        launch(toRgb_, rgb.width, rgb.height, args);
        rgb.id = id;
        rgb.matrix = matrix;
        rgb.range = range;
        rgb.siting = siting;
    }

public:
    NvidiaVideoEffect(Cuda &cuda, CUstream stream) : cuda_(cuda), stream_(stream) {}

    // Filter destroys this backend with its CUDA context current and stream drained.
    ~NvidiaVideoEffect() {
        graphs_.clear();
        if (effect_) destroyEffect_(effect_);
        for (auto *rgb : {&left_, &right_, &output_}) {
            if (rgb->image) destroyImage_(rgb->image);
            if (rgb->pixels) cuda_.cuMemFree(rgb->pixels);
        }
        if (module_) cuda_.cuModuleUnload(module_);
    }

    const char *vfgModeName() const {
        static constexpr const char *names[] = {"Low", "Medium", "High"};
        return names[loadedMode_];
    }

    const char *vfgGraphStatus() const { return graphs_.status(); }

private:
    void openRuntime(const std::filesystem::path &runtime, bool tenBit) {
        tenBit_ = tenBit;
        const auto bin = runtime / L"libs";
        const auto flags = LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_DEFAULT_DIRS;
        images_.open(bin / L"NVCVImage.dll", flags);
        effects_.open(bin / L"NVVideoEffects.dll", flags);
        createImage_ = images_.bind<decltype(createImage_)>("NvCVImage_Create");
        deallocImage_ = images_.bind<decltype(deallocImage_)>("NvCVImage_Dealloc");
        destroyImage_ = images_.bind<decltype(destroyImage_)>("NvCVImage_Destroy");
        initImage_ = images_.bind<decltype(initImage_)>("NvCVImage_Init");
        errorString_ = images_.bind<decltype(errorString_)>("NvCV_GetErrorStringFromCode");
        createEffect_ = effects_.bind<decltype(createEffect_)>("NvVFX_CreateEffect");
        destroyEffect_ = effects_.bind<decltype(destroyEffect_)>("NvVFX_DestroyEffect");
        setStream_ = effects_.bind<decltype(setStream_)>("NvVFX_SetCudaStream");
        setU32_ = effects_.bind<decltype(setU32_)>("NvVFX_SetU32");
        getU32_ = effects_.bind<decltype(getU32_)>("NvVFX_GetU32");
        setF32_ = effects_.bind<decltype(setF32_)>("NvVFX_SetF32");
        setImage_ = effects_.bind<decltype(setImage_)>("NvVFX_SetImage");
        loadEffect_ = effects_.bind<decltype(loadEffect_)>("NvVFX_Load");
        runEffect_ = effects_.bind<decltype(runEffect_)>("NvVFX_Run");

        // Read the fat binary ourselves to support non-ASCII installation paths.
        std::ifstream file(runtime / L"frelio-vfg-color.fatbin", std::ios::binary);
        const std::string kernel(std::istreambuf_iterator<char>{file}, {});
        if (kernel.empty())
            throw std::runtime_error("Missing Frelio NVIDIA VFG color kernels");
        check(cuda_.cuModuleLoadData(&module_, kernel.data()), "Loading the NVIDIA VFG CUDA color kernels");
        check(cuda_.cuModuleGetFunction(&toRgb_, module_, tenBit ? "p010ToRgb10" : "nv12ToRgba"), "Loading YUV to RGB");
        check(cuda_.cuModuleGetFunction(&fromRgb_, module_, tenBit ? "rgb10ToP010" : "rgbaToNv12"), "Loading RGB to YUV");

    }

public:
    void openVfg(const std::filesystem::path &runtime, CUdevice device, int width, int height, bool tenBit, unsigned mode, bool paired) {
        int major = 0, minor = 0;
        check(cuda_.cuDeviceGetAttribute(&major, CU_DEVICE_ATTRIBUTE_COMPUTE_CAPABILITY_MAJOR, device),
              "Checking NVIDIA VFG GPU support");
        check(cuda_.cuDeviceGetAttribute(&minor, CU_DEVICE_ATTRIBUTE_COMPUTE_CAPABILITY_MINOR, device),
              "Checking NVIDIA VFG GPU support");
        if (!(major == 8 && minor == 9) && major != 12)
            throw std::runtime_error("NVIDIA VFG requires an RTX 40 or RTX 50 series GPU on Windows");
        openRuntime(runtime, tenBit);
        for (auto *rgb : {&left_, &right_, &output_})
            makeImage(*rgb, width, height);
        verify(createEffect_("VideoFrameGeneration", &effect_), "creating the effect");
        verify(setStream_(effect_, "CudaStream", stream_), "binding the CUDA stream");
        verify(setU32_(effect_, "InputWidth", width), "setting the input width");
        verify(setU32_(effect_, "InputHeight", height), "setting the input height");
        verify(setU32_(effect_, "Mode", mode), "selecting the VFG model mode");
        verify(setU32_(effect_, "AutomaticShotChangeDetectionEnabled", 0), "selecting Frelio's cut detector");
        verify(loadEffect_(effect_), "loading the model");
        verify(getU32_(effect_, "Mode", &loadedMode_), "reading the loaded VFG model mode");
        if (loadedMode_ != mode)
            throw std::runtime_error("NVIDIA VFG loaded a different model mode");
        verify(setImage_(effect_, "DstImage0", output_.image), "binding the output image");
        verify(setU32_(effect_, "FrameMultiplier", 0), "selecting explicit timesteps");
        graphs_.open(cuda_.library, paired);
    }

    void openVsr(const std::filesystem::path &runtime, const Surface &input, const Surface &output, unsigned mode) {
        openRuntime(runtime, input.format == AJI_FMT_P010);
        const auto bin = runtime / L"libs";
        const auto flags = LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_DEFAULT_DIRS;
        ngxRuntime_.open(bin / L"nvngxruntime.dll", flags);
        ngxVsr_.open(bin / L"nvngx_vsr.dll", flags);
        vsrFeature_.open(bin / L"nvVFXVideoSuperRes.dll", flags);
        makeImage(left_, input.width, input.height);
        makeImage(output_, output.width, output.height);
        verify(createEffect_("VideoSuperRes", &effect_), "creating the VSR effect");
        verify(setU32_(effect_, "ImageEncodingMode", tenBit_ ? 1 : 0), "selecting the VSR input encoding");
        verify(setImage_(effect_, "SrcImage0", left_.image), "binding the VSR source image");
        verify(setImage_(effect_, "DstImage0", output_.image), "binding the VSR output image");
        verify(setStream_(effect_, "CudaStream", nullptr), "binding the default CUDA stream");
        verify(setU32_(effect_, "QualityLevel", mode), "selecting the VSR mode");
        verify(setF32_(effect_, "Strength", 1.0f), "selecting VSR strength");
        verify(loadEffect_(effect_), "loading the VSR model");
        verify(getU32_(effect_, "QualityLevel", &loadedMode_), "reading the loaded VSR mode");
        if (loadedMode_ != mode)
            throw std::runtime_error("NVIDIA VSR loaded a different mode");
    }

private:
    Color colorParams(int matrix, int range) const {
        const float factor = tenBit_ ? 4.0f : 1.0f;
        const float maximum = tenBit_ ? 1023.0f : 255.0f;
        const bool full = range == AJI_RANGE_FULL;
        Color color = {0.2126f, 0.0722f, full ? 0.0f : 16 * factor,
                       full ? maximum : 219 * factor, full ? maximum : 224 * factor};
        if (matrix == AJI_MATRIX_BT2020) {
            color.kr = 0.2627f;
            color.kb = 0.0593f;
        } else if (matrix == AJI_MATRIX_BT601) {
            color.kr = 0.2990f;
            color.kb = 0.1140f;
        }
        return color;
    }

    void writeYuv(const Surface &out, Color color) {
        CUdeviceptr y = out.device, uv = y + out.lumaSize();
        void *args[] = {&output_.pixels, &output_.pitch, &y, &uv, &output_.width, &output_.height, &color};
        launch(fromRgb_, output_.width / 2, output_.height / 2, args);
    }

public:
    void interpolate(const Surface &a, int64_t aId, const Surface &b, int64_t bId, const Surface &out,
                     float time, int matrix, int range, int siting) {
        if (aId != bId && ((aId >= 0 && right_.id == aId) || (bId >= 0 && left_.id == bId)))
            std::swap(left_, right_);
        convert(a, left_, aId, matrix, range, siting);
        convert(b, right_, bId, matrix, range, siting);
        verify(setImage_(effect_, "SrcImage0", left_.image), "binding the previous image");
        verify(setImage_(effect_, "SrcImage1", right_.image), "binding the next image");
        verify(setF32_(effect_, "Timestep", time), "setting the interpolation time");
        const auto run = [&]() noexcept { return runEffect_(effect_, 1); };
        if (!graphs_.submit(stream_, left_.pixels, right_.pixels, output_.pixels, time, run))
            verify(run(), "generating the frame");
        writeYuv(out, colorParams(matrix, range));
    }

    void runVsr(const Surface &input, int64_t id, const Surface &out, int matrix, int range, int siting) {
        convert(input, left_, id, matrix, range, siting);
        // On the tested SDK, a nonblocking custom stream can return the preceding VSR frame.
        check(cuda_.cuStreamSynchronize(nullptr), "Completing the VSR input conversion");
        verify(runEffect_(effect_, 0), "processing the current VSR frame"); // Synchronous SDK call.
        writeYuv(out, colorParams(matrix, range));
    }
};
