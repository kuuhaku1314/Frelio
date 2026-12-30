// One predicted output, always for the same two immutable inputs. No new
// VapourSynth requests. A seek or reordering invalidates the prediction.
struct PhaseQueue {
    CUevent downloaded = nullptr, computed = nullptr, uploaded = nullptr;
    CUstream copy = nullptr, worker = nullptr;
    decltype(&cuStreamWaitEvent) wait = nullptr;
    std::unique_ptr<NvidiaVideoEffect> second;
    // The loader owns only the second effect. VS calls are serialized, and
    // the filter joins the loader before releasing streams, DLLs or context.
    std::thread loader;
    std::atomic<bool> finished{false};
    std::unique_ptr<NvidiaVideoEffect> loading;
    std::string loadError;
    Surface spare;
    int pending = -1;
    bool onWorker = false;
    uint64_t submitted = 0, used = 0, secondaryUsed = 0;
    RetainedFrames pair;

    explicit PhaseQueue(const VSAPI *vs) : pair(vs) {}

    void finishLoad() {
        if (loader.joinable()) loader.join();
    }

    // Switch only at a fresh input pair. A predicted output still belongs
    // to the stream on which it was scheduled.
    bool activate() {
        if (!loader.joinable() || !finished.load(std::memory_order_acquire)) return false;
        finishLoad();
        second = std::move(loading);
        return true;
    }

    void open(Cuda &cuda, CUcontext context, CUdevice device, const Surface &target, bool split, bool dual, bool background,
              const std::string &runtime, unsigned mode, bool paired) {
        auto event = [&](CUevent *out) {
            check(cuda.cuEventCreate(out, CU_EVENT_DISABLE_TIMING), "Allocating interpolation fence");
        };
        event(&downloaded);
        if (!split && !dual) return;
        wait = cuda.library.bind<decltype(wait)>("cuStreamWaitEvent");
        spare.create(cuda, target.width, target.height, target.format, false);
        if (split) {
            event(&computed);
            check(cuda.cuStreamCreate(&copy, CU_STREAM_NON_BLOCKING), "Creating output stream");
        }
        if (dual) {
            event(&uploaded);
            check(cuda.cuStreamCreate(&worker, CU_STREAM_NON_BLOCKING), "Creating VFG worker stream");
            const int width = target.width, height = target.height;
            const bool tenBit = target.format == AJI_FMT_P010;
            auto load = [this, &cuda, runtime, device, width, height, tenBit, mode, paired] {
                auto effect = std::make_unique<NvidiaVideoEffect>(cuda, worker);
                effect->openVfg(std::filesystem::u8path(runtime), device, width, height, tenBit, mode, paired);
                return effect;
            };
            if (background) {
                loader = std::thread([this, &cuda, context, load] {
                    try {
                        CurrentContext current(cuda, context);
                        loading = load();
                    } catch (const std::exception &e) {
                        loadError = e.what();
                    } catch (...) {
                        loadError = "unknown NVIDIA error";
                    }
                    finished.store(true, std::memory_order_release);
                });
            } else {
                second = load();
            }
        }
    }

    bool drain(Cuda &cuda, CUstream stream) {
        bool ok = true;
        for (auto s : {stream, loader.joinable() ? CUstream{} : worker, copy}) {
            if (s && cuda.cuStreamSynchronize(s) != CUDA_SUCCESS) ok = false;
        }
        pending = -1;
        pair.clear();
        return ok;
    }

    // The caller has drained outstanding work and made the context current.
    void close(Cuda &cuda) {
        if (loader.joinable()) {
            finishLoad();
            cuda.cuStreamSynchronize(worker);
        }
        loading.reset();
        second.reset();
        for (auto *event : {&downloaded, &computed, &uploaded})
            if (*event) cuda.cuEventDestroy(std::exchange(*event, nullptr));
        for (auto *s : {&copy, &worker})
            if (*s) cuda.cuStreamDestroy(std::exchange(*s, nullptr));
        spare.release(cuda);
        spare = {};
    }

    void discard(Cuda &cuda, CUstream stream) {
        if (pending < 0) return;
        check(cuda.cuStreamSynchronize(onWorker ? worker : stream), "Discarding an interpolation after seek");
        pending = -1;
        pair.clear();
    }

    bool take(Cuda &cuda, CUstream stream, Surface &target, const VSFrame *a, const VSFrame *b, int n) {
        if (pending < 0) return false;
        const bool hit = n == pending && pair.first == a && pair.second == b;
        if (!hit) {
            discard(cuda, stream);
            return false;
        }
        ++used;
        if (onWorker) ++secondaryUsed;
        if (spare.device) {
            std::swap(spare.device, target.device);
        }
        pending = -1;
        pair.clear();
        return hit;
    }

    void shareInputs(Cuda &cuda, CUstream stream) {
        if (!second) return;
        check(cuda.cuEventRecord(uploaded, stream), "Recording upload");
        check(wait(worker, uploaded, 0), "Sharing input frames");
    }

    CUstream outputStream(Cuda &cuda, CUstream active, bool predict) {
        if (!predict || !copy) return active;
        check(cuda.cuEventRecord(computed, active), "Recording inference completion");
        check(wait(copy, computed, 0), "Ordering output after inference");
        return copy;
    }
};
