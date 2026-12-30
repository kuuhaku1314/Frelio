# 从源码构建

构建目标为 Windows x64。桌面端采用 Tauri 2（Rust + React / Tailwind CSS），需要安装 Rust 工具链与 Node.js（20+），并准备随包的便携版 Python / VapourSynth 运行时。在仓库根目录运行以下命令：

```powershell
./Build.ps1
```

`Build.ps1` 自动构建前端并编译单文件 `Frelio.exe` 放在仓库根目录。使用 `./Build.ps1 -StageOnly` 可将产物仅写到 `build/package/Frelio/`。

## PotPlayer 滤镜

- `tools/Build-LibAji.ps1` 需要 PATH 中的 64 位 MinGW-w64 `g++` 和 CUDA SDK。设置 `CUDA_PATH`，或传入 `-CudaSdk`。脚本下载并校验固定版本的 `aji.h`，产出 `data/potplayer/frelio_libaji.dll`。
- `tools/Build-PotPlayerFilter.ps1` 需要 Git、Visual Studio 2022 C++ 构建工具、ATL 和 Windows SDK。脚本在 `build/third-party/` 获取固定的上游源码及 SimpleIni，应用仓库里的补丁，产出 `data/potplayer/external-filter/frelio_vapoursynth_filter_64.ax`。

基础滤镜补丁位于 `potplayer/frelio-filter.patch`。滤镜使用独立的名称和类标识，从自身目录的 INI 加载脚本和 VapourSynth 运行库。它将 HDR 色彩标记和格式探测状态传给脚本，按节点所需的时间窗口保留相邻帧。在跳转、关闭或取帧失败时，滤镜会唤醒等待中的线程并处理已发出的回调。

运行 Frelio，在设置中注册滤镜，然后在自备的 PotPlayer 里添加。开发时也可将一个便携版 PotPlayer 放在 `data/potplayer/player/`，准备好 `PotPlayerMini64.exe` 及同名 INI 后执行 `./tools/Start-PotPlayerLibAji.ps1 -Video "D:/videos/example.mp4"`。

在仓库根目录运行 `python -m unittest discover -s tests`。DirectShow 测试使用临时副本加载编译好的 AX，检查片尾帧数、时间戳和格式变化，不修改系统注册。需要 64 位 LAV Filters、MinGW-w64、含 libx264 的 FFmpeg 和便携版 VapourSynth。缺少运行条件的测试会跳过。

### 配套的 DirectShow 构建

上述两个单独构建命令用于普通交付路径。发布打包脚本会单独编译包含 GPU 交付功能的桥接库、处理滤镜和 Frelio Video Renderer，保留原有工作区滤镜。它们需要 Git、MSVC v143、ATL、Windows SDK、CUDA Toolkit 12.9 或更高及带 VapourSynth 头文件的 Python。只构建这部分时可运行

~~~powershell
./tools/Build-LibAji.ps1 -Direct -Destination build/native/frelio-renderer
./tools/perf/direct/Build.ps1 -Queue -Flip -Timing -Precise -Pulse -PrivateRenderer
~~~

生成的两个 AX 与匹配源码位于命令输出的同一子目录。不要在正常打包时启用观察器或跟踪选项。[独立渲染器与隔离注册测试](https://github.com/kuuhaku1314/Frelio/blob/v0.4.2/tools/perf/direct/README.md)

## 本地运行资源

| 路径 | 内容 |
| --- | --- |
| `runtime/vapoursynth/` | 运行 `./tools/Prepare-VapourSynthRuntime.ps1` 下载并校验 64 位 Python 3.13.17 和 VapourSynth R82，旧运行时会备份到 `build/`。 |
| `runtime/animejanai/cuda/` | 默认构建通过 `./tools/Prepare-LibAjiRuntime.ps1` 从上游 libaji v0.35.1 提取 `aji.dll` 和 `aji_cuda.dll`。请保持该目录独立，避免混入优先加载的 `aji_trt.dll`。 |
| `runtime/animejanai/onnx/` | 根目录 `rules.json` 所列的超分、修复和时序模型。本地缺少 DeH264 或 TemporalFix 时，打包脚本下载指定的 ONNX 并校验 SHA256。 |
| `runtime/animejanai/rife/` | `rife_v4.25.onnx` 和 `rife_v4.22_lite.onnx`。 |
| `runtime/rifecpp/` | RIFE Vulkan 节点的 VapourSynth 插件和模型。`./tools/Prepare-RifeCppRuntime.ps1` 从 rife.cpp 0.2.1 下载并校验。 |
| `build/third-party/nvidia-vfg/nvidia_vfx-0.2.0.0-cp312-abi3-win_amd64.whl` | 从 [NVIDIA 官方索引](https://pypi.nvidia.com/nvidia-vfx/) 下载的 NVIDIA VFG 与 VSR 构建资源。两种效果共用一套颜色转换内核及 SDK 基础库。 |
| `data/potplayer/libvs_placebo.dll` | 可选。PotPlayer 的 GLSL 节点使用。 |

播放器、推理库与模型的来源见 [第三方组件](../THIRD_PARTY_NOTICES.md)。已验证的 mpv 二进制来自 [mpv-winbuild 的 41868e1757 构建](https://github.com/the-database/mpv-winbuild/releases/tag/2026-11-15-41868e1757-addons-43698509897)。

## 本地打包

### 默认构建（上游推理库）

直接运行下列命令，使用上游公开的 libaji v0.35.1。显式传入 `-UpstreamAji` 效果相同。输出为 `build/release/Frelio-0.4.2-Upstream-Windows-x64.zip`，保留已有的本地优化包。

```powershell
./tools/Build-Release.ps1
```

### 本地优化构建（多架构推理库）

使用 `-LibAjiBuild` 显式指定已验证的多架构 libaji 构建目录。将示例路径替换为实际目录，目录中应有 `manifest.json`、`build/CMakeCache.txt`、`build/aji.dll` 和 `build/aji_cuda.dll`。仓库不含这套库的 DLL 或修改版源码。

```powershell
./tools/Build-Release.ps1 -LibAjiBuild "D:/build/libaji-multi"
```

脚本检查清单中的源码树标识、构建的 CUDA 架构和两个 DLL 的 SHA-256，输出为 `build/release/Frelio-0.4.2-Windows-x64.zip`。应用性能参考页的实测数据使用这套多架构优化库。默认上游构建的表现可能有所不同。`-LibAjiBuild` 与 `-UpstreamAji` 不能同时使用。

### 两种构建共用的资源

每个压缩包只装入一套推理库，并包含 VFG 与 VSR 运行库、CUDA 格式转换内核及 NVIDIA 随附的许可文件。可用 `-VfgWheel` 指定 wheel 的本地路径。构建产物已就绪时可追加 `-SkipBuild -DirectBuild <配套构建目录>`，脚本从该目录收集两个 AX 与对应源码。`sources/Frelio-DirectShow-sources.zip` 提供修改后的源码、依赖头文件及离线重建脚本，`LICENSES/DirectShow/` 保存许可与变更记录。播放器由使用者自备。

`userdata/` 保存可复制到下一版的个人规则、设置和模型。发行包只建立空的个人模型目录，内置 ONNX 按根目录 `rules.json` 的清单打包。滤镜状态和会话缓存位于 `data/`。脚本下载的第三方源码、编译中间文件和本地测试记录位于 `build/`。
