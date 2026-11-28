# Frelio

Frelio 是 Windows x64 上的本地视频增强控制面板。它将 RIFE 插帧、AnimeJaNai 超分和其他视频处理节点编排为流程，使用 NVIDIA CUDA 原生推理。支持通过 VapourSynth 接入 PotPlayer，或通过 IPC 控制 mpv-AnimeJaNai。

## PotPlayer 快速开始

1. 解压发行包到固定目录并运行 `Frelio.exe`。电脑需要 64 位 PotPlayer、64 位 Python 3.13 和 VapourSynth R77。
2. 在 Frelio 打开「设置 → Frelio 滤镜」，点击「注册」，同意 Windows 的管理员提示。Windows 会记录解压目录中的 `.ax` 路径，移动目录后请重新注册。
3. 在 PotPlayer 打开「F5 → 滤镜 → 全局滤镜优先权 → 添加系统滤镜」。添加 **Frelio VapourSynth Filter**，设为「强制使用」。如果列表已有其他 VapourSynth 滤镜，将其设为「不使用」。保存并重启 PotPlayer。
4. 正常打开视频。Frelio 主页会显示选中的流程、滤镜输出和实际推理后端。

移除滤镜时，先在 PotPlayer 停用或移除该条目，再在 Frelio 点击「注销」。

## mpv-AnimeJaNai

将兼容的 mpv-AnimeJaNai 3.12.6 播放器放入 `runtime/`，主程序路径为 `runtime/mpv.exe`。可从 Frelio 打开视频，也可运行 `Frelio.exe --screen 1 --fullscreen "D:\视频\示例.mkv"`。 [mpv-AnimeJaNai 3.12.6](https://github.com/the-database/mpv-AnimeJaNai/releases/tag/3.12.6)

## 处理流程

- 在「主页 → 播放流程」选择自动匹配、原画或指定流程。
- 在「处理流程」按源视频宽度、高度和帧率设置规则，按顺序排列节点。自动匹配选择第一个符合条件的已启用流程，全部未命中时原画直通。
- RIFE 支持固定倍率、固定帧率与按屏幕刷新率分频。超分节点可以按源尺寸选模型，也可以手动指定。PotPlayer 的相邻「RIFE → 超分」在同一个原生节点内完成，中间帧保留在显存。
- 最小化可收起到系统托盘。可在设置中开启登录 Windows 时启动。

模型、配置字段和播放器接入方式见 [流程接口](docs/PIPELINE.md)。

## 构建与许可

构建工具、运行时目录和打包命令见 [从源码构建](docs/BUILD.md)。源码采用 [MIT 许可证](LICENSE)，第三方资产按各自许可提供。 [第三方组件](THIRD_PARTY_NOTICES.md)
