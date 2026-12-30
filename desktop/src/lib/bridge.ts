import { invoke } from "@tauri-apps/api/core";
import type {
  BootstrapPayload,
  CatalogMeta,
  FrelioDocument,
  FrelioSettings,
  PipelineConfig,
  PipelineNode,
  RuleCondition,
  TelemetryPayload,
} from "../types/frelio";

export async function bridgeCall<T = unknown>(
  method: string,
  params: Record<string, unknown> = {}
): Promise<T> {
  return invoke<T>("bridge_call", { method, params });
}

export async function fetchBootstrap(): Promise<BootstrapPayload> {
  return bridgeCall<BootstrapPayload>("bootstrap");
}

export async function pollTelemetry(): Promise<TelemetryPayload> {
  return bridgeCall<TelemetryPayload>("poll_telemetry");
}

export function getLivePlayback({ mpv, potplayer }: TelemetryPayload) {
  const potActive = potplayer?.available && potplayer.running;
  if (mpv?.running && (!potActive || (mpv.updated_at || 0) > (potplayer.updated_at || 0))) {
    return { activePlayer: "mpv", snap: mpv };
  }
  if (potActive) return { activePlayer: "PotPlayer", snap: potplayer };
  return { activePlayer: null, snap: null };
}

export async function saveRules(doc: FrelioDocument) {
  return bridgeCall<{ ok: boolean; doc?: FrelioDocument; error?: string }>("save_rules", { doc });
}

export async function reloadRules() {
  return bridgeCall<{
    ok: boolean;
    doc?: FrelioDocument;
    config_error?: string;
    models?: BootstrapPayload["models"];
    error?: string;
  }>("reload_rules");
}

export async function setGlobalEnabled(enabled: boolean) {
  return bridgeCall<{ ok: boolean; doc: FrelioDocument; error?: string }>("set_enabled", { enabled });
}

export async function setActivePipeline(active_pipeline: string) {
  return bridgeCall<{ ok: boolean; doc: FrelioDocument; error?: string }>("set_active_pipeline", {
    active_pipeline,
  });
}

export async function updateSetting(key: string, value: unknown) {
  return bridgeCall<{ ok: boolean; settings: FrelioSettings; error?: string }>("update_setting", {
    key,
    value,
  });
}

export async function fetchDiagnostics(): Promise<{ text: string }> {
  return bridgeCall<{ text: string }>("get_diagnostics");
}

export async function changeFilterRegistration(unregister: boolean) {
  let hwnd = 0;
  try {
    hwnd = await invoke<number>("get_window_hwnd");
  } catch {
    hwnd = 0;
  }
  return bridgeCall<{
    ok: boolean;
    launched?: boolean;
    filter_ready?: boolean;
    filter_note?: string;
    error?: string;
  }>("change_filter_registration", { unregister, hwnd });
}

export async function getStartupEnabled(): Promise<boolean> {
  return invoke<boolean>("get_startup_enabled");
}

export async function setStartupEnabled(enabled: boolean): Promise<boolean> {
  return invoke<boolean>("set_startup_enabled", { enabled });
}

export async function openLocalPath(path: string): Promise<void> {
  return invoke<void>("open_local_path", { path });
}

export async function copyToClipboard(text: string): Promise<void> {
  if (navigator.clipboard?.writeText) {
    await navigator.clipboard.writeText(text);
    return;
  }
  const ta = document.createElement("textarea");
  ta.value = text;
  ta.style.position = "fixed";
  ta.style.opacity = "0";
  document.body.appendChild(ta);
  ta.select();
  document.execCommand("copy");
  document.body.removeChild(ta);
}

// ── Pure domain formatting helpers (mirrors policy.py / pipeline_editor.py) ──

export type BadgeTone = "neutral" | "blue" | "emerald" | "amber" | "violet" | "rose";

export function formatHz(refresh?: number): string {
  if (!refresh) return "—";
  return `${Number(refresh).toFixed(2).replace(/\.?0+$/, "")} Hz`;
}

export function formatScale(inW?: number, inH?: number, outW?: number, outH?: number): string {
  if (!inW || !inH || !outW || !outH) return "";
  if (outW === inW && outH === inH) return "原分辨率";
  const ratio = outW / inW;
  if (Math.abs(ratio - Math.round(ratio)) < 0.03 && ratio >= 1.5) {
    return `${Math.round(ratio)}× 超分`;
  }
  if (ratio > 1.02) return `${ratio.toFixed(2)}× 放大`;
  return `${ratio.toFixed(2)}× 缩放`;
}

export function modelLabel(doc: FrelioDocument, kind: string, key: string): string {
  if (kind === "upscale" && key === "source") return "自动超分 2×";
  return doc.models?.[kind]?.[key]?.label || String(key);
}

