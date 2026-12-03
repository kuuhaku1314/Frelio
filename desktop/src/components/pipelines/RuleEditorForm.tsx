import { useState } from "react";
import type { CatalogMeta, PipelineRule, RuleCondition } from "../../types/frelio";
import { Select } from "../ui/Primitives";

const SIZE_PRESETS: Record<string, Partial<RuleCondition>> = {
  "不限分辨率": {},
  "≤ 1280×720": { width_max: 1280, height_max: 720 },
  "≤ 1920×1080": { width_max: 1920, height_max: 1080 },
  "超过 1080p": { width_min: 1921 },
};

const FPS_PRESETS: Record<string, Partial<RuleCondition>> = {
  "不限帧率": {},
  "低于 58 fps": { fps_max: 57.999 },
  "低于 31 fps": { fps_max: 31 },
  "31 至低于 58 fps": { fps_min: 31, fps_max: 57.999 },
};

function detectSizePreset(wMin: string, wMax: string, hMin: string, hMax: string): string {
  const cur: Record<string, string> = {};
  if (wMin.trim()) cur.width_min = wMin.trim();
  if (wMax.trim()) cur.width_max = wMax.trim();
  if (hMin.trim()) cur.height_min = hMin.trim();
  if (hMax.trim()) cur.height_max = hMax.trim();
  for (const [label, bounds] of Object.entries(SIZE_PRESETS)) {
    const target: Record<string, string> = {};
    for (const [k, v] of Object.entries(bounds)) {
      if (v != null) target[k] = String(v);
    }
    const keysA = Object.keys(cur).sort();
    const keysB = Object.keys(target).sort();
    if (keysA.length === keysB.length && keysA.every((k, i) => k === keysB[i] && cur[k] === target[k])) {
      return label;
    }
  }
  return "自定义";
}

function detectFpsPreset(cond: RuleCondition): string {
  const cur: Record<string, number> = {};
  if (cond.fps_min != null) cur.fps_min = cond.fps_min;
  if (cond.fps_max != null) cur.fps_max = cond.fps_max;
  for (const [label, bounds] of Object.entries(FPS_PRESETS)) {
    const keysA = Object.keys(cur).sort();
    const keysB = Object.keys(bounds).sort();
    if (
      keysA.length === keysB.length &&
      keysA.every((k, i) => k === keysB[i] && cur[k] === bounds[k as keyof RuleCondition])
    ) {
      return label;
    }
  }
  return "自定义范围";
}

