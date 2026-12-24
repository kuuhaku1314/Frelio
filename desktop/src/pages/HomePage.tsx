import { AlertTriangle, ArrowRight, CheckCircle2, Play, Sparkles } from "lucide-react";
import type { BootstrapPayload, TelemetryPayload } from "../types/frelio";
import { formatHz, formatScale, getLivePlayback, type BadgeTone } from "../lib/bridge";
import { Badge, Select, Switch } from "../components/ui/Primitives";

interface HomePageProps {
  boot: BootstrapPayload;
  telemetry: TelemetryPayload;
  onToggleGlobal: (enabled: boolean) => void;
  onSelectActivePipeline: (pid: string) => void;
  onRegisterFilter: () => void;
}

function stageTone(node?: string, title = ""): BadgeTone {
  if (node === "rife" || title.includes("RIFE")) return "blue";
  if (
    node === "vfg" ||
    node === "vsr" ||
    node === "vsr_denoise" ||
    node === "vsr_deblur" ||
    title.includes("VFG") ||
    title.includes("VSR")
  ) {
    return "violet";
  }
  if (node === "upscale" || title.includes("HD ") || title.includes("SD ") || title.includes("超分")) {
    return "emerald";
  }
  if (node === "restore" || node === "temporalfix") return "amber";
  return "neutral";
}

function MetricCard({
  title,
  value,
  sub,
  tone = "neutral",
  mono = false,
}: {
  title: string;
  value: string;
  sub: string;
  tone?: "neutral" | "blue" | "emerald" | "amber" | "rose";
  mono?: boolean;
}) {
  const valueColor =
    tone === "blue"
      ? "text-[#6EC2FF]"
      : tone === "emerald"
      ? "text-[#4ADE80]"
      : tone === "amber"
      ? "text-[#FBBF24]"
      : tone === "rose"
      ? "text-[#FCA5A5]"
      : "text-[#F4F4F5]";

  const barColor =
    tone === "blue"
      ? "bg-[#56B4FF]/70"
      : tone === "emerald"
      ? "bg-[#34D399]/70"
      : tone === "amber"
      ? "bg-[#F59E0B]/70"
      : tone === "rose"
      ? "bg-[#F87171]/70"
      : "bg-white/[0.12]";

  return (
    <div className="relative overflow-hidden rounded-xl border border-white/[0.08] bg-[#1E1E1E] px-4 py-3.5 transition-colors hover:border-white/[0.12]">
      <div className={`absolute inset-x-0 top-0 h-[2px] ${barColor}`} />
      <div className="text-[11.5px] font-medium text-[#8A8A92]">{title}</div>
      <div
        className={`mt-2 truncate ${
          mono ? "font-mono-num text-[22px]" : "text-[18px]"
        } font-semibold tracking-tight ${valueColor}`}
      >
        {value}
      </div>
      <div className="mt-1.5 truncate text-[12px] text-[#7E7E86]" title={sub}>{sub || "—"}</div>
    </div>
  );
}

