# 流程接口 v1

Frelio 将源信息和屏幕信息解析成播放计划。`policy.py` 负责选择规则和模型，`animejanai.py` 将计划编译成 AnimeJaNai 槽位并解释原生统计。PotPlayer 的滤镜和 mpv 中的 `mpv/frelio.lua` 分别读取规则。解码、计算和呈现均在播放器链路中完成。

| 接口 | 输入 | 输出 |
| --- | --- | --- |
| 规则解析 | `Source(width, height, fps, refresh, display)`、播放模式、用户设置 | `Plan(profile, reason, stages, ratio)` |
| 原生槽位编译 | 计划、推理偏好、槽位 ID | 独立会话的 `animejanai.conf` |
| mpv 滤镜控制 | 当前视频规格、播放计划 | 挂载或移除 `@frelio_aji` |
| 运行状态 | 当前槽位的原生统计 | 按节点返回 `cuda-native`、`unavailable`、`pending` 或 `inactive` |

`ratio` 是输出帧率除以源帧率的有理数。`Stage` 保存节点类型、模型标识和显示名。RIFE 节点另带上游模型版本码和切镜阈值。计划里的节点是期望配置，实际启用由统计和失败事件确认。

## 统一流程配置

mpv 与 PotPlayer 共用 `data/rules.json` 中的流程和模型。配置使用 `schema_version: 3`，初始模板位于仓库根目录的 `rules.json`。

- `models.rife` 用上游版本码选择对应的 RIFE ONNX。`models.upscale` 用模型目录内的 ONNX 文件名注册超分模型。
- `pipelines` 是有序流程数组，每条流程包含 `id`、`name`、`enabled`（流程开关）、`rules_enabled`（规则集开关）、`rules`（附属准入规则数组，每条含 `name`、`enabled`、`if`）与 `nodes`（有序逻辑节点数组）。
- 「处理流程」的匹配条件可分别配置源视频宽度、高度和帧率。尺寸预设仅填入宽高范围，上下限都包含边界。
- `rife` 节点可选 `factor`（固定 `2`× / `4`×）、`target_fps`（固定输出目标）或 `max_fps`（按屏幕刷新率整数分频，取不超过上限的最高帧率）。固定输出目标低于源帧率时保留源帧率。每个播放器在一个流程中最多启用一个 RIFE，可配置 `scene`、`model` 和 `player`（`all`、`mpv` 或 `potplayer`）。
- `upscale` 支持选择具体模型或自动选择（`source`）。输入宽 ≤ 1280 且高 ≤ 720 使用 SD Compact，其余使用设置中的 HD 模型。另有 `resize`、`crop`、`shader` 和 `vs` 节点。
- 自动匹配时从上到下选择第一个符合条件的已启用流程。规则集关闭或没有启用的子规则时，该流程匹配所有视频。有启用的子规则时，命中任意一条即可。若全部未命中，则原画直通。
- mpv 将 `rife` 和 `upscale` 编译为原生 AnimeJaNai 槽位。PotPlayer 可以单独调用 `libaji` 做插帧或超分，紧邻的 `rife → upscale` 在一个节点中执行，两步之间的帧保留在显存。两个播放器用同一方式计算自适应插帧倍率。

mpv 脚本在打开视频或配置变更时请求一次播放计划，之后由 mpv 内部运行滤镜。PotPlayer 在打开视频或重载滤镜时读取配置。

上游槽位支持按顺序运行多个超分模型，以及在整个超分链之前或之后执行一个 RIFE 节点。因此 v1 允许最多四个超分节点和一个首尾 RIFE 节点。各模式通过同一接口生成计划。任意 ONNX 的输入输出、形状和算子需要与所选模型节点及上游后端匹配。

## 添加自定义模型

不需要改代码，按下面两步即可在界面与规则中使用自己的模型：

1. **放入模型文件**（可在 Frelio 的「设置 → 本地 ONNX / RIFE 模型目录」直接打开）：
   - 超分模型（`.onnx`）放入 `runtime/animejanai/onnx/`
   - RIFE 模型（`.onnx`）放入 `runtime/animejanai/rife/`（文件名须与上游版本码对应，例如 `425` → `rife_v4.25.onnx`、`4221` → `rife_v4.22_lite.onnx`、`4262` → `rife_v4.26_heavy.onnx`）
2. **在 `data/rules.json` 的 `models` 中登记**（可在 Frelio「设置 → 统一流程配置」点「打开文件」编辑，保存后重新打开 Frelio 或在「处理流程」重新读取配置即可在下拉框中选择）：

```json
"models": {
  "rife": {
    "rife425": {"label": "RIFE 4.25", "code": 425},
    "rife426heavy": {"label": "RIFE 4.26 Heavy", "code": 4262}
  },
  "upscale": {
    "performance": {"label": "AnimeJaNai HD Performance 2×", "file": "2x_AnimeJaNai_HD_V3.1_Performance_SPANF3_b5f48_unshuffle_fp16.onnx"},
    "my_model": {"label": "自定义 2× 超分", "file": "2x_MyCustomModel_fp16.onnx"}
  }
}
```

> **兼容性说明**：Frelio 使用 `aji.dll`（`animejanai-inference`）的 CUDA 原生推理内核，新加入的超分 ONNX 需在输入输出格式、形状与算子上匹配上游内核（如 AnimeJaNai 系列及兼容的 FP16 SPAN / Compact 架构）；不兼容的模型会在首帧校验时在主页标记为不可用，详细原因记录在 `data/potplayer/logs/` 或 mpv 日志中。

## PotPlayer 的 libaji 节点

`potplayer/runtime.json` 记录可选 GLSL 节点所用的 Placebo 插件路径。播放条件使用共享的 `data/rules.json`，由 `potplayer/frelio.vpy` 读取。可在主页手动选择 4× 双增强。

`libaji` 是独立的 VapourSynth C++ 节点，可由 `vspipe` 或 PotPlayer 的 DirectShow 外部滤镜调用。它接受宽高为偶数、固定尺寸的 `YUV420P8` 和 `YUV420P10`，可执行插帧、2× 超分或两者，并保持输入位深。模型文件放在 `runtime/animejanai/rife` 和 `runtime/animejanai/onnx`。执行时需要有匹配的 CUDA 原生内核。

PotPlayer 的 10-bit SDR 输出使用 `P010`。内置 Direct3D 11 视频渲染器配合「10 位输出」是已验证的组合。

在 Frelio 设置中注册 **Frelio VapourSynth Filter**，然后在 PotPlayer 手动添加和启用。注册同时会在 `.ax` 旁写入独立脚本配置，供该滤镜加载。可直接在 PotPlayer 打开视频，Frelio 主页显示输出分辨率、帧率、命中流程与原生内核状态。

`data/potplayer/status.json` 记录滤镜输入和输出的帧规格。处理首帧时，节点检查所选模型的 CUDA 内核，并将结果写入 `data/potplayer/logs/`。

外部滤镜位于 `data/potplayer/external-filter/frelio_vapoursynth_filter_64.ax`，使用 Frelio 独立的 DirectShow 类标识。跳转和停止播放时，滤镜暂停接收新请求，等已发出的异步取帧回调结束，再释放脚本。 [重建滤镜](BUILD.md#potplayer-滤镜)