export function RuleEditorForm({
  rule,
  catalog,
  isNew = false,
  onApply,
  onCancel,
}: {
  rule: PipelineRule;
  catalog: CatalogMeta;
  isNew?: boolean;
  onApply: (updated: PipelineRule) => void;
  onCancel: () => void;
}) {
  const cond = rule.if || {};
  const [name, setName] = useState(rule.name || "");
  const [wMin, setWMin] = useState(cond.width_min != null ? String(cond.width_min) : "");
  const [wMax, setWMax] = useState(cond.width_max != null ? String(cond.width_max) : "");
  const [hMin, setHMin] = useState(cond.height_min != null ? String(cond.height_min) : "");
  const [hMax, setHMax] = useState(cond.height_max != null ? String(cond.height_max) : "");

  const [fpsPreset, setFpsPreset] = useState(() => detectFpsPreset(cond));
  const [fpsMin, setFpsMin] = useState(cond.fps_min != null ? String(cond.fps_min) : "");
  const [fpsMax, setFpsMax] = useState(cond.fps_max != null ? String(cond.fps_max) : "");
  const [backend, setBackend] = useState<string>(cond.requires_backend || "");
  const [bitDepth, setBitDepth] = useState(cond.bit_depth?.toString() || "");
  const [error, setError] = useState("");

  const sizePreset = detectSizePreset(wMin, wMax, hMin, hMax);

  const applySizePreset = (label: string) => {
    const bounds = SIZE_PRESETS[label];
    if (!bounds) return;
    setWMin(bounds.width_min != null ? String(bounds.width_min) : "");
    setWMax(bounds.width_max != null ? String(bounds.width_max) : "");
    setHMin(bounds.height_min != null ? String(bounds.height_min) : "");
    setHMax(bounds.height_max != null ? String(bounds.height_max) : "");
  };

  const parseBound = (raw: string, isInt: boolean, title: string): number | undefined => {
    const trimmed = raw.trim();
    if (!trimmed) return undefined;
    const num = isInt ? Number(trimmed) : Number(trimmed);
    if (!Number.isFinite(num) || num < 0 || (isInt && !Number.isInteger(num))) {
      throw new Error(`${title}请输入${isInt ? "非负整数" : "非负数字"}，或留空表示不限。`);
    }
    return num;
  };

  const handleSubmit = () => {
    try {
      const nextCond: RuleCondition = {};
      const wn = parseBound(wMin, true, "宽度下限");
      const wx = parseBound(wMax, true, "宽度上限");
      if (wn != null && wx != null && wn > wx) throw new Error("宽度上限必须大于或等于下限。");
      if (wn != null) nextCond.width_min = wn;
      if (wx != null) nextCond.width_max = wx;

      const hn = parseBound(hMin, true, "高度下限");
      const hx = parseBound(hMax, true, "高度上限");
      if (hn != null && hx != null && hn > hx) throw new Error("高度上限必须大于或等于下限。");
      if (hn != null) nextCond.height_min = hn;
      if (hx != null) nextCond.height_max = hx;

      if (fpsPreset === "自定义范围") {
        const fn = parseBound(fpsMin, false, "帧率下限");
        const fx = parseBound(fpsMax, false, "帧率上限");
        if (fn != null && fx != null && fn > fx) throw new Error("帧率上限必须大于或等于下限。");
        if (fn != null) nextCond.fps_min = fn;
        if (fx != null) nextCond.fps_max = fx;
      } else {
        Object.assign(nextCond, FPS_PRESETS[fpsPreset] || {});
      }

      if (backend) {
        nextCond.requires_backend = backend;
      }
      if (bitDepth) nextCond.bit_depth = Number(bitDepth);

      setError("");
      const updated: PipelineRule = {
        ...rule,
        enabled: rule.enabled !== false,
        if: nextCond,
      };
      if (name.trim()) {
        updated.name = name.trim();
      } else {
        delete updated.name;
      }
      onApply(updated);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  const inputCls =
    "rounded-lg border border-white/[0.1] bg-[#1C1C1C] px-2.5 py-1.5 text-[12.5px] text-[#ECECEC] outline-none transition-colors focus:border-[#56B4FF]/70";

  return (
    <div className="border-t border-white/[0.07] bg-[#141414] px-4 py-3.5 space-y-3">
      {/* Rule Name */}
      <div className="grid grid-cols-[104px_1fr] items-center gap-3">
        <label className="text-[12px] text-[#8E8E96]">规则名称</label>
        <input
          type="text"
          value={name}
          onChange={(e) => setName(e.target.value)}
          placeholder="选填，例如：1080p 低帧率番剧"
          className={`${inputCls} w-full`}
        />
      </div>

      {/* Resolution Preset */}
      <div className="grid grid-cols-[104px_1fr] items-center gap-3">
        <label className="text-[12px] text-[#8E8E96]">分辨率预设</label>
        <div className="flex items-center gap-2.5">
          <Select
            value={sizePreset}
            options={[...Object.keys(SIZE_PRESETS), "自定义"].map((k) => ({ value: k, label: k }))}
            onChange={applySizePreset}
            className="w-[180px]"
          />
          <span className="text-[11.5px] text-[#66666E]">留空表示不限</span>
        </div>
      </div>

      {/* Width Range */}
      <div className="grid grid-cols-[104px_1fr] items-center gap-3">
        <label className="text-[12px] text-[#8E8E96]">宽度 (px)</label>
        <div className="flex items-center gap-2">
          <input
            type="text"
            value={wMin}
            onChange={(e) => setWMin(e.target.value)}
            placeholder="下限"
            className={`${inputCls} w-[96px] font-mono-num`}
          />
          <span className="text-[#5E5E66]">—</span>
          <input
            type="text"
            value={wMax}
            onChange={(e) => setWMax(e.target.value)}
            placeholder="上限"
            className={`${inputCls} w-[96px] font-mono-num`}
          />
        </div>
      </div>

      {/* Height Range */}
      <div className="grid grid-cols-[104px_1fr] items-center gap-3">
        <label className="text-[12px] text-[#8E8E96]">高度 (px)</label>
        <div className="flex items-center gap-2">
          <input
            type="text"
            value={hMin}
            onChange={(e) => setHMin(e.target.value)}
            placeholder="下限"
            className={`${inputCls} w-[96px] font-mono-num`}
          />
          <span className="text-[#5E5E66]">—</span>
          <input
            type="text"
            value={hMax}
            onChange={(e) => setHMax(e.target.value)}
            placeholder="上限"
            className={`${inputCls} w-[96px] font-mono-num`}
          />
        </div>
      </div>

      {/* Source FPS */}
      <div className="grid grid-cols-[104px_1fr] items-center gap-3">
        <label className="text-[12px] text-[#8E8E96]">源帧率</label>
        <Select
          value={fpsPreset}
          options={[...Object.keys(FPS_PRESETS), "自定义范围"].map((k) => ({ value: k, label: k }))}
          onChange={(val) => {
            setFpsPreset(val);
            if (val !== "自定义范围") {
              const b = FPS_PRESETS[val] || {};
              setFpsMin(b.fps_min != null ? String(b.fps_min) : "");
              setFpsMax(b.fps_max != null ? String(b.fps_max) : "");
            }
          }}
          className="w-[210px]"
        />
      </div>

      {fpsPreset === "自定义范围" && (
        <div className="grid grid-cols-[104px_1fr] items-center gap-3">
          <label className="text-[12px] text-[#8E8E96]">帧率范围</label>
          <div className="flex items-center gap-2">
            <input
              type="text"
              value={fpsMin}
              onChange={(e) => setFpsMin(e.target.value)}
              placeholder="下限 fps"
              className={`${inputCls} w-[96px] font-mono-num`}
            />
            <span className="text-[#5E5E66]">—</span>
            <input
              type="text"
              value={fpsMax}
              onChange={(e) => setFpsMax(e.target.value)}
              placeholder="上限 fps"
              className={`${inputCls} w-[96px] font-mono-num`}
            />
          </div>
        </div>
      )}

      <div className="grid grid-cols-[104px_1fr] items-center gap-3">
        <label className="text-[12px] text-[#8E8E96]">视频位深</label>
        <Select
          value={bitDepth}
          options={[
            { value: "", label: "不限" },
            ...catalog.rule_bit_depths.map((depth) => ({ value: String(depth), label: `${depth}-bit` })),
          ]}
          onChange={setBitDepth}
          className="w-[180px]"
        />
      </div>

      {/* Required Backend */}
      <div className="grid grid-cols-[104px_1fr] items-center gap-3">
        <label className="text-[12px] text-[#8E8E96]">所需后端</label>
        <Select
          value={backend}
          options={[
            { value: "", label: "不限" },
            ...Object.entries(catalog.backend_labels).map(([k, label]) => ({ value: k, label })),
          ]}
          onChange={setBackend}
          className="w-[230px]"
        />
      </div>

      {/* Footer */}
      <div className="flex items-center justify-between gap-3 pt-1">
        <span className="text-[12px] text-[#F87171]">{error}</span>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={onCancel}
            className="rounded-lg border border-white/[0.1] bg-[#222222] px-3 py-1.5 text-[12px] font-medium text-[#D4D4D8] transition-colors hover:bg-[#2B2B2B] cursor-pointer"
          >
            取消
          </button>
          <button
            type="button"
            onClick={handleSubmit}
            className="rounded-lg bg-[#F4F4F5] px-3.5 py-1.5 text-[12px] font-medium text-[#111111] transition-colors hover:bg-white cursor-pointer"
          >
            {isNew ? "添加规则" : "应用规则"}
          </button>
        </div>
      </div>
    </div>
  );
}
