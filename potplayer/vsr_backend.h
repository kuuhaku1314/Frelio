// Included after the CUDA and VapourSynth frame helpers in libaji_bridge.cpp.
struct VsrMode {
    unsigned id;
    int scale;
    std::string name;
};

VsrMode vsrMode(int64_t id) {
    if (id == 21) return {21, 2, "Streaming Medium"};
    if (id == 23) return {23, 2, "Streaming Ultra"};
    static constexpr struct { int first, scale; const char *prefix; } families[] = {
        {1, 2, ""}, {8, 1, "Denoise "}, {12, 1, "Deblur "}, {16, 2, "High Bitrate "},
    };
    static constexpr const char *levels[] = {"Low", "Medium", "High", "Ultra"};
    for (const auto &family : families) {
        if (id >= family.first && id < family.first + 4)
            return {static_cast<unsigned>(id), family.scale, std::string(family.prefix) + levels[id - family.first]};
    }
    throw std::runtime_error("Unsupported NVIDIA VSR mode");
}

struct VsrConfig {
    std::filesystem::path runtime;
    int device, width, height, bits;
    VsrMode mode;

    bool operator==(const VsrConfig &other) const {
        return runtime == other.runtime && device == other.device && width == other.width &&
               height == other.height && bits == other.bits && mode.id == other.mode.id;
    }
};

enum class VsrState { loading, ready, failed };

// This object owns no VS node, core or frame. It can finish loading after a graph closes.
struct VsrSession {
    const VsrConfig config;
    const uint64_t id;
    std::atomic<VsrState> state{VsrState::loading};
    std::string error, gpu;
    Cuda cuda;
    CUdevice device{};
    CUcontext context{};
    std::unique_ptr<NvidiaVideoEffect> effect;
    Surface input, output;
    std::mutex renderMutex;
    int64_t nextId = 0;

    VsrSession(const VsrConfig &c, uint64_t serial) : config(c), id(serial) {}

    ~VsrSession() {
        if (!context) return;
        if (cuda.cuCtxPushCurrent(context) == CUDA_SUCCESS) {
            cuda.cuStreamSynchronize(nullptr);
            effect.reset();
            input.release(cuda);
            output.release(cuda);
            CUcontext previous;
            cuda.cuCtxPopCurrent(&previous);
        }
        cuda.cuDevicePrimaryCtxRelease(device);
    }

    void load() {
        cuda.open();
        check(cuda.cuInit(0), "Initializing CUDA for VSR");
        check(cuda.cuDeviceGet(&device, config.device), "Selecting the VSR GPU");
        if (config.mode.id == 21 || config.mode.id == 23) {
            int major = 0;
            check(cuda.cuDeviceGetAttribute(&major, CU_DEVICE_ATTRIBUTE_COMPUTE_CAPABILITY_MAJOR, device),
                  "Checking NVIDIA VSR Streaming GPU support");
            if (major < 8) throw std::runtime_error("NVIDIA VSR Streaming requires an Ampere or newer GPU");
        }
        char name[256]{};
        check(cuda.cuDeviceGetName(name, sizeof(name), device), "Reading the VSR GPU name");
        gpu = name;
        check(cuda.cuDevicePrimaryCtxRetain(&context, device), "Retaining the VSR CUDA context");
        CurrentContext current(cuda, context);
        const bool tenBit = config.bits == 10;
        const int fmt = tenBit ? AJI_FMT_P010 : AJI_FMT_NV12;
        input.create(cuda, config.width, config.height, fmt, true);
        output.create(cuda, config.width * config.mode.scale, config.height * config.mode.scale, fmt, true);
        effect = std::make_unique<NvidiaVideoEffect>(cuda, nullptr);
        effect->openVsr(config.runtime, input, output, config.mode.id);
    }

    void render(const VSAPI *vs, const VSFrame *source, VSFrame *destination) {
        std::lock_guard lock(renderMutex);
        CurrentContext current(cuda, context);
        const auto color = frameColor(vs, source);
        if (config.bits == 10) packP010(vs, source, input);
        else pack(vs, source, input);
        try {
            check(cuda.cuMemcpyHtoDAsync(input.device, input.host, input.size(), nullptr), "Uploading the VSR frame");
            effect->runVsr(input, nextId++, output, color.matrix, color.range, static_cast<int>(color.chroma));
            check(cuda.cuMemcpyDtoHAsync(output.host, output.device, output.size(), nullptr), "Downloading the VSR frame");
            check(cuda.cuStreamSynchronize(nullptr), "Completing VSR");
        } catch (...) {
            cuda.cuStreamSynchronize(nullptr);
            throw;
        }
        if (config.bits == 10) unpackP010(vs, output, destination);
        else unpack(vs, output, destination);
        // The RGB-to-420 kernel averages each 2x2 pixel block.
        vs->mapSetInt(vs->getFramePropertiesRW(destination), "_ChromaLocation", 1, maReplace);
    }
};

