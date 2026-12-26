# Frelio 使用指南

[返回首页](../README.md) · [PotPlayer 设置](#potplayer-快速开始) · [更换渲染器](#frelio-video-renderer) · [升级](#升级到新目录) · [mpv](#mpv-animejanai) · [处理流程](#处理流程) · [性能参考](#性能参考)

## 支持的显卡

RIFE、AnimeJaNai 和 TemporalFix 的原生内核适用于 GeForce RTX 30、40、50 系。PotPlayer 的 NVIDIA VSR 标准超分支持 RTX 20、30、40、50 系，NVIDIA VFG 插帧支持 RTX 40、50 系。自动规则会检查本机后端。没有可用推理设备时仍可播放原画，PotPlayer 流程也可单独使用裁剪和尺寸缩放。 [AnimeJaNai 硬件支持](https://github.com/the-database/mpv-AnimeJaNai/releases/tag/3.12.0) · [NVIDIA VFX 要求](https://docs.nvidia.com/maxine/vfx/latest/WindowsVFXSDK/GetStartedonWindows.html) · [VFG 硬件要求](https://docs.nvidia.com/maxine/vfx/latest/Filters/VideoFrameGeneration.html#hardware-requirements)

## PotPlayer 快速开始

1. 将发行包完整解压到固定目录，在该目录运行 `Frelio.exe`。如需从桌面启动，请创建快捷方式。发行包已内置 Python 3.13、VapourSynth R82 和原生 CUDA 推理库，自备 64 位 PotPlayer 即可。桌面界面使用 WebView2。
2. 在 Frelio 的「设置 → PotPlayer 滤镜与渲染器」点 **一键注册**，在 Windows 提示中确认一次。此操作同时注册 Frelio VapourSynth Filter 和 Frelio Video Renderer。无需手动安装 VapourSynth、MPCVR 或 DirectShow BaseClasses。
3. 打开 PotPlayer，按 **F5 → 滤镜 → 全局滤镜优先权 → 添加系统滤镜**，添加 **Frelio VapourSynth Filter** 和 **Frelio Video Renderer**。已在列表里的条目无需重复添加。
4. 按下表设置优先权，点「确定」后重启 PotPlayer，直接打开视频。平常播放无需先启动 Frelio。

### Frelio Video Renderer

**从 MPCVR 切换到 FVR**　已有 Frelio 处理滤镜的用户只需更换渲染器。在新版 Frelio 中完成「一键注册」，到 PotPlayer 的「F5 → 滤镜 → 全局滤镜优先权」检查下列条目。缺少的条目用「添加系统滤镜」补上。

| 全局滤镜列表中的条目 | 勾选与优先顺序 |
| --- | --- |
| Frelio VapourSynth Filter | 勾选并设为「强制使用」，保留这项视频处理滤镜 |
| Frelio Video Renderer（FVR） | 勾选并设为「强制使用」 |
| MPC Video Renderer（原版 MPCVR）、madVR 或其他视频渲染器 | 取消强制使用，保留安装 |
| 其他 VapourSynth Filter | 取消勾选，避免同一视频重复处理 |

如果曾在「F5 → 视频」里固定渲染器，先改为自动选择。LAV 解码器、分离器和音频滤镜保持原设置。FVR 和原版 MPCVR 的 HDR、色彩和字幕设置各自独立，首次切换后请按需检查。

- **确认生效**　重启 PotPlayer，播放一段命中插帧流程的视频。打开 Frelio 主页，确认「视频渲染器」为 **Frelio Video Renderer**，「画面交付」为 **显存直通**。也可在 PotPlayer 按 Tab 查看当前渲染器。
- **已选 FVR 但显示普通交付**　检查「设置 → GPU 直连与调度」已开启、RIFE 或 VFG 在流程末尾，并检查是否有中间滤镜。只超分或原画等流程通常使用普通交付。
- **字幕**　DirectVobSub 插在两个组件之间时会改用普通交付，主页会提示。可使用 PotPlayer 内置字幕加载同名外挂 SRT、ASS。依赖 PGS 图形字幕时请先确认显示正常，也可以保留原来的字幕滤镜。
- **VFG 并行**　在「设置」中默认选择「自动」。显存直通且倍率超过 2× 时，按 VFG 输入尺寸、位深和档位估算显存需求。「自动」在输出达到 100 fps 时尝试双实例，并在基础预算外再留 1.5 GiB。「优先双实例」不限输出帧率，只检查基础预算。显存不足或无法查询时使用单实例。若同时运行其他占用显存的应用，可选「仅单实例」。选择不会修改节点的倍率或目标帧率。重新打开视频后生效。首页截图演示了手动选择「优先双实例」的 5090Pro，使用自动模式时该流程通常运行单实例。
- **回退**　如需保留 FVR 但关闭直通，在 Frelio 关闭「GPU 直连与调度」并重新打开视频。如需切回原版 MPCVR，在全局滤镜列表取消勾选 FVR，恢复原渲染器的选择，保留 Frelio VapourSynth Filter，重启播放器。
- **卸载**　先在 PotPlayer 停用两个 Frelio 条目，退出播放器，再在 Frelio 设置中点「一并注销」。原版 MPCVR 会保留。

[直连条件和实测口径](PIPELINE.md#potplayer-gpu-直连)

### 驱动与杜比视界

**驱动与诊断**　RIFE、AnimeJaNai 和 TemporalFix 使用原生 CUDA 内核，需要支持 CUDA 13 的 NVIDIA 驱动（[R580 或更新](https://docs.nvidia.com/deploy/cuda-compatibility/latest/minor-version-compatibility.html)）。无需安装 CUDA Toolkit 或 TensorRT。「设置」里的基础检查查看显卡、驱动和运行库文件。打开视频后，在「诊断」查看实际启用的模型和错误详情。

**杜比视界片源**建议使用 LAV Video Decoder 和 MPC Video Renderer，保留 10-bit，先用「只插帧」确认效果。在 MPCVR 中启用「Prefer Dolby Vision over PQ and HLG」，通过渲染器的统计信息检查是否识别到 Dolby Vision。Frelio 转发解码器提供的动态元数据，由渲染器按显示设置映射为 HDR 或 SDR。[适用范围和限制](PIPELINE.md#dolby-vision)

### NVIDIA VFG 与 VSR

发行包已内置 NVIDIA VFG。Windows 上的 RTX 40／50 系可在「处理流程」中添加「NVIDIA VFG 插帧」，或在流程菜单切换 PotPlayer 插帧后端。展开 VFG 节点，在「VFG 模型档位」选择 Low、Medium 或 High，再按需要设置插帧策略与倍率或目标帧率。点击「保存更改」后重新打开视频，主页会显示本次播放使用的档位。「设置 → PotPlayer 增强硬件支持」可查看本机显卡和运行库状态。

**真人视频可使用 NVIDIA VSR。** 在 PotPlayer 流程里添加「NVIDIA VSR 超分 2×」。一般网络视频选「普通片源」，放大时也会减轻压缩痕迹。蓝光转存等画面干净的片源可选「高码率片源」，保留更多原有纹理。两种模式均有 Low、Medium、High、Ultra 四档画质。想先超分再插帧，就把这个节点放在 RIFE 或 VFG 前面。

「串流转码前」适合在重新编码前放大干净或轻度压缩的素材，提供 Medium、Ultra 两档，需 RTX 30 系或更新的受支持显卡。日常播放已压制的视频，优先按压缩程度选择「普通片源」或「高码率片源」。[NVIDIA 对 Streaming 模式的说明](https://docs.nvidia.com/maxine/vfx/latest/Filters/VideoSuperResolution.html#streaming-modes-21-and-23)

暗部有明显噪点时，可单独添加「NVIDIA VSR 降噪」。画面轻微失焦时，可添加「NVIDIA VSR 去模糊」。两者都保留当前分辨率，按流程里的顺序运行。打开视频后，各节点在播放器内后台加载。超分准备期间先用双三次缩放，降噪和去模糊准备期间先传递各自的输入画面，主页会显示实际启用的效果。[NVIDIA 模式说明](https://docs.nvidia.com/maxine/vfx/latest/Filters/VideoSuperResolution.html#choosing-a-vsr-mode)

## 升级到新目录

1. 在「设置 → 个人数据目录」点击「打开目录」，然后退出 Frelio 和播放器。在资源管理器中返回上一级即可选中整个 `userdata` 文件夹。
2. 将新版解压到新文件夹，把原来的整个 **`userdata` 文件夹**复制到新版 `Frelio.exe` 旁边，再运行新版。里面的 `rules.json` 是流程和自定义模型登记，`settings.json` 是个人设置，`models/` 放自己添加的 ONNX。
3. **PotPlayer**　在新版中点击「一键注册」以更新两个组件的路径，无需先注销。手动指定过旧 .ax 路径时，请改用系统滤镜。之前使用原版 MPCVR 或其他渲染器时，请按[切换步骤](#frelio-video-renderer)选中 FVR，重启播放器后检查主页。
4. **mpv**　通过「设置 → mpv-AnimeJaNai → 复制配置」更新 `mpv.conf` 中的脚本路径。无需注册 DirectShow 组件。

若使用开机启动，请在新目录的设置中重新开启。

个人流程沿用保存的优先级、开关和节点顺序。新版自带的模型自动出现在选择框中，程序、滤镜及运行库均使用新解压的版本。

## mpv-AnimeJaNai

使用支持 AnimeJaNai 滤镜的 mpv-AnimeJaNai 3.12.6 构建。在 Frelio 的「设置 → mpv-AnimeJaNai」点击「复制配置」，将得到的一行加入日常使用的 `mpv.conf`。脚本路径取自本机的 Frelio 安装目录。

```ini
script="D:/Apps/Frelio/mpv/frelio.lua"
```

如果已有 AnimeJaNai 滤镜条目，先将其停用。重启 mpv 后按平时的方式打开视频。脚本读取和 PotPlayer 共用的 `userdata/rules.json`，在 mpv 中挂载 AnimeJaNai。NVIDIA 机器要在滤镜间直接传递 CUDA 帧，可在播放器配置中使用 `hwdec=nvdec` 和支持 CUDA 互操作的渲染配置，例如 `vo=gpu-next` 搭配 `gpu-api=vulkan`。Frelio 主页显示实际输出和推理后端，mpv 日志会记录所选流程及原生统计。 [已验证的 mpv 构建](https://github.com/the-database/mpv-winbuild/releases/tag/2026-11-15-41868e1757-addons-43698509897)

## 处理流程

![处理流程的匹配顺序和节点设置](images/pipelines.png)

- **自动匹配只使用从上到下第一条命中的已启用流程。** 只执行这条流程里为当前播放器启用的节点，顺序由上到下。全部未命中时播放原画。在「主页 → 当前执行方式」也可以手动指定一条流程。
- 主页区分目标规格和已确认的滤镜规格。实际播放掉帧与显示节奏可在播放器中查看。
- 在「处理流程」按源视频宽度、高度和帧率设置规则。例如「1080p 双增强」和「所有视频只插帧」都能命中时，把「1080p 双增强」排在前面即可优先使用。
- 左侧匹配顺位与右侧处理节点均支持拖动排序。所有编辑先暂存于草稿，点击底部「保存更改」（或按 `Ctrl+S`）后写入 `userdata/rules.json` 生效，也可随时「放弃修改」。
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

模型、配置字段、添加自定义模型与播放器接入方式见 [流程接口](PIPELINE.md#添加自定义模型)。

## 性能参考

「性能参考」默认展示 v0.4.0 在 RTX 5090 上 PotPlayer 全屏实播的渲染帧率、丢帧和整卡负载，同时提供 4K120 / 4K60 下 VFG 单、双实例的表现。另列的吞吐数据用于对比模型和处理顺序，不含播放器解码、显存直通和显示。

![PotPlayer 全屏实播的渲染帧率、丢帧和整卡负载参考](images/performance.png)

- **查看实播负载**　「4K120 实播」「4K60 实播」和「原生 4K」展示 v0.4.0 搭配 FVR 显存直通时的实际渲染帧率、丢帧数与整卡功耗。
- **选择并行模式**　建议保留「自动」。如果已经能稳定达到目标帧率，双实例仍会增加显存和启动开销。遇到显存紧张可尝试「仅单实例」。
- **比较模型**　「组合吞吐」和「单项吞吐」使用预解码视频，包含格式转换和普通交付，不含播放器渲染。高于目标帧率表示该测试有余量，实际播放还受解码、字幕、渲染和其他 GPU 负载影响。

[v0.4.1 升级说明](releases/v0.4.1.md) · [v0.4.0 实播对比](https://github.com/kuuhaku1314/Frelio/releases/tag/v0.4.0)。构建和自备组件见 [从源码构建](BUILD.md)。
