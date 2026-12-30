# 处理流程与模型

Frelio 将源信息和屏幕信息解析成播放计划。`frelio/policy.py` 负责选择规则和模型，`frelio/animejanai.py` 将计划编译成 AnimeJaNai 槽位并解释原生统计。PotPlayer 的滤镜和 mpv 中的 `mpv/frelio.lua` 分别读取规则。解码、计算和呈现均在播放器链路中完成。

| 接口 | 输入 | 输出 |
| --- | --- | --- |
| 规则解析 | `Source(width, height, fps, refresh, bit_depth)`、播放模式、用户设置 | `Plan(profile, reason, stages, ratio)` |
| 原生槽位编译 | 计划、推理偏好、槽位 ID | 独立会话的 `animejanai.conf` |
| mpv 滤镜控制 | 当前视频规格、播放计划 | 挂载或移除 `@frelio_aji` |
| 运行状态 | 当前槽位的原生统计 | 按节点返回 `cuda-native`、`unavailable`、`pending` 或 `inactive` |

`ratio` 是输出帧率除以源帧率的有理数。`Stage` 保存节点类型、模型标识和显示名。RIFE 节点另带上游模型版本码和切镜阈值。计划里的节点是期望配置，实际启用由统计和失败事件确认。

## PotPlayer GPU 直连

`userdata/settings.json` 中的 `gpu_delivery` 默认为 `true`。它不会注册组件、选择渲染器或改变流程顺序。普通 MPCVR、其他渲染器和 mpv 继续使用各自的交付路径。

