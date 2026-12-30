#pragma once

// One feedback channel per terminal graph. No renderer, sample, or producer
// pointers cross this boundary. Units of time below are microseconds.
struct Submission {
    enum class Mode { Off, Align, Spread, Split };
    enum Stage { Copy = 1, Flushed, Presented };
    struct Pulse {
        int64_t stamp = 0;
        int stage = 0;
        int64_t ticket = 0;
        uint64_t count = 0, sequence = 0;
        int frameUs = 0, refreshUs = 0, pressure = 0, nextCopyUs = 0;
        int64_t presented = 0;

        // Express the lead in playback time, with at least three queued
        // surfaces. The bounded pool can never get arbitrarily far ahead.
        unsigned reserve() const noexcept {
            return frameUs ? std::clamp((40000 + frameUs - 1) / frameUs, 3, 10) : 0;
        }
        bool begin(int64_t token, int frame, int refresh, int64_t t, uint64_t serial) noexcept {
            if (token <= ticket || t < stamp || frame < 1000 || frame > 100000 ||
                refresh < 1000 || refresh > 100000) return false;
            const bool changed = std::abs(frameUs - frame) > frameUs / 20 ||
                                 std::abs(refreshUs - refresh) > refreshUs / 20;
            // Missing timing or a dropped sample must not train the Present-to-Copy
            // estimate or turn a two-frame gap into apparent rendering pressure.
            if (changed || t - stamp > 2 * std::max(frame,refresh)) {
                pressure = nextCopyUs = 0;
                presented = 0;
            } else if (stage != Presented || serial != sequence + 1) {
                pressure = std::max(0, pressure - 1);
                presented = 0;
            } else {
                const int gap = int(t - stamp);
                nextCopyUs = nextCopyUs ? (3 * nextCopyUs + gap) / 4 : gap;
            }
            sequence = serial;
            frameUs = frame;
            refreshUs = refresh;
            ticket = token;
            stage = Copy;
            stamp = t;
            ++count;
            return true;
        }
        bool advance(int64_t token, int phase, int64_t t) noexcept {
            // DirectShow may wake the renderer 8 ms early. Only the interval
            // after Flush includes clock alignment and up to one vblank.
            const int timeout = phase == Presented ? std::max(2 * frameUs, 8000 + refreshUs + 2000)
                                                   : 2 * frameUs;
            if (ticket != token || !frameUs || phase != stage + 1 || phase > Presented ||
                t < stamp || t - stamp > timeout) return false;
            if (phase == Flushed) {
                const bool slow = t - stamp >= std::min(frameUs, refreshUs) / 3;
                pressure = std::clamp(pressure + (slow ? 3 : -1), 0, 10);
            } else {
                // VSync can alternate between floor(F/R) and ceil(F/R) refreshes.
                // Allow the entire quantization step plus a little callback jitter.
                if (presented && t - presented > frameUs + refreshUs + refreshUs / 4)
                    pressure = std::min(10, pressure + 3);
                presented = t;
            }
            stamp = t;
            stage = phase;
            ++count;
            return true;
        }
    };
    struct Plan { int delay = 0; bool interrupt = false; };

    static int64_t now() noexcept {
        static const int64_t freq = [] { LARGE_INTEGER f; QueryPerformanceFrequency(&f); return f.QuadPart; }();
        LARGE_INTEGER t;
        QueryPerformanceCounter(&t);
        return (t.QuadPart / freq) * 1000000 + (t.QuadPart % freq) * 1000000 / freq;
    }

    // This snapshot and event are published while the ticket map is locked.
    // Unknown, late or duplicated notifications must not rewind the clock.
    Pulse pulse;
    int64_t cutoff = 0;
    HANDLE signal = nullptr;
    HANDLE timer = nullptr;
    Mode mode = Mode::Off;

