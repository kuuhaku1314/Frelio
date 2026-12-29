import { useMemo, useRef, useState } from "react";
import {
  DndContext,
  PointerSensor,
  closestCenter,
  useSensor,
  useSensors,
  type DragEndEvent,
} from "@dnd-kit/core";
import {
  SortableContext,
  arrayMove,
  useSortable,
  verticalListSortingStrategy,
} from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";
import {
  ArrowDown,
  ArrowRight,
  ArrowUp,
  ChevronDown,
  Copy,
  FileCode2,
  FolderOpen,
  GripVertical,
  MoreHorizontal,
  Pencil,
  Plus,
  RefreshCw,
  Repeat,
  RotateCcw,
  Save,
  Trash2,
} from "lucide-react";
import type {
  BootstrapPayload,
  FrelioDocument,
  PipelineConfig,
  PipelineNode,
  PipelineRule,
} from "../types/frelio";
import {
  formatRuleConditionChips,
  interpolationPlayers,
  mpvRequiredOperation,
  nodeCategory,
  nodeChainToken,
  nodeDisplayTitle,
  nodePlayerScope,
  nodesForPlayer,
  slugifyPipelineId,
  vsrDefaultQuality,
} from "../lib/bridge";
import { Accordion, Badge, Modal, PopoverMenu, Switch, type MenuItemSpec } from "../components/ui/Primitives";
import { RuleEditorForm } from "../components/pipelines/RuleEditorForm";
import { NodeParamsForm } from "../components/pipelines/NodeParamsForm";

interface PipelinesPageProps {
  boot: BootstrapPayload;
  draftDoc: FrelioDocument;
  isDirty: boolean;
  saving: boolean;
  onChangeDraft: (updater: (prev: FrelioDocument) => FrelioDocument) => void;
  onSave: () => Promise<boolean>;
  onDiscard: () => void;
  onReloadFromDisk: () => void;
  onOpenPath: (path: string) => void;
}