export function HomePage({
  boot,
  telemetry,
  onToggleGlobal,
  onSelectActivePipeline,
  onRegisterFilter,
}: HomePageProps) {
  const { doc, config_error } = boot;
  const filterReady = telemetry.filter_ready && telemetry.renderer?.ready !== false;
  const filterNote = telemetry.filter_ready && telemetry.renderer
    ? telemetry.renderer.note
    : telemetry.filter_note;
  const { activePlayer, snap } = getLivePlayback(telemetry);

  const pipelineOptions = [
    { value: "auto", label: "自动匹配", description: "按处理流程顺位与规则自动触发" },
    { value: "original", label: "原画直通", description: "跳过全部滤镜，保持原始画面" },
    ...(doc.pipelines || []).map((p) => ({
      value: p.id,
      label: p.name || p.id,
      description: p.enabled === false ? "当前流程未启用（锁定后强制执行）" : undefined,
    })),
  ];

  const activePipeline = pipelineOptions.some((o) => o.value === doc.active_pipeline)
    ? doc.active_pipeline
    : "auto";

  const pipelineName = (pid?: string) => {
    if (!pid) return "—";
    const found = (doc.pipelines || []).find((p) => p.id === pid);
    if (found) return found.name || found.id;
    if (pid === "original") return "原画直通";
    return boot.catalog.modes[pid] || pid;
  };

  // Compute live telemetry display values
  const state = snap?.output_state || "ready";
  const isTarget = state === "target";
  const inp = snap?.input || {};
  const out = state !== "unconfirmed" ? snap?.output || {} : {};

  let resValue = "—";
  const depthLabel = inp.bit_depth && out.bit_depth && inp.bit_depth !== out.bit_depth
    ? `${inp.bit_depth}-bit → ${out.bit_depth}-bit`
    : inp.bit_depth ? `${inp.bit_depth}-bit` : "";
  const sourceSize = inp.width && inp.height
    ? `源视频 ${inp.width}×${inp.height}${depthLabel ? ` · ${depthLabel}` : ""}`
    : "";
  let resSub = sourceSize || "等待滤镜输出尺寸";
  let resTone: "neutral" | "blue" | "amber" = "neutral";
  if (out.width && out.height) {
    resValue = `${out.width} × ${out.height}`;
    const scale = formatScale(inp.width, inp.height, out.width, out.height);
    const upscaled = Boolean(inp.width && out.width > inp.width);
    if (scale && sourceSize) resSub = `${sourceSize} · ${scale}`;
    resTone = isTarget ? "amber" : upscaled ? "blue" : "neutral";
  }

  let fpsValue = "—";
  let fpsSub = inp.fps ? `源 ${inp.fps.toFixed(2)} fps` : "等待滤镜输出帧率";
  let fpsTone: "neutral" | "blue" | "amber" = "neutral";
  if (out.fps && out.fps > 0) {
    const inFps = inp.fps || 0;
    const ratio = inFps > 0 ? out.fps / inFps : 1;
    const interp = ratio > 1.02;
    const ratioText =
      interp && Math.abs(ratio - Math.round(ratio)) < 0.05
        ? `${Math.round(ratio)}× 插帧`
        : interp
        ? `${ratio.toFixed(2)}×`
        : "原帧率";
    fpsValue = `${out.fps.toFixed(2)} fps`;
    fpsSub = `源 ${inFps.toFixed(2)} fps · ${ratioText} · ${formatHz(snap?.refresh)}`;
    fpsTone = isTarget ? "amber" : interp ? "blue" : "neutral";
  }

  const backendToneMap: Record<string, "neutral" | "blue" | "emerald" | "amber" | "rose"> = {
    accent: "emerald",
    cyan: "blue",
    amber: "amber",
    rose: "rose",
    muted: "neutral",
  };
  const backendTone = backendToneMap[snap?.backend_tone || ""] || "neutral";

  return (
    <div className="mx-auto max-w-[920px] space-y-6 px-7 py-6">
      {/* Page Header */}
      <div className="flex items-center justify-between gap-4">
        <div>
          <h1 className="text-[20px] font-semibold tracking-tight text-[#F4F4F5]">主页</h1>
          <p className="mt-0.5 text-[12.5px] text-[#7E7E86]">
            实时掌控 PotPlayer 与 mpv 本地 GPU 超分插帧状态
          </p>
        </div>

        {config_error ? (
          <Badge tone="amber">
            <AlertTriangle size={12} /> 个人规则读取失败，详见诊断
          </Badge>
        ) : activePlayer === "mpv" ? (
          <Badge tone="emerald">
            <CheckCircle2 size={12} /> mpv 已连接
          </Badge>
        ) : filterReady ? (
          <Badge tone="emerald">
            <CheckCircle2 size={12} /> PotPlayer 滤镜已就绪
          </Badge>
        ) : (
          <Badge tone="amber">
            <AlertTriangle size={12} /> PotPlayer 滤镜未就绪
          </Badge>
        )}
      </div>

      {/* Primary Global Control Card */}
      <section className="rounded-xl border border-white/[0.08] bg-[#1E1E1E] divide-y divide-white/[0.06]">
        <div className="flex items-center justify-between gap-4 px-5 py-4">
          <div className="min-w-0">
            <div className="text-[13.5px] font-medium text-[#F0F0F2]">视频增强总开关</div>
            <div className="mt-0.5 text-[12px] text-[#84848C]">
              开启后，在 PotPlayer 或 mpv 中打开视频时自动按处理流程匹配执行
            </div>
          </div>
          <Switch
            checked={doc.enabled !== false}
            onChange={onToggleGlobal}
            label={doc.enabled !== false ? "已开启" : "已关闭"}
          />
        </div>

        <div className="flex items-center justify-between gap-4 px-5 py-4">
          <div className="min-w-0">
            <div className="text-[13.5px] font-medium text-[#F0F0F2]">当前执行方式</div>
            <div className="mt-0.5 text-[12px] text-[#84848C]">
              默认为「自动匹配」，也可临时锁定某条处理流程或强制原画直通
            </div>
          </div>
          <Select
            value={activePipeline}
            options={pipelineOptions}
            onChange={onSelectActivePipeline}
            align="right"
            className="w-[220px] shrink-0"
          />
        </div>
      </section>

      {/* Filter Registration Warning Banner */}
      {!filterReady && activePlayer !== "mpv" && (
        <div className="flex items-center justify-between gap-4 rounded-xl border border-[#F59E0B]/[0.26] bg-[#F59E0B]/[0.08] px-4 py-3">
          <div className="flex items-center gap-2.5 min-w-0">
            <AlertTriangle size={16} className="shrink-0 text-[#FBBF24]" />
            <span className="truncate text-[12.5px] text-[#FDE68A]">{filterNote}</span>
          </div>
          <button
            type="button"
            onClick={onRegisterFilter}
            className="shrink-0 rounded-lg bg-[#F4F4F5] px-3 py-1.5 text-[12px] font-medium text-[#111111] transition-colors hover:bg-white cursor-pointer"
          >
            {telemetry.renderer ? "注册滤镜与渲染器" : "立即注册滤镜"}
          </button>
        </div>
      )}

      {/* Live Playback Telemetry Section */}
      <section className="space-y-3">
        <div className="flex items-center justify-between">
          <h2 className="text-[13.5px] font-semibold text-[#E4E4E7]">实时播放状态</h2>
          {activePlayer && (
            <Badge tone="emerald">
              <Play size={10} className="fill-current" /> {activePlayer} 播放中
            </Badge>
          )}
        </div>

        {!activePlayer || !snap ? (
          <div className="rounded-xl border border-dashed border-white/[0.1] bg-[#1A1A1A] px-6 py-9 text-center">
            <div className="mx-auto flex h-10 w-10 items-center justify-center rounded-xl bg-white/[0.05] text-[#8A8A92]">
              <Sparkles size={18} />
            </div>
            <div className="mt-3 text-[13.5px] font-medium text-[#E4E4E7]">等待播放器连接</div>
            <p className="mx-auto mt-1 max-w-[440px] text-[12px] leading-relaxed text-[#7E7E86]">
              直接在 PotPlayer 或 mpv-AnimeJaNai 中打开任意视频，这里会实时展示真实滤镜分辨率、输出帧率与 CUDA 推理后端状态。
            </p>
          </div>
        ) : (
          <div className="space-y-3">
            <div className="grid grid-cols-2 gap-3">
              <MetricCard
                title={isTarget ? "目标分辨率" : "滤镜分辨率"}
                value={resValue}
                sub={resSub}
                tone={resTone}
                mono
              />
              <MetricCard
                title={isTarget ? "目标帧率" : "滤镜帧率"}
                value={fpsValue}
                sub={fpsSub}
                tone={fpsTone}
                mono
              />
              <MetricCard
                title="命中流程"
                value={pipelineName(snap.profile)}
                sub={snap.rule || "自动匹配"}
                tone="neutral"
              />
              <MetricCard
                title="推理后端"
                value={snap.backend_summary || "—"}
                sub={snap.error || snap.gpu || "—"}
                tone={backendTone}
              />
            </div>

            {/* Live Chain Strip */}
            <div className="flex flex-wrap items-center gap-2 rounded-xl border border-white/[0.07] bg-[#141414] px-4 py-3">
              <span className="mr-1 font-mono-num text-[11px] font-semibold tracking-wide text-[#6E6E76]">
                执行管线
              </span>
              <Badge tone="neutral">源视频</Badge>
              {snap.stages && snap.stages.length > 0 ? (
                snap.stages.map((st, idx) => (
                  <span key={idx} className="inline-flex items-center gap-2">
                    <ArrowRight size={12} className="text-[#5C5C64]" />
                    <Badge tone={stageTone(st.node, st.display_title)}>
                      {st.display_title || st.node}
                    </Badge>
                  </span>
                ))
              ) : (
                <span className="inline-flex items-center gap-2">
                  <ArrowRight size={12} className="text-[#5C5C64]" />
                  <Badge tone="neutral">原画直通</Badge>
                </span>
              )}
            </div>
            {activePlayer === "PotPlayer" && (
              <div className="flex flex-wrap items-center gap-x-5 gap-y-2 px-1 text-[12px] text-[#A1A1AA]">
                <div className="flex items-center gap-2">
                  视频渲染器
                  <Badge tone={snap.fvr_active ? "emerald" : "neutral"}>
                    {snap.renderer_name || "未确认"}
                  </Badge>
                </div>
                <div className="flex items-center gap-2">
                  画面交付
                  <Badge tone={snap.delivery === "gpu" ? "emerald" : snap.delivery === "mixed" ? "blue" : "neutral"}>
                    {snap.delivery === "gpu" ? "显存直通" : snap.delivery === "mixed" ? "显存直通 · 部分回传"
                      : snap.delivery === "cpu" ? "普通交付" : "等待确认"}
                  </Badge>
                </div>
              </div>
            )}
            {snap.delivery_note && (
              <div role="status" className="flex items-center gap-2 text-[12px] text-[#F4CB81]">
                <AlertTriangle size={14} className="shrink-0" />
                <span>{snap.delivery_note}</span>
              </div>
            )}
          </div>
        )}
      </section>
    </div>
  );
}
