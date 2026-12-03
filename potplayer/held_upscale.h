// Plain spatial upscale. libaji makes the same look-ahead decision as mpv;
// the bridge owns one immutable output and four reusable NV12/P010 input slots.
void Filter::disableHeld(const std::string &reason) {
    if (held) {
        cuda.cuStreamSynchronize(stream);
        aji.aji_held_destroy(&held);
    }
    spatialCache.frames.clear();
    for (size_t i = 1; i < uploads.size(); ++i) {
        if (uploads[i].frame) vs->freeFrame(uploads[i].frame);
        uploads[i].image.release(cuda);
    }
    uploads.resize(1);
    nextUpload = 0;
    evidence += "\nHeld-frame detection unavailable; using exact reuse: " + reason;
    writeStats(evidence);
}

void Filter::openHeld(int pixelFormat) {
    try {
        aji.bindHeld();
        const aji_held_params params{sizeof(aji_held_params), AJI_HELD_THRESHOLD_DEFAULT,
                                     AJI_HELD_FADE_DEFAULT, AJI_HELD_MAX_RUN_DEFAULT};
        held = aji.aji_held_create(session, &params);
        if (!held) throw std::runtime_error("libaji cannot compare frames on this backend");
        uploads.resize(4); // Three chronological slots plus the last real upscale's input.
        for (size_t i = 1; i < uploads.size(); ++i)
            uploads[i].image.create(cuda, input.width, input.height, pixelFormat, true);
        evidence += "\nHeld-frame detection: libaji";
    } catch (const std::exception &error) {
        disableHeld(error.what());
    }
}

void Filter::writeHeldStats() const {
    writeStats(evidence + "\nHeld frames: reused " + std::to_string(heldReused) + " of " + std::to_string(heldSeen));
}

static double framePts(const VSAPI *vs, const VSFrame *f) {
    int error = 0;
    const double pts = vs->mapGetFloat(vs->getFramePropertiesRO(f), "_AbsoluteTime", 0, &error);
    return error ? std::numeric_limits<double>::quiet_NaN() : pts;
}

static double endPts(const VSAPI *vs, const VSMap *props, double pts) {
    const auto num = property(vs, props, "_DurationNum", 0), den = property(vs, props, "_DurationDen", 0);
    return num > 0 && den > 0 ? pts + static_cast<double>(num) / den : std::numeric_limits<double>::quiet_NaN();
}

static bool followsPts(double pts, double prev, double expected) {
    // Allow millisecond container rounding. Missing timestamps fall back to source indices.
    return !(pts <= prev || std::abs(pts - expected) > 0.002);
}

static bool sameSequence(const VSAPI *vs, const VSFrame *a, const VSFrame *b) {
    if (!a || !b) return false;
    const auto *ap = vs->getFramePropertiesRO(a), *bp = vs->getFramePropertiesRO(b);
    const double pts = framePts(vs, a);
    return !property(vs, ap, "_SceneChangeNext", 0) && !property(vs, bp, "_SceneChangePrev", 0) &&
           followsPts(framePts(vs, b), pts, endPts(vs, ap, pts)) && samePictureProperties(vs, a, b);
}

// A single aligned 8x8 luma tile above libaji's limit proves that the anchor must be replaced.
// Check a small grid on the existing VS planes before staging lookahead on obvious motion.
template<class Pixel>
static bool movingTile(const VSAPI *vs, const VSFrame *a, const VSFrame *b) {
    const int cols = vs->getFrameWidth(a, 0) / 8, rows = vs->getFrameHeight(a, 0) / 8;
    if (!cols || !rows) return false;
    const auto *left = vs->getReadPtr(a, 0), *right = vs->getReadPtr(b, 0);
    const auto ls = vs->getStride(a, 0), rs = vs->getStride(b, 0);
    if (left == right && ls == rs) return false;
    constexpr int limit = static_cast<int>(64 * AJI_HELD_THRESHOLD_DEFAULT) * (sizeof(Pixel) == 2 ? 4 : 1);
    for (int gy = 1; gy < 8; gy += 2) {
        const int y = static_cast<int>(int64_t(gy) * rows / 8) * 8;
        for (int gx = 1; gx < 12; gx += 2) {
            const int x = static_cast<int>(int64_t(gx) * cols / 12) * 8;
            int sum = 0;
            for (int k = 0; k < 8; ++k) {
                const auto *u = reinterpret_cast<const Pixel *>(left + (y + k) * ls) + x;
                const auto *v = reinterpret_cast<const Pixel *>(right + (y + k) * rs) + x;
                for (int j = 0; j < 8; ++j) sum += std::abs(int(u[j]) - int(v[j]));
            }
            if (sum > limit) return true;
        }
    }
    return false;
}

