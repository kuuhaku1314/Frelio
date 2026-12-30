# Frelio

在 Windows 上为 **PotPlayer** 和 **mpv-AnimeJaNai** 添加 AI 超分与插帧。配置一次，以后直接用播放器打开视频。Frelio 按视频尺寸、帧率和位深选择流程，播放时可以退出控制面板。

**[下载最新版（Windows x64）](https://github.com/kuuhaku1314/Frelio/releases/latest)** · [使用指南](docs/GUIDE.md) · [升级说明](docs/GUIDE.md#升级到新目录) · [更新记录](https://github.com/kuuhaku1314/Frelio/releases) · [性能实测](docs/GUIDE.md#性能参考)

> **从旧版升级**　解压到新目录，只迁移 `userdata`。PotPlayer 用户重新一键注册，mpv 用户更新脚本路径。[查看步骤](docs/GUIDE.md#升级到新目录)

![Frelio 实播主页，显示 5090Pro 的处理顺序、Frelio Video Renderer 和显存直通](docs/images/home.png)

## PotPlayer 快速开始

1. 完整解压压缩包，运行 `Frelio.exe`。在「设置 → PotPlayer 滤镜与渲染器」点 **一键注册**。
2. 在 64 位 PotPlayer 按 **F5 → 滤镜 → 全局滤镜优先权 → 添加系统滤镜**。添加 **Frelio VapourSynth Filter** 和 **Frelio Video Renderer**，两项均设为「强制使用」。取消其他视频渲染器的强制使用。如果「视频」页指定了渲染器，改为自动选择。
3. 重启 PotPlayer，打开视频。在 Frelio 主页确认命中的流程和实际后端。末节点使用 RIFE CUDA 或 VFG 时，还可检查 **Frelio Video Renderer · 显存直通**。[只显示普通交付？](docs/GUIDE.md#frelio-video-renderer)

## mpv-AnimeJaNai

在「设置 → mpv-AnimeJaNai」点 **复制配置**，将脚本行加入 `mpv.conf` 后重启播放器。无需注册滤镜或更换渲染器。[查看支持的构建和配置](docs/GUIDE.md#mpv-animejanai)

## 选择处理流程

先用 **自动匹配**。从上到下只执行第一条命中的流程，未命中时播放原画。想固定一条流程，可在主页更改「当前执行方式」。

| 用途 | 节点 | 显卡 |
| --- | --- | --- |
| 动画超分、时序稳定 | AnimeJaNai、TemporalFix | RTX 30 / 40 / 50 系 |
| 插帧 | RIFE CUDA | RTX 30 / 40 / 50 系 |
| 插帧 · PotPlayer | RIFE Vulkan | 支持 Vulkan 的显卡，无需 CUDA |
| 插帧 · PotPlayer | NVIDIA VFG | RTX 40 / 50 系 |
| 真人视频超分 · PotPlayer | NVIDIA VSR 标准超分 | RTX 20 / 30 / 40 / 50 系 |

RIFE Vulkan 通过系统内存交付画面。已有配置可在「处理流程 → 添加节点」中选择，先关闭同一播放器的其他插帧节点。

[流程和自定义模型](docs/PIPELINE.md) · [从源码构建](docs/BUILD.md) · [MIT 许可证](LICENSE) · [第三方组件与许可](THIRD_PARTY_NOTICES.md)

Frelio Video Renderer 基于 MPC Video Renderer，按 GPL v3 提供。发行包附对应源码和构建脚本。
