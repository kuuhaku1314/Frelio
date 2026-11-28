# Frelio

Frelio 是 Windows x64 上的本地视频增强控制面板。它将 RIFE 插帧、AnimeJaNai 超分和其他视频处理节点编排为流程，使用 NVIDIA CUDA 原生推理。一次配置后，直接在 PotPlayer 或 mpv-AnimeJaNai 中打开视频。Frelio 界面用于修改规则、查看状态，可最小化到托盘，也可在播放时退出。

## PotPlayer 快速开始

1. 解压发行包到固定目录并运行 `Frelio.exe`。发行包已内置便携版 Python 3.13 与 VapourSynth R77 运行时，无需单独安装 Python 或 VapourSynth，电脑只需自备 64 位 PotPlayer。
2. 在 Frelio 打开「设置 → Frelio 滤镜」，点击「注册」，同意 Windows 的管理员提示。Windows 会记录解压目录中的 `.ax` 路径，移动目录后请重新注册。
3. 在 PotPlayer 打开「F5 → 滤镜 → 全局滤镜优先权 → 添加系统滤镜」。添加 **Frelio VapourSynth Filter**，设为「强制使用」。如果列表已有其他 VapourSynth 滤镜，将其设为「不使用」。保存并重启 PotPlayer。
4. 正常打开视频。Frelio 主页会显示选中的流程、滤镜输出和实际推理后端。

移除滤镜时，先在 PotPlayer 停用或移除该条目，再在 Frelio 点击「注销」。

## mpv-AnimeJaNai

使用支持 AnimeJaNai 滤镜的 mpv-AnimeJaNai 3.12.6 构建。在 Frelio 的「设置 → mpv-AnimeJaNai」点击「复制配置」，将脚本项加入日常使用的 `mpv.conf`。以下是配置示例，脚本项使用 Frelio 安装目录中的实际路径。

```ini
vo=gpu-next
gpu-api=vulkan
hwdec=nvdec
script="D:/Apps/Frelio/mpv/frelio.lua"
```

如果已有 AnimeJaNai 滤镜条目，先将其停用。重启 mpv 后按平时的方式打开视频。脚本读取和 PotPlayer 共用的 `data/rules.json`，在 mpv 中挂载 AnimeJaNai。Frelio 主页显示实际输出和推理后端，mpv 日志也会记录所选流程及原生统计。播放器可以放在自己的目录，快捷键沿用播放器配置。 [已验证的 mpv 构建](https://github.com/the-database/mpv-winbuild/releases/tag/2026-11-15-41868e1757-addons-43698509897)

## 处理流程

- 在「主页 → 播放流程」选择自动匹配、原画或指定流程。
- 在「处理流程」按源视频宽度、高度和帧率设置规则，按顺序排列节点。自动匹配选择第一个符合条件的已启用流程，全部未命中时原画直通。
- RIFE 支持固定倍率、固定帧率与按屏幕刷新率分频。超分节点可以按源尺寸选模型，也可以手动指定。PotPlayer 的相邻「RIFE → 超分」在同一个原生节点内完成，中间帧保留在显存。
- 最小化可收起到系统托盘。可在设置中开启登录 Windows 时启动。

模型、配置字段、添加自定义模型与播放器接入方式见 [流程接口](docs/PIPELINE.md#添加自定义模型)。

## 构建与许可

构建工具、运行时目录和打包命令见 [从源码构建](docs/BUILD.md)。源码采用 [MIT 许可证](LICENSE)，第三方资产按各自许可提供。 [第三方组件](THIRD_PARTY_NOTICES.md)