VSFrame *Filter::heldUpscale(int index, const VSFrame *src, VSFrameContext *requests, VSCore *core) {
    CurrentContext current(cuda, context);
    const auto *props = vs->getFramePropertiesRO(src);
    const double pts = framePts(vs, src);
    if (index != heldLast + 1 || !followsPts(pts, heldLastPts, heldExpectedPts) || cutAfterLast ||
        property(vs, props, "_SceneChangePrev", 0) ||
        (spatialCache.frames.first && !samePictureProperties(vs, spatialCache.frames.first, src))) {
        aji.aji_held_reset(held);
        spatialCache.frames.clear();
    }
    heldLast = index;
    heldLastPts = pts;
    heldExpectedPts = endPts(vs, props, pts);
    cutAfterLast = property(vs, props, "_SceneChangeNext", 0) != 0;

    auto descriptor = [&](int n, const VSFrame *f) {
        auto &slot = uploads[n % 3];
        if (slot.index != n || slot.frame != f) {
            stageUpload(slot, f);
            slot.index = n;
        }
        const auto color = frameColor(vs, f);
        aji_held_frame d{};
        d.frame = slot.image.describe(color.matrix, color.range, color.siting);
        d.id = static_cast<uint64_t>(slot.id);
        return d;
    };
    // An exact match to the actual anchor is safe even at the tail or on a long freeze.
    bool reuse = spatialCache.frames.first && samePicture(vs, spatialCache.frames.first, src);
    const auto free = [this](const VSFrame *f) { if (f) vs->freeFrame(f); };
    std::unique_ptr<VSFrame, decltype(free)> out(nullptr, free);
    if (!reuse) {
        const auto inputFrame = descriptor(index, src);
        const auto *anchor = spatialCache.frames.first;
        if (anchor && !cutAfterLast && input.numFrames - index > 2 &&
            !(input.format.bitsPerSample == 10 ? movingTile<uint16_t>(vs, anchor, src)
                                               : movingTile<uint8_t>(vs, anchor, src))) {
            std::unique_ptr<const VSFrame, decltype(free)> next(vs->getFrameFilter(index + 1, source, requests), free);
            std::unique_ptr<const VSFrame, decltype(free)> after(vs->getFrameFilter(index + 2, source, requests), free);
            // DirectShow pads requests past EOS with the final sample and its timestamp.
            if (sameSequence(vs, src, next.get()) && sameSequence(vs, next.get(), after.get())) {
                const auto n1 = descriptor(index + 1, next.get());
                const auto n2 = descriptor(index + 2, after.get());
                aji_held_decision decision{};
                if (aji.aji_held_decide(held, &inputFrame, &n1, &n2, stream, &decision) != AJI_OK || decision.error) {
                    disableHeld(lastError());
                    return nullptr;
                }
                reuse = decision.action == AJI_HELD_REUSE &&
                        decision.anchor_id == static_cast<uint64_t>(uploads.back().id);
            }
        }
        if (!reuse) {
            out.reset(vs->newVideoFrame(&output.format, output.width, output.height, src, core));
            auto &slot = uploads[index % 3];
            render(src, nullptr, 0, index, requests, out.get(), &slot);
            if (aji.aji_held_set_anchor(held, &inputFrame) != AJI_OK) {
                disableHeld(lastError());
                return out.release();
            }
            // The anchor's already-uploaded storage stays untouched until replaced.
            std::swap(slot, uploads.back());
            spatialCache.remember(index, src, out.get());
        }
    }
    if (reuse) {
        out.reset(spatialCache.withCurrentProperties(src, core));
        ++heldReused;
    }
    ++heldSeen;
    if ((reuse && heldReused == 1) || heldSeen % 256 == 0) writeHeldStats();
    return out.release();
}