export function rateLabel(node: PipelineNode, catalog: CatalogMeta): string {
  if (node.factor && catalog.interpolation_factors.includes(node.factor)) {
    return `固定 ${node.factor}×`;
  }
  if (node.max_fps != null) {
    return `上限 ${node.max_fps} fps`;
  }
  return `固定 ${node.target_fps ?? catalog.default_target_fps} fps`;
}

export function vsrDefaultQuality(kind: string, source: string, catalog: CatalogMeta): string {
  if (kind === "vsr" && source === "streaming") return "medium";
  return catalog.vsr_default_quality[kind] || catalog.default_vsr_quality;
}

export function vsrLabel(node: PipelineNode, catalog: CatalogMeta): string {
  const kind = node.node;
  const source = node.source || catalog.default_vsr_source;
  const qKey = node.quality || vsrDefaultQuality(kind, source, catalog);
  const qLabel = catalog.vsr_quality_labels[qKey] || qKey;
  const base = catalog.vsr_node_labels[kind] || kind;
  if (kind === "vsr") {
    return `${base} 2× · ${catalog.vsr_source_labels[source] || source} · ${qLabel}`;
  }
  return `${base} 1× · ${qLabel}`;
}

function rifecppLabel(node: PipelineNode, catalog: CatalogMeta): string {
  const level = node.level || catalog.default_rifecpp_level;
  return `RIFE Vulkan · ${catalog.rifecpp_level_labels[level] || level}`;
}

export function nodeCategory(kind: string, catalog: CatalogMeta): { label: string; tone: BadgeTone } {
  if (kind === "rife") return { label: "插帧", tone: "blue" };
  if (kind === "vfg") return { label: "VFG 插帧", tone: "violet" };
  if (kind === "rifecpp") return { label: "Vulkan 插帧", tone: "blue" };
  if (kind === "upscale") return { label: "超分", tone: "emerald" };
  if (kind in catalog.vsr_node_labels) return { label: "NVIDIA VSR", tone: "violet" };
  if (kind in catalog.default_repair_models) return { label: "修复", tone: "amber" };
  if (kind === "resize" || kind === "crop") return { label: "几何", tone: "neutral" };
  if (kind === "depth8") return { label: "位深", tone: "neutral" };
  return { label: "扩展", tone: "neutral" };
}

export function nodePlayerScope(node: PipelineNode, catalog: CatalogMeta): string {
  if (node.node === "rife") {
    const scope = node.player || "all";
    return scope === "all" ? "双端" : scope === "mpv" ? "mpv" : "PotPlayer";
  }
  if (node.node === "vfg" || node.node === "rifecpp" || node.node in catalog.potplayer_operations) {
    return "PotPlayer";
  }
  return "双端";
}

export function nodeDisplayTitle(
  node: PipelineNode,
  doc: FrelioDocument,
  settings: FrelioSettings,
  catalog: CatalogMeta
): string {
  const kind = node.node;
  if (kind === "depth8") return "10-bit 转 8-bit";
  if (kind === "rife") {
    const m = modelLabel(doc, "rife", node.model || settings.rife || catalog.defaults.rife);
    return `${m} · ${rateLabel(node, catalog)}`;
  }
  if (kind === "vfg") {
    const m = catalog.vfg_mode_labels[node.mode || catalog.default_vfg_mode] || node.mode;
    return `NVIDIA VFG · ${m} · ${rateLabel(node, catalog)}`;
  }
  if (kind === "rifecpp") return `${rifecppLabel(node, catalog)} · ${rateLabel(node, catalog)}`;
  if (kind in catalog.vsr_node_labels) {
    return vsrLabel(node, catalog);
  }
  if (kind in catalog.default_repair_models) {
    const m = modelLabel(doc, kind, node.model || catalog.default_repair_models[kind]);
    return `${m} · 1×`;
  }
  if (kind === "upscale") {
    return modelLabel(doc, "upscale", node.model || "source");
  }
  if (kind === "resize") {
    return `缩放到上限 ${node.width ?? 1920}×${node.height ?? 1080} · ${node.method || "spline36"}`;
  }
  if (kind === "crop") {
    return `画面裁剪 · 左 ${node.left ?? 0} 上 ${node.top ?? 0} 右 ${node.right ?? 0} 下 ${node.bottom ?? 0}`;
  }
  if (kind === "shader") {
    const parts = (node.file || "").replace(/\\/g, "/").split("/");
    return `GLSL 着色器 · ${parts[parts.length - 1] || "未指定"}`;
  }
  if (kind === "vs") {
    return `VapourSynth · ${node.filter || "自定义滤镜"}`;
  }
  return kind;
}

