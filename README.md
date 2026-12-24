# Frelio

Frelio 是 Windows x64 上的本地视频增强控制面板。它将 RIFE 插帧、AnimeJaNai 超分和其他视频处理节点编排为流程，使用 NVIDIA CUDA 原生推理。一次配置后，直接在 PotPlayer 或 mpv-AnimeJaNai 中打开视频。Frelio 界面用于修改规则、查看状态，可最小化到托盘，也可在播放时退出。

![Frelio 主页实时状态](docs/images/home.png)

| 处理流程工作台（拖拽编排 + 草稿保存） | 性能参考（RTX 5090 实测） |
| :---: | :---: |
| ![Frelio 处理流程](docs/images/pipelines.png) | ![Frelio 性能参考](docs/images/performance.png) |

RIFE、AnimeJaNai 和 TemporalFix 的原生内核适用于 GeForce RTX 30、40、50 系。PotPlayer 的 NVIDIA VSR 标准超分支持 RTX 20、30、40、50 系，NVIDIA VFG 插帧支持 RTX 40、50 系。自动规则会检查本机后端。没有可用推理设备时仍可播放原画，PotPlayer 流程也可单独使用裁剪和尺寸缩放。 [AnimeJaNai 硬件支持](https://github.com/the-database/mpv-AnimeJaNai/releases/tag/3.12.0) · [NVIDIA VFX 要求](https://docs.nvidia.com/maxine/vfx/latest/WindowsVFXSDK/GetStartedonWindows.html) · [VFG 硬件要求](https://docs.nvidia.com/maxine/vfx/latest/Filters/VideoFrameGeneration.html#hardware-requirements)

## PotPlayer 快速开始

1. 将发行包完整解压到固定目录，在该目录运行 `Frelio.exe`。如需从桌面启动，请创建快捷方式。发行包已内置 Python 3.13、VapourSynth R82 和原生 CUDA 推理库，自备 64 位 PotPlayer 即可。桌面界面使用 WebView2。
2. 在 Frelio 打开「设置 → PotPlayer 外部滤镜」，点击「注册」，同意 Windows 的管理员提示。Windows 会将同一个系统滤镜指向当前目录。即使旧目录已经删除，也可以在新目录直接点「注册」修复。
3. 在 PotPlayer 打开「F5 → 滤镜 → 全局滤镜优先权 → 添加系统滤镜」。添加 **Frelio VapourSynth Filter**，设为「强制使用」。如果列表已有其他 VapourSynth 滤镜，将其设为「不使用」。保存并重启 PotPlayer。
4. 使用 PotPlayer 当前的视频渲染器打开视频即可，包括 PotPlayer 自带的渲染器。Frelio 滤镜先处理视频帧，再将结果交给渲染器显示。主页会显示选中的流程、滤镜输出和实际推理后端。

使用「添加系统滤镜」创建的条目会随新的注册路径生效，重新打开 PotPlayer 即可。如果曾用「添加外部滤镜」指定旧 `.ax` 文件，请将那一项换成上述系统滤镜。移除滤镜时，先在 PotPlayer 停用或移除该条目，再在 Frelio 点击「注销」。

**驱动与诊断**　RIFE、AnimeJaNai 和 TemporalFix 使用原生 CUDA 内核，需要支持 CUDA 13 的 NVIDIA 驱动（[R580 或更新](https://docs.nvidia.com/deploy/cuda-compatibility/latest/minor-version-compatibility.html)）。无需安装 CUDA Toolkit 或 TensorRT。「设置」里的基础检查查看显卡、驱动和运行库文件。打开视频后，在「诊断」查看实际启用的模型和错误详情。

**杜比视界片源**建议使用 LAV Video Decoder 和 MPC Video Renderer，保留 10-bit，先用「只插帧」确认效果。在 MPCVR 中启用「Prefer Dolby Vision over PQ and HLG」，通过渲染器的统计信息检查是否识别到 Dolby Vision。Frelio 转发解码器提供的动态元数据，由渲染器按显示设置映射为 HDR 或 SDR。[适用范围和限制](docs/PIPELINE.md#dolby-vision)

发行包已内置 NVIDIA VFG。Windows 上的 RTX 40／50 系可在「处理流程」中添加「NVIDIA VFG 插帧」，或在流程菜单切换 PotPlayer 插帧后端。展开 VFG 节点，在「VFG 模型档位」选择 Low、Medium 或 High，再按需要设置插帧策略与倍率或目标帧率。点击「保存更改」后重新打开视频，主页会显示本次播放使用的档位。「设置 → PotPlayer 增强硬件支持」可查看本机显卡和运行库状态。

**真人视频可使用 NVIDIA VSR。** 在 PotPlayer 流程里添加「NVIDIA VSR 超分 2×」。一般网络视频选「普通片源」，放大时也会减轻压缩痕迹。蓝光转存等画面干净的片源可选「高码率片源」，保留更多原有纹理。两种模式均有 Low、Medium、High、Ultra 四档画质。想先超分再插帧，就把这个节点放在 RIFE 或 VFG 前面。

「串流转码前」适合在重新编码前放大干净或轻度压缩的素材，提供 Medium、Ultra 两档，需 RTX 30 系或更新的受支持显卡。日常播放已压制的视频，优先按压缩程度选择「普通片源」或「高码率片源」。[NVIDIA 对 Streaming 模式的说明](https://docs.nvidia.com/maxine/vfx/latest/Filters/VideoSuperResolution.html#streaming-modes-21-and-23)

暗部有明显噪点时，可单独添加「NVIDIA VSR 降噪」；画面轻微失焦时，可添加「NVIDIA VSR 去模糊」。两者都保留当前分辨率，按流程里的顺序运行。打开视频后，各节点在播放器内后台加载。超分准备期间先用双三次缩放，降噪和去模糊准备期间先传递各自的输入画面，主页会显示实际启用的效果。[NVIDIA 模式说明](https://docs.nvidia.com/maxine/vfx/latest/Filters/VideoSuperResolution.html#choosing-a-vsr-mode)

## 升级到新目录

1. 在「设置 → 个人数据目录」点击「打开目录」，然后退出 Frelio 和播放器。在资源管理器中返回上一级即可选中整个 `userdata` 文件夹。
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

- **自动匹配只使用从上到下第一条命中的已启用流程。** 只执行这条流程里为当前播放器启用的节点，顺序由上到下。全部未命中时播放原画。在「主页 → 当前执行方式」也可以手动指定一条流程。
- 「性能参考」以 RTX 5090 实测常用的超分、修复和插帧组合，可对照先超分与先插帧的处理速度。「原生 4K」单列 3840×2160 片源直接插帧的结果。单个模型耗时和 PotPlayer 实播负载也可分别查看。
- 主页区分目标规格和已确认的滤镜规格。实际播放掉帧与显示节奏可在播放器中查看。
- 在「处理流程」按源视频宽度、高度和帧率设置规则。例如「1080p 双增强」和「所有视频只插帧」都能命中时，把「1080p 双增强」排在前面即可优先使用。左侧匹配顺位与右侧处理节点均支持拖动排序；所有编辑先暂存于草稿，点击底部「保存更改」（或按 `Ctrl+S`）后写入 `userdata/rules.json` 生效，也可随时「放弃修改」。
- 「视频位深」可选不限、8-bit 或 10-bit。想为 10-bit 使用较轻的流程，可将这条流程排在通用流程前面，并在规则中选择 10-bit。主页显示进入滤镜的实际位深。
- 想保留模型档位，也可在「添加节点」选择「10-bit 转 8-bit」，拖到超分和插帧之前。10-bit 视频从该节点起用 8-bit 处理，8-bit 输入会直接跳过。转换会减少可用色阶，HDR 片源保留原有传递曲线。mpv 的 NVDEC 路径在显存内完成 P010 → NV12 转换。
- 同一份流程可以在不同电脑上使用。要优先使用 VFG，可给第一条流程的规则选择「所需后端 → NVIDIA VFG（PotPlayer）」，下一条配置 RIFE 并选择「AnimeJaNai CUDA」。打开视频时按当前播放器、可见显卡和运行库匹配。硬件满足要求后，实际能跑到的帧率还取决于片源、节点顺序和所选模型。
- 出厂「双增强」优先在支持 VFG 的 PotPlayer 上先用 AnimeJaNai 超分，再用 NVIDIA VFG High 插到 60 fps。1080p 片源输出 4K。mpv 和没有 VFG 的 PotPlayer 自动匹配「双增强 · RIFE」，使用 RIFE 4.25。高分辨率片源可在 PotPlayer 手动选择「降至 1080p 后插帧」。
- 「设置 → 新建插帧节点的默认模型」可选已安装的 RIFE 模型或 NVIDIA VFG Low、Medium、High。打开「处理流程 → 添加节点」，首个插帧选项会带入所选模型。已有流程可通过流程菜单切换 PotPlayer 插帧后端，再展开节点调整档位。
- 低码率 H.264 片源出现方块或轮廓周围的碎点时，新配置可在主页手动选择「修复压缩痕迹」。已有自定义配置可在处理流程中添加「压缩修复 (DeH264 1×)」。DeH264 单独使用时保留源分辨率和帧率。
- 超分后的线条或纹理在相邻帧间闪动时，可手动添加「时序稳定 (TemporalFix 1×)」并拖到超分后。模型取连续七帧，保留当前尺寸和帧率，需要等待后续三帧。
- **同一流程里，每个播放器只能启用一个插帧节点。** PotPlayer 的 RIFE 与 VFG 互斥。若希望 mpv 用 RIFE、PotPlayer 用 VFG，在 RIFE 节点的「适用播放器」里选择「仅 mpv」，然后添加 VFG。
- 插帧可选择固定倍率、固定目标帧率或按显示器刷新率上限分频。选「固定 2.5×」时，23.976 fps 片源输出约 59.94 fps，24.000 fps 片源输出 60 fps。需要两种片源都输出 60 fps 时选「固定目标帧率」。
- 「设置 → 默认模型与行为 → 重复帧复用」默认开启。PotPlayer 和 mpv 的独立 AnimeJaNai 超分可沿用近似静帧的超分结果。PotPlayer 的 RIFE、VFG、NVIDIA VSR 和单独的逐帧修复只复用完全相同的画面。每个输出时刻照常送帧。改变开关后重新打开视频即可生效。
- 超分节点可以按源尺寸选模型，也可以手动指定。PotPlayer 的「插帧 → 超分」相邻时在同一个原生节点内执行，中间帧保留在显存。
- 最小化可收起到系统托盘。可在设置中开启登录 Windows 时启动。

模型、配置字段、添加自定义模型与播放器接入方式见 [流程接口](docs/PIPELINE.md#添加自定义模型)。

## 构建与许可

构建工具、运行时目录和打包命令见 [从源码构建](docs/BUILD.md)。源码采用 [MIT 许可证](LICENSE)，第三方资产按各自许可提供。 [第三方组件](THIRD_PARTY_NOTICES.md)
