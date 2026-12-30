import { CheckCircle2, Copy, ExternalLink, AlertTriangle, Cpu } from "lucide-react";
import type { BootstrapPayload, TelemetryPayload } from "../types/frelio";
import { Badge, Select, Switch } from "../components/ui/Primitives";

interface SettingsPageProps {
  boot: BootstrapPayload;
  telemetry: TelemetryPayload;
  startupEnabled: boolean;
  onUpdateSetting: (key: string, value: unknown) => void;
  onToggleStartup: (enabled: boolean) => void;
  onRegisterFilter: (unregister: boolean) => void;
  onCopyMpvConfig: () => void;
  onOpenPath: (path: string) => void;
}

export function SettingsPage({
  boot,
  telemetry,
  startupEnabled,
  onUpdateSetting,
  onToggleStartup,
  onRegisterFilter,
  onCopyMpvConfig,
  onOpenPath,
}: SettingsPageProps) {
  const { hardware, settings, models, paths, doc, catalog } = boot;

  const rifeInstalled = (models.rife || []).filter((m) => m.installed);
  const upscaleInstalled = (models.upscale || []).filter((m) => m.installed && m.key !== "sd");

  const buildModelOptions = (kind: "rife" | "upscale", list: typeof rifeInstalled, currentKey: string) => {
    const opts = list.map((m) => ({ value: m.key, label: m.label }));
    if (!opts.some((o) => o.value === currentKey)) {
      const fallback = doc.models?.[kind]?.[currentKey]?.label || currentKey;
      opts.unshift({ value: currentKey, label: `${fallback}（未安装）` });
    }
    return opts;
  };

  const rifeKey = settings.rife || catalog.defaults.rife;
  const motion = settings.interpolation;
  const motionOptions = [
    ...buildModelOptions("rife", rifeInstalled, rifeKey).map((m) => ({
      ...m, value: "rife:" + m.value, description: "mpv / PotPlayer",
    })),
    ...Object.entries(catalog.vfg_mode_labels).map(([mode, label]) => ({
      value: "vfg:" + mode, label: "NVIDIA VFG " + label,
      description: hardware.backends.vfg?.ready ? "PotPlayer" : "PotPlayer · 本机后端不可用",
    })),
  ];
  const upscaleKey = settings.upscale || catalog.defaults.upscale;

  const gpuText =
    hardware.devices.length > 0
      ? hardware.devices.map((d) => d.name).join("  ·  ")
      : hardware.backends.rifecpp?.ready || hardware.backends.rifecpp?.pending
        ? hardware.backends.rifecpp.label
        : "未检测到可用设备";

  const backendRows: Array<{ key: string; title: string }> = [
    { key: "animejanai", title: "RIFE CUDA / AnimeJaNai" },
    { key: "vfg", title: "NVIDIA VFG" },
    { key: "vsr", title: "NVIDIA VSR" },
    { key: "rifecpp", title: "RIFE Vulkan" },
  ];

  return (
    <div className="mx-auto max-w-[920px] space-y-6 px-7 py-6 pb-10">
      <div>
        <h1 className="text-[20px] font-semibold tracking-tight text-[#F4F4F5]">设置</h1>
        <p className="mt-0.5 text-[12.5px] text-[#7E7E86]">
          硬件后端检测、默认模型行为与播放器接入管理
        </p>
      </div>

      {/* Hardware Support Card */}
      <section className="space-y-2.5">
        <h2 className="text-[13px] font-semibold text-[#D4D4D8]">PotPlayer 增强硬件支持</h2>
        <div className="overflow-hidden rounded-xl border border-white/[0.08] bg-[#1E1E1E] divide-y divide-white/[0.06]">
          <div className="flex flex-wrap items-center gap-2.5 bg-[#161616] px-5 py-3">
            <Badge tone="blue" mono>
              <Cpu size={11} /> GPU
            </Badge>
            <span className="text-[13px] font-semibold text-[#F4F4F5]">{gpuText}</span>
            {(hardware.driver_version || hardware.cuda_driver_api) && (
              <span className="ml-auto text-xs text-[#B4B4BC]">
                {[
                  hardware.driver_version && `驱动 ${hardware.driver_version}`,
                  hardware.cuda_driver_api && `CUDA 驱动 API ${hardware.cuda_driver_api}`,
                ].filter(Boolean).join(" · ")}
              </span>
            )}
          </div>

          {backendRows.map(({ key, title }) => {
            const st = hardware.backends[key];
            const ready = st?.ready;
            return (
              <div key={key} className="flex items-center justify-between gap-4 px-5 py-3.5">
                <span className="shrink-0 text-[13px] text-[#E4E4E7]">{title}</span>
                {st?.pending ? (
                  <span className="text-xs text-[#B4B4BC]">{st.label}</span>
                ) : ready ? (
                  <Badge tone="emerald">
                    <CheckCircle2 size={12} /> {st.label}
                  </Badge>
                ) : (
                  <Badge tone="amber" className="min-w-0">
                    <AlertTriangle size={12} className="shrink-0" />
                    <span className="whitespace-normal break-words">{st?.label || "不可用"}</span>
                  </Badge>
                )}
              </div>
            );
          })}
        </div>
      </section>

      {/* Defaults & Behavior Card */}
      <section className="space-y-2.5">
        <h2 className="text-[13px] font-semibold text-[#D4D4D8]">默认模型与行为</h2>
        <div className="rounded-xl border border-white/[0.08] bg-[#1E1E1E] divide-y divide-white/[0.06]">
          <div className="flex items-center justify-between gap-4 px-5 py-3.5">
            <div>
              <div className="text-[13px] font-medium text-[#ECECEC]">新建插帧节点的默认模型</div>
            </div>
            <Select
              value={motion.node === "vfg" ? "vfg:" + motion.mode : "rife:" + rifeKey}
              options={motionOptions}
              onChange={(val) => onUpdateSetting("interpolation", val.startsWith("vfg:")
                ? { node: "vfg", mode: val.slice(4) }
                : { node: "rife", model: val.slice(5) })}
              align="right"
              className="w-[240px] shrink-0"
            />
          </div>

          <div className="flex items-center justify-between gap-4 px-5 py-3.5">
            <div>
              <div className="text-[13px] font-medium text-[#ECECEC]">自动超分的 HD 模型</div>
            </div>
            <Select
              value={upscaleKey}
              options={buildModelOptions("upscale", upscaleInstalled, upscaleKey)}
              onChange={(val) => onUpdateSetting("upscale", val)}
              align="right"
              className="w-[240px] shrink-0"
            />
          </div>

          <div className="flex items-center justify-between gap-4 px-5 py-3.5">
            <div>
              <div className="text-[13px] font-medium text-[#ECECEC]">重复帧复用</div>
              <div className="mt-0.5 text-[12px] text-[#84848C]">
                PotPlayer 的 RIFE CUDA、VFG、VSR 和单帧修复可复用完全相同的画面。独立 AnimeJaNai 超分还可复用近似静帧。重新打开视频后生效。
              </div>
            </div>
            <Switch
              checked={Boolean(settings.reuse_duplicates)}
              onChange={(val) => onUpdateSetting("reuse_duplicates", val)}
            />
          </div>

          <div className="flex items-center justify-between gap-4 px-5 py-3.5">
            <div>
              <div className="text-[13px] font-medium text-[#ECECEC]">登录 Windows 时启动</div>
              <div className="mt-0.5 text-[12px] text-[#84848C]">
                开机后自动静默收起到系统托盘，不弹出主窗口
              </div>
            </div>
            <Switch checked={startupEnabled} onChange={onToggleStartup} />
          </div>
        </div>
      </section>

      {/* Player Integration & Config Files */}
      <section className="space-y-2.5">
        <h2 className="text-[13px] font-semibold text-[#D4D4D8]">播放器接入与配置文件</h2>
        <div className="rounded-xl border border-white/[0.08] bg-[#1E1E1E] divide-y divide-white/[0.06]">
          <div className="flex items-center justify-between gap-4 px-5 py-3.5">
            <div className="min-w-0">
              <div className="text-[13px] font-medium text-[#ECECEC]">
                {telemetry.renderer ? "PotPlayer 滤镜与渲染器" : "PotPlayer 外部滤镜"}
              </div>
              <div className="mt-0.5 text-[12px] text-[#A1A1AA]">
                {telemetry.renderer
                  ? "注册后，在 PotPlayer 的全局滤镜优先权中添加 Frelio VapourSynth Filter 和 Frelio Video Renderer。"
                  : telemetry.filter_note}
              </div>
              {telemetry.renderer && (
                <div className="mt-1 flex flex-wrap gap-x-3 text-[12px]">
                  <span className={telemetry.filter_ready ? "text-[#6ACD94]" : "text-[#E4BC77]"} title={telemetry.filter_note}>
                    滤镜{telemetry.filter_ready ? "已注册" : "待注册"}
                  </span>
                  <span className={telemetry.renderer.ready ? "text-[#6ACD94]" : "text-[#E4BC77]"} title={telemetry.renderer.note}>
                    渲染器{telemetry.renderer.ready ? "已注册" : "待注册"}
                  </span>
                </div>
              )}
            </div>
            <div className="flex shrink-0 items-center gap-2">
              <button type="button" onClick={() => onRegisterFilter(false)}
                className="rounded-lg bg-[#F4F4F5] px-3 py-1.5 text-[12px] font-medium text-[#111111] transition-colors hover:bg-white cursor-pointer">
                {telemetry.renderer ? "一键注册" : "注册"}
              </button>
              <button type="button" onClick={() => onRegisterFilter(true)}
                className="rounded-lg border border-white/[0.1] bg-[#262626] px-3 py-1.5 text-[12px] font-medium text-[#DCDCE0] transition-colors hover:bg-[#303030] cursor-pointer">
                {telemetry.renderer ? "一并注销" : "注销"}
              </button>
            </div>
          </div>

          {telemetry.renderer && (
            <div className="flex items-center justify-between gap-4 px-5 py-3.5">
              <div>
                <div className="text-[13px] font-medium text-[#ECECEC]">GPU 直连与调度 · 实验</div>
                <div className="mt-0.5 text-[12px] text-[#84848C]">
                  仅用于 Frelio Video Renderer。RIFE CUDA 或 VFG 放在最后时，优先通过显存交付画面。高帧率 VFG 可能占用更多显存。重新打开视频后生效。
                </div>
              </div>
              <Switch checked={settings.gpu_delivery} onChange={(val) => onUpdateSetting("gpu_delivery", val)} />
            </div>
          )}

          {telemetry.renderer && settings.gpu_delivery && hardware.backends.vfg?.ready && (
            <div className="flex items-center justify-between gap-4 px-5 py-3.5">
              <div>
                <div className="text-[13px] font-medium text-[#ECECEC]">VFG 并行 · 实验</div>
                <div className="mt-0.5 text-[12px] text-[#84848C]">
                  显存直通且倍率超过 2× 时可用。自动模式从 100 fps 起尝试双实例，在估算用量之外多留 1.5 GiB。显存不足时使用单实例。重新打开视频后生效。
                </div>
              </div>
              <Select
                value={settings.vfg_parallel}
                options={[
                  { value: "auto", label: "自动" },
                  { value: "single", label: "仅单实例" },
                  { value: "dual", label: "优先双实例", description: "不限帧率，只检查基础显存预算" },
                ]}
                onChange={(val) => onUpdateSetting("vfg_parallel", val)}
                align="right"
                className="w-[210px] shrink-0"
              />
            </div>
          )}

          <div className="flex items-center justify-between gap-4 px-5 py-3.5">
            <div className="min-w-0">
              <div className="text-[13px] font-medium text-[#ECECEC]">mpv-AnimeJaNai</div>
              <div className="mt-0.5 text-[12px] text-[#84848C]">
                将脚本配置项加入日常使用的 mpv.conf
              </div>
            </div>
            <button
              type="button"
              onClick={onCopyMpvConfig}
              className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-white/[0.1] bg-[#262626] px-3 py-1.5 text-[12px] font-medium text-[#DCDCE0] transition-colors hover:bg-[#303030] cursor-pointer"
            >
              <Copy size={12} /> 复制配置
            </button>
          </div>

          <div className="flex items-center justify-between gap-4 px-5 py-3.5">
            <div className="min-w-0">
              <div className="text-[13px] font-medium text-[#ECECEC]">统一流程配置</div>
              <div className="mt-0.5 truncate font-mono-num text-[11.5px] text-[#7E7E86]">
                {paths.rules}
              </div>
            </div>
            <button
              type="button"
              onClick={() => onOpenPath(paths.rules)}
              className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-white/[0.1] bg-[#262626] px-3 py-1.5 text-[12px] font-medium text-[#DCDCE0] transition-colors hover:bg-[#303030] cursor-pointer"
            >
              <ExternalLink size={12} /> 打开文件
            </button>
          </div>

          <div className="flex items-center justify-between gap-4 px-5 py-3.5">
            <div className="min-w-0">
              <div className="text-[13px] font-medium text-[#ECECEC]">个人数据目录</div>
              <div className="mt-0.5 text-[12px] text-[#84848C]">
                升级时将 userdata 文件夹复制到新解压的 Frelio 目录即可保留配置与模型
              </div>
            </div>
            <button
              type="button"
              onClick={() => onOpenPath(paths.userdata)}
              className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-white/[0.1] bg-[#262626] px-3 py-1.5 text-[12px] font-medium text-[#DCDCE0] transition-colors hover:bg-[#303030] cursor-pointer"
            >
              <ExternalLink size={12} /> 打开目录
            </button>
          </div>
        </div>
      </section>
    </div>
  );
}