struct VsrWork {
    std::weak_ptr<VsrSession> session;
    std::shared_ptr<VsrSession> handoff;
    HMODULE module{};
    explicit VsrWork(const std::shared_ptr<VsrSession> &s) : session(s) {
        static const char address = 0;
        if (!GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS,
                                reinterpret_cast<LPCWSTR>(&address), &module))
            throw std::runtime_error("Cannot keep the VSR plugin loaded during initialization");
    }
    ~VsrWork() { if (module) FreeLibrary(module); }
    void releaseAfterCallback(PTP_CALLBACK_INSTANCE instance) {
        FreeLibraryWhenCallbackReturns(instance, std::exchange(module, nullptr));
    }
};

void CALLBACK loadVsr(PTP_CALLBACK_INSTANCE instance, void *data) {
    std::unique_ptr<VsrWork> work(static_cast<VsrWork *>(data));
    work->releaseAfterCallback(instance);
    // Only one SDK initialization at a time. Drop queued work if its graph already closed.
    static std::mutex loadMutex;
    std::lock_guard lock(loadMutex);
    auto session = work->session.lock();
    if (!session) return;
    auto &s = *session;
    try {
        s.load();
        s.state.store(VsrState::ready);
    } catch (const std::exception &e) {
        s.error = e.what();
        s.state.store(VsrState::failed);
    }
}

std::shared_ptr<VsrSession> acquireVsr(const VsrConfig &config) {
    static std::mutex registryMutex;
    static std::vector<std::weak_ptr<VsrSession>> sessions;
    static uint64_t serial = 0;
    std::lock_guard lock(registryMutex);
    sessions.erase(std::remove_if(sessions.begin(), sessions.end(), [](const auto &s) { return s.expired(); }),
                   sessions.end());
    for (const auto &entry : sessions) {
        auto s = entry.lock();
        if (s && s->config == config) return s;
    }
    auto s = std::make_shared<VsrSession>(config, ++serial);
    sessions.emplace_back(s);
    auto work = std::make_unique<VsrWork>(s);
    if (!TrySubmitThreadpoolCallback(loadVsr, work.get(), nullptr))
        throw std::runtime_error("Could not start background VSR initialization");
    work.release();
    return s;
}

void CALLBACK expireVsr(PTP_CALLBACK_INSTANCE instance, void *data, PTP_TIMER timer) {
    std::unique_ptr<VsrWork> work(static_cast<VsrWork *>(data));
    work->releaseAfterCallback(instance);
    CloseThreadpoolTimer(timer);
}

void retainVsrForSeek(const std::shared_ptr<VsrSession> &s) {
    // DirectShow destroys the script on a seek. Hand an already loaded effect to its
    // replacement graph briefly, then release the last reference even if playback stopped.
    auto work = std::make_unique<VsrWork>(s);
    PTP_TIMER timer = CreateThreadpoolTimer(expireVsr, work.get(), nullptr);
    if (!timer) return;
    work->handoff = s;
    LARGE_INTEGER delay;
    delay.QuadPart = -3 * 10'000'000LL;
    FILETIME due{delay.LowPart, static_cast<DWORD>(delay.HighPart)};
    work.release();
    SetThreadpoolTimer(timer, &due, 0, 0);
}

struct VsrNode {
    const VSAPI *vs;
    VSNode *source = nullptr, *fallback = nullptr;
    VSVideoInfo output{};
    VsrConfig config{};
    std::string stats, error, lastStatus;
    std::shared_ptr<VsrSession> session;
    std::atomic<bool> useModel{false};
    bool confirmed = false;
    bool reuseDuplicates = true;
    SpatialFrameCache spatialCache;
    bool notedReuse = false;

    explicit VsrNode(const VSAPI *api) : vs(api), spatialCache(api) {}
    ~VsrNode() {
        if (session && session->state.load() == VsrState::ready && error.empty()) {
            try { retainVsrForSeek(session); } catch (...) { /* Optional seek handoff. */ }
        }
        if (source) vs->freeNode(source);
        if (fallback) vs->freeNode(fallback);
    }
    void publish(const std::string &message) {
        if (stats.empty() || message == lastStatus) return;
        std::ofstream file(std::filesystem::u8path(stats), std::ios::trunc);
        file << message;
        if (session) file << "\nVSR session: " << session->id;
        lastStatus = message;
    }
    void publishFallback() {
        const auto message = error.empty() ? "Loading NVIDIA VSR " + config.mode.name : "Native CUDA failed: " + error;
        publish(message + "\nFallback output: " + std::to_string(output.width) + "x" + std::to_string(output.height));
    }
};

