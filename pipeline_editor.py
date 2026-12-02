"""Magpie-inspired unified accordion pipeline editor (frontend-agnostic)."""

import copy
import json
import math
import os
from pathlib import Path
import re
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

from engine import BACKEND_LABELS, USERDATA, USER_MODELS, backend_issue
from potplayer.config import UNIFIED_CONFIG as RULES
from policy import (
    DEFAULTS, DEFAULT_REPAIR_MODELS, DEFAULT_TARGET_FPS, DEFAULT_VFG_MODE, DEFAULT_VSR_SOURCE, INTERPOLATION_FACTORS,
    POTPLAYER_OPERATIONS, RESERVED_PIPELINE_IDS, RESOLUTIONS, RIFE_PLAYERS, SD_SIZE, VFG_MODE_LABELS,
    VSR_DEFAULT_QUALITY, VSR_NODE_LABELS, VSR_QUALITY_LABELS, VSR_SOURCE_LABELS,
    enabled_rules, format_rule_conditions, interpolation_players, mpv_required_operation, nodes_for_player,
    vsr_default_quality, vsr_quality_options,
)
from ui_theme import (
    ACCENT,
    BORDER,
    BORDER_STRONG,
    CANVAS_BG,
    CARD_BG,
    CARD_HOVER,
    DANGER,
    DIM,
    DIVIDER,
    INPUT_BG,
    MUTED,
    ROW_BG,
    ROW_HOVER,
    TEXT,
    Disclosure,
    FluentButton,
    FluentToggle,
    ScrollFrame,
    fluent_entry,
    fluent_menu,
    mono_font,
    ui_font,
)


NODE_TYPES = {
    "rife": "RIFE 插帧",
    "vfg": "NVIDIA VFG 插帧 · PotPlayer",
    "restore": "画面修复 (1×)",
    "temporalfix": "时序稳定 (TemporalFix)",
    "upscale": "视频超分 (2×)",
    **{kind: f"{label} {'2×' if kind == 'vsr' else '1×'} · PotPlayer" for kind, label in VSR_NODE_LABELS.items()},
    "resize": "缩放到尺寸上限",
    "crop": "画面裁剪",
    "shader": "GLSL 着色器",
    "vs": "自定义 VapourSynth",
}

FPS_PRESETS = {
    "不限": {},
    "≤ 24 fps": {"fps_max": 24},
    "≤ 30 fps": {"fps_max": 30},
    "≤ 60 fps": {"fps_max": 60},
    "15–30 fps": {"fps_min": 15, "fps_max": 30.001},
    "24–30 fps": {"fps_min": 24, "fps_max": 30},
    "31 至低于 58 fps": {"fps_min": 31, "fps_max": 57.999},
    "低于 58 fps": {"fps_max": 57.999},
}
RIFE_CAPS = (30, 48, 60, 72, 75, 90, 96, 100, 120, 144, 150, 165, 200, 240)
RIFE_PLAYER_LABELS = {"all": "mpv / PotPlayer", "mpv": "mpv", "potplayer": "PotPlayer"}
AUTO_UPSCALE_LABEL = "自动选择（SD / HD）"
SIZE_PRESETS = {"不限": {}}
for boundary, operator in (("max", "≤"), ("min", "≥")):
    for width, height in RESOLUTIONS:
        SIZE_PRESETS[f"{operator} {width}×{height}"] = {f"width_{boundary}": width, f"height_{boundary}": height}


def _model_label(doc, kind, key):
    if kind == "upscale" and key == "source":
        return "自动超分 2×"
    models = doc.get("models", {}).get(kind, {})
    return models.get(key, {}).get("label", str(key))


def _rife_rate_text(spec):
    if spec.get("factor") in INTERPOLATION_FACTORS:
        return f"固定 {spec['factor']:g}×"
    if spec.get("max_fps") is not None:
        return f"上限 {spec['max_fps']} fps"
    return f"固定 {spec.get('target_fps') or DEFAULT_TARGET_FPS} fps"


def _vfg_label(spec):
    return f"NVIDIA VFG · {VFG_MODE_LABELS[spec.get('mode', DEFAULT_VFG_MODE)]}"


def _vsr_label(spec):
    kind = spec["node"]
    source = spec.get("source", DEFAULT_VSR_SOURCE)
    quality = VSR_QUALITY_LABELS[spec.get("quality", vsr_default_quality(kind, source))]
    label = VSR_NODE_LABELS[kind]
    if kind == "vsr":
        return f"{label} 2× · {VSR_SOURCE_LABELS[source]} · {quality}"
    return f"{label} 1× · {quality}"


def node_chain_token(spec, doc, settings):
    kind = spec.get("node", "")
    if kind == "rife":
        name = _model_label(doc, kind, spec.get("model", settings.get("rife", DEFAULTS["rife"])))
        return f"{name} ({_rife_rate_text(spec)})"
    if kind == "vfg":
        return f"{_vfg_label(spec)} ({_rife_rate_text(spec)})"
    if kind in VSR_NODE_LABELS:
        return _vsr_label(spec)
    if kind in DEFAULT_REPAIR_MODELS:
        return _model_label(doc, kind, spec.get("model", DEFAULT_REPAIR_MODELS[kind]))
    if kind == "upscale":
        return _model_label(doc, kind, spec.get("model", "source"))
    if kind == "resize":
        return f"缩放至 {spec.get('width', 1920)}×{spec.get('height', 1080)}"
    if kind == "crop":
        return "裁剪"
    if kind == "shader":
        return Path(str(spec.get("file", "shader"))).name or "GLSL"
    if kind == "vs":
        return spec.get("filter") or "VapourSynth"
    return kind


def node_row_label(spec, doc, settings):
    kind = spec.get("node", "")
    prefix = "[已停用] " if not spec.get("enabled", True) else ""
    if kind == "rife":
        m_lbl = _model_label(doc, "rife", spec.get("model", settings.get("rife", DEFAULTS["rife"])))
        player = RIFE_PLAYER_LABELS[spec.get("player", "all")]
        return f"{prefix}{m_lbl} · {_rife_rate_text(spec)} · {player}"
    if kind == "vfg":
        return f"{prefix}{_vfg_label(spec)} · {_rife_rate_text(spec)} · PotPlayer"
    if kind in VSR_NODE_LABELS:
        return f"{prefix}{_vsr_label(spec)} · PotPlayer"
    if kind in DEFAULT_REPAIR_MODELS:
        return prefix + _model_label(doc, kind, spec.get("model", DEFAULT_REPAIR_MODELS[kind])) + " · 1×"
    if kind == "upscale":
        return prefix + _model_label(doc, kind, spec.get("model", "source"))
    if kind == "resize":
        return f"{prefix}缩放到上限 {spec.get('width', 1920)}×{spec.get('height', 1080)} · {spec.get('method', 'spline36')}"
    if kind == "crop":
        return f"{prefix}画面裁剪 · 左 {spec.get('left', 0)} 上 {spec.get('top', 0)} 右 {spec.get('right', 0)} 下 {spec.get('bottom', 0)}"
    if kind == "shader":
        return f"{prefix}GLSL 着色器 · {Path(str(spec.get('file', ''))).name or '未指定'}"
    if kind == "vs":
        return f"{prefix}VapourSynth · {spec.get('filter') or '自定义滤镜'}"
    return f"{prefix}{kind}"