- Frelio VapourSynth Filter 只在播放时向直接相邻的 Frelio Video Renderer 的 D3D11 输入查询私有接口。末节点为独立的 RIFE CUDA 或 VFG，且协商格式与输出位深匹配时可交付 NV12 或 P010。渲染器前插入其他滤镜、末尾还有超分或 GLSL、只开超分时，正常交付普通视频帧。
- RIFE Vulkan 通过 [rife.cpp 插件](https://github.com/playeriv65/rife.cpp/blob/v0.2.1/vapoursynth/plugin.cpp#L194-L209) 读写 VapourSynth 的系统内存帧。插件在 GPU 上插帧，FVR 通过普通视频样本接收结果。主页显示「普通交付」时，仍可在「推理后端」确认是否使用 Vulkan。切换到 FVR 不会改变插件的输出方式。
- RIFE CUDA 或 VFG 插帧前相邻的空间超分可复用仍在显存中的画面。直连保留 CPU 可读回退，输出池最多 20 帧且不超过 512 MiB。该上限只覆盖交付池。显存紧张时可关闭「GPU 直连与调度」并重新打开视频。
- VFG 并行适用于直连 FVR 且倍率超过 2× 的末尾插帧节点，不限定为 4K。同一对原帧之间需要多张中间帧时，副实例可提前生成下一张。「自动」要求输出至少 100 fps，「优先双实例」也会尝试低于 100 fps 的场景，「仅单实例」关闭并行。三种选择都保留节点原定的时间戳、倍率和档位。加载主实例后检查一次可用显存。基础预算覆盖两个实例后续的工作区、画面缓冲和渲染余量，按 VFG 实际输入尺寸、位深和档位估算。宽银幕裁切会保留长边对应的预算。「自动」比「优先双实例」额外预留 1.5 GiB。可用显存低于预算或查询失败时使用单实例。诊断日志中的 VFG memory 记录检查时的可用量和预算。重新打开视频后生效。
- 主页仅在副实例生成的预计算画面被实际采用后显示「双实例」。诊断日志的 `VFG workers` 记录实例数量，`predicted` 和 `used` 分别累计预计算与采用次数，`secondary` 是其中由副实例生成并采用的次数。实际采用次数不能直接换算为性能增幅。
- 双实例 VFG 使用 FVR 的 D3D11 渲染反馈，结合视频帧周期、屏幕刷新周期、渲染耗时和插帧耗时判断是否需要暂缓推理。只有反馈有效、已排队的画面足够且渲染或插帧负载持续较高时，才短暂让位或延后预计算。反馈缺失、过期或回退到 CPU 时不主动等待渲染器。关闭直连会恢复普通帧交付，独立渲染器仍可继续工作。
- 主页沿已连接的视频引脚识别末端渲染器，遇到不确定的分支显示「未确认」。仅在 FVR 确认实际使用显存画面后显示「显存直通」。既使用 GPU 又出现 CPU 回传时显示「部分回传」。交付记录按本次播放会话统计，首个状态变化立即记录，随后定期刷新。「渲染反馈」要求实收调度信号。`CPU fallback` 是输出池回退次数，不能据此推断显卡到屏幕全程零拷贝。诊断日志中的 `VFG graph: warming` 只表示等待可重用的精确相位，`active` 才表示已有重放。

多架构推理库中的标准版 RIFE 4.25 根据 CUDA 设备的计算能力和模型结构选择内核。SM 8.0、8.6、8.9 和 12.0 可使用融合投影、紧凑布局及中间缓存复用。SM 12.0 还会按运行时可用性启用 TMA 卷积。RIFE 4.22 Lite 继续使用常规路径。原生内核选择与播放器的交付方式独立。

性能页的普通交付吞吐计入预解码后的滤镜处理、格式转换及帧传输。4K120 实播组用同一段 1080p24、8-bit 视频，每次预热 4 秒后采集 12 秒。渲染器绘制与丢弃来自 DirectShow IQualProp，渲染帧率按绘制帧数与墙钟耗时计算。交付前的缺帧与桌面合成后的扫描输出不在计数范围内。整卡 GPU 占用由 NVML 采样，平均功耗按能耗差与时间计算。

## 统一流程配置

mpv 与 PotPlayer 共用 `userdata/rules.json`。内置的 `config/rules.json` 提供模型清单和首次使用的流程模板。个人配置使用 `schema_version: 4`，其中的 `models` 保存自定义登记。播放器按节点类型和模型 ID 合并模型，按个人配置中的顺序选择和执行流程。

升级时将整个 `userdata/` 文件夹放到新目录的 `Frelio.exe` 旁边。选中的模型缺少登记或 ONNX 时，播放状态会给出原因，节点保留在原位。 [升级到新目录](GUIDE.md#升级到新目录)

- `models.rife` 用上游版本码选择对应的 RIFE ONNX。`models.upscale` 用模型目录内的 ONNX 文件名注册超分模型。
- `pipelines` 是有序流程数组，每条流程包含 `id`、`name`、`enabled`（流程开关）、`rules_enabled`（规则集开关）、`rules`（附属准入规则数组，每条含 `name`、`enabled`、`if`）与 `nodes`（有序逻辑节点数组）。
- 「处理流程」的匹配条件可分别配置源视频宽度、高度和帧率。尺寸预设仅填入宽高范围，上下限都包含边界。
- `if.bit_depth` 可设为整数 `8` 或 `10`，省略表示不限。PotPlayer 读取进入滤镜的 VapourSynth 格式，mpv 读取解码器输出的像素格式。解码位深未知时，继续匹配其他规则。
- `{"node": "depth8"}` 按流程顺序将 10-bit 输入量化为 8-bit，其他位深直接通过。规则始终按流程入口匹配。PotPlayer 使用 zimg 有序抖动，保留尺寸、色度采样、色彩属性和时间戳。mpv 的 NVDEC P010 路径使用 `scale_cuda` 输出 NV12，常见软件解码 YUV 输入使用 `zscale`。转换 10-bit 4:2:0 片源时，mpv 的 AnimeJaNai 槽位也保留 4:2:0，让后续节点继续处理 8-bit。其他硬件表面的 10-bit 转换会在诊断中提示。HDR 片源仍使用原传递曲线。
- 每条规则可选 `if.requires_backend`。`animejanai` 检查 CUDA 显卡和 AnimeJaNai 运行库。`vfg` 与 `vsr` 分别检查 PotPlayer 及相应效果所需的显卡和运行库。省略时仅使用片源条件。所需后端不可用时继续按列表匹配，手动选定流程时直接执行该流程，并显示各节点的实际状态。
- 插帧节点默认固定 60 fps，可选 `factor`（`2`、`2.5` 或 `4` 倍）、`target_fps`（固定输出目标）或 `max_fps`（按屏幕刷新率整数分频，取不超过上限的最高帧率）。例如 `{"node": "rife", "factor": 2.5}` 使用精确的 5/2 倍率，将 24000/1001 fps 转为 60000/1001 fps。固定输出目标低于源帧率时保留源帧率。RIFE CUDA 可配置 `scene`、`model` 和 `player`（`all`、`mpv` 或 `potplayer`）。
- `vfg` 节点在 PotPlayer 中使用 NVIDIA VFG。`mode` 可取 `low`、`medium`、`high`，省略时使用 `medium`。档位可与插帧目标和切镜阈值独立配置。例如 `{"node": "vfg", "mode": "high", "factor": 2}` 表示用 High 档插到源帧率的两倍。**同一流程中，每个播放器只可启用一个插帧节点。** RIFE CUDA、RIFE Vulkan 与 VFG 的适用播放器重叠时互斥。配置 `{"node": "rife", "player": "mpv"}` 和 `{"node": "vfg"}` 即可让两个播放器各用一种。
- `{"node": "rifecpp", "level": "quality", "target_fps": 60}` 在 PotPlayer 中用 rife.cpp 的 Vulkan 内核插帧，无需 CUDA。`level` 可取 `smooth`、`balanced`、`quality`（默认），是允许使用的最高档，显卡来不及时自动降档，仍来不及则少补几帧。帧率选项与 `rife` 相同，切镜由插件判断。画面经内存交付，不使用显存直通。规则条件 `if.requires_backend: "rifecpp"` 检查插件、模型、时间戳桥接库及可用的 Vulkan 设备。桥接库只为这个节点校正帧时长及源帧编号，无需 CUDA。插件使用 CPU 或因性能不足跳过补帧时，主页会提示。
- `{"node": "vsr", "source": "high_bitrate", "quality": "high"}` 在 PotPlayer 中对高码率、压缩痕迹少的片源做 2× 超分。省略 `source` 或指定 `standard` 使用普通片源模式。两种模式均保留帧率，默认画质为 `high`。模型准备期间先输出双三次缩放画面。
- `{"node": "vsr", "source": "streaming", "quality": "medium"}` 是面向串流转码前的 2× 超分。可选 `medium`（默认，SDK 模式 21）或 `ultra`（模式 23），需要 Ampere 或更新的受支持 GPU。流程启用此节点并使用规则条件 `if.requires_backend: "vsr"` 时，匹配会检查该模式的显卡要求。[NVIDIA Streaming 模式](https://docs.nvidia.com/maxine/vfx/latest/Filters/VideoSuperResolution.html#streaming-modes-21-and-23)
- `{"node": "vsr_denoise", "quality": "medium"}` 降低噪点，`{"node": "vsr_deblur", "quality": "medium"}` 处理轻微模糊。两个节点保留输入尺寸和帧率，准备期间传递该节点的输入帧。两者与普通、高码率超分均可选 `low`、`medium`、`high`、`ultra`。降噪和去模糊默认使用 `medium`。处理顺序取自流程，节点在首次请求帧时后台加载，诊断页分别报告实际状态。[NVIDIA VSR 模式](https://docs.nvidia.com/maxine/vfx/latest/Filters/VideoSuperResolution.html#choosing-a-vsr-mode)
- `upscale` 支持选择具体模型或自动选择（`source`）。输入宽 ≤ 1280 且高 ≤ 720 使用 SD Compact，其余使用设置中的 HD 模型。另有 `resize`、`crop`、`shader` 和 `vs` 节点。
- `restore` 使用 `models.restore` 中登记的单帧 1× 修复模型，例如 `{"node": "restore", "model": "deh264"}`。DeH264 用于 H.264 压缩痕迹。所有新节点都追加到列表末尾，拖动后按保存的顺序执行。修复放在插帧前时，插帧模型读取修复后的源帧。放在插帧后时，修复模型也会处理生成的中间帧。
- `temporalfix` 使用 `models.temporalfix` 登记的七帧 1× TemporalFix 模型，例如 `{"node": "temporalfix", "model": "s1"}`。在节点输入帧率为 24 fps 时，三帧前瞻约为 125 ms。脚本保持中心帧的时间戳及色彩标记，缓存按当前流程的时间窗口分配。时序稳定与插帧的先后同样由列表决定。
- 自动匹配按流程列表从上到下检查已启用的流程，**命中第一条即停止，只执行该流程中适用于当前播放器的已启用节点**。关闭规则集或没有启用的子规则时，该流程匹配所有视频，适合放在列表末尾兜底。有启用的子规则时，命中其中任意一条即可。全部流程未命中时原画直通。
- 两个播放器读取同一个 `nodes` 列表。mpv 将节点按顺序编译为一个或多个原生 AnimeJaNai 滤镜，NVDEC 路径在滤镜间传递 CUDA 帧。PotPlayer 的 VapourSynth 脚本在相邻模型间复用原生节点，每组最多四个模型。当时序稳定需要读取插帧生成的相邻帧时，脚本将插帧输出连接到下一组模型。

mpv 脚本在打开视频或配置变更时请求一次播放计划，之后由 mpv 内部运行滤镜。PotPlayer 在打开视频或重载滤镜时读取配置。

mpv 的单个原生槽位容纳最多四个画面处理模型，RIFE 可位于槽位首尾。配置为「修复 → RIFE → 超分」时，第一段执行修复，第二段执行 RIFE 和超分。「RIFE → 超分 → 时序稳定」会分开插帧和时序推理，以保留指定顺序。若流程需要执行 PotPlayer 专用的缩放、裁剪、vs-placebo 或 VapourSynth 节点，mpv 会原画直通，主页显示原因。自定义 ONNX 的输入输出、形状和算子需要与所选节点及上游后端匹配。

## 添加自定义模型

1. 在「设置 → 个人数据目录」打开 `userdata/`。将 1× 修复、2× 超分和 TemporalFix 模型放进 `models/onnx/`，RIFE 模型放进 `models/rife/`。RIFE 文件名与上游版本码对应，例如 `4262` 对应 `rife_v4.26_heavy.onnx`。
2. 在「设置 → 统一流程配置」打开 `userdata/rules.json`。按模型种类在 `models` 中添加独立的 ID、文件名或版本码，保留原有登记。保存后点击「处理流程」右上角「••• → 从磁盘重新读取配置」，便可选择该模型。以下是合并到个人配置的示例片段，文件名和版本码请与实际下载的模型核对。

```json
{
  "models": {
    "rife": {
      "rife426heavy": {
        "label": "RIFE 4.26 Heavy",
        "code": 4262
      }
    },
    "upscale": {
      "my_model": {
        "label": "自定义 2× 超分",
        "file": "2x_MyCustomModel_fp16.onnx"
      }
    }
  }
}
```

老 DVD 动画若有颜色溢出线稿的问题，可在 `models.restore` 中登记 Sirosky 的 `1x_AniSD_DB_i2_SPAN_85K_fp32.onnx`，在超分前使用。该可选权重采用 CC BY-NC 4.0。[AniSD DeBleed 下载](https://github.com/Sirosky/Upscale-Hub/releases/tag/AniSD) · [模型许可](https://github.com/Sirosky/Upscale-Hub/blob/main/LICENSE.md)

> **自定义模型**　PotPlayer 和 mpv 的 AnimeJaNai 节点通过 libaji 的 `aji.dll` 加载 `aji_cuda.dll`。这个后端只运行原生 CUDA 内核，无需编译 TensorRT 引擎。自定义 ONNX 的输入输出格式、形状与算子需匹配上游内核，例如兼容的 FP16 SPAN 或 Compact 模型。加载失败时可查看 `data/potplayer/logs/` 或 mpv 日志。

## PotPlayer 的 libaji 节点

`potplayer/runtime.json` 记录可选 GLSL 节点所用的 Placebo 插件路径。播放条件使用共享的 `userdata/rules.json`，由 `potplayer/frelio.vpy` 读取。自定义着色器可以放在 `userdata/shaders/`，从节点中浏览选择后按相对于 `userdata/` 的路径保存。

`libaji` 是独立的 VapourSynth C++ 节点，可由 `vspipe` 或 PotPlayer 的 DirectShow 外部滤镜调用。它接受宽高为偶数、固定尺寸的 `YUV420P8` 和 `YUV420P10`，支持插帧、单帧修复、超分和时序稳定，并保持输入位深。内置权重从 `runtime/animejanai/` 加载，个人权重从 `userdata/models/` 加载。执行时需要有匹配的 CUDA 原生内核。

PotPlayer 的 10-bit 输出使用 `P010`。Frelio 的外部滤镜将解码器提供的 BT.2020、PQ 和 HLG 标记传入处理链，并按现有 DirectShow 路径转发解码器提供的 HDR 亮度元数据。向屏幕输出 HDR 取决于播放器使用的渲染器和显示设置。

多显卡机器按进程可见的 CUDA 设备顺序选择。PotPlayer 的内置推理节点共用第一张满足所选后端要求的显卡，含可用 VFG 节点时优先满足 VFG。mpv 使用其解码链提供的 CUDA 设备。显卡列表和运行库检查用于播放前匹配，诊断页显示原生运行日志中的实际 GPU。

VFG 运行库位于发行包的 `runtime/nvidia-vfg/`，适用于 Windows 上的 RTX 40／50 系。VFG 接收 8-bit RGBA 或 10-bit RGB10A2，格式转换在 CUDA 上完成。VFG 后紧接可融合的 AnimeJaNai 空间超分时，两个步骤共用 CUDA 上下文和流，中间帧保留在显存。VFG 初始化失败时，诊断页会显示原因，后续超分节点仍按配置运行。

在 Frelio 设置中一键注册 **Frelio VapourSynth Filter** 和 **Frelio Video Renderer**，然后在 PotPlayer 手动添加并启用。注册同时会在 `.ax` 旁写入独立脚本配置，供该滤镜加载。可直接在 PotPlayer 打开视频，Frelio 主页显示输出分辨率、帧率、命中流程与原生内核状态。

`data/potplayer/status.json` 记录滤镜输入和输出的帧规格。实时送帧情况可结合播放器的掉帧数、队列和抖动判断。处理首帧时，节点检查所选模型的 CUDA 内核，并将结果写入 `data/potplayer/logs/`。

空间处理保留源帧时长。PotPlayer 的 RIFE CUDA、RIFE Vulkan 和 VFG 按插帧相位细分输入帧的实际时间间隔。解码端跳过源帧或片源帧率变化时，输出保留经过的播放时间。

插帧和随后的单帧超分或修复在同一原生节点内运行时，切镜和片尾有时需要多次显示同一张源帧。连续输出时，滤镜会复用这张图像的空间处理结果，并为每次输出分别设置时间戳。TemporalFix 按相邻帧的时序窗口取样。

`userdata/settings.json` 中的 `reuse_duplicates` 默认为 `true`。PotPlayer 的独立 AnimeJaNai 空间处理链包含超分时，使用 libaji 的静帧判定，预读后续两个输入帧。检测器比较当前画面与最近一次实际超分的输入，检查局部变化和渐变。完全相同的画面可直接沿用结果。跳转、切镜标记或色彩标记变化会清除参考帧。检测器不可用时自动回到精确判重。诊断日志记录复用数和处理总数。

PotPlayer 的 RIFE CUDA、VFG、两者各自与超分融合的节点、独立 1× 修复和 NVIDIA VSR 采用精确判定，比较 Y、U、V 的有效像素、色彩和场序。各节点从当前帧继承时间戳、时长和其他逐帧属性。含 TemporalFix 的时序节点始终按完整窗口工作。

兼容的 mpv-AnimeJaNai 构建将此开关传给原生 `reuse_held_frames`。上游对纯空间处理链按静帧阈值决定是否复用，在含 RIFE 或时序模型的槽位内会关闭这项复用。[上游滤镜实现](https://github.com/the-database/mpv/blob/41868e1757bea768b07b0e020aa11b9654772c22/video/filter/vf_animejanai.c#L964-L986)

外部滤镜位于 `data/potplayer/external-filter/frelio_vapoursynth_filter_64.ax`，使用 Frelio 独立的 DirectShow 类标识。跳转和停止播放时，滤镜暂停接收新请求，等已发出的异步取帧回调结束，再释放脚本。 [重建滤镜](BUILD.md#单独构建和更新组件)

### Dolby Vision

PotPlayer 的 Frelio 滤镜通过 [DirectShow 的 IMediaSideData 接口](https://github.com/Nevcairiel/LAVFilters/blob/master/include/IMediaSideData.h) 接收和转发 Dolby Vision RPU、V1 和 V2 元数据。原帧使用自身的数据，RIFE 和 VFG 生成的中间帧沿用前一张源帧的数据。Frelio 不会为新画面重新生成 Dolby Vision 元数据。自定义节点需要保留源帧序号，解码器和渲染器也需要支持相应的接口。

建议使用 10-bit 输出，关闭「10-bit 转 8-bit」。超分、裁剪或改变色彩的节点可能使画面与原始元数据不再匹配。排查时先保留单个插帧节点，对照关闭增强前后 MPC Video Renderer 统计中的 `DolbyVision Profile`。只显示 P010 或 HDR 不能确认渲染器已识别 Dolby Vision。

验证范围为 LAV Video Decoder 与 MPC Video Renderer 下的 Profile 5 和 8.1。最终 HDR 或 SDR 映射由渲染器完成。此功能不包含增强层合成、显示器原生 Dolby Vision 信号输出或 mpv 路径。
