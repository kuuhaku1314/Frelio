# Frelio

Frelio 是 Windows x64 上的本地视频增强控制面板。它将 RIFE 插帧、AnimeJaNai 超分和其他视频处理节点编排为流程，使用 NVIDIA CUDA 原生推理。一次配置后，直接在 PotPlayer 或 mpv-AnimeJaNai 中打开视频。Frelio 界面用于修改规则、查看状态，可最小化到托盘，也可在播放时退出。

RIFE、AnimeJaNai 和 TemporalFix 的原生内核适用于 GeForce RTX 30、40、50 系。PotPlayer 的 NVIDIA VFG 支持 RTX 40、50 系。首次使用时，自动规则会检查本机后端。没有可用推理设备时仍可播放原画，PotPlayer 流程也可单独使用裁剪和尺寸缩放。 [AnimeJaNai 硬件支持](https://github.com/the-database/mpv-AnimeJaNai/releases/tag/3.12.0) · [NVIDIA VFG 硬件要求](https://docs.nvidia.com/maxine/vfx/latest/Filters/VideoFrameGeneration.html#hardware-requirements)

## PotPlayer 快速开始

1. 解压发行包到固定目录并运行 `Frelio.exe`。发行包已内置便携版 Python 3.13 与 VapourSynth R77 运行时，无需单独安装 Python 或 VapourSynth，电脑只需自备 64 位 PotPlayer。
2. 在 Frelio 打开「设置 → Frelio 滤镜」，点击「注册」，同意 Windows 的管理员提示。Windows 会将同一个系统滤镜指向当前目录。即使旧目录已经删除，也可以在新目录直接点「注册」修复。
3. 在 PotPlayer 打开「F5 → 滤镜 → 全局滤镜优先权 → 添加系统滤镜」。添加 **Frelio VapourSynth Filter**，设为「强制使用」。如果列表已有其他 VapourSynth 滤镜，将其设为「不使用」。保存并重启 PotPlayer。
4. 正常打开视频。Frelio 主页会显示选中的流程、滤镜输出和实际推理后端。

使用「添加系统滤镜」创建的条目会随新的注册路径生效，重新打开 PotPlayer 即可。如果曾用「添加外部滤镜」指定旧 `.ax` 文件，请将那一项换成上述系统滤镜。移除滤镜时，先在 PotPlayer 停用或移除该条目，再在 Frelio 点击「注销」。

发行包已内置 NVIDIA VFG。Windows 上的 RTX 40／50 系可在「处理流程」中添加「NVIDIA VFG 插帧」，或在流程菜单切换 PotPlayer 插帧后端。展开 VFG 节点，在「模型档位」选择 Low、Medium 或 High，再按需要设置插帧倍率或目标帧率。保存后重新打开视频，主页会显示本次播放使用的档位。「设置 → PotPlayer 增强支持」可查看本机显卡和运行库状态。

## 升级到新目录

1. 在「设置 → 个人数据」点击「打开目录」，然后退出 Frelio 和播放器。在资源管理器中返回上一级即可选中整个 `userdata` 文件夹。
2. 将新版解压到新文件夹，把原来的整个 **`userdata` 文件夹**复制到新版 `Frelio.exe` 旁边，再运行新版。里面的 `rules.json` 是流程和自定义模型登记，`settings.json` 是个人设置，`models/` 放自己添加的 ONNX。
3. 使用 PotPlayer 时，在新目录的 Frelio 中重新注册滤镜。使用 mpv 时，通过「设置 → mpv-AnimeJaNai → 复制配置」更新 `mpv.conf` 中的脚本路径。使用开机启动时，在新目录的设置中重新开启。

个人流程沿用保存的优先级、开关和节点顺序。新版自带的模型自动出现在选择框中，程序、滤镜及运行库均使用新解压的版本。

## mpv-AnimeJaNai

使用支持 AnimeJaNai 滤镜的 mpv-AnimeJaNai 3.12.6 构建。在 Frelio 的「设置 → mpv-AnimeJaNai」点击「复制配置」，将得到的一行加入日常使用的 `mpv.conf`。脚本路径取自本机的 Frelio 安装目录。

```ini
script="D:/Apps/Frelio/mpv/frelio.lua"
```

如果已有 AnimeJaNai 滤镜条目，先将其停用。重启 mpv 后按平时的方式打开视频。脚本读取和 PotPlayer 共用的 `userdata/rules.json`，在 mpv 中挂载 AnimeJaNai。NVIDIA 机器要在滤镜间直接传递 CUDA 帧，可在播放器配置中使用 `hwdec=nvdec` 和支持 CUDA 互操作的渲染配置，例如 `vo=gpu-next` 搭配 `gpu-api=vulkan`。Frelio 主页显示实际输出和推理后端，mpv 日志会记录所选流程及原生统计。 [已验证的 mpv 构建](https://github.com/the-database/mpv-winbuild/releases/tag/2026-11-15-41868e1757-addons-43698509897)

## 处理流程

- 在「主页 → 播放流程」选择自动匹配、原画或指定流程。
- 「性能参考」提供 RTX 5090 上 1080p 片源的实测数据，可查看单个模型耗时、不同节点顺序的吞吐，以及 PotPlayer 播放时的显卡占用和功耗。
- 主页区分目标规格和已确认的滤镜规格。实际播放掉帧与显示节奏可在播放器中查看。
- 在「处理流程」按源视频宽度、高度和帧率设置规则。新增节点放在末尾，拖动手柄即可调整顺序。播放器按列表从上到下处理各自启用的节点。自动匹配选择第一个符合条件的已启用流程，全部未命中时原画直通。
- 同一份流程可以在不同电脑上使用。要优先使用 VFG，可给第一条流程的规则选择「所需后端 → NVIDIA VFG（PotPlayer）」，下一条配置 RIFE 并选择「AnimeJaNai CUDA」。打开视频时按当前播放器、可见显卡和运行库匹配。硬件满足要求后，实际能跑到的帧率还取决于片源、节点顺序和所选模型。
- 出厂的「双增强」先用 AnimeJaNai 超分，再用 RIFE 插到目标 60 fps。升级时复制的个人流程沿用原有顺序，可以在「处理流程」拖动节点调整。高分辨率视频可在 PotPlayer 手动选择「降至 1080p 后插帧」。
- 低码率 H.264 片源出现方块或轮廓周围的碎点时，新配置可在主页手动选择「修复压缩痕迹」。已有自定义配置可在处理流程中添加「画面修复 (1×)」。DeH264 单独使用时保留源分辨率和帧率。
- 超分后的线条或纹理在相邻帧间闪动时，可手动添加「时序稳定 (TemporalFix)」并拖到超分后。模型取连续七帧，保留当前尺寸和帧率，需要等待后续三帧。
- 插帧支持固定倍率、固定帧率与按屏幕刷新率分频。超分节点可以按源尺寸选模型，也可以手动指定。PotPlayer 的「插帧 → 超分」相邻时在同一个原生节点内执行，中间帧保留在显存。
- 最小化可收起到系统托盘。可在设置中开启登录 Windows 时启动。

模型、配置字段、添加自定义模型与播放器接入方式见 [流程接口](docs/PIPELINE.md#添加自定义模型)。

## 构建与许可

构建工具、运行时目录和打包命令见 [从源码构建](docs/BUILD.md)。源码采用 [MIT 许可证](LICENSE)，第三方资产按各自许可提供。 [第三方组件](THIRD_PARTY_NOTICES.md)
