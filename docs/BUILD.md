# 从源码构建

构建目标为 Windows x64。使用带 Tk 的 64 位 Python 3.13，并确保 `python` 指向它。在仓库根目录运行以下命令。

```powershell
python -m pip install -r requirements-build.txt
./Build.ps1
```

`Build.ps1` 将 `Frelio.exe` 和 `app-libs/` 放在仓库根目录。使用 `./Build.ps1 -StageOnly` 可将产物仅写到 `build/package/Frelio/`。

## PotPlayer 滤镜

- `tools/Build-LibAji.ps1` 需要 PATH 中的 64 位 MinGW-w64 `g++` 和 CUDA SDK。设置 `CUDA_PATH`，或传入 `-CudaSdk`。脚本下载并校验固定版本的 `aji.h`，产出 `data/potplayer/frelio_libaji.dll`。
- `tools/Build-PotPlayerFilter.ps1` 需要 Git、Visual Studio 2022 C++ 构建工具、ATL 和 Windows SDK。脚本在 `build/third-party/` 获取固定的上游源码及 SimpleIni，应用仓库里的补丁，产出 `data/potplayer/external-filter/frelio_vapoursynth_filter_64.ax`。

`potplayer/vapoursynth-filter-drain.patch` 让滤镜在跳转或停止时等待已发出的异步取帧回调，再释放脚本。`potplayer/vapoursynth-filter-identity.patch` 为 Frelio 滤镜分配独立的名称、类标识和脚本入口。打包产物中的 `.ax` 包含两项补丁。

运行 Frelio，在设置中注册滤镜，然后在自备的 PotPlayer 里添加。开发时也可将一个便携版 PotPlayer 放在 `data/potplayer/player/`，准备好 `PotPlayerMini64.exe` 及同名 INI 后执行 `./tools/Start-PotPlayerLibAji.ps1 -Video "D:/videos/example.mp4"`。

## 本地运行资源

| 路径 | 内容 |
| --- | --- |
| `runtime/vapoursynth/` | 便携版 64 位 Python 3.13 Embeddable + VapourSynth R77（运行 `./tools/Prepare-VapourSynthRuntime.ps1` 自动准备，使 PotPlayer 发行包零外部 Python 依赖）。 |
| `runtime/animejanai/inference/` | AnimeJaNai 的 `aji.dll`、原生后端 DLL 及其匹配的 CUDA / TensorRT 依赖。 |
| `runtime/animejanai/onnx/` | 根目录 `rules.json` 所列的 AnimeJaNai 超分 ONNX。 |
| `runtime/animejanai/rife/` | `rife_v4.25.onnx` 和 `rife_v4.22_lite.onnx`。 |
| `data/potplayer/libvs_placebo.dll` | 可选。PotPlayer 的 GLSL 节点使用。 |

播放器、推理库与模型的来源见 [第三方组件](../THIRD_PARTY_NOTICES.md)。已验证的 mpv 二进制来自 [mpv-winbuild 的 41868e1757 构建](https://github.com/the-database/mpv-winbuild/releases/tag/2026-11-15-41868e1757-addons-43698509897)。

## 本地打包

本地运行资源就绪后，执行 `./tools/Build-Release.ps1`。输出为 `build/release/Frelio-Windows-x64.zip`。如当前构建产物已经就绪，可加 `-SkipBuild`。播放器由使用者自备。

用户配置、滤镜日志和会话缓存位于 `data/`。脚本下载的第三方源码、编译中间文件和本地测试记录位于 `build/`。
