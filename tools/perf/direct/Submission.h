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
        uint64_t count = 0;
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
    bool notify(int64_t token, int stage) noexcept {
        if (stage < Copy || stage > Presented || mode == Mode::Off || token < cutoff ||
            token < pulse.ticket || (token == pulse.ticket && stage <= pulse.stage)) return false;
        pulse = {now(), stage, token, pulse.count + 1};
        if (stage == Flushed || stage == Presented) SetEvent(signal);
        return true;
    }
    // Only the serialized VS terminal touches these fields.
    int lastIndex = -1;
    int64_t lastLaunch = 0;
    uint64_t waits = 0, waitedUs = 0, aligned = 0, skips = 0, pulses = 0;
    bool breakPair = false;
    void reset() noexcept {
        lastIndex = -1;
        lastLaunch = 0;
        breakPair = false;
    }

    // If a late Present has not completed yet, do not submit even more
    // speculative work ahead of it. Never cancel an already submitted output.
    static Plan plan(Mode mode, Pulse p, unsigned queued, int64_t nowUs,
                     int64_t previous, bool newPair) noexcept {
        const auto age = nowUs - p.stamp;
        if (mode == Mode::Off || !p.count || queued < 5 || age < 0 || age > 16000) return {};
        // The render thread is in CopySample/Process. Yield to Flush, bounded
        // even when the renderer stops sending notifications mid-frame.
        if (p.stage == Copy && age < 1600) return {int(1600 - age), true};
        if (p.stage == Flushed && age >= 5200) return {1450, true};
        if (p.stage == Presented && age > 5800) return {};
        // At 120 fps the observed next D3D submission usually follows a
        // successful Present by ~4 ms. Only guard the near end of that gap.
        int delay = 0;
        if (p.stage == Presented && age >= 2600 && age < 4600)
            return {int(4700-age), true};
        if (p.stage == Flushed && age < 700) delay = int(700-age);
        if (mode == Mode::Spread && previous && nowUs >= previous && nowUs-previous < 5700) {
            const int gap = queued >= 7 ? 5700 : 3600;
            delay = std::max(delay, int(gap-(nowUs-previous)));
        }
        if (newPair && queued >= 6 && p.stage == Presented && age < 900)
            delay = std::max(delay, int(1100-age));
        return {std::min(delay, 2200), false};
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
               " deferred " + std::to_string(skips);
    }
};