function SortableRailItem({
  pipe,
  index,
  total,
  selected,
  onSelect,
  onMove,
}: {
  pipe: PipelineConfig;
  index: number;
  total: number;
  selected: boolean;
  onSelect: () => void;
  onMove: (delta: number) => void;
}) {
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({
    id: pipe.id,
  });
  const style = {
    transform: CSS.Transform.toString(transform),
    transition,
    zIndex: isDragging ? 30 : undefined,
  };

  const enabled = pipe.enabled !== false;
  const activeNodes = (pipe.nodes || []).filter((n) => n.enabled !== false).length;
  const activeRules =
    pipe.rules_enabled === false ? 0 : (pipe.rules || []).filter((r) => r.enabled !== false).length;

  return (
    <div
      ref={setNodeRef}
      style={style}
      onClick={onSelect}
      className={`group relative flex items-center gap-2 rounded-xl border px-2.5 py-2.5 transition-all cursor-pointer ${
        isDragging
          ? "border-[#56B4FF]/50 bg-[#282828] shadow-xl opacity-95"
          : selected
          ? "border-white/[0.12] bg-[#252525]"
          : "border-transparent bg-transparent hover:bg-white/[0.04]"
      }`}
    >
      {/* Left accent bar on selected */}
      <div
        className={`h-7 w-[2.5px] shrink-0 rounded-full transition-colors ${
          selected ? (enabled ? "bg-[#56B4FF]" : "bg-[#7A7A82]") : "bg-transparent"
        }`}
      />

      {/* Drag handle */}
      <button
        type="button"
        {...attributes}
        {...listeners}
        onClick={(e) => e.stopPropagation()}
        title="拖动调整匹配顺位"
        className="shrink-0 text-[#54545C] opacity-0 transition-opacity group-hover:opacity-100 hover:text-[#B4B4BC] cursor-grab active:cursor-grabbing"
      >
        <GripVertical size={13} />
      </button>

      <div className="min-w-0 flex-1">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2 min-w-0">
            <span
              className={`shrink-0 rounded px-1.5 py-0.5 font-mono-num text-[10.5px] font-semibold ${
                selected && enabled
                  ? "bg-[#56B4FF]/[0.14] text-[#7CC7FF]"
                  : "bg-white/[0.06] text-[#7E7E86]"
              }`}
            >
              {String(index + 1).padStart(2, "0")}
            </span>
            <span
              className={`truncate text-[13px] ${
                enabled
                  ? selected
                    ? "font-semibold text-[#F4F4F5]"
                    : "font-medium text-[#DCDCE0]"
                  : "text-[#6E6E76]"
              }`}
            >
              {pipe.name || pipe.id}
            </span>
          </div>
          <span
            className={`h-1.5 w-1.5 shrink-0 rounded-full ${
              enabled ? "bg-[#4ADE80]" : "bg-[#4B4B52]"
            }`}
          />
        </div>

        <div className="mt-1 flex items-center justify-between gap-2">
          <span className="truncate text-[11px] text-[#76767E]">
            {activeNodes} 节点 · {activeRules > 0 ? `${activeRules} 条规则` : "全部视频"}
          </span>
          {selected && total > 1 && (
            <div className="flex items-center gap-0.5">
              <button
                type="button"
                disabled={index === 0}
                title="上移优先级"
                onClick={(e) => {
                  e.stopPropagation();
                  onMove(-1);
                }}
                className="rounded p-0.5 text-[#8A8A92] hover:bg-white/[0.08] hover:text-white disabled:opacity-25 cursor-pointer"
              >
                <ArrowUp size={11} />
              </button>
              <button
                type="button"
                disabled={index === total - 1}
                title="下移优先级"
                onClick={(e) => {
                  e.stopPropagation();
                  onMove(1);
                }}
                className="rounded p-0.5 text-[#8A8A92] hover:bg-white/[0.08] hover:text-white disabled:opacity-25 cursor-pointer"
              >
                <ArrowDown size={11} />
              </button>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

function SortableNodeCard({
  sortableId,
  index,
  pipe,
  node,
  pipeEnabled,
  isOpen,
  boot,
  draftDoc,
  onToggleOpen,
  onToggleEnabled,
  onPatch,
  onDelete,
}: {
  sortableId: string;
  index: number;
  pipe: PipelineConfig;
  node: PipelineNode;
  pipeEnabled: boolean;
  isOpen: boolean;
  boot: BootstrapPayload;
  draftDoc: FrelioDocument;
  onToggleOpen: () => void;
  onToggleEnabled: (next: boolean) => void;
  onPatch: (patch: Partial<PipelineNode>, removeKeys?: Array<keyof PipelineNode>) => void;
  onDelete: () => void;
}) {
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({
    id: sortableId,
  });
  const style = {
    transform: CSS.Transform.toString(transform),
    transition,
    zIndex: isDragging ? 30 : undefined,
  };

  const enabled = node.enabled !== false;
  const cat = nodeCategory(node.node, boot.catalog);
  const scope = nodePlayerScope(node, boot.catalog);
  const title = nodeDisplayTitle(node, draftDoc, boot.settings, boot.catalog);

  return (
    <div ref={setNodeRef} style={style}>
      {index > 0 && (
        <div className="flex items-center pl-8 py-1">
          <ArrowDown
            size={13}
            className={
              pipeEnabled && enabled && pipe.nodes[index - 1]?.enabled !== false
                ? "text-[#56B4FF]/70"
                : "text-[#46464E]"
            }
          />
        </div>
      )}

      <div
        className={`overflow-hidden rounded-xl border transition-all ${
          isDragging
            ? "border-[#56B4FF]/55 bg-[#282828] shadow-[0_14px_34px_rgba(0,0,0,0.65)]"
            : isOpen
            ? "border-white/[0.15] bg-[#232323]"
            : "border-white/[0.08] bg-[#232323] hover:border-white/[0.13]"
        }`}
      >
        {/* Row Header */}
        <div
          onClick={onToggleOpen}
          className="flex items-center gap-2.5 px-3.5 py-2.5 transition-colors hover:bg-white/[0.025] cursor-pointer"
        >
          <button
            type="button"
            {...attributes}
            {...listeners}
            onClick={(e) => e.stopPropagation()}
            title="拖动调整执行顺序"
            className="shrink-0 text-[#5E5E66] hover:text-[#B4B4BC] cursor-grab active:cursor-grabbing"
          >
            <GripVertical size={14} />
          </button>

          <span
            className={`shrink-0 rounded-md bg-[#161616] px-1.5 py-0.5 font-mono-num text-[11px] font-semibold ${
              enabled ? "text-[#6EC2FF]" : "text-[#5C5C64]"
            }`}
          >
            {String(index + 1).padStart(2, "0")}
          </span>

          <Badge tone={enabled ? cat.tone : "neutral"}>{cat.label}</Badge>

          <span
            className={`min-w-0 flex-1 truncate text-[13px] ${
              enabled ? "text-[#ECECEC]" : "text-[#6E6E76] line-through decoration-white/20"
            }`}
          >
            {title}
          </span>

          <div
            className="flex shrink-0 items-center gap-2.5"
            onClick={(e) => e.stopPropagation()}
          >
            <Badge tone="neutral">{scope}</Badge>
            <Switch checked={enabled} onChange={onToggleEnabled} />
            <button
              type="button"
              onClick={onToggleOpen}
              className="inline-flex items-center gap-1 rounded-lg border border-white/[0.08] bg-[#1B1B1B] px-2.5 py-1 text-[11.5px] text-[#B4B4BC] transition-colors hover:bg-[#2A2A2A] hover:text-white cursor-pointer"
            >
              <span>{isOpen ? "收起" : "参数"}</span>
              <ChevronDown
                size={12}
                className={`transition-transform duration-150 ${isOpen ? "rotate-180" : ""}`}
              />
            </button>
            <button
              type="button"
              title="删除此节点（暂存为草稿）"
              onClick={onDelete}
              className="rounded-lg p-1.5 text-[#76767E] transition-colors hover:bg-[#F87171]/[0.14] hover:text-[#FCA5A5] cursor-pointer"
            >
              <Trash2 size={13} />
            </button>
          </div>
        </div>

        {/* Smooth Accordion Parameter Drawer */}
        <Accordion open={isOpen}>
          <NodeParamsForm
            pipe={pipe}
            nodeIndex={index}
            node={node}
            doc={draftDoc}
            settings={boot.settings}
            models={boot.models}
            catalog={boot.catalog}
            userdataPath={boot.paths.userdata}
            onPatch={onPatch}
          />
        </Accordion>
      </div>
    </div>
  );
}

export function PipelinesPage({
  boot,
  draftDoc,
  isDirty,
  saving,
  onChangeDraft,
  onSave,
  onDiscard,
  onReloadFromDisk,
  onOpenPath,
}: PipelinesPageProps) {
  const pipes = draftDoc.pipelines || [];
  // Editor identities survive moves and immutable field edits, and stay out of rules.json.
  const editorKeys = useRef(new WeakMap<PipelineNode | PipelineRule, string>());
  const nextKey = useRef(0);
  const editorKey = (entry: PipelineNode | PipelineRule) => {
    let key = editorKeys.current.get(entry);
    if (!key) {
      key = `entry-${++nextKey.current}`;
      editorKeys.current.set(entry, key);
    }
    return key;
  };
  const editNode = (key: string, patch: Partial<PipelineNode>, removeKeys: Array<keyof PipelineNode> = []) => {
    updateSelectedPipe((p) => ({
      ...p,
      nodes: p.nodes.map((n) => {
        if (editorKey(n) !== key) return n;
        const next = { ...n, ...patch };
        for (const field of removeKeys) delete next[field];
        editorKeys.current.set(next, key);
        return next;
      }),
    }));
  };
  const motionDefault = boot.settings.interpolation;
  const vfgMode = motionDefault.node === "vfg" ? motionDefault.mode : boot.catalog.default_vfg_mode;
  const [selectedId, setSelectedId] = useState<string>(() => {
    if (pipes.some((p) => p.id === "both")) return "both";
    return pipes.find((p) => p.enabled !== false)?.id || pipes[0]?.id || "";
  });

  // Only one drawer open at a time, glides smoothly with CSS grid
  const [openDrawer, setOpenDrawer] = useState<string | null>(null);
  const [newRuleDraft, setNewRuleDraft] = useState<{ pipeId: string; rule: PipelineRule } | null>(null);

  // Clean in-app modal state for create / rename
  const [nameModal, setNameModal] = useState<
    | { mode: "create"; value: string }
    | { mode: "rename"; pipeId: string; value: string }
    | null
  >(null);

  const sensors = useSensors(useSensor(PointerSensor, { activationConstraint: { distance: 5 } }));

  const selectedIndex = useMemo(() => {
    const idx = pipes.findIndex((p) => p.id === selectedId);
    return idx >= 0 ? idx : pipes.length > 0 ? 0 : -1;
  }, [pipes, selectedId]);

  const selectedPipe = selectedIndex >= 0 ? pipes[selectedIndex] : null;

  const updateSelectedPipe = (mutator: (pipe: PipelineConfig) => PipelineConfig) => {
    if (!selectedPipe) return;
    const pid = selectedPipe.id;
    onChangeDraft((prev) => ({
      ...prev,
      pipelines: prev.pipelines.map((p) => (p.id === pid ? mutator(p) : p)),
    }));
  };

  // ── Priority Reordering ────────────────────────────────────────────────────

  const movePipeline = (fromIdx: number, toIdx: number) => {
    if (fromIdx === toIdx || toIdx < 0 || toIdx >= pipes.length) return;
    onChangeDraft((prev) => ({
      ...prev,
      pipelines: arrayMove(prev.pipelines, fromIdx, toIdx),
    }));
  };

  const handleRailDragEnd = (event: DragEndEvent) => {
    const { active, over } = event;
    if (!over || active.id === over.id) return;
    const oldIndex = pipes.findIndex((p) => p.id === active.id);
    const newIndex = pipes.findIndex((p) => p.id === over.id);
    if (oldIndex >= 0 && newIndex >= 0) {
      movePipeline(oldIndex, newIndex);
    }
  };

  // ── Pipeline CRUD ──────────────────────────────────────────────────────────

  const submitNameModal = () => {
    if (!nameModal) return;
    const trimmed = nameModal.value.trim();
    if (!trimmed) return;
    if (nameModal.mode === "create") {
      const existing = new Set(pipes.map((p) => p.id));
      const newId = slugifyPipelineId(trimmed, existing, boot.catalog.reserved_pipeline_ids);
      const created: PipelineConfig = {
        id: newId,
        name: trimmed,
        enabled: true,
        rules_enabled: true,
        rules: [],
        nodes: [],
      };
      onChangeDraft((prev) => ({
        ...prev,
        pipelines: [...prev.pipelines, created],
      }));
      setSelectedId(newId);
      setOpenDrawer(null);
      setNewRuleDraft(null);
    } else {
      const pid = nameModal.pipeId;
      onChangeDraft((prev) => ({
        ...prev,
        pipelines: prev.pipelines.map((p) => (p.id === pid ? { ...p, name: trimmed } : p)),
      }));
    }
    setNameModal(null);
  };

  const duplicateSelectedPipeline = () => {
    if (!selectedPipe) return;
    const existing = new Set(pipes.map((p) => p.id));
    const newId = slugifyPipelineId(
      `${selectedPipe.id}_copy`,
      existing,
      boot.catalog.reserved_pipeline_ids
    );
    const copyPipe: PipelineConfig = {
      ...structuredClone(selectedPipe),
      id: newId,
      name: `${selectedPipe.name || selectedPipe.id}（副本）`,
    };
    const insertAt = selectedIndex + 1;
    onChangeDraft((prev) => {
      const next = [...prev.pipelines];
      next.splice(insertAt, 0, copyPipe);
      return { ...prev, pipelines: next };
    });
    setSelectedId(newId);
    setOpenDrawer(null);
  };

  const deleteSelectedPipeline = () => {
    if (!selectedPipe) return;
    const pid = selectedPipe.id;
    const nextPipes = pipes.filter((p) => p.id !== pid);
    onChangeDraft((prev) => ({
      ...prev,
      active_pipeline: prev.active_pipeline === pid ? "auto" : prev.active_pipeline,
      pipelines: prev.pipelines.filter((p) => p.id !== pid),
    }));
    const fallback = nextPipes[Math.min(selectedIndex, nextPipes.length - 1)]?.id || "";
    setSelectedId(fallback);
    setOpenDrawer(null);
    setNewRuleDraft(null);
  };

  const switchPotplayerMotionBackend = (nodeIdx: number) => {
    if (!selectedPipe) return;
    updateSelectedPipe((pipe) => {
      const nodes = [...pipe.nodes];
      const node = nodes[nodeIdx];
      if (!node) return pipe;
      if (node.node === "rife") {
        const replacement: PipelineNode = {
          ...node,
          node: "vfg",
          mode: vfgMode,
        };
        delete replacement.player;
        if ((node.player || "all") === "all") {
          nodes.splice(nodeIdx, 1, { ...node, player: "mpv" }, replacement);
        } else {
          nodes[nodeIdx] = replacement;
        }
      } else if (node.node === "vfg") {
        const restored: PipelineNode = { ...node, node: "rife", player: "potplayer" };
        delete restored.mode;
        const prevNode = nodeIdx > 0 ? nodes[nodeIdx - 1] : null;
        const mpvCopy: PipelineNode = { ...restored, player: "mpv" };
        if (prevNode && Object.keys(prevNode).length === Object.keys(mpvCopy).length &&
            Object.entries(mpvCopy).every(([k, v]) => prevNode[k as keyof PipelineNode] === v)) {
          const merged = { ...restored, player: "all" as const };
          nodes.splice(nodeIdx - 1, 2, merged);
        } else {
          nodes[nodeIdx] = restored;
        }
      }
      return { ...pipe, nodes };
    });
    setOpenDrawer(null);
  };

  // ── Node CRUD & Drag Reorder ───────────────────────────────────────────────

  const addNode = (kind: string) => {
    if (!selectedPipe) return;
    let node: PipelineNode;
    if (kind === "rife") {
      const taken = new Set<"mpv" | "potplayer">();
      selectedPipe.nodes.forEach((n) => {
        if (n.enabled !== false) {
          for (const p of interpolationPlayers(n)) taken.add(p);
        }
      });
      let player: "all" | "mpv" | "potplayer" = "all";
      let enabled = true;
      if (taken.has("potplayer") && !taken.has("mpv")) player = "mpv";
      else if (taken.has("mpv") && !taken.has("potplayer")) player = "potplayer";
      else if (taken.has("mpv") && taken.has("potplayer")) enabled = false;
      node = {
        node: "rife",
        model: boot.settings.rife || boot.catalog.defaults.rife,
        target_fps: boot.catalog.default_target_fps,
        scene: 0.15,
        player,
        enabled,
      };
    } else if (kind === "vfg" || kind === "rifecpp") {
      const potTaken = selectedPipe.nodes.some(
        (n) => n.enabled !== false && interpolationPlayers(n).has("potplayer")
      );
      node = {
        node: kind,
        ...(kind === "vfg" ? { mode: vfgMode } : { level: boot.catalog.default_rifecpp_level }),
        target_fps: boot.catalog.default_target_fps,
        enabled: !potTaken,
      };
    } else if (kind === "vsr") {
      node = {
        node: "vsr",
        source: boot.catalog.default_vsr_source,
        quality: vsrDefaultQuality("vsr", boot.catalog.default_vsr_source, boot.catalog),
        enabled: true,
      };
    } else if (kind === "vsr_denoise" || kind === "vsr_deblur") {
      node = {
        node: kind,
        quality: vsrDefaultQuality(kind, boot.catalog.default_vsr_source, boot.catalog),
        enabled: true,
      };
    } else if (kind === "upscale") {
      node = { node: "upscale", model: "source", enabled: true };
    } else if (kind === "restore" || kind === "temporalfix") {
      node = { node: kind, model: boot.catalog.default_repair_models[kind], enabled: true };
    } else if (kind === "depth8") {
      node = { node: "depth8", enabled: true };
    } else if (kind === "resize") {
      node = { node: "resize", width: 1920, height: 1080, method: "spline36", enabled: true };
    } else if (kind === "crop") {
      node = { node: "crop", left: 0, top: 0, right: 0, bottom: 0, enabled: true };
    } else if (kind === "shader") {
      node = { node: "shader", file: "", enabled: false };
    } else {
      node = { node: "vs", filter: "", args: {}, enabled: false };
    }

    updateSelectedPipe((pipe) => ({ ...pipe, nodes: [...pipe.nodes, node] }));
    setOpenDrawer(editorKey(node));
  };

  const handleNodesDragEnd = (event: DragEndEvent) => {
    if (!selectedPipe) return;
    const { active, over } = event;
    if (!over || active.id === over.id) return;
    const oldIndex = selectedPipe.nodes.findIndex((n) => editorKey(n) === active.id);
    const newIndex = selectedPipe.nodes.findIndex((n) => editorKey(n) === over.id);
    if (oldIndex >= 0 && newIndex >= 0 && oldIndex !== newIndex) {
      updateSelectedPipe((pipe) => ({
        ...pipe,
        nodes: arrayMove(pipe.nodes, oldIndex, newIndex),
      }));
      setOpenDrawer(null);
    }
  };

  // ── Chain Preview Calculation ──────────────────────────────────────────────

  const renderChainPreview = (pipe: PipelineConfig) => {
    const potNodes = nodesForPlayer(pipe, "potplayer");
    const mpvNodes = nodesForPlayer(pipe, "mpv");
    const potTokens = potNodes.map((n) => ({
      kind: n.node,
      label: nodeChainToken(n, draftDoc, boot.settings, boot.catalog),
    }));

    let mpvNote = "";
    const mpvTokens: Array<{ kind: string; label: string }> = [];
    for (const n of mpvNodes) {
      const op = mpvRequiredOperation(n, boot.catalog);
      if (op && n.node !== "resize") {
        mpvNote = `原画直通（${op}仅支持 PotPlayer）`;
        mpvTokens.length = 0;
        break;
      }
      if (!(n.node in boot.catalog.potplayer_operations)) {
        mpvTokens.push({
          kind: n.node,
          label: nodeChainToken(n, draftDoc, boot.settings, boot.catalog),
        });
      }
    }
    if (!mpvNote && mpvNodes.some((n) => n.node === "resize")) {
      mpvNote = "（需缩放时原画直通）";
    }

    const potStr = potTokens.map((t) => t.label).join(" -> ");
    const mpvStr = mpvTokens.map((t) => t.label).join(" -> ") + mpvNote;
    const same = !mpvNote && potStr === mpvStr;

    const renderRow = (
      prefix: string,
      tokens: Array<{ kind: string; label: string }>,
      note = ""
    ) => (
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="w-[66px] shrink-0 font-mono-num text-[11px] font-medium text-[#6C6C74]">
          {prefix}
        </span>
        <Badge tone="neutral">源视频</Badge>
        {tokens.length === 0 ? (
          <>
            <ArrowRight size={11} className="text-[#56565E]" />
            <Badge tone="neutral">{note || "原画直通"}</Badge>
          </>
        ) : (
          <>
            {tokens.map((t, i) => (
              <span key={i} className="inline-flex items-center gap-1.5">
                <ArrowRight size={11} className="text-[#56565E]" />
                <Badge tone={nodeCategory(t.kind, boot.catalog).tone}>{t.label}</Badge>
              </span>
            ))}
            {note && <span className="ml-1 text-[11.5px] text-[#84848C]">{note}</span>}
          </>
        )}
      </div>
    );

    return (
      <div className="mt-3.5 space-y-2 rounded-xl border border-white/[0.06] bg-[#141414] px-3.5 py-2.5">
        {same ? (
          renderRow("执行链路", potTokens)
        ) : (
          <>
            {renderRow("PotPlayer", potTokens)}
            {renderRow("mpv", mpvTokens, mpvNote)}
          </>
        )}
      </div>
    );
  };

  // ── Menus ──────────────────────────────────────────────────────────────────

  const pageMenuItems: MenuItemSpec[] = [
    {
      label: "打开配置文件 (rules.json)",
      icon: <FileCode2 size={13} />,
      onClick: () => onOpenPath(boot.paths.rules),
    },
    {
      label: "打开个人模型目录",
      icon: <FolderOpen size={13} />,
      onClick: () => onOpenPath(boot.paths.user_models),
    },
    { divider: true },
    {
      label: "从磁盘重新读取配置",
      icon: <RefreshCw size={13} />,
      onClick: onReloadFromDisk,
    },
  ];

  const vfgIssue = boot.hardware.backends.vfg?.issue;
  const vsrIssue = boot.hardware.backends.vsr?.issue;
  const rifeItem = { label: "RIFE 插帧", hint: "双端", onClick: () => addNode("rife") };
  const vfgItem = { label: "NVIDIA VFG 插帧", hint: vfgIssue ? "本机不可用" : "PotPlayer", onClick: () => addNode("vfg") };
  const preferVfg = motionDefault.node === "vfg";
  const motionLabel = preferVfg
    ? "NVIDIA VFG " + boot.catalog.vfg_mode_labels[vfgMode]
    : (draftDoc.models.rife[boot.settings.rife]?.label || boot.settings.rife);

  const addNodeMenuItems: MenuItemSpec[] = [
    { section: "超分与插帧" },
    { label: "视频超分 (2×)", hint: "AnimeJaNai", onClick: () => addNode("upscale") },
    { ...(preferVfg ? vfgItem : rifeItem), label: `插帧 · ${motionLabel}` },
    preferVfg ? rifeItem : vfgItem,
    {
      label: "RIFE Vulkan 插帧",
      hint: boot.hardware.backends.rifecpp?.issue ? "不可用" : "PotPlayer",
      onClick: () => addNode("rifecpp"),
    },
    {
      label: "NVIDIA VSR 超分 2×",
      hint: vsrIssue ? "不可用" : "PotPlayer",
      onClick: () => addNode("vsr"),
    },
    { section: "画面修复" },
    { label: "压缩修复 (DeH264 1×)", onClick: () => addNode("restore") },
    { label: "时序稳定 (TemporalFix 1×)", onClick: () => addNode("temporalfix") },
    {
      label: "NVIDIA VSR 降噪 1×",
      hint: vsrIssue ? "不可用" : "PotPlayer",
      onClick: () => addNode("vsr_denoise"),
    },
    {
      label: "NVIDIA VSR 去模糊 1×",
      hint: vsrIssue ? "不可用" : "PotPlayer",
      onClick: () => addNode("vsr_deblur"),
    },
    { section: "几何与自定义" },
    { label: "10-bit 转 8-bit", onClick: () => addNode("depth8") },
    { label: "尺寸缩放 (Resize)", hint: "PotPlayer", onClick: () => addNode("resize") },
    { label: "画面裁剪 (Crop)", hint: "PotPlayer", onClick: () => addNode("crop") },
    { label: "GLSL 着色器", hint: "PotPlayer", onClick: () => addNode("shader") },
    { label: "自定义 VapourSynth 滤镜", hint: "PotPlayer", onClick: () => addNode("vs") },
  ];

  const pipeMenuItems: MenuItemSpec[] = useMemo(() => {
    if (!selectedPipe) return [];
    const items: MenuItemSpec[] = [
      {
        label: "上移优先级",
        icon: <ArrowUp size={13} />,
        disabled: selectedIndex <= 0,
        onClick: () => movePipeline(selectedIndex, selectedIndex - 1),
      },
      {
        label: "下移优先级",
        icon: <ArrowDown size={13} />,
        disabled: selectedIndex >= pipes.length - 1,
        onClick: () => movePipeline(selectedIndex, selectedIndex + 1),
      },
    ];
    const motionIdx = selectedPipe.nodes.findIndex(
      (n) => n.enabled !== false && n.node !== "rifecpp" && interpolationPlayers(n).has("potplayer")
    );
    if (motionIdx >= 0) {
      const mNode = selectedPipe.nodes[motionIdx];
      const nextBackend = mNode.node === "rife" ? "NVIDIA VFG" : "RIFE";
      items.push({
        label: `PotPlayer 插帧改用 ${nextBackend}`,
        hint: mNode.node === "rife" && vfgIssue ? "不可用" : undefined,
        icon: <Repeat size={13} />,
        onClick: () => switchPotplayerMotionBackend(motionIdx),
      });
    }
    items.push(
      { divider: true },
      {
        label: "重命名流程",
        icon: <Pencil size={13} />,
        onClick: () =>
          setNameModal({
            mode: "rename",
            pipeId: selectedPipe.id,
            value: selectedPipe.name || selectedPipe.id,
          }),
      },
      {
        label: "复制流程",
        icon: <Copy size={13} />,
        onClick: duplicateSelectedPipeline,
      },
      { divider: true },
      {
        label: "删除此流程",
        icon: <Trash2 size={13} />,
        danger: true,
        onClick: deleteSelectedPipeline,
      }
    );
    return items;
  }, [selectedPipe, selectedIndex, pipes.length, vfgIssue, vfgMode]);

  const pipeEnabled = selectedPipe?.enabled !== false;
  const rulesEnabled = selectedPipe?.rules_enabled !== false;
  const activeRuleCount =
    selectedPipe && rulesEnabled
      ? (selectedPipe.rules || []).filter((r) => r.enabled !== false).length
      : 0;
  const totalRuleCount = selectedPipe?.rules?.length || 0;

  return (
    <div className="relative flex h-full flex-col">
      {/* Top Studio Header */}
      <div className="flex shrink-0 items-center justify-between gap-4 border-b border-white/[0.06] px-7 py-4">
        <div>
          <h1 className="text-[19px] font-semibold tracking-tight text-[#F4F4F5]">处理流程</h1>
          <p className="mt-0.5 text-[12px] text-[#7E7E86]">
            按左侧顺位从上到下匹配，命中首条启用流程即执行；所有改动暂存为草稿，点「保存更改」写入生效
          </p>
        </div>

        <div className="flex shrink-0 items-center gap-2">
          <button
            type="button"
            onClick={() => setNameModal({ mode: "create", value: "" })}
            className="inline-flex items-center gap-1.5 rounded-lg border border-white/[0.1] bg-[#242424] px-3 py-1.5 text-[12.5px] font-medium text-[#ECECEC] transition-colors hover:bg-[#2E2E2E] cursor-pointer"
          >
            <Plus size={14} /> 新建流程
          </button>

          <PopoverMenu
            items={pageMenuItems}
            trigger={() => (
              <button
                type="button"
                title="更多配置操作"
                className="flex h-[32px] w-[32px] items-center justify-center rounded-lg border border-white/[0.08] bg-[#202020] text-[#9A9AA2] transition-colors hover:bg-[#2A2A2A] hover:text-white cursor-pointer"
              >
                <MoreHorizontal size={15} />
              </button>
            )}
          />
        </div>
      </div>

      {/* Main Master-Detail Split Body */}
      <div className="flex min-h-0 flex-1">
        {/* Left Priority Stack Rail */}
        <div className="flex w-[244px] shrink-0 flex-col border-r border-white/[0.06] bg-[#141414]">
          <div className="flex items-center justify-between px-3.5 py-2.5 text-[11.5px]">
            <span className="font-medium text-[#A4A4AC]">匹配顺位</span>
            <span className="font-mono-num text-[10.5px] text-[#66666E]">优先 1 → N</span>
          </div>

          <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-3 space-y-0.5">
            {pipes.length === 0 ? (
              <div className="px-3 py-6 text-center text-[12px] text-[#6E6E76]">
                暂无流程，点击右上角新建
              </div>
            ) : (
              <DndContext
                sensors={sensors}
                collisionDetection={closestCenter}
                onDragEnd={handleRailDragEnd}
              >
                <SortableContext items={pipes.map((p) => p.id)} strategy={verticalListSortingStrategy}>
                  {pipes.map((pipe, idx) => (
                    <SortableRailItem
                      key={pipe.id}
                      pipe={pipe}
                      index={idx}
                      total={pipes.length}
                      selected={pipe.id === selectedPipe?.id}
                      onSelect={() => {
                        setSelectedId(pipe.id);
                        setOpenDrawer(null);
                        if (newRuleDraft && newRuleDraft.pipeId !== pipe.id) {
                          setNewRuleDraft(null);
                        }
                      }}
                      onMove={(delta) => movePipeline(idx, idx + delta)}
                    />
                  ))}
                </SortableContext>
              </DndContext>
            )}
          </div>

          {/* Pinned Fallback Footer */}
          <div className="flex items-center justify-between border-t border-white/[0.06] bg-[#121212] px-3.5 py-2.5">
            <span className="text-[11.5px] text-[#6E6E76]">↳ 全部未命中</span>
            <Badge tone="neutral">原画直通</Badge>
          </div>
        </div>

        {/* Right Single-Pipeline Workbench */}
        <div
          className={`min-h-0 flex-1 overflow-y-auto px-6 py-5 ${isDirty ? "pb-24" : "pb-8"}`}
        >
          {!selectedPipe ? (
            <div className="rounded-xl border border-dashed border-white/[0.1] bg-[#1C1C1C] px-6 py-12 text-center">
              <div className="text-[14px] font-medium text-[#E4E4E7]">暂无处理流程</div>
              <p className="mt-1 text-[12.5px] text-[#7E7E86]">
                点击右上角「+ 新建流程」创建你的第一条增强管线。
              </p>
            </div>
          ) : (
            <div className="mx-auto max-w-[820px] space-y-4">
              {/* 1. Overview & Live Flow Card */}
              <section className="rounded-xl border border-white/[0.08] bg-[#1E1E1E] p-4">
                <div className="flex items-center justify-between gap-3">
                  <div className="flex items-center gap-2.5 min-w-0">
                    <Badge tone={pipeEnabled ? "blue" : "neutral"} mono>
                      优先级 #{selectedIndex + 1}
                    </Badge>
                    <h2
                      className={`truncate text-[16px] font-semibold ${
                        pipeEnabled ? "text-[#F4F4F5]" : "text-[#7A7A82]"
                      }`}
                    >
                      {selectedPipe.name || selectedPipe.id}
                    </h2>
                    {!pipeEnabled && <Badge tone="neutral">已停用</Badge>}
                  </div>

                  <div className="flex shrink-0 items-center gap-2.5">
                    <Switch
                      checked={pipeEnabled}
                      label={pipeEnabled ? "已启用" : "未启用"}
                      onChange={(val) => updateSelectedPipe((p) => ({ ...p, enabled: val }))}
                    />
                    <PopoverMenu
                      items={pipeMenuItems}
                      trigger={() => (
                        <button
                          type="button"
                          className="flex h-[30px] w-[30px] items-center justify-center rounded-lg border border-white/[0.09] bg-[#252525] text-[#A4A4AC] transition-colors hover:bg-[#303030] hover:text-white cursor-pointer"
                        >
                          <MoreHorizontal size={14} />
                        </button>
                      )}
                    />
                  </div>
                </div>

                {renderChainPreview(selectedPipe)}
              </section>

              {/* 2. Zone A: Admission Rules (WHEN) */}
              <section className="overflow-hidden rounded-xl border border-white/[0.08] bg-[#1E1E1E]">
                <div className="flex items-center justify-between gap-3 border-b border-white/[0.06] bg-[#191919] px-4 py-3">
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <Badge tone="amber" mono>
                        WHEN
                      </Badge>
                      <span className="text-[13.5px] font-semibold text-[#F0F0F2]">准入规则</span>
                    </div>
                    <div
                      className={`mt-1 text-[11.5px] ${
                        !rulesEnabled ? "text-[#FBBF24]" : "text-[#7E7E86]"
                      }`}
                    >
                      {!rulesEnabled
                        ? "规则已暂停 · 当前匹配所有流经此顺位的视频"
                        : activeRuleCount > 0
                        ? `满足以下任一规则即命中（${activeRuleCount}/${totalRuleCount} 条生效）`
                        : "无生效规则 · 启用时默认匹配所有视频"}
                    </div>
                  </div>

                  <div className="flex shrink-0 items-center gap-3">
                    <Switch
                      checked={rulesEnabled}
                      label={rulesEnabled ? "启用规则" : "忽略规则"}
                      onChange={(val) =>
                        updateSelectedPipe((p) => ({ ...p, rules_enabled: val }))
                      }
                    />
                    <button
                      type="button"
                      onClick={() => {
                        setNewRuleDraft({
                          pipeId: selectedPipe.id,
                          rule: { enabled: true, if: {} },
                        });
                        setOpenDrawer("rule-new");
                      }}
                      className="inline-flex items-center gap-1 rounded-lg border border-white/[0.1] bg-[#262626] px-2.5 py-1.5 text-[12px] font-medium text-[#E4E4E7] transition-colors hover:bg-[#303030] cursor-pointer"
                    >
                      <Plus size={13} /> 添加规则
                    </button>
                  </div>
                </div>

                <div className="p-3.5 space-y-2.5">
                  {selectedPipe.rules.length === 0 && newRuleDraft?.pipeId !== selectedPipe.id ? (
                    <div className="rounded-xl border border-white/[0.06] bg-[#141414] px-4 py-3 text-[12px] text-[#7E7E86]">
                      暂无准入条件 — 当此流程启用时，将匹配所有流经此顺位的视频。
                    </div>
                  ) : (
                    <>
                      {selectedPipe.rules.map((rule, rIdx) => {
                        const drawerKey = editorKey(rule);
                        const isOpen = openDrawer === drawerKey;
                        const active = pipeEnabled && rulesEnabled && rule.enabled !== false;
                        const chips = formatRuleConditionChips(rule.if || {}, boot.catalog);

                        return (
                          <div
                            key={drawerKey}
                            className={`overflow-hidden rounded-xl border transition-colors ${
                              isOpen
                                ? "border-white/[0.15] bg-[#232323]"
                                : "border-white/[0.08] bg-[#232323] hover:border-white/[0.13]"
                            }`}
                          >
                            <div
                              onClick={() => setOpenDrawer(isOpen ? null : drawerKey)}
                              className="flex items-start justify-between gap-3 px-3.5 py-2.5 hover:bg-white/[0.025] cursor-pointer"
                            >
                              <div className="min-w-0 flex-1 space-y-1.5">
                                {rule.name && (
                                  <div
                                    className={`text-[12.5px] font-medium ${
                                      active ? "text-[#ECECEC]" : "text-[#6E6E76]"
                                    }`}
                                  >
                                    {rule.name}
                                  </div>
                                )}
                                <div className="flex flex-wrap items-center gap-1.5">
                                  {chips.map((c, ci) => (
                                    <Badge key={ci} tone={active ? "blue" : "neutral"}>
                                      {c}
                                    </Badge>
                                  ))}
                                </div>
                              </div>

                              <div
                                className="flex shrink-0 items-center gap-2.5 pt-0.5"
                                onClick={(e) => e.stopPropagation()}
                              >
                                <Switch
                                  checked={rule.enabled !== false}
                                  onChange={(val) =>
                                    updateSelectedPipe((p) => ({
                                      ...p,
                                      rules: p.rules.map((r, i) => {
                                        if (i !== rIdx) return r;
                                        const next = { ...r, enabled: val };
                                        editorKeys.current.set(next, drawerKey);
                                        return next;
                                      }),
                                    }))
                                  }
                                />
                                <button
                                  type="button"
                                  onClick={() => setOpenDrawer(isOpen ? null : drawerKey)}
                                  className="inline-flex items-center gap-1 rounded-lg border border-white/[0.08] bg-[#1B1B1B] px-2.5 py-1 text-[11.5px] text-[#B4B4BC] transition-colors hover:bg-[#2A2A2A] hover:text-white cursor-pointer"
                                >
                                  <span>{isOpen ? "收起" : "编辑"}</span>
                                  <ChevronDown
                                    size={12}
                                    className={`transition-transform duration-150 ${
                                      isOpen ? "rotate-180" : ""
                                    }`}
                                  />
                                </button>
                                <button
                                  type="button"
                                  title="删除规则（暂存为草稿）"
                                  onClick={() => {
                                    updateSelectedPipe((p) => ({
                                      ...p,
                                      rules: p.rules.filter((_, i) => i !== rIdx),
                                    }));
                                    if (openDrawer === drawerKey) setOpenDrawer(null);
                                  }}
                                  className="rounded-lg p-1.5 text-[#76767E] transition-colors hover:bg-[#F87171]/[0.14] hover:text-[#FCA5A5] cursor-pointer"
                                >
                                  <Trash2 size={13} />
                                </button>
                              </div>
                            </div>

                            <Accordion open={isOpen}>
                              {isOpen && (
                                <RuleEditorForm
                                  rule={rule}
                                  catalog={boot.catalog}
                                  onApply={(updated) => {
                                    updateSelectedPipe((p) => ({
                                      ...p,
                                      rules: p.rules.map((r, i) => (i === rIdx ? updated : r)),
                                    }));
                                    setOpenDrawer(null);
                                  }}
                                  onCancel={() => setOpenDrawer(null)}
                                />
                              )}
                            </Accordion>
                          </div>
                        );
                      })}

                      {/* Inline New Rule Draft */}
                      {newRuleDraft?.pipeId === selectedPipe.id && (
                        <div className="overflow-hidden rounded-xl border border-[#F59E0B]/[0.35] bg-[#232323]">
                          <div className="flex items-center justify-between px-3.5 py-2.5">
                            <span className="text-[12.5px] font-medium text-[#FBBF24]">
                              新准入规则（填写条件后点「添加规则」）
                            </span>
                          </div>
                          <RuleEditorForm
                            rule={newRuleDraft.rule}
                            catalog={boot.catalog}
                            isNew
                            onApply={(created) => {
                              updateSelectedPipe((p) => ({
                                ...p,
                                rules: [...p.rules, created],
                              }));
                              setNewRuleDraft(null);
                              setOpenDrawer(null);
                            }}
                            onCancel={() => {
                              setNewRuleDraft(null);
                              setOpenDrawer(null);
                            }}
                          />
                        </div>
                      )}
                    </>
                  )}
                </div>
              </section>

              {/* 3. Zone B: Processing Nodes (PIPELINE) */}
              <section className="overflow-hidden rounded-xl border border-white/[0.08] bg-[#1E1E1E]">
                <div className="flex items-center justify-between gap-3 border-b border-white/[0.06] bg-[#191919] px-4 py-3">
                  <div>
                    <div className="flex items-center gap-2">
                      <Badge tone="blue" mono>
                        PIPELINE
                      </Badge>
                      <span className="text-[13.5px] font-semibold text-[#F0F0F2]">处理节点</span>
                    </div>
                    <div className="mt-1 text-[11.5px] text-[#7E7E86]">
                      按从上到下顺序串联执行 · 拖动左侧手柄可自由调整节点顺序
                    </div>
                  </div>

                  <PopoverMenu
                    items={addNodeMenuItems}
                    minWidth={248}
                    trigger={() => (
                      <button
                        type="button"
                        className="inline-flex items-center gap-1 rounded-lg bg-[#F4F4F5] px-3 py-1.5 text-[12px] font-medium text-[#111111] transition-colors hover:bg-white cursor-pointer"
                      >
                        <Plus size={13} /> 添加节点
                      </button>
                    )}
                  />
                </div>

                <div className="p-3.5">
                  {selectedPipe.nodes.length === 0 ? (
                    <div className="rounded-xl border border-white/[0.06] bg-[#141414] px-4 py-4 text-[12px] text-[#7E7E86]">
                      暂无处理节点（命中此流程时保持原画直通）。点击右上角「+ 添加节点」开始编排。
                    </div>
                  ) : (
                    <DndContext
                      sensors={sensors}
                      collisionDetection={closestCenter}
                      onDragEnd={handleNodesDragEnd}
                    >
                      <SortableContext
                        items={selectedPipe.nodes.map(editorKey)}
                        strategy={verticalListSortingStrategy}
                      >
                        <div>
                          {selectedPipe.nodes.map((node, nIdx) => {
                            const drawerKey = editorKey(node);
                            return (
                              <SortableNodeCard
                                key={drawerKey}
                                sortableId={drawerKey}
                                index={nIdx}
                                pipe={selectedPipe}
                                node={node}
                                pipeEnabled={pipeEnabled}
                                isOpen={openDrawer === drawerKey}
                                boot={boot}
                                draftDoc={draftDoc}
                                onToggleOpen={() =>
                                  setOpenDrawer(openDrawer === drawerKey ? null : drawerKey)
                                }
                                onToggleEnabled={(enabled) => editNode(drawerKey, { enabled })}
                                onPatch={(patch, removeKeys) => editNode(drawerKey, patch, removeKeys)}
                                onDelete={() => {
                                  updateSelectedPipe((p) => ({
                                    ...p,
                                    nodes: p.nodes.filter((n) => editorKey(n) !== drawerKey),
                                  }));
                                  if (openDrawer === drawerKey) setOpenDrawer(null);
                                }}
                              />
                            );
                          })}
                        </div>
                      </SortableContext>
                    </DndContext>
                  )}
                </div>
              </section>
            </div>
          )}
        </div>
      </div>

      {/* Floating Codex-style Unsaved Confirmation Bar */}
      {isDirty && (
        <div className="pointer-events-none absolute inset-x-0 bottom-4 z-40 flex justify-center px-6">
          <div className="animate-slide-up pointer-events-auto flex w-full max-w-[780px] items-center justify-between gap-4 rounded-2xl border border-[#F59E0B]/[0.32] bg-[#1C1A16]/95 px-4 py-2.5 shadow-[0_18px_46px_rgba(0,0,0,0.75)] backdrop-blur-md">
            <div className="flex items-center gap-2.5 min-w-0">
              <Badge tone="amber">未保存</Badge>
              <span className="truncate text-[12.5px] text-[#EAEAEA]">
                当前修改暂存于草稿，尚未写入 rules.json（按 Ctrl+S 可快速保存）
              </span>
            </div>
            <div className="flex shrink-0 items-center gap-2">
              <button
                type="button"
                disabled={saving}
                onClick={() => {
                  setOpenDrawer(null);
                  setNewRuleDraft(null);
                  onDiscard();
                }}
                className="inline-flex items-center gap-1.5 rounded-lg border border-white/[0.12] bg-[#262626] px-3 py-1.5 text-[12px] font-medium text-[#DCDCE0] transition-colors hover:bg-[#323232] cursor-pointer"
              >
                <RotateCcw size={12} /> 放弃修改
              </button>
              <button
                type="button"
                disabled={saving}
                onClick={() => onSave()}
                className="inline-flex items-center gap-1.5 rounded-lg bg-[#F4F4F5] px-4 py-1.5 text-[12px] font-semibold text-[#111111] transition-colors hover:bg-white disabled:opacity-50 cursor-pointer"
              >
                <Save size={12} /> {saving ? "保存中…" : "保存更改"}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Clean In-App Create / Rename Modal */}
      <Modal
        open={nameModal !== null}
        title={nameModal?.mode === "create" ? "新建处理流程" : "重命名处理流程"}
        description={
          nameModal?.mode === "create"
            ? "输入新流程的名称，创建后可自由添加准入规则与处理节点。"
            : "修改后记得点击底部「保存更改」写入 rules.json。"
        }
        onClose={() => setNameModal(null)}
        footer={
          <>
            <button
              type="button"
              onClick={() => setNameModal(null)}
              className="rounded-lg border border-white/[0.1] bg-[#242424] px-3.5 py-1.5 text-[12.5px] text-[#DCDCE0] hover:bg-[#2E2E2E] cursor-pointer"
            >
              取消
            </button>
            <button
              type="button"
              onClick={submitNameModal}
              disabled={!nameModal?.value.trim()}
              className="rounded-lg bg-[#F4F4F5] px-4 py-1.5 text-[12.5px] font-medium text-[#111111] hover:bg-white disabled:opacity-40 cursor-pointer"
            >
              确认
            </button>
          </>
        }
      >
        <input
          type="text"
          autoFocus
          value={nameModal?.value || ""}
          onChange={(e) =>
            setNameModal((prev) => (prev ? { ...prev, value: e.target.value } : null))
          }
          onKeyDown={(e) => {
            if (e.key === "Enter") submitNameModal();
          }}
          placeholder="例如：4K 电影插帧"
          className="w-full rounded-xl border border-white/[0.12] bg-[#141414] px-3.5 py-2 text-[13px] text-[#F4F4F5] outline-none focus:border-[#56B4FF]/70"
        />
      </Modal>
    </div>
  );
}
