// Adjacent spatial and motion nodes still expose real VS frames to PlaneStats
// and the cut detector. Retaining their immutable planes lets the next node
// find the already converted device copy even across std.SetFrameProps.
class SurfaceCache {
    struct Slot {
        Surface image;
        const VSFrame *frame = nullptr;
        CUevent consumed = nullptr;
    };
    static inline std::mutex mutex;
    static inline std::vector<SurfaceCache *> producers;
    CUcontext context = nullptr;
    const VSAPI *api = nullptr;
    Slot slots[6]{};
    unsigned cursor = 0;
    bool publish = false, consume = false;
    decltype(&cuEventQuery) query = nullptr;
    decltype(&cuMemcpyDtoDAsync) transfer = nullptr;

    static bool sharesPlanes(const VSAPI *vs, const VSFrame *a, const VSFrame *b) {
        for (int p = 0; p < 3; ++p) {
            if (vs->getReadPtr(a, p) != vs->getReadPtr(b, p) || vs->getStride(a, p) != vs->getStride(b, p))
                return false;
        }
        return true;
    }

public:
    void open(Cuda &cuda, const VSAPI *vs, CUcontext ctx, const Surface &image, bool producer) {
        api = vs;
        context = ctx;
        if (!producer) {
            transfer = cuda.library.bind<decltype(transfer)>("cuMemcpyDtoDAsync_v2");
            consume = true;
            return;
        }
        query = cuda.library.bind<decltype(query)>("cuEventQuery");
        for (auto &slot : slots) {
            slot.image.create(cuda, image.width, image.height, image.format, false);
            check(cuda.cuEventCreate(&slot.consumed, CU_EVENT_DISABLE_TIMING), "Creating a surface fence");
        }
        std::scoped_lock guard(mutex);
        producers.push_back(this);
        publish = true;
    }

    // Losing the CUDA context must not leave a pointer to this producer
    // in another graph. Releasing VS references never requires a device.
    ~SurfaceCache() { detach(); }

    void detach() {
        if (publish) {
            std::scoped_lock guard(mutex);
            producers.erase(std::remove(producers.begin(), producers.end(), this), producers.end());
            publish = false;
        }
        consume = false;
        for (auto &slot : slots)
            if (slot.frame) api->freeFrame(std::exchange(slot.frame, nullptr));
    }

    void close(Cuda &cuda) {
        detach();
        for (auto &slot : slots) {
            if (slot.consumed) {
                cuda.cuEventSynchronize(slot.consumed);
                cuda.cuEventDestroy(slot.consumed);
            }
            slot.image.release(cuda);
            slot = {};
        }
    }

    // Called only after the producer's DMA and unpack have finished.
    void remember(Surface &image, const VSFrame *frame) {
        if (!publish) return;
        const VSFrame *old = nullptr;
        {
            std::scoped_lock guard(mutex);
            for (unsigned i = 0; i < std::size(slots); ++i) {
                auto &slot = slots[cursor++ % std::size(slots)];
                if (query(slot.consumed) != CUDA_SUCCESS) continue;
                std::swap(image.device, slot.image.device);
                old = slot.frame;
                slot.frame = api->addFrameRef(frame);
                break;
            }
        }
        if (old) api->freeFrame(old);
    }

    bool reuse(Cuda &cuda, CUstream stream, Surface &image, const VSFrame *frame) {
        if (!consume) return false;
        std::unique_lock guard(mutex);
        for (auto *source : producers) {
            if (source->context != context || source->api != api) continue;
            for (auto &slot : source->slots) {
                const auto &from = slot.image;
                if (!slot.frame || from.width != image.width || from.height != image.height ||
                    from.format != image.format || !sharesPlanes(api, slot.frame, frame)) continue;
                check(transfer(image.device, from.device, image.size(), stream), "Copying the cached upscale");
                // Single-use. The producer may release this slot only after the copy.
                if (cuda.cuEventRecord(slot.consumed, stream) != CUDA_SUCCESS)
                    check(cuda.cuStreamSynchronize(stream), "Completing the cached upscale copy");
                auto *old = std::exchange(slot.frame, nullptr);
                guard.unlock();
                api->freeFrame(old);
                return true;
            }
        }
        return false;
    }
};
