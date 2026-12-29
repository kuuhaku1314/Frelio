import { useState } from "react";
import { open as openFileDialog } from "@tauri-apps/plugin-dialog";
import { FolderOpen } from "lucide-react";
import type {
  CatalogMeta,
  FrelioDocument,
  FrelioSettings,
  ModelEntry,
  PipelineConfig,
  PipelineNode,
} from "../../types/frelio";
import { interpolationPlayers, modelLabel, vsrDefaultQuality } from "../../lib/bridge";
import { Select } from "../ui/Primitives";

const RIFE_PLAYER_OPTIONS = [
  { value: "all", label: "mpv / PotPlayer" },
  { value: "potplayer", label: "仅 PotPlayer" },
  { value: "mpv", label: "仅 mpv" },
];

function FpsInput({ value, catalog, integer = false, className, onCommit }: {
  value: number;
  catalog: CatalogMeta;
  integer?: boolean;
  className: string;
  onCommit: (value: number) => void;
}) {
  const [text, setText] = useState<string | null>(null);
  const [error, setError] = useState(false);
  const min = catalog.min_target_fps, max = catalog.max_target_fps;
  return (
    <>
      <input type="number" min={min} max={max} step={integer ? 1 : "any"} required
        value={text ?? value} className={className} aria-invalid={error}
        onChange={(e) => { setText(e.target.value); setError(!e.target.validity.valid); }}
        onKeyDown={(e) => { if (e.key === "Enter") e.currentTarget.blur(); }}
        onBlur={(e) => {
          const field = e.currentTarget;
          if (field.validity.valid && field.valueAsNumber !== value) onCommit(field.valueAsNumber);
          setError(false);
          setText(null);
        }}
      />
      {error && <span className="text-[11.5px] text-[#F87171]">请输入 {min}–{max} {integer ? "之间的整数" : "fps"}</span>}
    </>
  );
}

