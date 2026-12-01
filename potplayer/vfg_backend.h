// Included after Surface in libaji_bridge.cpp. NvCVImage descriptors are allocated
// by the VFX runtime so the bridge does not depend on the SDK's struct layout.
struct NvCVImage;

class VideoFrameGeneration {
    using Effect = void *;
    using Status = int;
    static constexpr int rgba = 6, rgb10a2 = 13, u8 = 1, p32 = 11;
    static constexpr unsigned chunky = 0, cpu = 0, gpu = 1;
    static constexpr int blockWidth = 32, blockHeight = 8;

    struct Rgb {
        CUdeviceptr pixels = 0;
        NvCVImage *image = nullptr;
        int64_t id = -1;
    };

    struct Color {
        float kr, kb;
        float lumaOffset, lumaScale, chromaScale;
    };

    Cuda &cuda_;
    CUstream stream_;
    Library images_, effects_;
    CUmodule module_ = nullptr;
    CUfunction toRgb_ = nullptr, fromRgb_ = nullptr;
    Effect effect_ = nullptr;
    Rgb left_, right_, output_;
    int width_ = 0, height_ = 0, pitch_ = 0;
    bool tenBit_ = false;
    unsigned loadedMode_ = 1;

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
            throw std::runtime_error(std::string("NVIDIA VFG: ") + operation + " (" +
                                     (detail ? detail : "VFX error") + ", " + std::to_string(status) + ")");
        }
    }

    void makeImage(Rgb &image) {
        check(cuda_.cuMemAlloc(&image.pixels, static_cast<size_t>(pitch_) * sizeof(uint32_t) * height_),
              "Allocating an NVIDIA VFG RGB surface");
        const int format = tenBit_ ? rgb10a2 : rgba, type = tenBit_ ? p32 : u8;
        verify(createImage_(1, 1, format, type, chunky, cpu, 1, &image.image), "creating an image descriptor");
        deallocImage_(image.image);
        verify(initImage_(image.image, width_, height_, pitch_ * sizeof(uint32_t),
                          reinterpret_cast<void *>(image.pixels), format, type, chunky, gpu),
               "binding a CUDA image buffer");
    }

    void launch(CUfunction op, int width, int height, void **args) {
        check(cuda_.cuLaunchKernel(op, (width + blockWidth - 1) / blockWidth, (height + blockHeight - 1) / blockHeight,
                                   1, blockWidth, blockHeight, 1, 0, stream_, args, nullptr),
              "Converting the NVIDIA VFG frame on CUDA");
    }

    void convert(const Surface &input, Rgb &rgb, int64_t id, Color color, int siting) {
        if (rgb.id == id)
            return;
        CUdeviceptr y = input.device, uv = y + input.lumaSize();
        void *args[] = {&y, &uv, &rgb.pixels, &pitch_, &width_, &height_, &color, &siting};
        launch(toRgb_, width_, height_, args);
        rgb.id = id;
    }

public:
    VideoFrameGeneration(Cuda &cuda, CUstream stream) : cuda_(cuda), stream_(stream) {}

    // Filter destroys this backend with its CUDA context current and stream drained.
    ~VideoFrameGeneration() {
        if (effect_) destroyEffect_(effect_);
        for (auto *rgb : {&left_, &right_, &output_}) {
            if (rgb->image) destroyImage_(rgb->image);
            if (rgb->pixels) cuda_.cuMemFree(rgb->pixels);
        }
        if (module_) cuda_.cuModuleUnload(module_);
    }

    const char *modeName() const {
        static constexpr const char *names[] = {"Low", "Medium", "High"};
        return names[loadedMode_];
    }

    void open(const std::filesystem::path &runtime, CUdevice device, int width, int height, bool tenBit, unsigned mode) {
        int major = 0, minor = 0;
        check(cuda_.cuDeviceGetAttribute(&major, CU_DEVICE_ATTRIBUTE_COMPUTE_CAPABILITY_MAJOR, device),
              "Checking NVIDIA VFG GPU support");
        check(cuda_.cuDeviceGetAttribute(&minor, CU_DEVICE_ATTRIBUTE_COMPUTE_CAPABILITY_MINOR, device),
              "Checking NVIDIA VFG GPU support");
        if (!(major == 8 && minor == 9) && major != 12)
            throw std::runtime_error("NVIDIA VFG requires an RTX 40 or RTX 50 series GPU on Windows");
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

        width_ = width;
        height_ = height;
        pitch_ = (width + 7) / 8 * 8;
        tenBit_ = tenBit;
        for (auto *rgb : {&left_, &right_, &output_})
            makeImage(*rgb);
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
    }

    void interpolate(const Surface &a, int64_t aId, const Surface &b, int64_t bId, const Surface &out,
                     float time, int matrix, int range, int siting) {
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
        if (right_.id == aId || left_.id == bId)
            std::swap(left_, right_);
        convert(a, left_, aId, color, siting);
        convert(b, right_, bId, color, siting);
        verify(setImage_(effect_, "SrcImage0", left_.image), "binding the previous image");
        verify(setImage_(effect_, "SrcImage1", right_.image), "binding the next image");
        verify(setF32_(effect_, "Timestep", time), "setting the interpolation time");
        verify(runEffect_(effect_, 1), "generating the frame");
        CUdeviceptr y = out.device, uv = y + out.lumaSize();
        void *args[] = {&output_.pixels, &pitch_, &y, &uv, &width_, &height_, &color};
        launch(fromRgb_, width_ / 2, height_ / 2, args);
    }
};
