#include <cuda_runtime.h>
#include <stdint.h>

struct Color {
    float kr, kb;
    float lumaOffset, lumaScale, chromaScale;
};

template<typename Sample>
__device__ float readCode(const Sample *plane, int index) {
    return sizeof(Sample) == 2 ? plane[index] >> 6 : plane[index];
}

template<typename Sample>
__device__ Sample writeCode(float value) {
    constexpr bool tenBit = sizeof(Sample) == 2;
    const auto code = __float2uint_rn(fminf(tenBit ? 1023.0f : 255.0f, fmaxf(0, value)));
    return static_cast<Sample>(tenBit ? code << 6 : code);
}

template<typename Sample>
__device__ float chromaAt(const Sample *uv, int width, int height, float x, float y, int channel) {
    x = fminf(width / 2 - 1, fmaxf(0, x));
    y = fminf(height / 2 - 1, fmaxf(0, y));
    const int left = static_cast<int>(x), top = static_cast<int>(y);
    const int right = min(left + 1, width / 2 - 1), bottom = min(top + 1, height / 2 - 1);
    const float a = readCode(uv, top * width + 2 * left + channel);
    const float b = readCode(uv, top * width + 2 * right + channel);
    const float c = readCode(uv, bottom * width + 2 * left + channel);
    const float d = readCode(uv, bottom * width + 2 * right + channel);
    const float upper = a + (b - a) * (x - left);
    const float lower = c + (d - c) * (x - left);
    return upper + (lower - upper) * (y - top);
}

template<int Bits>
__device__ uint32_t packRgb(float red, float green, float blue) {
    constexpr unsigned maximum = (1u << Bits) - 1;
    const auto r = __float2uint_rn(__saturatef(red) * maximum);
    const auto g = __float2uint_rn(__saturatef(green) * maximum);
    const auto b = __float2uint_rn(__saturatef(blue) * maximum);
    return r | (g << Bits) | (b << (2 * Bits)) | (~0u << (3 * Bits));
}

template<typename Sample, int Bits>
__device__ void toRgb(const Sample *luma, const Sample *uv, uint32_t *rgb, int pitch,
                      int width, int height, Color color, int siting) {
    const int x = blockIdx.x * blockDim.x + threadIdx.x;
    const int y = blockIdx.y * blockDim.y + threadIdx.y;
    if (x >= width || y >= height)
        return;
    const float cx = (x - (siting == 1 ? 0.5f : 0.0f)) * 0.5f;
    const float cy = (y - (siting == 2 ? 0.0f : 0.5f)) * 0.5f;
    constexpr float neutral = 1u << (Bits - 1);
    const float yy = (readCode(luma, y * width + x) - color.lumaOffset) / color.lumaScale;
    const float cb = (chromaAt(uv, width, height, cx, cy, 0) - neutral) / color.chromaScale;
    const float cr = (chromaAt(uv, width, height, cx, cy, 1) - neutral) / color.chromaScale;
    const float red = yy + 2 * (1 - color.kr) * cr;
    const float blue = yy + 2 * (1 - color.kb) * cb;
    const float green = (yy - color.kr * red - color.kb * blue) / (1 - color.kr - color.kb);
    rgb[y * pitch + x] = packRgb<Bits>(red, green, blue);
}

template<int Bits>
__device__ float3 toYuv(uint32_t rgb, Color color) {
    constexpr unsigned maximum = (1u << Bits) - 1;
    constexpr float inverse = 1.0f / maximum;
    const float r = (rgb & maximum) * inverse;
    const float g = ((rgb >> Bits) & maximum) * inverse;
    const float b = ((rgb >> (2 * Bits)) & maximum) * inverse;
    const float y = color.kr * r + (1 - color.kr - color.kb) * g + color.kb * b;
    return make_float3(y, (b - y) / (2 * (1 - color.kb)), (r - y) / (2 * (1 - color.kr)));
}

template<typename Sample, int Bits>
__device__ void fromRgb(const uint32_t *rgb, int pitch, Sample *luma, Sample *uv,
                        int width, int height, Color color) {
    const int x = 2 * (blockIdx.x * blockDim.x + threadIdx.x);
    const int y = 2 * (blockIdx.y * blockDim.y + threadIdx.y);
    if (x >= width || y >= height)
        return;
    const auto a = toYuv<Bits>(rgb[y * pitch + x], color);
    const auto b = toYuv<Bits>(rgb[y * pitch + x + 1], color);
    const auto c = toYuv<Bits>(rgb[(y + 1) * pitch + x], color);
    const auto d = toYuv<Bits>(rgb[(y + 1) * pitch + x + 1], color);
    luma[y * width + x] = writeCode<Sample>(color.lumaOffset + a.x * color.lumaScale);
    luma[y * width + x + 1] = writeCode<Sample>(color.lumaOffset + b.x * color.lumaScale);
    luma[(y + 1) * width + x] = writeCode<Sample>(color.lumaOffset + c.x * color.lumaScale);
    luma[(y + 1) * width + x + 1] = writeCode<Sample>(color.lumaOffset + d.x * color.lumaScale);
    constexpr float neutral = 1u << (Bits - 1);
    uv[y / 2 * width + x] = writeCode<Sample>(neutral + (a.y + b.y + c.y + d.y) * 0.25f * color.chromaScale);
    uv[y / 2 * width + x + 1] = writeCode<Sample>(neutral + (a.z + b.z + c.z + d.z) * 0.25f * color.chromaScale);
}

extern "C" __global__ void nv12ToRgba(const uint8_t *y, const uint8_t *uv, uint32_t *rgb,
                                     int pitch, int w, int h, Color color, int siting) {
    toRgb<uint8_t, 8>(y, uv, rgb, pitch, w, h, color, siting);
}

extern "C" __global__ void p010ToRgb10(const uint16_t *y, const uint16_t *uv, uint32_t *rgb,
                                     int pitch, int w, int h, Color color, int siting) {
    toRgb<uint16_t, 10>(y, uv, rgb, pitch, w, h, color, siting);
}

extern "C" __global__ void rgbaToNv12(const uint32_t *rgb, int pitch, uint8_t *y, uint8_t *uv,
                                     int w, int h, Color color) {
    fromRgb<uint8_t, 8>(rgb, pitch, y, uv, w, h, color);
}

extern "C" __global__ void rgb10ToP010(const uint32_t *rgb, int pitch, uint16_t *y, uint16_t *uv,
                                      int w, int h, Color color) {
    fromRgb<uint16_t, 10>(rgb, pitch, y, uv, w, h, color);
}
