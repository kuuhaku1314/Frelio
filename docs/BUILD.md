# 从源码构建

在 Windows x64 上使用 PowerShell 7，从 Frelio 根目录执行命令。日常使用只需解压完整发行包，参阅 [使用指南](GUIDE.md)。构建脚本不会替你注册滤镜。

## 项目布局

| 目录 | 职责 |
| --- | --- |
| `desktop/` | Tauri、React 和 Rust 桌面端 |
| `frelio/` | Python 后端、配置、规则与播放器控制 |
| `config/` | 出厂规则和组件依赖清单 |
| `potplayer/`、`mpv/` | 播放器入口与各自的执行逻辑 |
| `native/bridge/`、`native/nvidia/`、`native/scheduling/` | VapourSynth 原生桥、NVIDIA 效果、显存交付及调度 |
| `tests/`、`tools/perf/` | 自动测试和独立播放验证 |
| `build/`、`runtime/`、`data/`、`userdata/` | 本地构建、运行资源、会话文件与个人配置，均不随源码提交 |

默认打包会自动下载匹配的 DirectShow 与 CUDA 推理组件。只有在修改这些组件或从源码重建时，才需要把 [Frelio Video Renderer](https://github.com/kuuhaku1314/Frelio-VideoRenderer)、[Frelio VapourSynth Filter](https://github.com/kuuhaku1314/Frelio-VapourSynth-Filter) 和 [animejanai-inference](https://github.com/kuuhaku1314/animejanai-inference) 的工作树放在主仓旁边。以下命令适用于首次获取源码。

~~~text
workspace/
  Frelio/
  Frelio-VideoRenderer/
  Frelio-VapourSynth-Filter/
  animejanai-inference/
~~~

~~~powershell
$lock = Get-Content ./config/dependencies.lock.json -Raw | ConvertFrom-Json -AsHashtable
foreach ($component in $lock.components.Values) {
    $dir = Join-Path .. $component.directory
    git clone --branch frelio $component.repository $dir
    git -C $dir switch --detach $component.commit
}
git -C ../Frelio-VideoRenderer submodule update --init --recursive
~~~

[依赖清单](../config/dependencies.lock.json) 记录上游基线、第三方资源摘要、显存交付接口版本和组件包名。只有同时设置了组件的 `url` 和 `sha256` 才启用预构建包。未指定预构建包时使用同级工作树，保留从上游基线到构建提交的 Git 历史。显式传入已构建目录时优先使用该目录。

## 构建环境与本地资源

- 桌面端需要 Rust stable MSVC、Node.js 20+、npm 和 WebView2。只编译桌面端可执行 `./Build.ps1 -StageOnly`，生成 `build/package/Frelio/Frelio.exe`。省略该参数也会复制到项目根目录。运行时还要准备脚本、配置和运行库。
- 原生组件需要 Git、Visual Studio 2022 C++ x64、ATL、Windows SDK、MinGW-w64 的 g++，以及带 VapourSynth 头文件的 64 位 Python。用 `CUDA_PATH` 指定桥接与 NVIDIA 效果的 CUDA Toolkit。编译推理库还需要 CMake 和 Ninja。已验证的工具链组合为桥接与 NVIDIA 效果使用 CUDA 12.9，推理库使用 CUDA 13.4。若两个目录不同，用 `-Toolkit` 单独指定推理库的工具链。
- 执行 `./tools/Prepare-VapourSynthRuntime.ps1` 准备便携 Python 和 VapourSynth。已有运行时会备份到 build 目录。
- 按 [模型清单](../config/rules.json) 在 `runtime/animejanai/onnx/` 准备超分和修复模型，在 `runtime/animejanai/rife/` 准备清单中的 RIFE 模型。缺少 DeH264 和 TemporalFix 时脚本会下载并校验。Vulkan 插件和模型由 `Prepare-RifeCppRuntime.ps1` 准备。来源见 [第三方组件](../THIRD_PARTY_NOTICES.md)。
- 从 [NVIDIA 官方索引](https://pypi.nvidia.com/nvidia-vfx/) 取得依赖清单中 `vfx.wheel` 指定的文件，放入 `build/third-party/nvidia-vfg/` 或用 `-VfgWheel` 指定。可选 GLSL 节点使用 `data/potplayer/libvs_placebo.dll`。

## 生成完整包

~~~powershell
./tools/Build-Release.ps1
~~~

输出在 `build/release/`。正式打包要求组件来自已提交的干净工作树。带未提交修改的组件用 `-Review` 在本地验证，文件名会标注 Review。用 `-UpstreamAji` 可改为依赖清单锁定的上游 libaji，对照包标记为 Upstream。播放器由用户自备。可迁移的配置和模型位于 `userdata/`。

打包会核对组件清单、ABI、二进制摘要、隔离注册、源码包和桥接插件。DirectShow 两个 AX 配套分发，离线重建脚本和对应源码位于包内 `sources/Frelio-DirectShow-sources.zip`。保留 `LICENSES/DirectShow/` 及各组件声明。

## 单独构建和更新组件

~~~powershell
./tools/Build-DirectShow.ps1 -Destination build/components/directshow
pwsh -NoProfile -File ../animejanai-inference/Build-Frelio.ps1 -Destination build/components/inference
./tools/Pack-Components.ps1 -Review -DirectBuild build/components/directshow -LibAjiBuild build/components/inference
./tools/Build-Release.ps1 -Review -DirectBuild build/components/directshow -LibAjiBuild build/components/inference
~~~

`Pack-Components.ps1` 只在本地生成两份组件 ZIP 和 `packages.json`。使用 `-Review` 时输出带 Review 后缀的压缩包和 `packages-review.json`。对外分发时省略两个打包命令的 `-Review`。将固定的下载地址、摘要和对应组件的 `commit` 写入主仓依赖清单。已锁定的包缓存在 `build/components/cache/`。本地未提交的改动在组件清单中标记为 modified，提交号只表示工作树基线。

只修改 Python 或文档时，若已有相同版本的前端、桥接、模型及运行库，可在最后一条命令加 `-SkipBuild`。重编桥接可单独执行 `./tools/Build-LibAji.ps1 -Direct -Destination build/native/frelio-renderer`。使用 `-Observer` 或 `-Trace` 生成的测试 AX 不能打入发行包。

## 核验

从主仓切到解压后的 Frelio 目录，运行主仓的测试以验证实际打包内容。请将示例路径换成解压目录。

~~~powershell
$tests = (Resolve-Path ./tests).Path
Push-Location D:/Apps/Frelio
try { python -B -X utf8 -m unittest discover -s $tests -v } finally { Pop-Location }
~~~

部分测试还需要 64 位 LAV Filters、含 libx264 的 FFmpeg、MinGW-w64 和显卡，条件不足时会跳过。另见 源码仓库中的 [DirectShow 隔离注册与原生测试](https://github.com/kuuhaku1314/Frelio/tree/main/tools/perf/direct) 和 [真实播放采样](https://github.com/kuuhaku1314/Frelio/tree/main/tools/perf/playback)。提交前可在主仓执行 `cargo test --manifest-path desktop/src-tauri/Cargo.toml --locked`。
