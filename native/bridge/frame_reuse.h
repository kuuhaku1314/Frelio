// Included in the native bridge. All callers have constant-size, planar YUV420 clips.
bool samePictureProperties(const VSAPI *vs, const VSFrame *a, const VSFrame *b) {
    const auto *ap = vs->getFramePropertiesRO(a), *bp = vs->getFramePropertiesRO(b);
    for (const char *key : {"_Matrix", "_Range", "_ColorRange", "_ChromaLocation", "_Transfer",
                            "_Primaries", "_FieldBased", "_Field", "_SARNum", "_SARDen"}) {
        if (property(vs, ap, key, -1) != property(vs, bp, key, -1)) return false;
    }
    return true;
}

bool samePixels(const VSAPI *vs, const VSFrame *a, const VSFrame *b) {
    if (a == b) return true;
    const auto &format = *vs->getVideoFrameFormat(a);
    for (int p = 0; p < format.numPlanes; ++p) {
        const auto *left = vs->getReadPtr(a, p), *right = vs->getReadPtr(b, p);
        const auto ls = vs->getStride(a, p), rs = vs->getStride(b, p);
        if (left == right && ls == rs) continue;
        const int height = vs->getFrameHeight(a, p);
        const ptrdiff_t bytes = static_cast<ptrdiff_t>(vs->getFrameWidth(a, p)) * format.bytesPerSample;
        // Reject typical motion early even on letterboxed video. A match still checks every row.
        if (p == 0 && std::memcmp(left + (height / 2) * ls, right + (height / 2) * rs, bytes)) return false;
        if (ls == bytes && rs == bytes) {
            if (std::memcmp(left, right, static_cast<size_t>(bytes) * height)) return false;
        } else {
            for (int y = 0; y < height; ++y) {
                if (std::memcmp(left + y * ls, right + y * rs, bytes)) return false;
            }
        }
    }
    return true;
}

bool samePicture(const VSAPI *vs, const VSFrame *a, const VSFrame *b) {
    return a == b || (samePixels(vs, a, b) && samePictureProperties(vs, a, b));
}

struct RetainedFrames {
    const VSAPI *vs;
    const VSFrame *first = nullptr, *second = nullptr;

    explicit RetainedFrames(const VSAPI *api) : vs(api) {}
    RetainedFrames(const RetainedFrames &) = delete;
    RetainedFrames &operator=(const RetainedFrames &) = delete;
    ~RetainedFrames() { clear(); }

    void clear() {
        if (first) vs->freeFrame(first);
        if (second) vs->freeFrame(second);
        first = second = nullptr;
    }

    void store(const VSFrame *a, const VSFrame *b) {
        clear();
        first = vs->addFrameRef(a);
        second = vs->addFrameRef(b);
    }
};

struct SpatialFrameCache {
    RetainedFrames frames;
    int index = -1;

    explicit SpatialFrameCache(const VSAPI *vs) : frames(vs) {}

    void remember(int n, const VSFrame *source, const VSFrame *output) {
        frames.store(source, output);
        index = n;
    }

    VSFrame *reuse(int n, const VSFrame *source, bool comparePixels, VSCore *core) const {
        if (!frames.first || (n != index && n != index + 1)) return nullptr;
        if (source != frames.first && (!comparePixels || !samePicture(frames.vs, source, frames.first))) return nullptr;
        return withCurrentProperties(source, core);
    }

    VSFrame *withCurrentProperties(const VSFrame *source, VSCore *core) const {
        const auto *vs = frames.vs;
        // Share the processed planes, but take PTS, duration and other properties from this input.
        const auto *output = frames.second;
        const VSFrame *sources[] = {output, output, output};
        const int planes[] = {0, 1, 2};
        auto *frame = vs->newVideoFrame2(vs->getVideoFrameFormat(output), vs->getFrameWidth(output, 0),
                                         vs->getFrameHeight(output, 0), sources, planes, source, core);
        vs->mapSetInt(vs->getFramePropertiesRW(frame), "_ChromaLocation",
                      property(vs, vs->getFramePropertiesRO(output), "_ChromaLocation", 0), maReplace);
        return frame;
    }
};
