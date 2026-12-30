#pragma once

// Free memory at the decision point: the primary effect is loaded, but both
// SDK workspaces, CUDA graphs, output slots and D3D surfaces can still grow.
// These are conservative envelopes for the bundled SDK, not VRAM allocations.
static size_t vfgBudgetMiB(int width, int height, unsigned mode, bool tenBit, bool automatic) noexcept {
    const int major = std::max(width, height), minor = std::min(width, height);
    if (minor <= 0 || major > 16384 || mode > 2) return 0;
    // Cropping black bars need not shrink the SDK's internal working set.
    const double pixels = major * std::max(double(minor), major * 9.0 / 16);
    const double scale = pixels / (3840.0 * 2160);
    const bool high = mode == 2;
    const int fixed = high ? 2048 : 0;
    const int perUhd = (mode == 1 ? 3072 : 1536) + (tenBit ? 384 : 0);
    const int margin = 896 + (high && major >= 2 * minor ? 256 : 0);
    const auto mib = fixed + perUhd * scale + margin;
    const auto blocks = size_t(mib / 256);
    // Auto leaves another 1.5 GiB for other apps and variations across GPUs.
    return 256 * (blocks + (mib > blocks * 256)) + (automatic ? 1536 : 0);
}

static bool vfgFits(size_t freeBytes, size_t budgetMiB) noexcept {
    return budgetMiB && (freeBytes >> 20) >= budgetMiB;
}
