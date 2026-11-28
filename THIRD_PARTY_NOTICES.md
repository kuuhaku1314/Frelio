# 第三方组件

Frelio 自有源码采用 MIT 许可证。项目使用下列独立的第三方组件，每项组件随其自身许可和声明提供。

| 组件 | 用途及来源 |
| --- | --- |
| AviSynth Filter / VapourSynth Filter | Frelio DirectShow 适配器的上游。构建脚本获取固定提交，仓库保留本项目的修改和上游 MIT 声明。 [固定提交](https://github.com/CrendKing/avisynth_filter/tree/a07ccda967261832233185f1e1d9979ba12593c0) · [许可证](LICENSES/avisynth_filter.txt) |
| SimpleIni | 构建 DirectShow 适配器时拉取的上游依赖。 [固定提交](https://github.com/brofield/simpleini/tree/2b09bcb4fe08e8677b023f31bed1259ee076ee05) |
| VapourSynth R77 | DirectShow 适配器调用的本机运行时。 [项目](https://github.com/vapoursynth/vapoursynth/tree/R77) |
| mpv-AnimeJaNai 3.12.6 | mpv 播放分支与超分模型来源。 [发行版](https://github.com/the-database/mpv-AnimeJaNai/releases/tag/3.12.6) |
| AnimeJaNai inference | libaji 接口、运行库和 RIFE ONNX 包。 [接口 v0.33.0](https://github.com/the-database/animejanai-inference/tree/v0.33.0) · [Windows 运行库](https://github.com/the-database/animejanai-inference/releases/tag/runtime-2) · [RIFE FP16 模型](https://github.com/the-database/animejanai-inference/releases/tag/models-rife-fp16-2) |
| NVIDIA CUDA / TensorRT | AnimeJaNai 运行库的依赖。 [CUDA 许可](https://docs.nvidia.com/cuda/eula/index.html) · [TensorRT 许可](https://docs.nvidia.com/deeplearning/tensorrt/latest/reference/sla.html) |
| vs-placebo | 可选的 VapourSynth GLSL 节点插件。 [项目与许可证](https://github.com/Lypheo/vs-placebo) |
| Python / PyInstaller | 桌面程序运行时及打包工具。 [Python 许可](https://docs.python.org/3.13/license.html) · [PyInstaller 许可](https://pyinstaller.org/en/stable/license.html) |

源码仓库通过 `.gitignore` 排除本地播放器、运行库和模型。本地完整测试包从工作区复制这些资产。公开分发二进制包时，按包内各资产的条款核对再分发权限，并附上相应的许可证及声明。AnimeJaNai inference 发行页未明确列出相关二进制和模型的再分发条款，这部分仍需向上游核对。
