#pragma once

// Both interpolation paths round shared boundaries once on the DirectShow clock.
// This also preserves source gaps and avoids multiplying large rational denominators.
struct InterpolationTiming {
    explicit InterpolationTiming(const VSAPI *api) : vs(api) {}
    const VSAPI *vs;
    VSVideoInfo input{};
    int ratioNum = 1, ratioDen = 1;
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

// No GPU context or pixel conversion. VapourSynth copyFrame shares planes
// until a consumer requests write access.
struct Retime : InterpolationTiming {
    using InterpolationTiming::InterpolationTiming;
    VSNode *source = nullptr, *clip = nullptr;
    int frames = 0;
    ~Retime() {
        if (clip) vs->freeNode(clip);
        if (source) vs->freeNode(source);
    }
};

static const VSFrame *VS_CC retimeFrame(int n, int reason, void *data, void **, VSFrameContext *ctx,
                                        VSCore *core, const VSAPI *vs) {
    const auto &r = *static_cast<Retime *>(data);
    const auto pos = int64_t(n) * r.ratioDen;
    const int index = int(pos / r.ratioNum), phase = int(pos % r.ratioNum);
    const int end = n == r.frames - 1 ? r.ratioNum : phase + r.ratioDen;
    if (reason == arInitial) {
        vs->requestFrameFilter(n, r.clip, ctx);
        vs->requestFrameFilter(index, r.source, ctx);
        if (end > r.ratioNum) vs->requestFrameFilter(index + 1, r.source, ctx);
        return nullptr;
    }
    if (reason != arAllFramesReady) return nullptr;
    const auto free = [vs](const VSFrame *f) { if (f) vs->freeFrame(f); };
    std::unique_ptr<const VSFrame, decltype(free)> a(vs->getFrameFilter(index, r.source, ctx), free);
    std::unique_ptr<const VSFrame, decltype(free)> b(
        end > r.ratioNum ? vs->getFrameFilter(index + 1, r.source, ctx) : nullptr, free);
    std::unique_ptr<const VSFrame, decltype(free)> frame(vs->getFrameFilter(n, r.clip, ctx), free);
    try {
        std::unique_ptr<VSFrame, decltype(free)> out(vs->copyFrame(frame.get(), core), free);
        r.setTiming(out.get(), a.get(), b.get(), phase, end);
        // A held picture can come from the right endpoint. Keep the source
        // queue and its HDR metadata anchored to the actual output interval.
        int err = 0;
        const auto id = vs->mapGetInt(vs->getFramePropertiesRO(a.get()), "AVSF_SourceFrameNb", 0, &err);
        if (!err) vs->mapSetInt(vs->getFramePropertiesRW(out.get()), "AVSF_SourceFrameNb", id, maReplace);
        return out.release();
    } catch (const std::exception &error) {
        vs->setFilterError(error.what(), ctx);
        return nullptr;
    }
}

static void VS_CC freeRetime(void *data, VSCore *, const VSAPI *) {
    delete static_cast<Retime *>(data);
}

static void VS_CC createRetime(const VSMap *in, VSMap *out, void *, VSCore *core, const VSAPI *vs) {
    auto r = std::make_unique<Retime>(vs);
    r->source = vs->mapGetNode(in, "source", 0, nullptr);
    r->clip = vs->mapGetNode(in, "clip", 0, nullptr);
    r->input = *vs->getVideoInfo(r->source);
    const auto vi = *vs->getVideoInfo(r->clip);
    const auto num = property(vs, in, "ratio_num", 0), den = property(vs, in, "ratio_den", 0);
    if (den <= 0 || den > 1001 || num <= den || num > 8 * den || !r->input.fpsNum ||
        vi.numFrames != (int64_t(r->input.numFrames) * num + den - 1) / den) {
        vs->mapSetError(out, "Unexpected RIFE interpolation ratio or frame count");
        return;
    }
    r->ratioNum = int(num);
    r->ratioDen = int(den);
    r->frames = vi.numFrames;
    const VSFilterDependency deps[] = {{r->clip, rpStrictSpatial}, {r->source, rpGeneral}};
    auto *node = vs->createVideoFilter2("Retime", &vi, retimeFrame, freeRetime, fmParallel, deps, 2, r.get(), core);
    if (!node) {
        vs->mapSetError(out, "Failed to attach source timing");
        return;
    }
    r.release();
    vs->mapConsumeNode(out, "clip", node, maReplace);
}
