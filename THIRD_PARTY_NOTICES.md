# 第三方组件

Frelio 自有源码采用 MIT 许可证。项目使用下列独立的第三方组件，每项组件随其自身许可和声明提供。

| 组件 | 用途及来源 |
| --- | --- |
| AviSynth Filter / VapourSynth Filter | Frelio DirectShow 适配器的上游。[Frelio 分支](https://github.com/kuuhaku1314/Frelio-VapourSynth-Filter) 随包提供修改后的源码和上游 MIT 声明。 [固定提交](https://github.com/CrendKing/avisynth_filter/tree/a07ccda967261832233185f1e1d9979ba12593c0) · [许可证](LICENSES/avisynth_filter.txt) |
| [Frelio Video Renderer](https://github.com/kuuhaku1314/Frelio-VideoRenderer) | 基于 [MPC Video Renderer](https://github.com/Aleksoid1978/VideoRenderer/tree/1e8c29292a839d50eda86cda89d62365359ba3f3) 修改，按上游 GPL v3 提供。包含独立的 DirectShow 注册、显存交付与呈现调度。随包 `sources/Frelio-DirectShow-sources.zip` 包含对应的渲染器、BaseClasses、MinHook、处理滤镜源码和重建脚本。变更记录与许可见 `LICENSES/DirectShow/`。 |
| SimpleIni | 构建 DirectShow 适配器时拉取的上游依赖。 [固定提交](https://github.com/brofield/simpleini/tree/2b09bcb4fe08e8677b023f31bed1259ee076ee05) |
| VapourSynth | DirectShow 适配器调用的本机运行时。[LGPL 2.1](LICENSES/VapourSynth-LGPL-2.1.txt) · [项目](https://github.com/vapoursynth/vapoursynth/tree/R82) · [Windows 运行库](https://pypi.org/project/VapourSynth/82/) |
| mpv-AnimeJaNai | mpv 播放分支与超分模型来源。 [发行版](https://github.com/the-database/mpv-AnimeJaNai/releases/tag/3.12.6) |
| AnimeJaNai inference | [多架构优化版](https://github.com/kuuhaku1314/animejanai-inference) 基于 [animejanai-inference](https://github.com/the-database/animejanai-inference/tree/916b7418cb597270e8c296794f75208210c3330e)，含 Frelio 的 RIFE 4.25 布局和融合内核改动。对照版使用 [上游 Windows x64 构建](https://github.com/the-database/animejanai-inference/releases/tag/v0.35.1)。[C 接口](https://github.com/the-database/animejanai-inference/blob/v0.35.1/include/aji.h) · [RIFE FP16 模型](https://github.com/the-database/animejanai-inference/releases/tag/models-rife-fp16-2) |
| rife.cpp | RIFE Vulkan 节点的 VapourSynth 插件，采用 Apache-2.0，许可和声明随包存放于 `runtime/rifecpp/`。随附模型由 RIFE 4.25 lite 微调而来，权重采用 MIT。 [项目](https://github.com/playeriv65/rife.cpp/tree/v0.2.1) · [发行版](https://github.com/playeriv65/rife.cpp/releases/tag/v0.2.1) |
| 1x DeH264 SPAN | TNTwise 训练的压缩修复模型，采用 CC BY 4.0。发行包使用 TheAnimeScripter 发布的 FP16 ONNX 转换版，文件原样分发。 [原始权重](https://github.com/TNTwise/Models/releases/tag/DeH264_V1_Batch) · [ONNX 文件](https://github.com/NevermindNilas/TAS-Models-Host/releases/download/main/1x_DeH264_SPAN_fp16_op20_slim.onnx) · [许可证](LICENSES/CC-BY-4.0.txt) |
| TemporalFix | pifroggi 的时序稳定模型，发行包使用上游随 mpv-AnimeJaNai 分发的 S1 v1.1 FP16 ONNX，采用 Apache-2.0。[作者项目](https://github.com/pifroggi/vs_temporalfix) · [许可证](LICENSES/vs_temporalfix.txt) |
| NVIDIA CUDA | AnimeJaNai 原生 CUDA 内核及 VFX 运行库。[CUDA 许可](LICENSES/CUDA.txt) |
| NVIDIA Video Effects SDK | Video Frame Generation 和 Video Super Resolution 运行库来自 NVIDIA `nvidia-vfx` Windows x64 包。NVIDIA 软件与模型许可和第三方声明随发行包存放于 `runtime/nvidia-vfg/licenses/`。 [官方运行库](https://pypi.nvidia.com/nvidia-vfx/) · [VFG](https://catalog.ngc.nvidia.com/orgs/nvidia/maxine/collections/nvvfxvideoframegeneration/-) · [VSR](https://catalog.ngc.nvidia.com/orgs/nvidia/maxine/collections/nvvfxvideosuperres/-) · [模型声明](LICENSES/NVIDIA-NOTICE.txt) |
| vs-placebo | 可选的 VapourSynth GLSL 节点插件。 [项目与许可证](https://github.com/Lypheo/vs-placebo) |
| Tauri 2 / React / Tailwind CSS | 桌面端原生壳与前端界面（MIT / Apache-2.0）。 [Tauri](https://github.com/tauri-apps/tauri) · [React](https://github.com/facebook/react) |
| Python Embeddable | 随包便携运行库，供 DirectShow 滤镜脚本与策略桥接调用。[Windows 发行版](https://www.python.org/downloads/release/python-31317/) · [Python 许可](https://docs.python.org/3.13/license.html) |

播放器由用户自行安装。运行库与模型的来源见上表，发行包附带相应的许可文件。