export function NodeParamsForm({
  pipe,
  nodeIndex,
  node,
  doc,
  settings,
  models,
  catalog,
  userdataPath,
  onPatch,
}: {
  pipe: PipelineConfig;
  nodeIndex: number;
  node: PipelineNode;
  doc: FrelioDocument;
  settings: FrelioSettings;
  models: Record<string, ModelEntry[]>;
  catalog: CatalogMeta;
  userdataPath: string;
  onPatch: (patch: Partial<PipelineNode>, removeKeys?: Array<keyof PipelineNode>) => void;
}) {
  const kind = node.node;
  const inputCls =
    "rounded-lg border border-white/[0.1] bg-[#1C1C1C] px-2.5 py-1.5 text-[12.5px] text-[#ECECEC] outline-none transition-colors focus:border-[#56B4FF]/70";

  // Custom VS JSON args local editing state
  const [vsArgsText, setVsArgsText] = useState(() => JSON.stringify(node.args || {}, null, 2));
  const [vsError, setVsError] = useState("");

  // Compute taken interpolation players by OTHER enabled motion nodes
  const takenPlayers = new Set<"mpv" | "potplayer">();
  if (kind === "rife") {
    pipe.nodes.forEach((other, idx) => {
      if (idx !== nodeIndex && other.enabled !== false) {
        for (const p of interpolationPlayers(other)) takenPlayers.add(p);
      }
    });
  }

  const buildModelOptions = (mKind: string, currentKey: string, includeAuto = false) => {
    const list = models[mKind] || [];
    const opts = list
      .filter((m) => m.installed || m.key === currentKey)
      .map((m) => ({
        value: m.key,
        label: m.installed ? m.label : `${m.label}（未安装）`,
      }));
    if (includeAuto) {
      opts.unshift({ value: "source", label: "自动选择（SD / HD）" });
    }
    if (!opts.some((o) => o.value === currentKey)) {
      opts.push({ value: currentKey, label: modelLabel(doc, mKind, currentKey) });
    }
    return opts;
  };

  // Shared rate controls for RIFE & VFG
  const renderRateControls = () => {
    const mode =
      node.factor && catalog.interpolation_factors.includes(node.factor)
        ? "factor"
        : node.max_fps != null
        ? "max_fps"
        : "target_fps";

    const factorChoices = catalog.interpolation_factors;

    return (
      <>
        <div className="grid grid-cols-[104px_1fr] items-center gap-3">
          <label className="text-[12px] text-[#8E8E96]">插帧策略</label>
          <Select
            value={mode}
            options={[
              { value: "target_fps", label: "固定目标帧率" },
              { value: "factor", label: "固定倍率（2× / 2.5× / 4×）" },
              { value: "max_fps", label: "按显示器刷新率上限" },
            ]}
            onChange={(nextMode) => {
              if (nextMode === "target_fps") {
                onPatch({ target_fps: node.target_fps ?? catalog.default_target_fps }, ["factor", "max_fps"]);
              } else if (nextMode === "factor") {
                onPatch({ factor: node.factor ?? 2 }, ["target_fps", "max_fps"]);
              } else {
                onPatch({ max_fps: node.max_fps ?? 120 }, ["target_fps", "factor"]);
              }
            }}
            className="w-[240px]"
          />
        </div>

        {mode === "target_fps" && (
          <div className="grid grid-cols-[104px_1fr] items-center gap-3">
            <label className="text-[12px] text-[#8E8E96]">目标帧率</label>
            <div className="flex flex-wrap items-center gap-2">
              {[48, 60, 72, 90, 120, 144].map((fps) => {
                const active = (node.target_fps ?? catalog.default_target_fps) === fps;
                return (
                  <button
                    key={fps}
                    type="button"
                    onClick={() => onPatch({ target_fps: fps }, ["factor", "max_fps"])}
                    className={`rounded-lg border px-2.5 py-1 font-mono-num text-[12px] transition-colors cursor-pointer ${
                      active
                        ? "border-[#56B4FF]/50 bg-[#56B4FF]/[0.14] text-[#7CC7FF] font-medium"
                        : "border-white/[0.09] bg-[#1D1D1D] text-[#B4B4BC] hover:bg-[#262626]"
                    }`}
                  >
                    {fps} fps
                  </button>
                );
              })}
              <FpsInput
                catalog={catalog} integer
                value={node.target_fps ?? catalog.default_target_fps}
                onCommit={(fps) => onPatch({ target_fps: fps }, ["factor", "max_fps"])}
                className={`${inputCls} w-[76px] font-mono-num`}
              />
            </div>
          </div>
        )}

        {mode === "factor" && (
          <div className="grid grid-cols-[104px_1fr] items-center gap-3">
            <label className="text-[12px] text-[#8E8E96]">倍率</label>
            <div className="flex items-center gap-2">
              {factorChoices.map((fac) => {
                const active = node.factor === fac;
                return (
                  <button
                    key={fac}
                    type="button"
                    onClick={() => onPatch({ factor: fac }, ["target_fps", "max_fps"])}
                    className={`rounded-lg border px-3 py-1 font-mono-num text-[12px] transition-colors cursor-pointer ${
                      active
                        ? "border-[#56B4FF]/50 bg-[#56B4FF]/[0.14] text-[#7CC7FF] font-medium"
                        : "border-white/[0.09] bg-[#1D1D1D] text-[#B4B4BC] hover:bg-[#262626]"
                    }`}
                  >
                    {fac}×
                  </button>
                );
              })}
            </div>
          </div>
        )}

        {mode === "max_fps" && (
          <div className="grid grid-cols-[104px_1fr] items-center gap-3">
            <label className="text-[12px] text-[#8E8E96]">刷新率上限</label>
            <div className="flex items-center gap-2">
              <FpsInput
                catalog={catalog}
                value={node.max_fps ?? 120}
                onCommit={(fps) => onPatch({ max_fps: fps }, ["target_fps", "factor"])}
                className={`${inputCls} w-[96px] font-mono-num`}
              />
              <span className="text-[12px] text-[#7E7E86]">fps（自动整除当前显示器刷新率）</span>
            </div>
          </div>
        )}
      </>
    );
  };

  return (
    <div className="border-t border-white/[0.07] bg-[#141414] px-4 py-3.5 space-y-3">
      {kind === "rife" && (
        <>
          <div className="grid grid-cols-[104px_1fr] items-center gap-3">
            <label className="text-[12px] text-[#8E8E96]">插帧模型</label>
            <Select
              value={node.model || settings.rife || catalog.defaults.rife}
              options={buildModelOptions("rife", node.model || settings.rife || catalog.defaults.rife)}
              onChange={(val) => onPatch({ model: val })}
              className="w-[240px]"
            />
          </div>

          <div className="grid grid-cols-[104px_1fr] items-center gap-3">
            <label className="text-[12px] text-[#8E8E96]">适用播放器</label>
            <Select
              value={node.player || "all"}
              options={RIFE_PLAYER_OPTIONS.map((o) => {
                const need: Array<"mpv" | "potplayer"> =
                  o.value === "all" ? ["mpv", "potplayer"] : [o.value as "mpv" | "potplayer"];
                const conflict = node.enabled !== false && need.some((p) => takenPlayers.has(p));
                return {
                  value: o.value,
                  label: conflict ? `${o.label}（已被同流程其他插帧占用）` : o.label,
                  disabled: conflict,
                };
              })}
              onChange={(val) => onPatch({ player: val as PipelineNode["player"] })}
              className="w-[240px]"
            />
          </div>

        </>
      )}

      {kind === "vfg" && (
        <>
          <div className="grid grid-cols-[104px_1fr] items-center gap-3">
            <label className="text-[12px] text-[#8E8E96]">VFG 模型档位</label>
            <Select
              value={node.mode || catalog.default_vfg_mode}
              options={Object.entries(catalog.vfg_mode_labels).map(([k, label]) => ({
                value: k,
                label,
              }))}
              onChange={(val) => onPatch({ mode: val })}
              className="w-[240px]"
            />
          </div>
        </>
      )}

      {kind === "rifecpp" && (
        <>
          <div className="grid grid-cols-[104px_1fr] items-center gap-3">
            <label className="text-[12px] text-[#8E8E96]">最高档位</label>
            <Select
              value={node.level || catalog.default_rifecpp_level}
              options={Object.entries(catalog.rifecpp_level_labels).map(([value, label]) => ({ value, label }))}
              onChange={(val) => onPatch({ level: val })}
              className="w-[240px]"
            />
          </div>
          {renderRateControls()}
        </>
      )}

      {(kind === "rife" || kind === "vfg") && (
        <>
          {renderRateControls()}
          <div className="grid grid-cols-[104px_1fr] items-center gap-3">
            <label className="text-[12px] text-[#8E8E96]">切镜阈值</label>
            <div className="flex items-center gap-3">
              <input type="range" min={0.01} max={1} step={0.01} value={node.scene ?? 0.15}
                onChange={(e) => onPatch({ scene: Number(e.target.value) })}
                className="w-[160px] accent-[#56B4FF] cursor-pointer" />
              <span className="font-mono-num text-[12px] text-[#D4D4D8]">{node.scene ?? 0.15}</span>
              <span className="text-[11.5px] text-[#6E6E76]">值越小越容易判定切镜</span>
            </div>
          </div>
        </>
      )}

      {kind === "vsr" && (
        <>
          <div className="grid grid-cols-[104px_1fr] items-center gap-3">
            <label className="text-[12px] text-[#8E8E96]">片源类型</label>
            <Select
              value={node.source || catalog.default_vsr_source}
              options={Object.entries(catalog.vsr_source_labels).map(([k, label]) => ({
                value: k,
                label,
              }))}
              onChange={(nextSource) => {
                const allowed =
                  nextSource === "streaming" ? catalog.vsr_streaming_qualities : catalog.vsr_quality_labels;
                const curQ = node.quality || vsrDefaultQuality(kind, node.source || catalog.default_vsr_source, catalog);
                const nextQ = curQ in allowed ? curQ : vsrDefaultQuality(kind, nextSource, catalog);
                onPatch({ source: nextSource, quality: nextQ });
              }}
              className="w-[240px]"
            />
          </div>
          <div className="grid grid-cols-[104px_1fr] items-center gap-3">
            <label className="text-[12px] text-[#8E8E96]">画质档位</label>
            <Select
              value={
                node.quality ||
                vsrDefaultQuality(kind, node.source || catalog.default_vsr_source, catalog)
              }
              options={Object.entries(
                (node.source || catalog.default_vsr_source) === "streaming"
                  ? catalog.vsr_streaming_qualities
                  : catalog.vsr_quality_labels
              ).map(([k, label]) => ({ value: k, label }))}
              onChange={(val) => onPatch({ quality: val })}
              className="w-[240px]"
            />
          </div>
        </>
      )}

      {(kind === "vsr_denoise" || kind === "vsr_deblur") && (
        <div className="grid grid-cols-[104px_1fr] items-center gap-3">
          <label className="text-[12px] text-[#8E8E96]">处理强度</label>
          <Select
            value={node.quality || vsrDefaultQuality(kind, catalog.default_vsr_source, catalog)}
            options={Object.entries(catalog.vsr_quality_labels).map(([k, label]) => ({
              value: k,
              label,
            }))}
            onChange={(val) => onPatch({ quality: val })}
            className="w-[240px]"
          />
        </div>
      )}

      {(kind === "restore" || kind === "temporalfix") && (
        <div className="grid grid-cols-[104px_1fr] items-center gap-3">
          <label className="text-[12px] text-[#8E8E96]">
            {kind === "restore" ? "修复模型" : "时序模型"}
          </label>
          <Select
            value={node.model || catalog.default_repair_models[kind]}
            options={buildModelOptions(kind, node.model || catalog.default_repair_models[kind])}
            onChange={(val) => onPatch({ model: val })}
            className="w-[280px]"
          />
        </div>
      )}

      {kind === "upscale" && (
        <div className="space-y-1.5">
          <div className="grid grid-cols-[104px_1fr] items-center gap-3">
            <label className="text-[12px] text-[#8E8E96]">超分模型</label>
            <Select
              value={node.model || "source"}
              options={buildModelOptions("upscale", node.model || "source", true)}
              onChange={(val) => onPatch({ model: val })}
              className="w-[280px]"
            />
          </div>
          {(node.model || "source") === "source" && (
            <div className="pl-[116px] text-[11.5px] text-[#7A7A82]">
              宽 ≤ {catalog.sd_size[0]} 且高 ≤ {catalog.sd_size[1]} 时使用 SD Compact，其余使用{" "}
              {modelLabel(doc, "upscale", settings.upscale || catalog.defaults.upscale)}。
            </div>
          )}
        </div>
      )}

      {kind === "depth8" && (
        <p className="text-[12px] text-[#8E8E96]">仅在输入为 10-bit 时转换。放在超分或插帧前，可让后续节点处理 8-bit 画面。</p>
      )}
      {kind === "resize" && (
        <>
          <div className="grid grid-cols-[104px_1fr] items-center gap-3">
            <label className="text-[12px] text-[#8E8E96]">尺寸上限</label>
            <div className="flex items-center gap-2">
              <input
                type="number"
                min={64}
                value={node.width ?? 1920}
                onChange={(e) => {
                  const v = parseInt(e.target.value, 10);
                  if (v > 0) onPatch({ width: v });
                }}
                className={`${inputCls} w-[92px] font-mono-num`}
              />
              <span className="text-[#66666E]">×</span>
              <input
                type="number"
                min={64}
                value={node.height ?? 1080}
                onChange={(e) => {
                  const v = parseInt(e.target.value, 10);
                  if (v > 0) onPatch({ height: v });
                }}
                className={`${inputCls} w-[92px] font-mono-num`}
              />
            </div>
          </div>
          <div className="grid grid-cols-[104px_1fr] items-center gap-3">
            <label className="text-[12px] text-[#8E8E96]">缩放算法</label>
            <Select
              value={node.method || "spline36"}
              options={[
                { value: "spline36", label: "spline36（均衡锐利）" },
                { value: "bicubic", label: "bicubic（柔和快速）" },
                { value: "lanczos", label: "lanczos（高锐度）" },
              ]}
              onChange={(val) => onPatch({ method: val })}
              className="w-[220px]"
            />
          </div>
        </>
      )}

      {kind === "crop" && (
        <div className="grid grid-cols-[104px_1fr] items-center gap-3">
          <label className="text-[12px] text-[#8E8E96]">裁剪边距 (px)</label>
          <div className="flex flex-wrap items-center gap-2">
            {(
              [
                ["left", "左"],
                ["top", "上"],
                ["right", "右"],
                ["bottom", "下"],
              ] as const
            ).map(([edge, label]) => (
              <div key={edge} className="flex items-center gap-1.5">
                <span className="text-[11.5px] text-[#7E7E86]">{label}</span>
                <input
                  type="number"
                  min={0}
                  value={node[edge] ?? 0}
                  onChange={(e) => {
                    const v = parseInt(e.target.value, 10);
                    if (!Number.isNaN(v) && v >= 0) onPatch({ [edge]: v });
                  }}
                  className={`${inputCls} w-[68px] font-mono-num`}
                />
              </div>
            ))}
          </div>
        </div>
      )}

      {kind === "shader" && (
        <div className="grid grid-cols-[104px_1fr] items-center gap-3">
          <label className="text-[12px] text-[#8E8E96]">GLSL 文件</label>
          <div className="flex items-center gap-2">
            <input
              type="text"
              value={node.file || ""}
              onChange={(e) => onPatch({ file: e.target.value })}
              placeholder="选择 .glsl 着色器文件"
              className={`${inputCls} flex-1 font-mono-num`}
            />
            <button
              type="button"
              onClick={async () => {
                try {
                  const picked = await openFileDialog({
                    multiple: false,
                    filters: [{ name: "GLSL 着色器", extensions: ["glsl", "hook"] }],
                  });
                  if (typeof picked === "string" && picked) {
                    const normPicked = picked.replace(/\\/g, "/");
                    const normBase = userdataPath.replace(/\\/g, "/").replace(/\/+$/, "");
                    const saved =
                      normBase && normPicked.toLowerCase().startsWith(`${normBase.toLowerCase()}/`)
                        ? normPicked.slice(normBase.length + 1)
                        : picked;
                    onPatch({ file: saved });
                  }
                } catch {
                  // ignored if canceled
                }
              }}
              className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-white/[0.1] bg-[#242424] px-3 py-1.5 text-[12px] text-[#DCDCE0] transition-colors hover:bg-[#2E2E2E] cursor-pointer"
            >
              <FolderOpen size={13} /> 浏览
            </button>
          </div>
        </div>
      )}

      {kind === "vs" && (
        <div className="space-y-2.5">
          <div className="grid grid-cols-[104px_1fr] items-center gap-3">
            <label className="text-[12px] text-[#8E8E96]">滤镜名称</label>
            <input
              type="text"
              value={node.filter ?? ""}
              onChange={(e) => onPatch({ filter: e.target.value })}
              onBlur={(e) => {
                const name = e.currentTarget.value.trim();
                if (name !== node.filter) onPatch({ filter: name });
              }}
              placeholder="例如：std.PlaneStats"
              className={`${inputCls} font-mono-num`}
            />
          </div>
          <div className="grid grid-cols-[104px_1fr] items-start gap-3">
            <label className="pt-1.5 text-[12px] text-[#8E8E96]">参数 JSON</label>
            <div className="space-y-1.5">
              <textarea
                rows={3}
                value={vsArgsText}
                onChange={(e) => {
                  setVsArgsText(e.target.value);
                  setVsError("");
                }}
                onBlur={() => {
                  try {
                    const parsed = JSON.parse(vsArgsText || "{}");
                    if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
                      setVsError("args 必须是 JSON 对象，例如 {}");
                      return;
                    }
                    if (JSON.stringify(parsed) !== JSON.stringify(node.args ?? {})) onPatch({ args: parsed });
                    setVsError("");
                  } catch {
                    setVsError("JSON 语法有误，未应用参数");
                  }
                }}
                className={`${inputCls} w-full resize-y font-mono-num text-[12px]`}
              />
              {vsError && <div className="text-[11.5px] text-[#F87171]">{vsError}</div>}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
