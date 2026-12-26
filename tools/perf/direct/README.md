# Frelio Video Renderer 与 DirectShow 显存交付

Windows x64 版 Frelio Video Renderer 基于 MPC Video Renderer。它使用独立的 DirectShow 类、属性页、窗口类与设置，保留上游的 IVideoRenderer、IExFilterConfig 等接口。构建脚本不会注册任何组件或修改播放器。原版 MPCVR 可继续使用。

## 构建

在 Frelio 仓库根目录，用 PowerShell 7、Git、Visual Studio 2022 的 x64 C++ 和 ATL 工具、Windows SDK、CUDA Toolkit 12.9、MinGW-w64 g++ 和带 VapourSynth 头文件的 Python 构建。

~~~powershell
./tools/perf/direct/Build.ps1 -Queue -Flip -Timing -Precise -Pulse -PrivateRenderer
~~~

输出在屏幕提示的 build/perf-lab/direct/direct-* 子目录里。每次从指定版本的上游源代码创建新工作树，应用 Frelio 的常规补丁，再应用目录内的实验补丁。构建顺序为未插桩的 Frelio AX、MPCVR、可选的观察版 AX。观察版加上测量代码并原样返回基类的质量反馈。未指定 -Observer 时得到两份可运行文件和对应的干净源码工作树。

私有版产物为 `FrelioVideoRenderer64.ax` 和 `frelio_vapoursynth_filter_64.ax`。前者的默认呈现模式为 Auto。在支持的窗口 SDR 配置中，先尝试双缓冲 Flip，失败后使用 Discard。用户选择 Flip 时保留上游逻辑。自建渲染器对以下六项默认开启，仍受设备、媒体、刷新率和交换链条件限制。设置对应环境变量为 `0` 可逐项关闭。

- 显存上传使用 `FRELIO_GPU_EARLY` 和 `FRELIO_GPU_PRIO`。
- 呈现与调度使用 `FRELIO_MPC_FLIP`、`FRELIO_MPC_TIMING`、`FRELIO_MPC_PRECISE`、`FRELIO_MPC_PULSE`。高精度等待只用于实际创建成功的实验交换链。FVR 的推理反馈使用独立的帧周期与刷新周期，兼容普通刷新率。

## 注册身份和隔离检查

| 对象 | 标识 |
| --- | --- |
| Frelio Video Renderer | `{719B1B65-4E5C-4D9A-9436-36D172590B2B}` |
| 设置属性页 | `{701EF6A6-7ACE-4820-820C-7E553EBB1DFE}` |
| 信息属性页 | `{56837BB8-7DAA-4B24-BEE1-5487A7C744A3}` |
| 设置 | `HKCU\Software\Frelio\Video Renderer` |
| 窗口类 | `FrelioVideoRendererWindow` |

渲染器保留 `MERIT_DO_NOT_USE`，由播放器显式选择。两种 AX 各有独立的注册互斥锁，重新注册可接管旧安装路径。卸载前逐一核对各自三个类的 `InprocServer32`，发现其他路径则返回 `ERROR_NOT_OWNER`，不删除任何类。如果原目录已删除，请先从新位置重新注册。渲染器上游 BaseClasses 注册函数使用 MAX_PATH 缓冲区，路径过长会在注册前报错。注销保留用户选项。

私有构建在处理 AX 上额外导出 `DllInstall`。Frelio 在一次 Windows 提权中调用 `regsvr32 /n /i:FrelioPair <处理 AX>` 注册两项，注销时使用 `/u /n /i:FrelioPair`。入口只接受固定令牌，从 `external-filter` 的同级 `renderer` 目录取 `FrelioVideoRenderer64.ax`。它检查渲染器的三个类工厂，锁定两项注册，并在操作失败时尝试恢复相关的 COM 和 DirectShow 注册值。使用原有独立注册导出仍可分别管理。配套注册不会改写播放器配置。

实际播放时，处理 AX 在加载脚本时查询一次已连接的视频路径。格式探测阶段不提供下列字段，无法确认时传 `unknown`。

| UTF-8 字段 | 含义 |
| --- | --- |
| `VpsFilterDownstream` | 与处理 AX 的输出引脚直接连接的下游滤镜名 |
| `VpsFilterOutputSubtype` | 输出像素格式，如 NV12 或 P010 |
| `VpsFilterRenderer` | 经过字幕等中间滤镜后的末端视频渲染器名称 |
| `VpsFilterRendererClsid` | 末端渲染器实际返回的 CLSID |

只沿唯一的已连接视频输出继续查询。出现环路、多个视频输出、枚举失败、超过 12 个下游滤镜或单个滤镜超过 64 个引脚时，保留已知的相邻节点和格式，不推断末端。末端还须通过渲染器标志或 `IQualProp` 接口确认。安装路径与已加载模块均不参与判断。

