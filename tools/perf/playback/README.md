# Windows 播放验证

在仓库根目录运行。按照 [构建文档](../../../docs/BUILD.md) 构建正式 AX，再运行 ./tools/Build-DirectShow.ps1 -Observer。观察器在 build/native/instrumented/observer.ax，使用独立播放器副本进行采样。

## PotPlayer

使用 `--vfg-parallel auto`、`--vfg-parallel single` 或 `--vfg-parallel dual` 比较自动、单实例和优先双实例。测试沿用实际播放器设置入口，不设置 `FRELIO_VFG_DUAL`。以原生日志 `VFG workers` 中的 `secondary` 判断副实例是否实际提供了输出帧。

测试需要独立的 64 位便携版 PotPlayer。测试目录中的 `PotPlayerMini64.ini` 应已设好 LAV、MPC Video Renderer 和外部文件方式添加的 Frelio 滤镜。请使用带静音计时轨的本地 24 fps 视频。打开真实窗口时，请使用实测屏幕的物理坐标并留出空间。窗口位置根据各个显示器及其 DPI 而异。

```powershell
$nodes = '[{"node":"upscale","model":"performance"},{"node":"rife","model":"rife425","target_fps":60}]'
python -X utf8 -B tools/perf/playback/pot.py --pack .\build\test\Frelio --renderer .\build\native\directshow\FrelioVideoRenderer64.ax --player .\build\test\player --video .\build\test\silent.mp4 --nodes $nodes --width 3840 --fps 60 --warmup 2 --seconds 3 --seek 1 --x 120
```

脚本复制解压后的测试包和播放器到全新测试目录，使用本次进程的独立 INI、规则和 AX。每轮完成后记录原始日志与 `result.json`，自动关闭本轮播放器。请在有足够存储空间的目录中使用。比较不同版本时固定播放器、同一份观测 AX、片源、屏幕、窗口和规则。播放器的渲染计数来自 [IQualProp](https://learn.microsoft.com/en-us/windows/win32/api/strmif/nn-strmif-iqualprop)，仅表示渲染器报告的绘制帧数。检查 `window.visible`、`window.center_uncovered` 和 `window.foreground`，复核监视器电源及实际刷新率。隐藏窗口不能用于衡量物理屏幕呈现。

- 预热后按图时钟对应的帧号取样，端点计数相减。每 12 帧采一次渲染统计。启动和跳转耗时分别以启动请求、跳转命令为起点，以对应段首张成功交付为终点。
- `source_to_delivery_ms` 包含从原帧入队到向渲染器交付返回的缓冲、预读、调度、处理与渲染器等待。单帧推理用时需单独测量。
- `ready_lead_ms` 由图时钟、交付后时间戳和 VapourSynth 回调记录推算。可见线程切换与日志开销。晚到计数和交付时间分布包含区间两端。
- 同步偏差是渲染器相对于图时钟上报的累计毫秒数。即使图时钟来自音频渲染器，也不能据此判断音箱到屏幕的物理同步。预热后无掉帧不代表首开无掉帧。

## D3D11 与 CUDA

用 MinGW-w64、Windows SDK 和本机 CUDA 驱动库编译运行以下独立实验。

```powershell
$dir = New-Item -ItemType Directory -Force build/perf-lab/play
g++ -std=c++17 -O2 -static -I "$env:CUDA_PATH\include" tools/perf/playback/interop.cpp "$env:CUDA_PATH\lib\x64\cuda.lib" -ld3d11 -ldxgi -ld3dcompiler -o "$dir/interop.exe"
& "$dir/interop.exe"
```

程序对比从同一张 3840×2160 测试纹理向持久化 CUDA 线性缓冲区传递 Y 和 UV 的两种方法。每轮 8 次预热、100 次计时，包含流同步。第一和最后一轮取回两个平面逐字节校验。直接映射单个纹理无法验证 UV 时，程序另行测试通过 D3D11 整数视图及 HLSL 合并平面、注册共享缓冲区、映射并在设备内复制。查阅 [DXGI 格式](https://learn.microsoft.com/en-us/windows/win32/api/dxgiformat/ne-dxgiformat-dxgi_format) 与 [CUDA D3D11 接口](https://docs.nvidia.com/cuda/cuda-driver-api/group__CUDA__D3D11.html)。该实验只测输入交接，未包含解码器、模型与渲染器。实际 AX 的上下游还需提供兼容的 D3D11 对象、同步与生命周期管理。