export function nodeChainToken(
  node: PipelineNode,
  doc: FrelioDocument,
  settings: FrelioSettings,
  catalog: CatalogMeta
): string {
  const kind = node.node;
  if (kind === "depth8") return "10-bit 转 8-bit";
  if (kind === "rife") {
    const m = modelLabel(doc, "rife", node.model || settings.rife || catalog.defaults.rife);
    return `${m} (${rateLabel(node, catalog)})`;
  }
  if (kind === "vfg") {
    const m = catalog.vfg_mode_labels[node.mode || catalog.default_vfg_mode] || node.mode;
    return `NVIDIA VFG · ${m} (${rateLabel(node, catalog)})`;
  }
  if (kind === "rifecpp") return `${rifecppLabel(node, catalog)} (${rateLabel(node, catalog)})`;
  if (kind in catalog.vsr_node_labels) {
    return vsrLabel(node, catalog);
  }
  if (kind in catalog.default_repair_models) {
    return modelLabel(doc, kind, node.model || catalog.default_repair_models[kind]);
  }
  if (kind === "upscale") {
    return modelLabel(doc, "upscale", node.model || "source");
  }
  if (kind === "resize") {
    return `缩放至 ${node.width ?? 1920}×${node.height ?? 1080}`;
  }
  if (kind === "crop") return "裁剪";
  if (kind === "shader") {
    const parts = (node.file || "").replace(/\\/g, "/").split("/");
    return parts[parts.length - 1] || "GLSL";
  }
  if (kind === "vs") return node.filter || "VapourSynth";
  return kind;
}

export function interpolationPlayers(node: PipelineNode): Set<"mpv" | "potplayer"> {
  if (node.node === "vfg" || node.node === "rifecpp") return new Set(["potplayer"]);
  if (node.node === "rife") {
    const p = node.player || "all";
    if (p === "mpv") return new Set(["mpv"]);
    if (p === "potplayer") return new Set(["potplayer"]);
    return new Set(["mpv", "potplayer"]);
  }
  return new Set();
}

export function nodesForPlayer(pipe: PipelineConfig, player: "mpv" | "potplayer"): PipelineNode[] {
  return (pipe.nodes || []).filter((n) => {
    if (n.enabled === false) return false;
    if (n.node === "rife" || n.node === "vfg" || n.node === "rifecpp") {
      return interpolationPlayers(n).has(player);
    }
    return true;
  });
}

export function mpvRequiredOperation(node: PipelineNode, catalog: CatalogMeta): string | null {
  if (node.node === "crop" && !(node.left || node.top || node.right || node.bottom)) {
    return null;
  }
  return catalog.potplayer_operations[node.node] || null;
}

export function formatRuleConditionChips(cond: RuleCondition, catalog: CatalogMeta): string[] {
  const parts: string[] = [];
  const bounds: Array<[string, number | undefined, number | undefined]> = [
    ["宽", cond.width_min, cond.width_max],
    ["高", cond.height_min, cond.height_max],
  ];
  for (const [label, lo, hi] of bounds) {
    if (lo != null && hi != null) parts.push(`${label} ${lo}–${hi}`);
    else if (lo != null) parts.push(`${label} ≥ ${lo}`);
    else if (hi != null) parts.push(`${label} ≤ ${hi}`);
  }
  const num = (v: number) => (Number.isInteger(v) ? String(v) : String(v));
  const fMin = cond.fps_min;
  const fMax = cond.fps_max;
  if (fMin != null && fMax != null) {
    const end = fMax === 57.999 ? "至低于 58" : `至 ${num(fMax)}`;
    parts.push(`${num(fMin)} ${end} fps`);
  } else if (fMin != null) {
    parts.push(`≥ ${num(fMin)} fps`);
  } else if (fMax != null) {
    parts.push(fMax === 57.999 ? "< 58 fps" : `≤ ${num(fMax)} fps`);
  }
  if (cond.bit_depth != null) parts.push(`${cond.bit_depth}-bit`);
  if (cond.requires_backend) {
    parts.push(`${catalog.backend_labels[cond.requires_backend] || cond.requires_backend} 可用`);
  }
  return parts.length ? parts : ["匹配所有视频"];
}

export function slugifyPipelineId(name: string, existing: Set<string>, reserved: string[]): string {
  const reservedSet = new Set(reserved);
  let base = name
    .trim()
    .replace(/[^a-zA-Z0-9_]+/g, "_")
    .replace(/^_+|_+$/g, "")
    .toLowerCase();
  if (!base || reservedSet.has(base)) base = "pipeline";
  let candidate = base;
  let n = 2;
  while (existing.has(candidate) || reservedSet.has(candidate)) {
    candidate = `${base}_${n}`;
    n += 1;
  }
  return candidate;
}