`private-delivery.patch` 在 FVR 成功处理一张带 GPU 票据的画面后报告交付方式。`Notify(4)` 表示 D3D11 处理器接收了 GPU 画面，`Notify(5)` 表示这张画面回读至 CPU 后交付。普通 CPU 样本没有票据，不发送这两个通知。回调取锁失败时，样本在释放票据时一并补报本次 GPU 或 CPU 交付，渲染线程无需重试或等待。它们与呈现反馈 `Begin`、`Notify(2)` 和 `Notify(3)` 分开统计，均不能作为显示器实际扫描输出的证明。

对声明为隔行的媒体，预上传和 GPU 交付都要求当前样本标记为完整 WEAVE 且无单场或重复场标记。只有确认 GPU 交付的完整样本才会额外允许高刷精确等待，仍须满足交换链和时钟条件。

在 Windows 11 x64 上对可信的本机构建运行下列检查。脚本在独立进程中把注册表根键映射到临时应用配置单元，核对重定向生效后才加载渲染器并调用注册导出。它检查类工厂、筛选器类别、低优先级、重复注册、从新目录接管和旧目录误注销。验证处理 AX 时还会从同一构建目录读取配套渲染器，检查一次注册、换目录接管、部分缺失修复及重复注销。无需管理员权限。此检查只隔离注册表访问，请勿用它加载来源不明的 DLL。

~~~powershell
$exp = Resolve-Path 'build/perf-lab/direct/direct-XXXXXXXX' # 替换为构建脚本输出的路径
python -I tools/perf/direct/verify_registration.py "$exp/FrelioVideoRenderer64.ax"
python -I tools/perf/direct/verify_registration.py "$exp/frelio_vapoursynth_filter_64.ax"
~~~

## 实验副本

不指定 `-PrivateRenderer` 时得到只按文件路径加载的 `MpcVideoRenderer64.ax`，不导出注册函数。该版本保留上游的类标识和选项位置，实验开关默认关闭。请在独立便携播放器中验证，避免改动常用配置。完整的呈现调度实验使用 `./tools/perf/direct/Build.ps1 -Queue -Flip -Timing -Precise -Observer`。

将下例的实验目录和独立 Frelio 副本路径替换为实际位置。副本中应已有同一提交的 Python 文件、运行时和 Frelio 独立配置。AX 必须位于 data/potplayer/external-filter 下，以便从正确的父目录找到已加载的 frelio_libaji.dll。构建实验桥需要 Frelio 构建脚本的 -Direct 选项。

~~~powershell
$exp = Resolve-Path 'build/perf-lab/direct/direct-XXXXXXXX'
$app = Resolve-Path 'build/test/Frelio'
./tools/Build-LibAji.ps1 -Direct -Destination "$app/data/potplayer"
Copy-Item -LiteralPath "$exp/frelio_vapoursynth_filter_64.ax" -Destination "$app/data/potplayer/external-filter"
$env:FRELIO_PACKED = '5'
$env:FRELIO_GPU_EARLY = '1'
$env:FRELIO_GPU_PRIO = '1'
~~~

使用 [播放测量工具](../playback/README.md)，额外指定 --observer "$exp/observer.ax" 和 --renderer "$exp/MpcVideoRenderer64.ax"。设置只对当前 PowerShell 和其启动的子进程有效。关闭实验窗口即可。设置 `FRELIO_PACKED=0` 或在设置中关闭「GPU 直连与调度」可使用常规 CPU 视频交付。移除该环境变量会恢复自动协商。设置 FRELIO_MPCVR_STOCK=1 可同时关闭实验上传路径。复现未改动版本需使用原始 DLL、AX 和原始渲染器。

## 数据路径和回退

- 仅在 D3D11 的直接相邻输入 pin 和配套接口均可用时协商显存协议。探测阶段和普通播放器仍按常规 NV12 或 P010 连接。视频格式或设备变化时，重新核对深度、尺寸和每行字节数。
- 只有流程末尾单独的插帧节点可以启用此路径。原帧、切镜和显存池耗尽仍可交付 CPU 样本。一个节点最多保留 20 个槽，池容量上限为 512 MiB。输出缓冲区交换可通过 FRELIO_GPU_EXCHANGE=0 恢复为一次 CUDA 设备复制。
- 显存槽通过一次性票据移交给样本。样本和未完成的 D3D11 传输持有同一份引用。收到 seek、flush、停止或媒体格式变更时，未领取的票据可取消，已领取的显存保持有效直至最后一次访问完成。MPCVR 保持独立的三张共享 R32 纹理和完成查询，避免覆盖 D3D11 尚在访问的像素。
- 提前提交只处理运行中、通过原始 ScheduleSample 的样本，保留其接受或拒绝决定。暂停、冲刷和停止时不做早提交。跳转时等待专用 CUDA 传输流结束，释放尚未显示的旧样本引用。D3D11 纹理的完成查询在重用前仍然有效。此路径仍包含 CUDA 到共享纹理的设备复制和一次按位解包。
- 设备或共享资源不可用、显存槽繁忙、校验不同等情况会退回同一帧的 CPU 交付。若显卡设备已丢失，CPU 回读也可能失败。此时返回错误，拒绝将没有填充过的样本交给视频处理器。