    ~Submission() {
        if (timer) CloseHandle(timer);
        if (signal) CloseHandle(signal);
    }
    bool enable(Mode choice) {
        if (choice == Mode::Off) return false;
        signal = CreateEventW(nullptr, FALSE, FALSE, nullptr);
        timer = CreateWaitableTimerExW(nullptr, nullptr, CREATE_WAITABLE_TIMER_HIGH_RESOLUTION,
                                       TIMER_MODIFY_STATE | SYNCHRONIZE);
        if (!timer || !signal) return false;
        mode = choice;
        return true;
    }
    bool begin(int64_t token, int frameUs, int refreshUs, uint64_t serial) noexcept {
        return mode != Mode::Off && token >= cutoff && pulse.begin(token, frameUs, refreshUs, now(), serial);
    }
    bool notify(int64_t token, int stage) noexcept {
        if (mode == Mode::Off || token < cutoff || !pulse.advance(token, stage, now())) return false;
        SetEvent(signal);
        return true;
    }
    void fallback(int64_t token) noexcept {
        if (mode == Mode::Off || token < cutoff || token < pulse.ticket) return;
        pulse = {};
        cutoff = token + 1;
        SetEvent(signal);
    }
    // Only the serialized VS terminal touches these fields.
    int lastIndex = -1;
    int64_t lastLaunch = 0, workStart = 0, seenCutoff = 0;
    uint64_t waits = 0, waitedUs = 0, aligned = 0, skips = 0, pulses = 0;
    int frameUs = 0, refreshUs = 0, pressure = 0, workUs = 0;
    bool breakPair = false;
    void reset() noexcept {
        frameUs = refreshUs = pressure = workUs = 0;
        pulses = 0;
        lastIndex = -1;
        lastLaunch = workStart = 0;
        breakPair = false;
    }

    // Flush is asynchronous. Measure how long actual interpolation keeps
    // the terminal busy too, excluding queue waits and upstream requests.
    // Clip one-off initialization/seek stalls, smooth across phase pairs.
    void sampleWork(int64_t end) noexcept {
        const auto start = workStart;
        workStart = 0; // A later publish without beforeMotion must not re-sample.
        if (frameUs && start && end > start) {
            const int cost = int(std::min<int64_t>(end - start, 2 * frameUs));
            workUs += (cost - workUs) / 8;
        }
    }

    // If a late Present has not completed yet, do not submit even more
    // speculative work ahead of it. Never cancel an already submitted output.
    static Plan plan(Mode mode, Pulse p, unsigned queued, int64_t nowUs,
                     int64_t previous, bool newPair, int workUs) noexcept {
        const auto age = nowUs - p.stamp;
        const bool busy = p.pressure >= 5 || workUs >= p.frameUs * 3 / 5;
        if (mode == Mode::Off || !p.presented || !busy || queued < p.reserve() ||
            age < 0 || age >= 2 * p.frameUs) return {};
        const int tick = std::min(p.frameUs, p.refreshUs);
        const int limit = std::min({2200, p.frameUs / 4, tick / 3});
        int delay = 0;
        if (p.stage == Copy) delay = tick / 4 - int(age);
        if (p.stage == Flushed) {
            delay = tick / 10 - int(age);
            if (age >= p.frameUs * 5 / 8) delay = tick / 5;
        }
        if (p.stage == Presented && p.nextCopyUs > 0) {
            const int untilCopy = p.nextCopyUs - int(age);
            // Cover the predicted copy, not just its start. Flush signals
            // early completion. Never extend the wait beyond the normal cap.
            const int guard = tick / 8;
            if (untilCopy > 0 && untilCopy <= limit) {
                if (mode == Mode::Split && newPair && queued > p.reserve())
                    return {limit, true}; // Producer defers prediction without sleeping.
                if (untilCopy + guard > limit) return {};
                delay = untilCopy + guard;
            }
            if (newPair && queued > p.reserve()) delay = std::max(delay, tick / 6 - int(age));
        }
        if (mode == Mode::Spread && previous && nowUs >= previous && nowUs - previous < tick)
            delay = std::max(delay, tick / 2 - int(nowUs - previous));
        return delay >= 100 ? Plan{std::min(delay, limit), true} : Plan{};
    }

    void wait(Plan decision) noexcept {
        if (decision.delay < 100) return;
        LARGE_INTEGER due;
        due.QuadPart = -10LL * decision.delay;
        if (!SetWaitableTimer(timer, &due, 0, nullptr, nullptr, FALSE)) return;
        auto start = now();
        HANDLE objects[] = {timer,signal};
        auto status = WaitForMultipleObjects(decision.interrupt ? 2 : 1, objects, FALSE, 3);
        if (status == WAIT_OBJECT_0 + 1) ++aligned;
        ++waits;
        waitedUs += now()-start;
    }
    std::string stats() const {
        if (mode == Mode::Off) return {};
        return " pulse " + std::to_string(pulses) + " waits " + std::to_string(waits) +
               " waitUs " + std::to_string(waitedUs) + " released " + std::to_string(aligned) +
               " deferred " + std::to_string(skips) + " frameUs " + std::to_string(frameUs) +
               " refreshUs " + std::to_string(refreshUs) + " pressure " + std::to_string(pressure) +
               " workUs " + std::to_string(workUs);
    }
};