const VSFrame *VS_CC getVsrFrame(int n, int reason, void *data, void **frameData, VSFrameContext *frame,
                                 VSCore *core, const VSAPI *vs) {
    auto &node = *static_cast<VsrNode *>(data);
    if (reason == arInitial) {
        // A 1x restoration node uses the source itself as its fallback.
        auto *request = node.useModel.load() ? &node.source : &node.fallback;
        *frameData = request;
        vs->requestFrameFilter(n, *request, frame);
        return nullptr;
    }
    if (reason != arAllFramesReady) return nullptr;
    if (*frameData == &node.fallback) {
        try {
            if (!node.session && node.error.empty()) node.session = acquireVsr(node.config);
            if (node.session) {
                const auto state = node.session->state.load();
                if (state == VsrState::failed) node.error = node.session->error;
                node.useModel.store(state == VsrState::ready && node.error.empty());
            }
        } catch (const std::exception &e) { node.error = e.what(); }
        const auto *out = vs->getFrameFilter(n, node.fallback, frame);
        if (out && (!node.confirmed || !node.error.empty())) node.publishFallback();
        return out;
    }
    const auto free = [vs](const VSFrame *f) { vs->freeFrame(f); };
    std::unique_ptr<const VSFrame, decltype(free)> src(vs->getFrameFilter(n, node.source, frame), free);
    if (node.error.empty()) {
        try {
            if (node.reuseDuplicates) {
                if (auto *cached = node.spatialCache.reuse(n, src.get(), true, core)) {
                    node.spatialCache.remember(n, src.get(), cached);
                    if (!node.notedReuse) {
                        node.publish(node.lastStatus + "\nExact duplicate: reused spatial output");
                        node.notedReuse = true;
                    }
                    return cached;
                }
                node.spatialCache.frames.clear();
            }
            std::unique_ptr<VSFrame, decltype(free)> out(vs->newVideoFrame(&node.output.format,
                node.output.width, node.output.height, src.get(), core), free);
            node.session->render(vs, src.get(), out.get());
            if (!node.confirmed) {
                node.publish("GPU: " + node.session->gpu + "\nNative kernels: nvidia_vsr (NVIDIA VFX SDK, " +
                    node.config.mode.name +
                    (node.config.bits == 10 ? ", RGB10A2)\n" : ", RGBA8)\n") + "New Video Resolution: " +
                    std::to_string(node.output.width) + "x" + std::to_string(node.output.height) +
                    "\nVSR mode: " + std::to_string(node.config.mode.id));
                node.confirmed = true;
            }
            if (node.reuseDuplicates) node.spatialCache.remember(n, src.get(), out.get());
            return out.release();
        } catch (const std::exception &e) {
            node.error = e.what();
            node.useModel.store(false);
        }
    }
    // A runtime error still has to deliver this very frame to DirectShow.
    if (node.config.mode.scale == 1) {
        node.publishFallback();
        return src.release();
    }
    *frameData = &node.fallback;
    vs->requestFrameFilter(n, node.fallback, frame);
    return nullptr;
}

void VS_CC createVsr(const VSMap *in, VSMap *out, void *, VSCore *core, const VSAPI *vs) {
    try {
        auto n = std::make_unique<VsrNode>(vs);
        n->reuseDuplicates = property(vs, in, "reuse_duplicates", 1) != 0;
        n->source = vs->mapGetNode(in, "clip", 0, nullptr);
        n->fallback = vs->mapGetNode(in, "fallback", 0, nullptr);
        const auto &source = *vs->getVideoInfo(n->source);
        n->output = *vs->getVideoInfo(n->fallback);
        const auto &f = source.format;
        const auto mode = vsrMode(property(vs, in, "quality", 3));
        const auto device = property(vs, in, "device", 0);
        if (device < 0 || device > INT_MAX) throw std::runtime_error("Invalid VSR CUDA device");
        if (source.width <= 0 || source.height <= 0 || (source.width % 2) || (source.height % 2) ||
            f.colorFamily != cfYUV || f.sampleType != stInteger || (f.bitsPerSample != 8 && f.bitsPerSample != 10) ||
            f.subSamplingW != 1 || f.subSamplingH != 1 || int64_t(source.width) * source.height > INT_MAX / 4)
            throw std::runtime_error("VSR requires constant-size even 8-bit or 10-bit YUV420 input");
        const auto &b = n->output;
        if (b.width != source.width * mode.scale || b.height != source.height * mode.scale || b.fpsNum != source.fpsNum ||
            b.fpsDen != source.fpsDen || b.numFrames != source.numFrames || b.format.colorFamily != f.colorFamily ||
            b.format.sampleType != f.sampleType || b.format.bitsPerSample != f.bitsPerSample ||
            b.format.subSamplingW != f.subSamplingW || b.format.subSamplingH != f.subSamplingH)
            throw std::runtime_error("VSR fallback must match the mode's output size, format and timing");
        if (mode.scale == 1 && n->fallback != n->source)
            throw std::runtime_error("VSR restoration requires the source clip as fallback");
        n->config = {std::filesystem::u8path(vs->mapGetData(in, "runtime", 0, nullptr)),
                     static_cast<int>(device), source.width, source.height, f.bitsPerSample, mode};
        if (auto *stats = vs->mapGetData(in, "stats", 0, nullptr)) n->stats = stats;
        const VSFilterDependency deps[] = {{n->source, rpStrictSpatial}, {n->fallback, rpStrictSpatial}};
        vs->createVideoFilter(out, "VideoSuperRes", &n->output, getVsrFrame,
            [](void *data, VSCore *, const VSAPI *) { delete static_cast<VsrNode *>(data); },
            fmParallelRequests, deps, n->source == n->fallback ? 1 : 2, n.get(), core);
        n.release();
    } catch (const std::exception &e) { vs->mapSetError(out, e.what()); }
}