## 可选的 GPU 等待与直写

以下两个变量只对 `-Queue` 版本有效。先开启单项做对照，再验证组合。统计和时钟策略与基础版相同。

- `FRELIO_GPU_FENCE=1` 将 D3D11 共享围栏导入 CUDA 作为外部信号量，按序递增的值让 D3D11 命令队列等待 CUDA 写入。保留原来的 CUDA 事件以保护上游显存，并在重用前检查 D3D11 完成查询。创建共享围栏失败会记录 code=4001，继续使用 CPU 事件等待。
- `FRELIO_GPU_UAV=1` 尝试给视频处理器的输入纹理创建两个可写视图，直接写亮度和色度平面，省去解包后的一次 CopyResource。若纹理的尺寸、格式、绑定标志或驱动支持不满足要求，仍用中间纹理复制。该选项仍需一次 CUDA 共享纹理传输和两次着色器调度。
- `.gpu` 尾行中的 fence 记录提交的信号序号，uav 记录直接写入次数。两者均应结合 id、fallback 和 bad 检查。开启环境变量并不保证设备支持相应功能。

## 可选的呈现与调度实验

- `-Flip` 配合 `FRELIO_MPC_FLIP=1` 只在 Windows 10 及以上、MPCVR 自行创建 D3D11 设备、窗口 SDR 且原模式为 DISCARD 时尝试双缓冲 FLIP_DISCARD。失败后使用原有交换链参数。创建成功时尝试将设备最大帧延迟设为 1，交换链释放时恢复原值。独占全屏、外部解码设备与已有 Flip 模式不受该开关影响。
- `-Timing` 配合 `FRELIO_MPC_TIMING=1` 在 D3D11 显示刷新率至少为 100 Hz、视频帧间隔小于 12.5 ms 且起始时间戳至少为 8 ms 时，用半个刷新周期计算迟到量。保留原有 8 ms 提前准备时间，质量反馈、等待估计与丢帧决策使用新的迟到量。输入样本时间戳、播放时钟和丢帧统计仍由原链路提供。

## 可选的推理调度反馈

在完整呈现实验的构建参数后加 `-Pulse`。同时需要分段记录时再加 `-Observer -PacingTrace`。后者沿用已有的 `.pace` 字段和计数。反馈接口只改动 MPCVR，现有实验 AX 和观察 AX 均可继续使用。

使用 `FRELIO_MPC_FLIP=1`、`FRELIO_MPC_TIMING=1`、`FRELIO_MPC_PRECISE=1` 和 `FRELIO_MPC_PULSE=1`。保持前文的 GPU 交付设置。FVR 使用自建 D3D11 设备、启用呈现时间调整且关闭「呈现前等待垂直同步」时，通过样本的 GPU 票据调用可选导出 `FrelioGpuTiming(token, frameUs, refreshUs)`。关闭 `FRELIO_MPC_TIMING` 不会关闭周期测量或推理反馈。缺少时序导出时仍单独统计 GPU 和 CPU 交付。

- FVR 在 CopySample 前用 `Begin` 传递两个周期。随后通过 `FrelioGpuPulse(token, stage)` 通知桥接层，2 表示本帧的 Flush 刚返回，3 表示 Present 成功返回。后两个阶段仅针对成功使用 GPU 交付的样本。Present 返回不能证明画面已在屏幕显示。
- 反馈回调与当前样本同寿命，禁止阻塞。失败、跳转或设备变化可能中断阶段序列，桥端应设置失效时间。缺失反馈不可阻止播放。用 `FRELIO_SCHEDULE=0` 可停用双实例 VFG 的调度反馈进行对照。诊断中的 `pulse` 是反馈次数，`waits` 是实际等待次数，`deferred` 是延后预测的次数。
- `frameUs` 和 `refreshUs` 分别是视频帧周期和显示刷新周期。渲染端用复制到 Flush 的耗时及相邻 Present 的间隔估计压力。非整倍刷新率下，相邻呈现间隔允许一个刷新周期的量化误差和四分之一周期的抖动。桥接端还统计最近的插帧处理耗时 `workUs`，排除主动让位和等待上游的时间。该值包含主机开销，不等同于 GPU 内核运行时间。
- 双实例仅在至少积压约 40 ms 的未领取画面（3 至 10 帧）时才可能让位。单次请求最多 2.2 ms，等待超时参数 3 ms。跳转、CPU 回传及反馈超时均有保护。
- Flush 到 Present 的回调接收窗口取两个视频帧周期与「8 ms 提前量 + 一个刷新周期 + 2 ms 余量」的较大值。调度决策只采纳两个视频帧周期内的反馈。缺失回调时跳过不连续的间隔，保留插帧耗时估计。