def chain_preview_text(pipe, doc, settings):
    def chain(nodes):
        return " → ".join(node_chain_token(n, doc, settings) for n in nodes) or "原画"

    pot = chain(nodes_for_player(pipe, "potplayer"))
    mpv_nodes = nodes_for_player(pipe, "mpv")
    mpv = chain(n for n in mpv_nodes if n["node"] not in POTPLAYER_OPERATIONS)
    for node in mpv_nodes:
        operation = mpv_required_operation(node)
        if operation and node["node"] != "resize":
            mpv = f"原画直通（{operation}仅支持 PotPlayer）"
            break
    else:
        if any(n["node"] == "resize" for n in mpv_nodes):
            mpv += "（需缩放时原画直通）"
    return pot if pot == mpv else f"PotPlayer  {pot}\nmpv  {mpv}"


def _slugify_id(name, existing):
    base = re.sub(r"[^a-zA-Z0-9_]+", "_", name.strip()).strip("_").lower()
    if not base or base in RESERVED_PIPELINE_IDS:
        base = "pipeline"
    candidate = base
    n = 2
    while candidate in existing:
        candidate = f"{base}_{n}"
        n += 1
    return candidate


class PipelinesPage(tk.Frame):
    """Unified Magpie-style accordion editor for ordered pipelines, rules, and nodes."""

    def __init__(self, parent, store):
        super().__init__(parent, bg=CANVAS_BG)
        self.store = store
        self.expanded = {"both"}
        self.open_drawer = None  # ("node", pid, idx) or ("rule", pid, idx)
        self._drag_state = None
        self._cards = {}
        self._drawers = {}
        self._finishing_drawers = set()
        self._context = None
        self._order = []
        self._saving = False
        self._draft_rule = None
        self._build()
        self.refresh()

    def _build(self):
        header = tk.Frame(self, bg=CANVAS_BG)
        header.pack(fill="x", pady=(0, 4))

        tk.Label(header, text="处理流程", bg=CANVAS_BG, fg=TEXT,
                 font=ui_font(20, bold=True)).pack(side="left")

        self.btn_more = FluentButton(header, "•••", self._show_page_menu,
                                     variant="ghost", font_size=11, padx=9, pady=4)
        self.btn_more.pack(side="right")

        self.btn_new = FluentButton(header, "+ 新建流程", self._create_pipeline,
                                    variant="standard", font_size=9, padx=11, pady=5)
        self.btn_new.pack(side="right", padx=(0, 8))

        tk.Label(
            self,
            text="自动匹配从上到下，只使用第一条命中的已启用流程。没有命中时保持原画。",
            bg=CANVAS_BG, fg=MUTED, font=ui_font(9), anchor="w",
        ).pack(fill="x", pady=(0, 12))

        self.scroll = ScrollFrame(self, bg=CANVAS_BG)
        self.scroll.pack(fill="both", expand=True)
        self.empty = tk.Label(self.scroll.inner, text="暂无处理流程", bg=CARD_BG, fg=MUTED,
                              font=ui_font(10), anchor="w", padx=16, pady=20)

    def _pipelines(self):
        return self.store.doc["pipelines"]

    def _find_pipeline(self, pid):
        for i, p in enumerate(self._pipelines()):
            if p["id"] == pid:
                return i, p
        return None, None

    def _commit(self, toast="已自动保存"):
        self._saving = True
        try:
            return self.store.save_config(toast)
        finally:
            self._saving = False

    def refresh(self):
        if self._saving:
            return
        pipelines = self._pipelines()
        ids = [pipe["id"] for pipe in pipelines]
        context = (self.store.doc.get("models"), self.store.settings.get("rife"), self.store.settings.get("upscale"))
        y = self.scroll.canvas.canvasy(0)
        changed = self._order != ids
        self.expanded.intersection_update(ids)
        for pid in self._order:
            if pid not in ids:
                self._destroy_card(pid)
        for p_idx, pipe in enumerate(pipelines):
            pid = pipe["id"]
            card = self._cards.get(pid)
            draft = self._draft_rule[1] if self._draft_rule and self._draft_rule[0] == pid else None
            if (card is None or card.pipe is not pipe or card.snapshot != pipe
                    or card.draft is not draft or context != self._context):
                self._destroy_card(pid)
                card = self._build_pipeline_card(self.scroll.inner, pipe, draft=draft)
                self._cards[pid] = card
                changed = True
            card.title.configure(text=f"{p_idx + 1}. {pipe.get('name') or pid}")
        if changed:
            self.empty.pack_forget()
            if not ids:
                self.empty.pack(fill="x")
            before = None
            for pid in reversed(ids):
                card = self._cards[pid]
                if before is None:
                    card.pack(fill="x", pady=(0, 8))
                else:
                    card.pack(fill="x", pady=(0, 8), before=before)
                before = card
            self.update_idletasks()
            self.scroll.scroll_to(y)
        elif not ids and not self.empty.winfo_manager():
            self.empty.pack(fill="x")
        self._order = ids
        self._context = copy.deepcopy(context)

    def _destroy_card(self, pid):
        card = self._cards.pop(pid, None)
        if card is not None:
            for key in tuple(self._drawers):
                if key[1] == pid:
                    del self._drawers[key]
                    self._finishing_drawers.discard(key)
            card.destroy()

    def _update_chain(self, card):
        chain = chain_preview_text(card.pipe, self.store.doc, self.store.settings)
        if card.pipe.get("enabled", True):
            count = len(enabled_rules(card.pipe))
            hint = f"{count}/{len(card.pipe['rules'])} 条规则已启用" if count else "匹配所有视频"
            chain = f"{chain}   ·   {hint}"
        card.summary.configure(text=chain)

    def _update_card_flags(self, card):
        enabled = card.pipe.get("enabled", True)
        rules_enabled = card.pipe.get("rules_enabled", True)
        card.title.configure(fg=TEXT if enabled else DIM)
        card.summary.configure(fg=MUTED if enabled else DIM)

        if not enabled:
            card.badge.configure(text="未启用")
            if not card.badge.winfo_manager():
                card.badge.pack(side="left", padx=(8, 0))
        else:
            card.badge.pack_forget()

        for rule, title, detail in card.rule_labels:
            active = enabled and rules_enabled and rule.get("enabled", True)
            if title.cget("fg") != (TEXT if active else DIM):
                title.configure(fg=TEXT if active else DIM)
                if detail is not None:
                    detail.configure(fg=MUTED if active else DIM)

    def _set_card_flag(self, card, target, key, value):
        previous = target.get(key, True)
        target[key] = value
        if not self._commit(""):
            target[key] = previous
            return False
        self._update_card_flags(card)
        self._update_chain(card)
        card.snapshot = copy.deepcopy(card.pipe)
        return True

    # ── Pipeline Accordion Card ──────────────────────────────────────────────

    def _build_pipeline_card(self, parent, pipe, *, draft):
        pid = pipe["id"]
        is_expanded = pid in self.expanded
        pipe_enabled = pipe.get("enabled", True)
        rules_enabled = pipe.get("rules_enabled", True)
        rules = pipe.get("rules", [])

        card = tk.Frame(parent, bg=CARD_BG, highlightthickness=1, highlightbackground=BORDER)
        card.pipe = pipe
        card.snapshot = copy.deepcopy(pipe)
        card.draft = draft
        card.node_titles = {}
        card.rule_labels = []

        head = tk.Frame(card, bg=CARD_BG, padx=16, pady=12, cursor="hand2")
        head.pack(fill="x")
        card.head = head

        btn_chevron = FluentButton(
            head, "∧" if is_expanded else "∨", lambda k=pid: self._toggle_expand(k),
            variant="card_ghost", font_size=10, padx=8, pady=4,
        )
        btn_chevron.pack(side="right", padx=(4, 0))
        card.chevron = btn_chevron

        btn_menu = FluentButton(head, "•••", lambda: None, variant="icon", font_size=9, padx=9, pady=4)
        btn_menu.configure(command=lambda k=pid, b=btn_menu: self._show_pipeline_menu(k, b))
        btn_menu.pack(side="right", padx=(8, 0))

        FluentToggle(
            head, value=pipe_enabled, command=lambda value: self._set_card_flag(card, pipe, "enabled", value),
            bg=CARD_BG,
        ).pack(side="right", padx=(10, 0))

        info = tk.Frame(head, bg=CARD_BG, cursor="hand2")
        info.pack(side="left", fill="x", expand=True)

        title_row = tk.Frame(info, bg=CARD_BG, cursor="hand2")
        title_row.pack(fill="x")
        title_lbl = tk.Label(
            title_row,
            text=pipe.get("name") or pid,
            bg=CARD_BG,
            fg=TEXT if pipe_enabled else DIM,
            font=ui_font(11),
            anchor="w",
            cursor="hand2",
        )
        title_lbl.pack(side="left")
        card.title = title_lbl

        card.badge = tk.Label(title_row, bg=ROW_BG, fg=MUTED, font=ui_font(8), padx=6, pady=2)

        sub_lbl = tk.Label(
            info,
            bg=CARD_BG,
            fg=MUTED if pipe_enabled else DIM,
            font=ui_font(9),
            anchor="w",
            justify="left",
            wraplength=520,
            cursor="hand2",
        )
        sub_lbl.pack(fill="x", pady=(3, 0))
        card.summary = sub_lbl
        self._update_chain(card)
        info.bind("<Configure>", lambda e, l=sub_lbl: l.configure(wraplength=max(220, e.width - 10)))

        def on_hover(entering):
            bg = CARD_HOVER if entering else CARD_BG
            for w in (head, info, title_row, title_lbl, sub_lbl):
                w.configure(bg=bg)

        for w in (head, info, title_row, title_lbl, sub_lbl):
            w.bind("<Button-1>", lambda _, k=pid: self._toggle_expand(k))
            w.bind("<Enter>", lambda _: on_hover(True))
            w.bind("<Leave>", lambda _: on_hover(False))

        card.disclosure = Disclosure(card, bg=ROW_BG)
        body = card.disclosure.content

        # ── Section 1: Attached Admission Rules ──
        tk.Frame(body, bg=DIVIDER, height=1).pack(fill="x")
        r_head = tk.Frame(body, bg="#2f2f2f", padx=16, pady=8)
        r_head.pack(fill="x")

        FluentButton(
            r_head, "+ 添加规则", lambda k=pid: self._add_rule(k),
            variant="row_ghost", font_size=9, padx=9, pady=2, bg_override="#2f2f2f",
        ).pack(side="right")

        FluentToggle(
            r_head, value=rules_enabled, text_on="启用规则", text_off="启用规则", bg="#2f2f2f",
            command=lambda value: self._set_card_flag(card, pipe, "rules_enabled", value),
        ).pack(side="right", padx=(0, 12))

        tk.Label(r_head, text="匹配规则", bg="#2f2f2f", fg=TEXT, font=ui_font(9, bold=True)).pack(side="left")

        if not rules and not draft:
            tk.Frame(body, bg=DIVIDER, height=1).pack(fill="x")
            empty_r = tk.Frame(body, bg=ROW_BG, padx=20, pady=10)
            empty_r.pack(fill="x")
            tk.Label(
                empty_r, text="暂无匹配规则",
                bg=ROW_BG, fg=DIM, font=ui_font(9), anchor="w",
            ).pack(fill="x")
        for r_idx, rule in enumerate(rules):
            tk.Frame(body, bg=DIVIDER, height=1).pack(fill="x")
            self._build_rule_row(body, card, r_idx, rule)
        if draft is not None:
            tk.Frame(body, bg=DIVIDER, height=1).pack(fill="x")
            self._build_rule_row(body, card, len(rules), draft, draft=True)

        # ── Section 2: Ordered Processing Nodes ──
        tk.Frame(body, bg=DIVIDER, height=1).pack(fill="x")
        n_head = tk.Frame(body, bg="#2f2f2f", padx=16, pady=8)
        n_head.pack(fill="x")

        btn_add_node = FluentButton(
            n_head, "+ 添加节点", lambda: None,
            variant="row_ghost", font_size=9, padx=9, pady=2, bg_override="#2f2f2f",
        )
        btn_add_node.configure(command=lambda k=pid, b=btn_add_node: self._show_add_node_menu(k, b))
        btn_add_node.pack(side="right")

        tk.Label(n_head, text="处理节点", bg="#2f2f2f", fg=TEXT, font=ui_font(9, bold=True)).pack(side="left")
        tk.Label(n_head, text="拖动手柄调整顺序", bg="#2f2f2f", fg=DIM,
                 font=ui_font(8)).pack(side="left", padx=(8, 0))

        nodes = pipe.get("nodes", [])
        row_widgets = []
        if not nodes:
            tk.Frame(body, bg=DIVIDER, height=1).pack(fill="x")
            empty_n = tk.Frame(body, bg=ROW_BG, padx=20, pady=10)
            empty_n.pack(fill="x")
            tk.Label(empty_n, text="暂无处理节点", bg=ROW_BG, fg=DIM,
                     font=ui_font(9), anchor="w").pack(fill="x")
        else:
            for n_idx, spec in enumerate(nodes):
                tk.Frame(body, bg=DIVIDER, height=1).pack(fill="x")
                row_wrap = tk.Frame(body, bg=ROW_BG, highlightthickness=2, highlightbackground=ROW_BG)
                row_wrap.pack(fill="x")
                row_widgets.append(row_wrap)
                self._build_node_row(row_wrap, card, n_idx, spec, row_widgets)
        if is_expanded:
            card.disclosure.set_expanded(True, animate=False)
        self._update_card_flags(card)
        return card

    def _register_drawer(self, key, parent, row, button, build):
        drawer = Disclosure(parent, bg=INPUT_BG)
        self._drawers[key] = (drawer, row, button, build)
        if self.open_drawer == key:
            build(drawer.content)
            drawer.set_expanded(True, animate=False)

    # ── Admission Rule Row & Inline Editor ───────────────────────────────────

    def _build_rule_row(self, parent, card, r_idx, rule, *, draft=False):
        pid = card.pipe["id"]
        drawer_open = self.open_drawer == ("rule", pid, r_idx)
        r_enabled = rule.get("enabled", True)

        wrap = tk.Frame(parent, bg=ROW_BG)
        wrap.pack(fill="x")

        row = tk.Frame(wrap, bg=ROW_BG, padx=18, pady=9, cursor="hand2")
        row.pack(fill="x")

        if not draft:
            FluentButton(
                row, "🗑", lambda: self._remove_pipeline_item(pid, "rules", r_idx),
                variant="icon_danger", font_size=9, padx=8, pady=3,
            ).pack(side="right", padx=(6, 0))

        chevron = FluentButton(
            row, "∧" if drawer_open else "∨", lambda: self._toggle_drawer("rule", pid, r_idx),
            variant="icon", font_size=9, padx=8, pady=3,
        )
        chevron.pack(side="right", padx=(8, 0))

        if not draft:
            FluentToggle(
                row, value=r_enabled, command=lambda value: self._set_card_flag(card, rule, "enabled", value),
                bg=ROW_BG,
            ).pack(side="right", padx=(8, 0))

        text_box = tk.Frame(row, bg=ROW_BG, cursor="hand2")
        text_box.pack(side="left", fill="x", expand=True)

        cond_str = format_rule_conditions(rule.get("if", {}))
        r_name = "新规则 · 待保存" if draft else rule.get("name") or cond_str
        lbl1 = tk.Label(
            text_box, text=r_name, bg=ROW_BG,
            fg=TEXT, font=ui_font(9), anchor="w", cursor="hand2",
        )
        lbl1.pack(fill="x")
        if rule.get("name"):
            lbl2 = tk.Label(
                text_box, text=cond_str, bg=ROW_BG,
                fg=MUTED, font=ui_font(8), anchor="w", cursor="hand2",
            )
            lbl2.pack(fill="x", pady=(1, 0))
            targets = (row, text_box, lbl1, lbl2)
        else:
            lbl2 = None
            targets = (row, text_box, lbl1)

        card.rule_labels.append((rule, lbl1, lbl2))
        for w in targets:
            w.bind("<Button-1>", lambda _, k=pid, i=r_idx: self._toggle_drawer("rule", k, i))

        key = ("rule", pid, r_idx)
        self._register_drawer(key, wrap, row, chevron, lambda p: self._build_rule_editor(p, key, rule, draft=draft))

    def _build_rule_editor(self, parent, key, rule, *, draft):
        form = tk.Frame(parent, bg=INPUT_BG, padx=20, pady=10)
        form.pack(fill="x")
        cond = rule.get("if", {})

        def line(parent, title):
            row = tk.Frame(parent, bg=INPUT_BG)
            row.pack(fill="x", pady=3)
            tk.Label(row, text=title, bg=INPUT_BG, fg=MUTED, font=ui_font(9), width=13,
                     anchor="w").pack(side="left", padx=(0, 6))
            return row

        def combo(row, choices, current, width):
            field = ttk.Combobox(row, values=list(choices), state="readonly", style="Fluent.TCombobox", width=width)
            field.set(current)
            field.pack(side="left")
            return field

        def range_input(parent, title, prefix, cast):
            row = line(parent, title)
            entries = []
            fields = {}
            for index, (suffix, hint) in enumerate((("min", "最小值"), ("max", "最大值"))):
                if index:
                    tk.Label(row, text="  至  ", bg=INPUT_BG, fg=DIM, font=ui_font(9)).pack(side="left")
                name = f"{prefix}_{suffix}"
                fields[name] = tk.StringVar(value=cond.get(name, ""))
                field = fluent_entry(row, textvariable=fields[name], width=9, mono=True)
                tk.Label(row, text=hint, bg=INPUT_BG, fg=MUTED, font=ui_font(8)).pack(side="left", padx=(0, 4))
                field.pack(side="left", ipady=3)
                entries.append((name, field))

            def read():
                values = {}
                for name, field in entries:
                    raw = field.get().strip()
                    if raw:
                        try:
                            value = cast(raw)
                            if not math.isfinite(value) or value < 0:
                                raise ValueError
                        except (ValueError, OverflowError):
                            field.focus_set()
                            unit = "非负整数" if cast is int else "非负数字"
                            raise ValueError(f"{title}请输入{unit}，或留空表示不限。") from None
                        values[name] = value
                lo, hi = (name for name, _ in entries)
                if lo in values and hi in values and values[lo] > values[hi]:
                    entries[1][1].focus_set()
                    raise ValueError(f"{title}的最大值必须大于或等于最小值。")
                return values

            return read, fields

        name_var = tk.StringVar(value=rule.get("name", ""))
        fluent_entry(line(form, "名称（选填）"), textvariable=name_var).pack(side="left", fill="x", expand=True, ipady=3)

        size_row = line(form, "尺寸预设")
        size_preset = combo(size_row, [*SIZE_PRESETS, "自定义"], "", 16)
        tk.Label(size_row, text="留空表示不限", bg=INPUT_BG, fg=MUTED, font=ui_font(8)).pack(side="left", padx=8)
        read_width, width_fields = range_input(form, "宽度 (px)", "width", int)
        read_height, height_fields = range_input(form, "高度 (px)", "height", int)
        size_fields = {**width_fields, **height_fields}

        def sync_size_preset(*_):
            values = {key: var.get().strip() for key, var in size_fields.items() if var.get().strip()}
            name = next((label for label, bounds in SIZE_PRESETS.items()
                         if values == {key: str(value) for key, value in bounds.items()}), "自定义")
            size_preset.set(name)

        def apply_size_preset(_):
            bounds = SIZE_PRESETS.get(size_preset.get())
            if bounds is not None:
                for key, var in size_fields.items():
                    var.set(bounds.get(key, ""))

        size_preset.bind("<<ComboboxSelected>>", apply_size_preset)
        for var in size_fields.values():
            var.trace_add("write", sync_size_preset)
        sync_size_preset()

        all_fps = {k: v for k, v in cond.items() if k.startswith("fps_")}
        fps_name = next((name for name, fields in FPS_PRESETS.items() if fields == all_fps), "自定义范围")
        fps_box = tk.Frame(form, bg=INPUT_BG)
        fps_box.pack(fill="x")
        fps_mode = combo(line(fps_box, "源帧率"), [*FPS_PRESETS, "自定义范围"], fps_name, 22)
        fps_more = Disclosure(fps_box, bg=INPUT_BG)
        fps_range, _ = range_input(fps_more.content, "帧率范围 (fps)", "fps", float)
        fps_more.set_expanded(fps_name == "自定义范围", animate=False)
        fps_mode.bind("<<ComboboxSelected>>", lambda _: fps_more.set_expanded(fps_mode.get() == "自定义范围"))

        backend_keys = [None, *BACKEND_LABELS]
        required = combo(line(form, "所需后端"), ["不限", *BACKEND_LABELS.values()],
                         BACKEND_LABELS.get(cond.get("requires_backend"), "不限"), 25)

        footer = tk.Frame(form, bg=INPUT_BG)
        footer.pack(fill="x", pady=(6, 0))
        error = tk.Label(footer, bg=INPUT_BG, fg=DANGER, font=ui_font(8), anchor="w", justify="left", wraplength=260)
        error.pack(side="left", fill="x", expand=True)

        def apply_rule():
            try:
                new_cond = {**read_width(), **read_height()}
                new_cond.update(fps_range() if fps_mode.get() == "自定义范围" else FPS_PRESETS[fps_mode.get()])
                if backend := backend_keys[required.current()]:
                    new_cond["requires_backend"] = backend
            except ValueError as err:
                error.configure(text=str(err))
                return
            previous = rule.copy()
            rule.update(name=name_var.get().strip(), **{"if": new_cond})
            if draft:
                rules = self._cards[key[1]].pipe["rules"]
                rules.append(rule)
            if self._commit():
                if draft:
                    self._draft_rule = None
                self._finish_rule_edit(key, self.refresh)
            else:
                if draft:
                    rules.pop()
                rule.clear()
                rule.update(previous)

        def cancel():
            if draft:
                self._draft_rule = None

            def finish():
                form.destroy()
                if draft:
                    self.refresh()

            self._finish_rule_edit(key, finish)

        FluentButton(footer, "保存规则", apply_rule, variant="accent", font_size=9, padx=12, pady=4).pack(side="right")
        FluentButton(footer, "取消", cancel, variant="standard", font_size=9, padx=10, pady=4).pack(side="right", padx=(0, 8))

    def _finish_rule_edit(self, key, callback):
        self.open_drawer = None
        self._finishing_drawers.add(key)

        def finish():
            self._finishing_drawers.discard(key)
            callback()

        self._set_drawer(key, False, done=finish)

    # ── Processing Node Row & Drag-and-Drop ──────────────────────────────────

    def _build_node_row(self, row_wrap, card, idx, spec, row_widgets):
        pid = card.pipe["id"]
        drawer_open = self.open_drawer == ("node", pid, idx)
        row = tk.Frame(row_wrap, bg=ROW_BG, padx=16, pady=9, cursor="hand2")
        row.pack(fill="x")

        FluentButton(
            row, "🗑", lambda k=pid, i=idx: self._remove_pipeline_item(k, "nodes", i),
            variant="icon_danger", font_size=9, padx=8, pady=3,
        ).pack(side="right", padx=(6, 0))

        chevron = FluentButton(
            row, "∧" if drawer_open else "∨", lambda: self._toggle_drawer("node", pid, idx),
            variant="icon", font_size=9, padx=8, pady=3,
        )
        chevron.pack(side="right")

        grip = tk.Label(row, text="⋮⋮", bg=ROW_BG, fg=DIM, font=ui_font(10), cursor="fleur")
        grip.pack(side="left", padx=(0, 10))

        title = tk.Label(
            row, text=node_row_label(spec, self.store.doc, self.store.settings),
            bg=ROW_BG, fg=TEXT if spec.get("enabled", True) else DIM,
            font=ui_font(10), anchor="w", cursor="hand2",
        )
        title.pack(side="left", fill="x", expand=True)
        card.node_titles[id(spec)] = title

        for w in (row, grip, title):
            w.bind("<Enter>", lambda _, r=row, g=grip, t=title: self._row_hover(r, g, t, True))
            w.bind("<Leave>", lambda _, r=row, g=grip, t=title: self._row_hover(r, g, t, False))

        for target in (row, title):
            target.bind("<Button-1>", lambda _: self._toggle_drawer("node", pid, idx))
        grip.bind("<ButtonPress-1>", lambda e: self._drag_start(e, pid, idx, row_widgets))
        grip.bind("<B1-Motion>", self._drag_motion)
        grip.bind("<ButtonRelease-1>", self._drag_end)
        self._register_drawer(("node", pid, idx), row_wrap, row, chevron,
                              lambda parent: self._build_node_params(parent, card, spec))

    def _row_hover(self, row, grip, title, entering):
        if self._drag_state:
            return
        bg = ROW_HOVER if entering else ROW_BG
        row.configure(bg=bg)
        grip.configure(bg=bg, fg=MUTED if entering else DIM)
        title.configure(bg=bg)

    def _drag_start(self, event, pid, idx, row_widgets):
        self._drag_state = {
            "pid": pid, "src": idx, "target": idx,
            "start_y": event.y_root, "moved": False, "rows": row_widgets,
        }

    def _drag_motion(self, event):
        state = self._drag_state
        if not state:
            return
        if not state["moved"] and abs(event.y_root - state["start_y"]) < 8:
            return
        state["moved"] = True
        rows = state["rows"]
        target = state["src"]
        for i, rw in enumerate(rows):
            top = rw.winfo_rooty()
            if top <= event.y_root <= top + rw.winfo_height():
                target = i
                break
            if event.y_root > top + rw.winfo_height() / 2:
                target = i
        state["target"] = target
        for i, rw in enumerate(rows):
            rw.configure(highlightbackground=ACCENT if i == target and i != state["src"] else ROW_BG)

    def _drag_end(self, _):
        state = self._drag_state
        self._drag_state = None
        if not state:
            return
        for rw in state["rows"]:
            try:
                rw.configure(highlightbackground=ROW_BG)
            except tk.TclError:
                pass
        if not state["moved"]:
            self._toggle_drawer("node", state["pid"], state["src"])
            return
        if state["src"] != state["target"]:
            self._reorder_node(state["pid"], state["src"], state["target"])

    def _reorder_node(self, pid, src, dst):
        _, pipe = self._find_pipeline(pid)
        if pipe is None:
            return
        nodes = pipe["nodes"]
        if not (0 <= src < len(nodes) and 0 <= dst < len(nodes)):
            return
        nodes.insert(dst, nodes.pop(src))
        if self._commit():
            self.open_drawer = None
            self.refresh()
        else:
            nodes.insert(src, nodes.pop(dst))

    # ── Unified Node Inline Parameter Drawer ─────────────────────────────────

    def _build_node_params(self, parent, card, spec):
        drawer = tk.Frame(parent, bg=INPUT_BG, padx=26, pady=12)
        drawer.pack(fill="x")
        drawer.columnconfigure(1, weight=1)
        kind = spec.get("node", "")

        def set_param(field, value):
            return self._update_spec(card, spec, {field: value})

        def add_row(r, label, widget):
            tk.Label(drawer, text=label, bg=INPUT_BG, fg=MUTED, font=ui_font(9), width=14, anchor="w").grid(
                row=r, column=0, sticky="w", padx=(0, 12), pady=5
            )
            widget.grid(row=r, column=1, sticky="ew", pady=5)

        def option_picker(field, options, fallback, on_change=None):
            keys = list(options)
            box = ttk.Combobox(drawer, state="readonly", values=list(options.values()), style="Fluent.TCombobox")
            box.current(keys.index(spec.get(field, fallback)))

            def choose(_):
                if not set_param(field, keys[box.current()]):
                    box.current(keys.index(spec.get(field, fallback)))
                elif on_change:
                    on_change()

            box.bind("<<ComboboxSelected>>", choose)
            return box

        def model_picker(fallback, on_change=None):
            models = self.store.doc["models"][kind]
            options = {"source": AUTO_UPSCALE_LABEL} if kind == "upscale" else {}
            options.update({key: model.get("label", key) for key, model in models.items()})
            current = spec.get("model", fallback)
            if current not in options:
                options[current] = f"{current}（未登记）"
            return option_picker("model", options, fallback, on_change)

        row_idx = 0
        tk.Label(drawer, text="节点状态", bg=INPUT_BG, fg=MUTED, font=ui_font(9), anchor="w").grid(
            row=row_idx, column=0, sticky="w", padx=(0, 12), pady=5
        )
        FluentToggle(
            drawer, value=spec.get("enabled", True),
            command=lambda val: set_param("enabled", val),
            text_on="已启用", text_off="已停用", bg=INPUT_BG,
        ).grid(row=row_idx, column=1, sticky="w", pady=5)
        row_idx += 1

        if kind in {"rife", "vfg"}:
            if kind == "rife":
                add_row(row_idx, "适用播放器", option_picker("player", RIFE_PLAYER_LABELS, "all"))
                row_idx += 1
                add_row(row_idx, "插帧模型", model_picker(self.store.settings.get("rife", DEFAULTS["rife"])))
            else:
                add_row(row_idx, "模型档位", option_picker("mode", VFG_MODE_LABELS, DEFAULT_VFG_MODE))
            row_idx += 1

            rate_modes = {"max_fps": "按刷新率分频", "target_fps": "固定帧率",
                          **{factor: f"固定 {factor:g}×" for factor in INTERPOLATION_FACTORS}}
            rate_keys = list(rate_modes)

            def rate_mode():
                if spec.get("factor") in INTERPOLATION_FACTORS:
                    return spec["factor"]
                return "max_fps" if spec.get("max_fps") is not None else "target_fps"

            rm_box = ttk.Combobox(drawer, state="readonly", values=list(rate_modes.values()), style="Fluent.TCombobox")
            rm_box.current(rate_keys.index(rate_mode()))

            add_row(row_idx, "插帧目标", rm_box)
            row_idx += 1

            cap_row = tk.Frame(drawer, bg=INPUT_BG)
            cap_lbl = tk.Label(drawer, text="帧率上限 (fps)", bg=INPUT_BG, fg=MUTED,
                               font=ui_font(9), width=14, anchor="w")
            cap_lbl.grid(row=row_idx, column=0, sticky="w", padx=(0, 12), pady=5)
            cap_row.grid(row=row_idx, column=1, sticky="ew", pady=5)
            fps_box = ttk.Combobox(cap_row, values=RIFE_CAPS, style="Fluent.TCombobox", width=10)
            fps_box.set(spec.get("target_fps") or spec.get("max_fps") or DEFAULT_TARGET_FPS)
            fps_box.pack(side="left", padx=(0, 8))
            cap_hint = tk.Label(cap_row, bg=INPUT_BG, fg=DANGER, font=ui_font(8), anchor="w", justify="left")
            cap_hint.pack(side="left", fill="x", expand=True)
            row_idx += 1

            def commit_fps(_=None):
                mode = rate_mode()
                if mode not in ("max_fps", "target_fps"):
                    return
                try:
                    v = int(fps_box.get())
                    if not 15 <= v <= 240:
                        raise ValueError
                except ValueError:
                    cap_hint.configure(text="请输入 15–240 的整数", fg=DANGER)
                    return
                if set_param(mode, v):
                    cap_hint.configure(text="")

            def show_fps():
                mode = rate_mode()
                cap_lbl.configure(text="目标帧率 (fps)" if mode == "target_fps" else "帧率上限 (fps)")
                for widget in (cap_lbl, cap_row):
                    if mode in ("max_fps", "target_fps"):
                        widget.grid()
                    else:
                        widget.grid_remove()

            def on_rate_mode(_):
                chosen = rate_keys[rm_box.current()]
                if chosen in ("max_fps", "target_fps"):
                    try:
                        fps = int(fps_box.get())
                    except ValueError:
                        fps = 0
                    key, value = chosen, fps if 15 <= fps <= 240 else DEFAULT_TARGET_FPS
                else:
                    key, value = "factor", chosen
                remove = tuple(field for field in ("factor", "max_fps", "target_fps") if field != key)
                if self._update_spec(card, spec, {key: value}, remove=remove):
                    if key != "factor":
                        fps_box.set(value)
                    cap_hint.configure(text="")
                else:
                    rm_box.current(rate_keys.index(rate_mode()))
                show_fps()

            rm_box.bind("<<ComboboxSelected>>", on_rate_mode)
            for event in ("<<ComboboxSelected>>", "<FocusOut>", "<Return>"):
                fps_box.bind(event, commit_fps)
            show_fps()

            scene_var = tk.StringVar(value=str(spec.get("scene", 0.15)))
            tk.Label(drawer, text="切镜阈值 (0–1)", bg=INPUT_BG, fg=MUTED, font=ui_font(9), anchor="w").grid(
                row=row_idx, column=0, sticky="w", padx=(0, 12), pady=5
            )
            scene_ent = fluent_entry(drawer, textvariable=scene_var, width=10, mono=True)
            scene_ent.grid(row=row_idx, column=1, sticky="w", pady=5, ipady=4)

            def commit_scene(_=None):
                try:
                    v = round(float(scene_var.get()), 4)
                    if 0 < v <= 1 and v != spec.get("scene"):
                        set_param("scene", v)
                except ValueError:
                    pass

            scene_ent.bind("<FocusOut>", commit_scene)
            scene_ent.bind("<Return>", commit_scene)

        elif kind == "vsr":
            sources = tuple(VSR_SOURCE_LABELS)
            source_box = ttk.Combobox(drawer, state="readonly", values=tuple(VSR_SOURCE_LABELS.values()),
                                      style="Fluent.TCombobox")
            quality_box = ttk.Combobox(drawer, state="readonly", style="Fluent.TCombobox")
            add_row(row_idx, "片源类型", source_box)
            add_row(row_idx + 1, "画质档位", quality_box)
            hint = tk.Label(drawer, text="适用于重新编码前放大画面，需 RTX 30 系或更新的显卡。",
                            bg=INPUT_BG, fg=MUTED, font=ui_font(8), anchor="w")

            def sync_source():
                source = spec.get("source", DEFAULT_VSR_SOURCE)
                options = vsr_quality_options(source)
                source_box.set(VSR_SOURCE_LABELS[source])
                quality_box.configure(values=tuple(options.values()))
                quality_box.set(options[spec.get("quality", vsr_default_quality(kind, source))])
                if source == "streaming":
                    hint.grid(row=row_idx + 2, column=1, sticky="w")
                else:
                    hint.grid_remove()

            def choose_source(_):
                source = sources[source_box.current()]
                previous = spec.get("source", DEFAULT_VSR_SOURCE)
                quality = spec.get("quality", vsr_default_quality(kind, previous))
                if quality not in vsr_quality_options(source):
                    quality = vsr_default_quality(kind, source)
                self._update_spec(card, spec, {"source": source, "quality": quality})
                sync_source()

            def choose_quality(_):
                options = vsr_quality_options(spec.get("source", DEFAULT_VSR_SOURCE))
                set_param("quality", tuple(options)[quality_box.current()])
                sync_source()

            source_box.bind("<<ComboboxSelected>>", choose_source)
            quality_box.bind("<<ComboboxSelected>>", choose_quality)
            sync_source()
        elif kind in VSR_NODE_LABELS:
            add_row(row_idx, "处理强度", option_picker("quality", VSR_QUALITY_LABELS, VSR_DEFAULT_QUALITY[kind]))
        elif kind in DEFAULT_REPAIR_MODELS:
            add_row(row_idx, "修复模型" if kind == "restore" else "时序模型", model_picker(DEFAULT_REPAIR_MODELS[kind]))
        elif kind == "upscale":
            hint = tk.Label(drawer, bg=INPUT_BG, fg=MUTED, font=ui_font(8), anchor="w", justify="left", wraplength=360)

            def describe_auto():
                if spec.get("model", "source") == "source":
                    hd_key = self.store.settings.get("upscale", DEFAULTS["upscale"])
                    hd = _model_label(self.store.doc, "upscale", hd_key)
                    width, height = SD_SIZE
                    hint.configure(text=f"宽 ≤ {width} 且高 ≤ {height} 用 SD Compact，其余用 {hd}。")
                    hint.grid(row=row_idx + 1, column=1, sticky="w", pady=(0, 5))
                else:
                    hint.grid_remove()

            add_row(row_idx, "超分模型", model_picker("source", describe_auto))
            describe_auto()

        elif kind == "resize":
            dim = tk.Frame(drawer, bg=INPUT_BG)
            w_var = tk.StringVar(value=str(spec.get("width", 1920)))
            h_var = tk.StringVar(value=str(spec.get("height", 1080)))
            w_ent = fluent_entry(dim, textvariable=w_var, width=8, mono=True)
            h_ent = fluent_entry(dim, textvariable=h_var, width=8, mono=True)
            w_ent.pack(side="left", ipady=4)
            tk.Label(dim, text=" × ", bg=INPUT_BG, fg=MUTED, font=mono_font(10)).pack(side="left")
            h_ent.pack(side="left", ipady=4)

            def commit_dim(_=None):
                try:
                    w, h = int(w_var.get()), int(h_var.get())
                    if w > 0 and h > 0:
                        self._update_spec(card, spec, {"width": w, "height": h})
                except ValueError:
                    pass

            w_ent.bind("<FocusOut>", commit_dim)
            h_ent.bind("<FocusOut>", commit_dim)
            w_ent.bind("<Return>", commit_dim)
            h_ent.bind("<Return>", commit_dim)
            add_row(row_idx, "尺寸上限", dim)
            row_idx += 1

            methods = ["spline36", "bicubic", "lanczos"]
            m_box = ttk.Combobox(drawer, state="readonly", values=methods, style="Fluent.TCombobox")
            cur_m = spec.get("method", "spline36")
            m_box.current(methods.index(cur_m) if cur_m in methods else 0)
            m_box.bind("<<ComboboxSelected>>", lambda _: set_param("method", methods[m_box.current()]))
            add_row(row_idx, "缩放算法", m_box)

        elif kind == "crop":
            grid = tk.Frame(drawer, bg=INPUT_BG)
            for c, (edge, lbl) in enumerate((("left", "左"), ("top", "上"), ("right", "右"), ("bottom", "下"))):
                tk.Label(grid, text=lbl, bg=INPUT_BG, fg=MUTED, font=ui_font(8)).pack(side="left", padx=(0 if c == 0 else 10, 4))
                v = tk.StringVar(value=str(spec.get(edge, 0)))
                e = fluent_entry(grid, textvariable=v, width=5, mono=True)
                e.pack(side="left", ipady=3)

                def commit_edge(ed=edge, var=v):
                    try:
                        val = int(var.get())
                        if val >= 0:
                            set_param(ed, val)
                    except ValueError:
                        pass

                e.bind("<FocusOut>", lambda _, fn=commit_edge: fn())
                e.bind("<Return>", lambda _, fn=commit_edge: fn())
            add_row(row_idx, "裁剪像素", grid)

        elif kind == "shader":
            f_row = tk.Frame(drawer, bg=INPUT_BG)
            f_var = tk.StringVar(value=str(spec.get("file", "identity.glsl")))
            f_ent = fluent_entry(f_row, textvariable=f_var)
            f_ent.pack(side="left", fill="x", expand=True, ipady=4)

            def commit_file(_=None):
                val = f_var.get().strip()
                if val:
                    set_param("file", val)

            def browse():
                path = filedialog.askopenfilename(
                    parent=self.winfo_toplevel(),
                    filetypes=[("GLSL 着色器", "*.glsl *.hook"), ("所有文件", "*.*")],
                )
                if path:
                    chosen = Path(path)
                    f_var.set(chosen.relative_to(USERDATA).as_posix() if chosen.is_relative_to(USERDATA) else path)
                    commit_file()

            f_ent.bind("<FocusOut>", commit_file)
            f_ent.bind("<Return>", commit_file)
            FluentButton(f_row, "浏览…", browse, variant="standard", font_size=9, padx=10, pady=4).pack(
                side="left", padx=(6, 0)
            )
            add_row(row_idx, "着色器文件", f_row)

        else:
            params = {k: v for k, v in spec.items() if k not in {"node", "enabled"}}
            txt = tk.Text(
                drawer, height=5, bg=ROW_BG, fg=TEXT, insertbackground=ACCENT, relief="flat",
                highlightthickness=1, highlightbackground=BORDER_STRONG, padx=8, pady=6, font=mono_font(9),
            )
            txt.insert("1.0", json.dumps(params, ensure_ascii=False, indent=2))
            add_row(row_idx, "参数 (JSON)", txt)

            def apply_raw():
                try:
                    parsed = json.loads(txt.get("1.0", "end"))
                    if not isinstance(parsed, dict):
                        raise ValueError("需为 JSON 对象")
                except ValueError as err:
                    messagebox.showerror("JSON 格式错误", str(err), parent=self.winfo_toplevel())
                    return
                parsed.update(node=kind, enabled=spec.get("enabled", True))
                self._update_spec(card, spec, parsed, remove=spec.keys() - parsed.keys())

            FluentButton(drawer, "应用参数", apply_raw, variant="standard", font_size=9, padx=10, pady=4).grid(
                row=row_idx + 1, column=1, sticky="e", pady=(4, 0)
            )

    def _update_spec(self, card, spec, fields, *, remove=()):
        previous = spec.copy()
        for key in remove:
            spec.pop(key, None)
        spec.update(fields)
        if spec == previous:
            return True
        if self._commit("" if fields.keys() == {"enabled"} else "已自动保存"):
            title = card.node_titles[id(spec)]
            title.configure(text=node_row_label(spec, self.store.doc, self.store.settings),
                            fg=TEXT if spec.get("enabled", True) else DIM)
            self._update_chain(card)
            card.snapshot = copy.deepcopy(card.pipe)
            return True
        spec.clear()
        spec.update(previous)
        return False

    # ── Actions ──────────────────────────────────────────────────────────────

    def _toggle_expand(self, pid):
        card = self._cards[pid]
        if pid in self.expanded:
            self.expanded.remove(pid)
        else:
            self.expanded.add(pid)
        expanded = pid in self.expanded
        card.chevron.configure(text="∧" if expanded else "∨")
        card.disclosure.set_expanded(expanded)

    def _toggle_drawer(self, kind, pid, idx):
        key = (kind, pid, idx)
        if key in self._finishing_drawers:
            return
        previous = self.open_drawer
        self.open_drawer = None if previous == key else key
        if previous:
            self._set_drawer(previous, False)
        if self.open_drawer:
            self._set_drawer(key, True)

    def _set_drawer(self, key, expanded, *, animate=True, done=None):
        entry = self._drawers.get(key)
        if entry is None:
            return
        drawer, row, chevron, build = entry
        if expanded:
            if not drawer.content.winfo_children():
                build(drawer.content)

            def reveal():
                drawer.update_idletasks()
                if self.winfo_viewable():
                    self.scroll.reveal(drawer, leading=row)

            done = reveal
        chevron.configure(text="∧" if expanded else "∨")
        drawer.set_expanded(expanded, animate=animate, done=done)

    def _show_page_menu(self):
        menu = fluent_menu(self)
        menu.add_command(label="打开配置文件 (JSON)", command=lambda: os.startfile(RULES))
        menu.add_command(label="打开个人模型目录", command=lambda: os.startfile(USER_MODELS))
        menu.add_separator()
        menu.add_command(label="重新读取磁盘配置", command=self.store.reload_config)
        menu.tk_popup(self.btn_more.winfo_rootx(), self.btn_more.winfo_rooty() + self.btn_more.winfo_height() + 2)

    def _show_pipeline_menu(self, pid, button):
        idx, pipe = self._find_pipeline(pid)
        if pipe is None:
            return
        total = len(self._pipelines())
        menu = fluent_menu(self)
        menu.add_command(label="上移", state="normal" if idx > 0 else "disabled",
                         command=lambda: self._move_pipeline(idx, -1))
        menu.add_command(label="下移", state="normal" if idx < total - 1 else "disabled",
                         command=lambda: self._move_pipeline(idx, 1))
        for index, node in enumerate(pipe["nodes"]):
            if node.get("enabled", True) and "potplayer" in interpolation_players(node):
                issue = backend_issue("vfg") if node["node"] == "rife" else ""
                backend = "NVIDIA VFG" if node["node"] == "rife" else "RIFE"
                label = f"PotPlayer 插帧改用 {backend}"
                menu.add_command(label=f"{label}（本机不可用）" if issue else label,
                                 command=lambda index=index: self._switch_potplayer_backend(pid, index))
                break
        menu.add_separator()
        menu.add_command(label="重命名", command=lambda: self._rename_pipeline(pid))
        menu.add_command(label="复制流程", command=lambda: self._duplicate_pipeline(pid))
        menu.add_separator()
        menu.add_command(label="删除流程", command=lambda: self._delete_pipeline(pid))
        menu.tk_popup(button.winfo_rootx(), button.winfo_rooty() + button.winfo_height() + 2)

    def _switch_potplayer_backend(self, pid, index):
        _, pipe = self._find_pipeline(pid)
        if pipe is None or not 0 <= index < len(pipe["nodes"]):
            return
        nodes = pipe["nodes"]
        node = nodes[index]
        if "potplayer" not in interpolation_players(node):
            return
        previous = nodes[:]
        if node["node"] == "rife":
            replacement = {**node, "node": "vfg", "mode": DEFAULT_VFG_MODE}
            replacement.pop("player", None)
            if node.get("player", "all") == "all":
                nodes[index:index + 1] = [{**node, "player": "mpv"}, replacement]
            else:
                nodes[index] = replacement
        else:
            restored = {**node, "node": "rife", "player": "potplayer"}
            restored.pop("mode", None)
            if index and nodes[index - 1] == {**restored, "player": "mpv"}:
                nodes[index - 1:index + 1] = [{**restored, "player": "all"}]
            else:
                nodes[index] = restored
        if self._commit("插帧后端已更新，重新打开视频后生效"):
            if self.open_drawer and self.open_drawer[0:2] == ("node", pid):
                self.open_drawer = None
            self.refresh()
        else:
            nodes[:] = previous

    def _move_pipeline(self, idx, offset):
        pipes = self._pipelines()
        target = idx + offset
        if 0 <= target < len(pipes):
            pipes.insert(target, pipes.pop(idx))
            if self._commit():
                self.refresh()
            else:
                pipes.insert(idx, pipes.pop(target))

    def _create_pipeline(self):
        name = simpledialog.askstring("新建处理流程", "输入新流程名称：", parent=self.winfo_toplevel())
        if not name or not name.strip():
            return
        pipes = self._pipelines()
        pid = _slugify_id(name, {p["id"] for p in pipes})
        pipes.append({
            "id": pid,
            "name": name.strip(),
            "enabled": False,
            "rules_enabled": True,
            "rules": [],
            "nodes": [],
        })
        if self._commit():
            self.expanded.add(pid)
            self.refresh()
        else:
            pipes.pop()

    def _rename_pipeline(self, pid):
        _, pipe = self._find_pipeline(pid)
        if pipe is None:
            return
        name = simpledialog.askstring("重命名流程", "输入新的流程名称：",
                                      initialvalue=pipe.get("name", pid), parent=self.winfo_toplevel())
        if name and name.strip():
            previous = pipe["name"]
            pipe["name"] = name.strip()
            if self._commit():
                self.refresh()
            else:
                pipe["name"] = previous

    def _duplicate_pipeline(self, pid):
        idx, pipe = self._find_pipeline(pid)
        if pipe is None:
            return
        pipes = self._pipelines()
        new_id = _slugify_id(f"{pid}_copy", {p["id"] for p in pipes})
        cloned = copy.deepcopy(pipe)
        cloned["id"] = new_id
        cloned["name"] = f"{pipe.get('name', pid)} 副本"
        pipes.insert(idx + 1, cloned)
        if self._commit():
            self.expanded.add(new_id)
            self.refresh()
        else:
            pipes.pop(idx + 1)

    def _delete_pipeline(self, pid):
        idx, _ = self._find_pipeline(pid)
        if idx is None:
            return
        pipes = self._pipelines()
        removed = pipes.pop(idx)
        was_active = self.store.doc.get("active_pipeline") == pid
        if was_active:
            self.store.doc["active_pipeline"] = "auto"
        if not self._commit():
            pipes.insert(idx, removed)
            if was_active:
                self.store.doc["active_pipeline"] = pid
            return
        if self._draft_rule and self._draft_rule[0] == pid:
            self._draft_rule = None
        self.expanded.discard(pid)
        if self.open_drawer and self.open_drawer[1] == pid:
            self.open_drawer = None
        self.refresh()

    def _add_rule(self, pid):
        _, pipe = self._find_pipeline(pid)
        if pipe is None:
            return
        key = ("rule", pid, len(pipe["rules"]))
        if self.open_drawer == key:
            return
        if self._draft_rule is None or self._draft_rule[0] != pid:
            self._draft_rule = (pid, {
                "name": "", "enabled": True,
                "if": {"width_max": 1920, "height_max": 1080, "fps_max": 30},
            })
            self.refresh()
        self._toggle_drawer(*key)

    def _remove_pipeline_item(self, pid, field, index):
        _, pipe = self._find_pipeline(pid)
        if pipe is None or not (0 <= index < len(pipe[field])):
            return
        removed = pipe[field].pop(index)
        if self._commit():
            self.open_drawer = None
            self.refresh()
        else:
            pipe[field].insert(index, removed)

    def _show_add_node_menu(self, pid, button):
        _, pipe = self._find_pipeline(pid)
        occupied = set().union(*(interpolation_players(node) for node in pipe["nodes"] if node.get("enabled", True)))
        menu = fluent_menu(self)
        menu.add_command(label="同一流程中，PotPlayer 插帧只能启用 RIFE 或 VFG 之一", state="disabled")
        vsr_unavailable = backend_issue("vsr")
        for k, lbl in NODE_TYPES.items():
            if k == "rife":
                scope = next((key for key, players in RIFE_PLAYERS.items() if not players & occupied), None)
                title = f"{lbl} · {RIFE_PLAYER_LABELS[scope]}" if scope in {"mpv", "potplayer"} else lbl
                menu.add_command(label=title, state="normal" if scope else "disabled",
                                 command=lambda: self._add_node(pid, "rife", scope))
            elif k == "vfg":
                menu.add_command(label=f"{lbl}（本机不可用）" if backend_issue("vfg") else lbl,
                                 state="disabled" if "potplayer" in occupied else "normal",
                                 command=lambda: self._add_node(pid, "vfg"))
                menu.add_separator()
            elif k in VSR_NODE_LABELS:
                menu.add_command(label=f"{lbl}（本机不可用）" if vsr_unavailable else lbl,
                                 command=lambda kind=k: self._add_node(pid, kind))
            elif k in DEFAULT_REPAIR_MODELS and not self.store.doc["models"][k]:
                menu.add_command(label=lbl, state="disabled")
            else:
                menu.add_command(label=lbl, command=lambda kind=k: self._add_node(pid, kind))
        menu.tk_popup(button.winfo_rootx(), button.winfo_rooty() + button.winfo_height() + 2)

    def _add_node(self, pid, kind, player="all"):
        _, pipe = self._find_pipeline(pid)
        if pipe is None:
            return
        rife_model = self.store.settings.get("rife", DEFAULTS["rife"])
        rife_models = self.store.doc["models"]["rife"]
        if rife_model not in rife_models:
            rife_model = next(iter(rife_models))
        defaults = {
            "rife": {"node": "rife", "player": player, "model": rife_model,
                     "target_fps": DEFAULT_TARGET_FPS, "scene": 0.15, "enabled": True},
            "vfg": {"node": "vfg", "mode": DEFAULT_VFG_MODE, "target_fps": DEFAULT_TARGET_FPS,
                    "scene": 0.15, "enabled": True},
            "upscale": {"node": "upscale", "model": "source", "enabled": True},
            "resize": {"node": "resize", "width": 1920, "height": 1080, "method": "spline36", "enabled": True},
            "crop": {"node": "crop", "left": 0, "top": 0, "right": 0, "bottom": 0, "enabled": True},
            "shader": {"node": "shader", "file": "identity.glsl", "enabled": True},
            "vs": {"node": "vs", "filter": "", "args": {}, "enabled": False},
        }
        nodes = pipe["nodes"]
        if kind in DEFAULT_REPAIR_MODELS:
            model = next(iter(self.store.doc["models"][kind]), DEFAULT_REPAIR_MODELS[kind])
            nodes.append({"node": kind, "model": model, "enabled": True})
        elif kind in VSR_NODE_LABELS:
            nodes.append({"node": kind, "quality": VSR_DEFAULT_QUALITY[kind], "enabled": True})
        else:
            nodes.append(defaults[kind])
        previous_drawer = self.open_drawer
        self.open_drawer = ("node", pid, len(nodes) - 1)
        if self._commit():
            self.refresh()
        else:
            nodes.pop()
            self.open_drawer = previous_drawer
