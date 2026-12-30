// Opt-in cache for a single VFG instance. Only NvVFX_Run is captured:
// the RGB conversion depends on the current frame's color properties.
class VfgGraphs {
    struct Entry {
        CUdeviceptr a = 0, b = 0;
        float phase = 0;
        CUgraphExec exec = nullptr;
    };
    // 5x has four intermediate phases and two possible input orientations.
    // Fractional source rates can yield thousands of phases. Never quantize
    // these or let an unbounded cache grow for a long film.
    static constexpr int capacity = 16;
    Entry entries_[capacity]{};
    int count_ = 0;
    uint64_t phases_ = 0;
    bool requested_ = false, failed_ = false, replayed_ = false;
    decltype(&cuStreamBeginCapture) begin_ = nullptr;
    decltype(&cuStreamEndCapture) end_ = nullptr;
    decltype(&cuGraphGetNodes) nodes_ = nullptr;
    decltype(&cuGraphNodeGetType) type_ = nullptr;
    decltype(&cuGraphMemcpyNodeGetParams) copy_ = nullptr;
    decltype(&cuGraphInstantiate) instantiate_ = nullptr;
    decltype(&cuGraphDestroy) destroy_ = nullptr;
    decltype(&cuGraphExecDestroy) release_ = nullptr;
    decltype(&cuGraphLaunch) launch_ = nullptr;

    // A 1001/200 ratio has 1000 nonzero phases. Reject most full-table
    // misses cheaply without losing exact matches on later cycles. A bit
    // collision only triggers a lookup, never a replay.
    static uint64_t phaseBit(float phase) {
        uint32_t bits;
        static_assert(sizeof(bits) == sizeof(phase));
        std::memcpy(&bits, &phase, sizeof(bits));
        return uint64_t{1} << (((bits & 0x7fffffffu) * 0x9e3779b9u) >> 26);
    }

    // The tested VFX runtime copies the two registered input buffers to
    // CUDA arrays, then copies its result back. Some SDKs report successful
    // capture even if they recorded copies without the actual inference.
    bool complete(CUgraph graph, const Entry &key, CUdeviceptr output) const {
        CUgraphNode nodes[256];
        size_t n = 0;
        if (!graph || nodes_(graph, nullptr, &n) || n > 256 || nodes_(graph, nodes, &n)) return false;
        bool a = false, b = false, dst = false;
        int kernels = 0;
        for (size_t i = 0; i < n; ++i) {
            CUgraphNodeType type{};
            if (type_(nodes[i], &type)) return false;
            if (type == CU_GRAPH_NODE_TYPE_KERNEL) {
                ++kernels;
            } else if (type == CU_GRAPH_NODE_TYPE_MEMCPY) {
                CUDA_MEMCPY3D c{};
                if (copy_(nodes[i], &c)) return false;
                if (c.srcMemoryType == CU_MEMORYTYPE_DEVICE && c.dstMemoryType == CU_MEMORYTYPE_ARRAY) {
                    a |= c.srcDevice == key.a;
                    b |= c.srcDevice == key.b;
                } else if (c.srcMemoryType == CU_MEMORYTYPE_ARRAY && c.dstMemoryType == CU_MEMORYTYPE_DEVICE) {
                    dst |= c.dstDevice == output;
                } else return false;
            } else if (type != CU_GRAPH_NODE_TYPE_MEMSET) return false;
        }
        return a && b && dst && kernels >= 8;
    }

public:
    void open(const Library &driver, bool paired) {
        wchar_t value[2]{};
        const auto len = GetEnvironmentVariableW(L"FRELIO_VFG_GRAPH", value, 2);
        if (len ? len != 1 || value[0] != L'1' : !paired) return;
        requested_ = true;
        try {
            begin_ = driver.bind<decltype(begin_)>("cuStreamBeginCapture_v2");
            end_ = driver.bind<decltype(end_)>("cuStreamEndCapture");
            nodes_ = driver.bind<decltype(nodes_)>("cuGraphGetNodes");
            type_ = driver.bind<decltype(type_)>("cuGraphNodeGetType");
            copy_ = driver.bind<decltype(copy_)>("cuGraphMemcpyNodeGetParams");
            instantiate_ = driver.bind<decltype(instantiate_)>("cuGraphInstantiateWithFlags");
            destroy_ = driver.bind<decltype(destroy_)>("cuGraphDestroy");
            release_ = driver.bind<decltype(release_)>("cuGraphExecDestroy");
            launch_ = driver.bind<decltype(launch_)>("cuGraphLaunch");
        } catch (const std::runtime_error &) {
            failed_ = true;
        }
    }

    const char *status() const {
        if (!requested_) return nullptr;
        if (failed_) return "fallback";
        if (replayed_) return "active";
        return count_ == capacity ? "warming, waiting for a repeated phase" : "warming";
    }

    void clear() {
        for (int i = 0; i < count_; ++i) {
            if (entries_[i].exec) release_(entries_[i].exec);
        }
        count_ = 0;
        phases_ = 0;
        replayed_ = false;
    }

    template<class Run>
    bool submit(CUstream stream, CUdeviceptr a, CUdeviceptr b, CUdeviceptr out, float phase, Run run) {
        if (!requested_ || failed_) return false;
        if (count_ == capacity && !(phases_ & phaseBit(phase))) return false;
        int i = 0;
        while (i < count_ && !(entries_[i].a == a && entries_[i].b == b && entries_[i].phase == phase)) ++i;
        if (i == count_) {
            if (count_ < capacity) {
                entries_[count_++] = {a, b, phase, nullptr};
                phases_ |= phaseBit(phase);
            }
            return false;  // initialize the SDK normally, only capture recurring keys
        }
        auto &key = entries_[i];
        if (!key.exec) {
            CUgraph graph = nullptr;
            if (!begin_(stream, CU_STREAM_CAPTURE_MODE_THREAD_LOCAL)) {
                const int status = run(); // no exceptions between begin and end
                const auto ended = end_(stream, &graph);
                if (!status && !ended && complete(graph, key, out)) {
                    CUgraphExec exec = nullptr;
                    if (!instantiate_(&exec, graph, 0)) key.exec = exec;
                }
                if (graph) destroy_(graph);
            }
        }
        if (!key.exec || launch_(key.exec, stream)) {
            // Stop trying for this session. The original SDK path still
            // has the exact descriptors and timestep bound by interpolate().
            failed_ = true;
            // CUDA defers destruction of in-flight graphs until completion.
            clear();
            return false;
        }
        replayed_ = true;
        return true;
    }
};