## 核验

FRELIO_MPC_TRACE 指向一个可写的独立文件名。渲染器在此文件名后加 .gpu，记录成功次数 id、逐字节比对次数 verified、差异次数 bad 和回退次数 fallback。该统计覆盖本次媒体会话，不等同于预热后的 IQualProp 计数。对照工具会自动设置追踪文件名。

- FRELIO_VERIFY=1 在渲染器内定期读回解包纹理，与同一 CUDA 槽 CPU 回读结果的有效像素逐行比较。额外设置 FRELIO_VERIFY_ALL=1 核对每个通过 GPU 交付的样本。该模式不用于测量吞吐。
- FRELIO_TEST_FALLBACK=1 在交付阶段主动拒绝 GPU 纹理，以验证 CPU 回退和帧时间连续性。性能采样时应移除此变量。
- CPU 所有权自测可单独编译运行，无需显卡。覆盖 8-bit、10-bit、对齐填充、缓冲区交换、领取后刷新、重复领取、队列溢出、分配失败，以及另一线程在回读期间释放样本并销毁旧图的情况。

~~~powershell
New-Item -ItemType Directory -Force build/perf-lab/direct | Out-Null
g++ -std=c++17 -O2 -static -I "$env:CUDA_PATH/include" tools/perf/direct/LedgerTest.cpp -o build/perf-lab/direct/LedgerTest.exe
./build/perf-lab/direct/LedgerTest.exe
~~~

## 上游组件

[MPC Video Renderer](https://github.com/Aleksoid1978/VideoRenderer/tree/1e8c29292a839d50eda86cda89d62365359ba3f3) 和 [VapourSynth Filter](https://github.com/CrendKing/avisynth_filter/tree/a07ccda967261832233185f1e1d9979ba12593c0) 分别按其上游许可处理。发布修改后的外部组件时应一并提供各自的许可证、对应源码和构建说明。

## 在 Linux 上检查私有版源码

发行版的配套源码包包含已经打好补丁的工作树。如果要从 Frelio 仓库和上游 Git 提交还原渲染器源码，可在 Frelio 根目录运行下列命令。请保留 `Candidate.patch` 原有的混合换行。该步骤只还原源码，二进制编译仍在 Windows 上完成。

~~~bash
set -eu
td="$PWD/tools/perf/direct"
vr="$(mktemp -d)/renderer"
git clone -c core.autocrlf=false --no-checkout https://github.com/Aleksoid1978/VideoRenderer.git "$vr"
git -C "$vr" checkout --detach 1e8c29292a839d50eda86cda89d62365359ba3f3
git -C "$vr" submodule update --init -- external/BaseClasses external/minhook
test "$(git -C "$vr/external/BaseClasses" rev-parse HEAD)" = de6f4a9971efcd4f53b2ef94552914c5af25c638
test "$(git -C "$vr/external/minhook" rev-parse HEAD)" = c3fcafdc10146beb5919319d0683e44e3c30d537
git -C "$vr" apply --whitespace=nowarn "$td/../mpcvr/Candidate.patch"
cp "$td/SurfaceAbi.h" "$td/GpuInput.h" "$td/GpuUnpack.h" "$vr/Source/"
sed -i 's/\r$//' "$vr/Source/VideoRenderer.cpp" "$vr/Source/VideoRenderer.h" \
    "$vr/Source/dllmain.cpp" "$vr/Source/SurfaceAbi.h" "$vr/Source/GpuInput.h"
for patch in mpc queue flip timing precise guard pulse private private-delivery; do
    git -C "$vr" apply --whitespace=nowarn "$td/$patch.patch"
done
git -C "$vr" status --short
echo "$vr"
~~~

对应的 AX 基于 `CrendKing/avisynth_filter` 的 `a07ccda967261832233185f1e1d9979ba12593c0`，依次应用 `potplayer/frelio-filter.patch`、`tools/perf/direct/ax.patch`、`tools/perf/direct/ax-registration.patch`、`tools/perf/direct/ax-diagnostics.patch` 及私有版专用的 `tools/perf/direct/ax-pair.patch`，再将此目录的 `SurfaceAbi.h` 与 `Terminal.h` 放进 `vapoursynth_filter/src/`。构建脚本还会从 `brofield/simpleini` 的 `2b09bcb4fe08e8677b023f31bed1259ee076ee05` 复制 SimpleIni.h 和本机 VapourSynth 包的开发头文件。配套源码包内附这些构建依赖。
