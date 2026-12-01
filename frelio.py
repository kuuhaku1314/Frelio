"""Frelio — Unified Magpie-style Fluent Dark configuration studio (frontend-agnostic)."""

import argparse
import copy
import ctypes
import json
import os
import tkinter as tk
import uuid
from tkinter import messagebox, ttk

from engine import ASSETS, DATA, FACTORY_RULES, ROOT, USERDATA, atomic_text, backend_issue, cuda_device, cuda_devices, model_path
from mpv_direct import read_snapshot as read_mpv_snapshot
from performance_reference import PerformancePage
from pipeline_editor import PipelinesPage
from policy import DEFAULTS, MODES, Policy, registered_filename
from potplayer.config import SETTINGS_FILE, UNIFIED_CONFIG as RULES, config_path, read_settings
from potplayer.setup import change_system_filter_registration, filter_status
from potplayer.telemetry import read_snapshot as read_potplayer_snapshot
from wintray import DesktopInstance, TrayIcon, set_startup, starts_with_windows
from ui_theme import (
    ACCENT,
    BORDER,
    CANVAS_BG,
    CARD_BG,
    DANGER,
    DIM,
    DIVIDER,
    INPUT_BG,
    MUTED,
    NAV_BG,
    SUCCESS,
    TEXT,
    WARN,
    WARN_BORDER,
    WARN_SOFT,
    FluentButton,
    FluentToggle,
    NavItem,
    ScrollFrame,
    apply_dark_titlebar,
    apply_theme,
    build_logo,
    dpi_scale,
    format_hz,
    format_scale,
    mono_font,
    scaled_geometry,
    ui_font,
)


class ConfigStore:
    """Single unified, auto-saving configuration store for all playback frontends."""

    def __init__(self):
        self.error = ""
        self.on_change = []
        self.on_toast = None

        try:
            policy = Policy(config_path())
        except (ValueError, TypeError, KeyError, OSError, AttributeError) as err:
            policy = Policy(FACTORY_RULES)
            self.error = f"个人规则读取失败：{err}"
        self.doc = copy.deepcopy(policy.document)
        self.saved_rules = policy.source_bytes
        self.personal_models = policy.personal_models
        self.settings = read_settings()
        self.filter_ready, self.filter_note = filter_status()

    def _notify(self, message="已自动保存"):
        for callback in self.on_change:
            callback()
        if self.on_toast and message:
            self.on_toast(message)

    def save_config(self, toast="已自动保存"):
        if self.error:
            messagebox.showerror("无法保存规则", f"{self.error}\n请在设置中打开规则文件，修正后重新读取。")
            return False
        try:
            personal = {**self.doc, "models": self.personal_models}
            raw = (json.dumps(personal, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
            temp = RULES.with_name(f".{RULES.name}.{uuid.uuid4().hex}.tmp")
            try:
                temp.write_bytes(raw)
                Policy(temp)
                if RULES.read_bytes() != self.saved_rules:
                    messagebox.showerror("规则已在外部修改", "请在「处理流程」的菜单中重新读取磁盘配置，再进行本次修改。")
                    return False
                temp.replace(RULES)
                self.saved_rules = raw
            finally:
                temp.unlink(missing_ok=True)
            self._notify(toast)
            return True
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as err:
            messagebox.showerror("配置校验失败", str(err))
            return False

    def update_setting(self, key, value):
        updated = {**self.settings, key: value}
        try:
            atomic_text(SETTINGS_FILE, json.dumps(updated, ensure_ascii=False, indent=2))
        except OSError as err:
            messagebox.showerror("设置保存失败", str(err))
        else:
            self.settings = updated
        self._notify("")

    def set_enabled(self, enabled):
        previous = self.doc.get("enabled", True)
        self.doc["enabled"] = enabled
        if self.save_config(""):
            return True
        self.doc["enabled"] = previous
        return False

    def set_active_pipeline(self, pid):
        previous = self.doc.get("active_pipeline", "auto")
        self.doc["active_pipeline"] = pid or "auto"
        if not self.save_config("执行方式已更新"):
            self.doc["active_pipeline"] = previous

    def reload_config(self):
        try:
            reloaded = Policy(RULES)
            self.doc = copy.deepcopy(reloaded.document)
            self.saved_rules = reloaded.source_bytes
            self.personal_models = reloaded.personal_models
            self.error = ""
            self._notify("已重新读取磁盘配置")
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as err:
            self.error = f"个人规则读取失败：{err}"
            self._notify("")
            messagebox.showerror("重新读取失败", str(err))

    def pipeline_name(self, pid):
        for p in self.doc.get("pipelines", []):
            if p["id"] == pid:
                return p.get("name") or pid
        if pid == "original":
            return "原画直通"
        return MODES.get(pid, pid)


class MetricCard(tk.Frame):
    """Calm Fluent telemetry card for the 4 priority playback metrics."""

    def __init__(self, parent, title, *, numeric=False):
        super().__init__(parent, bg=CARD_BG, padx=16, pady=13,
                         highlightthickness=1, highlightbackground=BORDER)
        self._numeric = numeric
        self.title_lbl = tk.Label(self, text=title, bg=CARD_BG, fg=MUTED, font=ui_font(9), anchor="w")
        self.title_lbl.pack(fill="x")
        self.value_lbl = tk.Label(
            self, text="—", bg=CARD_BG, fg=TEXT, anchor="w", justify="left",
            font=mono_font(16, bold=True) if numeric else ui_font(11, bold=True),
        )
        self.value_lbl.pack(fill="x", pady=(6, 3))
        self.sub_lbl = tk.Label(self, text="", bg=CARD_BG, fg=MUTED, anchor="w",
                                justify="left", font=ui_font(9))
        self.sub_lbl.pack(fill="x")

    def set(self, value, sub="", *, fg=TEXT):
        if (value, fg) != (self.value_lbl.cget("text"), self.value_lbl.cget("fg")):
            self.value_lbl.configure(text=value, fg=fg)
        if sub != self.sub_lbl.cget("text"):
            self.sub_lbl.configure(text=sub)

    def set_title(self, title):
        if title != self.title_lbl.cget("text"):
            self.title_lbl.configure(text=title)

    def set_wrap(self, width):
        if not self._numeric:
            self.value_lbl.configure(wraplength=max(160, width))
        self.sub_lbl.configure(wraplength=max(160, width))


class Window:
    def __init__(self, root, activation):
        self.root = root
        self.closing = False
        self.mpv_snapshot = {}
        self.pot_snapshot = {}
        self.current_page = "home"
        self._poll_counter = 0
        self._toast_after = None

        self.store = ConfigStore()
        self.store.on_toast = self._show_toast
        self.store.on_change.append(self._on_store_changed)

        self.build()
        apply_dark_titlebar(self.root)
        self.tray = TrayIcon(self.raise_window, self.close, activation, icon_path=ASSETS / "assets" / "frelio.ico")
        root.bind("<Unmap>", self._on_unmap, add=True)

        self._refresh_snapshots()
        self.switch_page("home")
        self.root.after(60, self.poll)

    # ── Navigation and content ───────────────────────────────────────────────

    def build(self):
        root = self.root
        root.title("Frelio")
        scaled_geometry(root, 900, 640, 760, 540)
        root.configure(bg=CANVAS_BG)
        root.iconbitmap(default=str(ASSETS / "assets" / "frelio.ico"))
        apply_theme(root)

        root.protocol("WM_DELETE_WINDOW", self.close)

        nav_w = int(round(196 * dpi_scale(root)))
        sidebar = tk.Frame(root, bg=NAV_BG, width=nav_w)
        sidebar.pack(side="left", fill="y")
        sidebar.pack_propagate(False)

        brand = tk.Frame(sidebar, bg=NAV_BG, padx=16, pady=16)
        brand.pack(fill="x")
        build_logo(brand, bg=NAV_BG, size=20).pack(side="left", padx=(2, 10))
        tk.Label(brand, text="Frelio", bg=NAV_BG, fg=TEXT, font=ui_font(11)).pack(side="left")

        self.nav_items = {}
        self.nav_items["home"] = NavItem(sidebar, "⌂", "主页", lambda: self.switch_page("home"))
        self.nav_items["home"].pack(fill="x")

        self.nav_items["pipelines"] = NavItem(sidebar, "✦", "处理流程", lambda: self.switch_page("pipelines"))
        self.nav_items["pipelines"].pack(fill="x")
        self.nav_items["performance"] = NavItem(sidebar, "▥", "性能参考", lambda: self.switch_page("performance"))
        self.nav_items["performance"].pack(fill="x")

        bottom_nav = tk.Frame(sidebar, bg=NAV_BG, pady=8)
        bottom_nav.pack(side="bottom", fill="x")

        self.nav_items["diag"] = NavItem(bottom_nav, "ⓘ", "诊断", lambda: self.switch_page("diag"))
        self.nav_items["diag"].pack(fill="x")

        self.nav_items["settings"] = NavItem(bottom_nav, "⚙", "设置", lambda: self.switch_page("settings"))
        self.nav_items["settings"].pack(fill="x")

        tk.Frame(root, bg="#181818", width=1).pack(side="left", fill="y")

        self.canvas_host = tk.Frame(root, bg=CANVAS_BG, padx=28, pady=20)
        self.canvas_host.pack(side="left", fill="both", expand=True)

        self.toast_lbl = tk.Label(self.canvas_host, text="", bg=CANVAS_BG, fg=ACCENT, font=ui_font(9))

        self.pages = {
            "home": self._build_home_page(self.canvas_host),
            "pipelines": PipelinesPage(self.canvas_host, self.store),
            "performance": None,
            "diag": self._build_diag_page(self.canvas_host),
            "settings": self._build_settings_page(self.canvas_host),
        }
        self.canvas_host.rowconfigure(0, weight=1)
        self.canvas_host.columnconfigure(0, weight=1)

    # ── Page 1: 主页 (Unified Auto-Active + Live Filter Telemetry) ───────────

    def _build_home_page(self, parent):
        page = tk.Frame(parent, bg=CANVAS_BG)

        head = tk.Frame(page, bg=CANVAS_BG)
        head.pack(fill="x", pady=(0, 14))
        tk.Label(head, text="主页", bg=CANVAS_BG, fg=TEXT, font=ui_font(20, bold=True)).pack(side="left")
        self.home_ready_lbl = tk.Label(head, text="", bg=CANVAS_BG, fg=SUCCESS, font=ui_font(9))
        self.home_ready_lbl.pack(side="right", pady=(6, 0))

        ctrl_card = tk.Frame(page, bg=CARD_BG, highlightthickness=1, highlightbackground=BORDER)
        ctrl_card.pack(fill="x", pady=(0, 18))

        row1 = tk.Frame(ctrl_card, bg=CARD_BG, padx=16, pady=13)
        row1.pack(fill="x")
        self.master_toggle = FluentToggle(
            row1,
            value=self.store.doc.get("enabled", True),
            command=self.store.set_enabled,
            text_on="已开启",
            text_off="已关闭",
            bg=CARD_BG,
        )
        self.master_toggle.pack(side="right", padx=(12, 0))
        r1_text = tk.Frame(row1, bg=CARD_BG)
        r1_text.pack(side="left", fill="x", expand=True)
        tk.Label(r1_text, text="视频增强", bg=CARD_BG, fg=TEXT, font=ui_font(10), anchor="w").pack(fill="x")

        tk.Frame(ctrl_card, bg=DIVIDER, height=1).pack(fill="x")

        row2 = tk.Frame(ctrl_card, bg=CARD_BG, padx=16, pady=13)
        row2.pack(fill="x")
        self.home_mode_combo = ttk.Combobox(row2, state="readonly", width=22, style="Fluent.TCombobox")
        self.home_mode_combo.pack(side="right", padx=(12, 0))
        self.home_mode_combo.bind("<<ComboboxSelected>>", self._on_home_mode_selected)
        r2_text = tk.Frame(row2, bg=CARD_BG)
        r2_text.pack(side="left", fill="x", expand=True)
        tk.Label(r2_text, text="播放流程", bg=CARD_BG, fg=TEXT, font=ui_font(10), anchor="w").pack(fill="x")

        self.filter_warn = tk.Frame(page, bg=WARN_SOFT, padx=14, pady=10,
                                    highlightthickness=1, highlightbackground=WARN_BORDER)
        FluentButton(self.filter_warn, "注册滤镜", self._change_filter_registration,
                     variant="standard", font_size=9, padx=11, pady=4).pack(side="right", padx=(12, 0))
        self.filter_warn_lbl = tk.Label(self.filter_warn, text="", bg=WARN_SOFT, fg=WARN,
                                        font=ui_font(9), anchor="w")
        self.filter_warn_lbl.pack(side="left", fill="x", expand=True)

        self.st_head = tk.Frame(page, bg=CANVAS_BG)
        self.st_head.pack(fill="x", pady=(0, 10))
        tk.Label(self.st_head, text="播放状态", bg=CANVAS_BG, fg=TEXT, font=ui_font(12, bold=True)).pack(side="left")
        self.home_source_note = tk.Label(self.st_head, text="",
                                         bg=CANVAS_BG, fg=DIM, font=ui_font(9))
        self.home_source_note.pack(side="right", pady=(2, 0))

        self.home_idle = tk.Frame(page, bg=CARD_BG, padx=16, pady=17,
                                  highlightthickness=1, highlightbackground=BORDER)
        tk.Label(self.home_idle, text="等待播放", bg=CARD_BG, fg=TEXT, font=ui_font(11, bold=True)).pack(anchor="w")
        tk.Label(self.home_idle, text="请在播放器中打开视频。",
                 bg=CARD_BG, fg=MUTED, font=ui_font(9)).pack(anchor="w", pady=(4, 0))
        self.home_idle.pack(fill="x")

        self.kpi_grid = tk.Frame(page, bg=CANVAS_BG)
        self.kpi_grid.columnconfigure(0, weight=1, uniform="home_kpi")
        self.kpi_grid.columnconfigure(1, weight=1, uniform="home_kpi")

        self.card_res = MetricCard(self.kpi_grid, "输出分辨率", numeric=True)
        self.card_res.grid(row=0, column=0, sticky="nsew", padx=(0, 6), pady=(0, 10))

        self.card_fps = MetricCard(self.kpi_grid, "输出帧率", numeric=True)
        self.card_fps.grid(row=0, column=1, sticky="nsew", padx=(6, 0), pady=(0, 10))

        self.card_rule = MetricCard(self.kpi_grid, "当前流程", numeric=False)
        self.card_rule.grid(row=1, column=0, sticky="nsew", padx=(0, 6), pady=(0, 10))

        self.card_backend = MetricCard(self.kpi_grid, "处理方式", numeric=False)
        self.card_backend.grid(row=1, column=1, sticky="nsew", padx=(6, 0), pady=(0, 10))

        self.kpi_grid.bind("<Configure>", self._reflow_home_cards)

        self.home_chain_lbl = tk.Label(
            page, text="", bg=CANVAS_BG, fg=MUTED, font=ui_font(9), anchor="w", justify="left"
        )
        page.bind("<Configure>", lambda e: self.home_chain_lbl.configure(wraplength=max(260, e.width - 10)))
        return page

    def _show_playback_state(self, player):
        if player != self.home_source_note.cget("text"):
            self.home_source_note.configure(text=player)
        if player and not self.kpi_grid.winfo_manager():
            self.home_idle.pack_forget()
            self.kpi_grid.pack(fill="x")
            self.home_chain_lbl.pack(fill="x", pady=(2, 0))
        elif not player and not self.home_idle.winfo_manager():
            self.kpi_grid.pack_forget()
            self.home_chain_lbl.pack_forget()
            self.home_idle.pack(fill="x")

    def _reflow_home_cards(self, event):
        w = max(160, (event.width - 12) // 2 - 34)
        for card in (self.card_res, self.card_fps, self.card_rule, self.card_backend):
            card.set_wrap(w)

    def _on_home_mode_selected(self, _=None):
        idx = self.home_mode_combo.current()
        if 0 <= idx < len(self._home_mode_keys):
            self.store.set_active_pipeline(self._home_mode_keys[idx])

    def _render_home(self):
        enabled = self.store.doc.get("enabled", True)
        self.master_toggle.set(enabled)
        ready = self.store.filter_ready
        note = self.store.filter_note
        if self.mpv_snapshot.get("running"):
            self.filter_warn.pack_forget()
            self.home_ready_lbl.configure(text="● mpv 已连接", fg=SUCCESS)
        elif not ready:
            self.home_ready_lbl.configure(text="▲ PotPlayer 滤镜未就绪", fg=WARN)
            self.filter_warn_lbl.configure(text=note)
            if not self.filter_warn.winfo_manager():
                self.filter_warn.pack(fill="x", pady=(0, 14), before=self.st_head)
        else:
            self.filter_warn.pack_forget()
            self.home_ready_lbl.configure(text="● PotPlayer 滤镜已就绪", fg=SUCCESS)
        if self.store.error:
            self.home_ready_lbl.configure(text="▲ 个人规则读取失败，详见诊断", fg=WARN)

        pipes = self.store.doc.get("pipelines", [])
        self._home_mode_keys = ["auto", "original"] + [p["id"] for p in pipes]
        labels = ("自动匹配", "原画", *(p.get("name") or p["id"] for p in pipes))
        if self.home_mode_combo.cget("values") != labels:
            self.home_mode_combo.configure(values=labels)
        active = self.store.doc.get("active_pipeline") or "auto"
        if active not in self._home_mode_keys:
            active = "auto"
        selection = self._home_mode_keys.index(active)
        if self.home_mode_combo.current() != selection:
            self.home_mode_combo.current(selection)

        if self.mpv_snapshot.get("running") and (
            not self.pot_snapshot.get("running")
            or self.mpv_snapshot["updated_at"] > self.pot_snapshot["updated_at"]
        ):
            self._render_playback("mpv", self.mpv_snapshot)
        else:
            self._render_playback("PotPlayer", self.pot_snapshot)

    def _render_playback(self, player, snap):
        if not snap.get("available") or not snap.get("running"):
            self._show_playback_state("")
            return

        self._show_playback_state(player)
        inp = snap.get("input") or {}
        state = snap.get("output_state", "ready")
        target = state == "target"
        out = (snap.get("output") or {}) if state != "unconfirmed" else {}
        self.card_res.set_title("目标分辨率" if target else "滤镜分辨率")
        self.card_fps.set_title("目标帧率" if target else "滤镜帧率")
        out_w, out_h = out.get("width"), out.get("height")
        in_w, in_h = inp.get("width"), inp.get("height")
        source_size = f"源视频 {in_w}×{in_h}" if in_w and in_h else ""
        if out_w and out_h:
            scale = format_scale(in_w, in_h, out_w, out_h)
            upscaled = bool(in_w and out_w > in_w)
            sub = f"{source_size} · {scale}" if source_size and scale else source_size
            self.card_res.set(f"{out_w} × {out_h}", sub, fg=WARN if target else ACCENT if upscaled else TEXT)
        else:
            self.card_res.set("—", source_size or "等待滤镜输出尺寸", fg=DIM)

        out_fps = out.get("fps") or 0.0
        in_fps = inp.get("fps") or 0.0
        if out_fps > 0:
            ratio = out_fps / in_fps if in_fps > 0 else 1.0
            interp = ratio > 1.02
            ratio_txt = f"{int(round(ratio))}× 插帧" if (interp and abs(ratio - round(ratio)) < 0.05) else (
                f"{ratio:.2f}×" if interp else "原帧率"
            )
            sub_fps = f"源 {in_fps:.2f} fps · {ratio_txt} · {format_hz(snap.get('refresh'))}"
            self.card_fps.set(f"{out_fps:.2f} fps", sub_fps, fg=WARN if target else ACCENT if interp else TEXT)
        else:
            self.card_fps.set("—", f"源 {in_fps:.2f} fps" if in_fps else "等待滤镜输出帧率", fg=DIM)

        prof_name = self.store.pipeline_name(snap.get("profile", ""))
        self.card_rule.set(prof_name, snap["rule"], fg=MUTED if snap.get("pass_through") else TEXT)

        tone_color = {"accent": SUCCESS, "cyan": ACCENT, "amber": WARN, "rose": DANGER, "muted": MUTED}.get(
            snap.get("backend_tone"), TEXT
        )
        self.card_backend.set(snap["backend_summary"], snap.get("error") or snap.get("gpu", ""), fg=tone_color)

        stages = snap.get("stages") or []
        chain_str = "  →  ".join(s.get("display_title", s.get("node", "")) for s in stages)
        self.home_chain_lbl.configure(text=chain_str)

    # ── Page 3: 诊断 ─────────────────────────────────────────────────────────

    def _build_diag_page(self, parent):
        page = tk.Frame(parent, bg=CANVAS_BG)
        head = tk.Frame(page, bg=CANVAS_BG)
        head.pack(fill="x", pady=(0, 12))
        tk.Label(head, text="诊断", bg=CANVAS_BG, fg=TEXT, font=ui_font(20, bold=True)).pack(side="left")

        FluentButton(head, "打开数据目录", lambda: os.startfile(DATA),
                     variant="standard", font_size=9, padx=11, pady=5).pack(side="right")
        FluentButton(head, "复制", self._copy_diag, variant="standard",
                     font_size=9, padx=11, pady=5).pack(side="right", padx=(0, 8))

        self.diag_text = tk.Text(
            page, bg=INPUT_BG, fg=TEXT, insertbackground=ACCENT, relief="flat", wrap="word",
            highlightthickness=1, highlightbackground=BORDER, padx=14, pady=12, font=mono_font(9),
        )
        self.diag_text.pack(fill="both", expand=True)
        return page

    def _render_diag(self):
        self.diag_text.configure(state="normal")
        self.diag_text.delete("1.0", "end")
        snap = read_potplayer_snapshot()
        devices = "、".join(f"#{device.ordinal} {device.name}" for device in cuda_devices())
        blocks = [
            f"外部滤镜状态：{snap.get('filter_note')}（就绪：{snap.get('filter_ready')}）",
            f"本机可见 CUDA 设备：{devices or '未检测到'}",
            f"RIFE / AnimeJaNai：{backend_issue('animejanai') or '显卡和运行库就绪'}",
            f"NVIDIA VFG：{backend_issue('vfg') or '显卡和运行库就绪'}",
            f"统一配置文件：{RULES}",
            *([self.store.error] if self.store.error else []),
            *([snap["error"]] if snap.get("error") else []),
            "",
            "=== PotPlayer 原生 CUDA 日志 ===",
            snap.get("libaji_log") or "暂无原生内核日志。",
            "",
            "=== Frelio 滤镜状态快照 (data/potplayer/status.json) ===",
            json.dumps(snap.get("raw_status") or {}, indent=2, ensure_ascii=False),
        ]
        if snap := read_mpv_snapshot():
            blocks += [
                "",
                "=== mpv 原生 CUDA 日志 ===",
                snap["error"],
                snap["native_stats"].strip() or "暂无原生内核日志。",
                json.dumps(snap["raw_status"], indent=2, ensure_ascii=False),
            ]
        self.diag_text.insert("1.0", "\n".join(blocks))
        self.diag_text.configure(state="disabled")

    def _copy_diag(self):
        self.root.clipboard_clear()
        self.root.clipboard_append(self.diag_text.get("1.0", "end"))
        self._show_toast("已复制诊断信息")

    # ── Page 4: 设置 ─────────────────────────────────────────────────────────

    def _build_settings_page(self, parent):
        page = tk.Frame(parent, bg=CANVAS_BG)
        tk.Label(page, text="设置", bg=CANVAS_BG, fg=TEXT, font=ui_font(20, bold=True)).pack(
            anchor="w", pady=(0, 14)
        )
        self.settings_scroll = ScrollFrame(page, bg=CANVAS_BG)
        self.settings_scroll.pack(fill="both", expand=True)
        self._build_settings_controls(self.settings_scroll.inner)
        self._render_settings()
        return page

    def _settings_row(self, card, title, subtitle, control_builder, *, first=False):
        if not first:
            tk.Frame(card, bg=DIVIDER, height=1).pack(fill="x")
        row = tk.Frame(card, bg=CARD_BG, padx=16, pady=12)
        row.pack(fill="x")
        ctrl = control_builder(row)
        ctrl.pack(side="right", padx=(14, 0))
        left = tk.Frame(row, bg=CARD_BG)
        left.pack(side="left", fill="x", expand=True)
        tk.Label(left, text=title, bg=CARD_BG, fg=TEXT, font=ui_font(10), anchor="w").pack(fill="x")
        if subtitle:
            label = tk.Label(left, text=subtitle, bg=CARD_BG, fg=MUTED, font=ui_font(9), anchor="w")
            label.pack(fill="x", pady=(2, 0))
            return label

    def _installed_models(self, kind, exclude=()):
        models = self.store.doc.get("models", {}).get(kind, {})
        entries = {}
        for key, model in models.items():
            if key in exclude:
                continue
            try:
                f = model_path(kind, registered_filename(kind, model))
            except (KeyError, ValueError, TypeError):
                continue
            if f.is_file():
                entries[key] = model.get("label", key)
        return entries

    def _build_settings_controls(self, container):
        self._setting_boxes = {}
        self._setting_choices = {}
        tk.Label(container, text="PotPlayer 增强支持", bg=CANVAS_BG, fg=TEXT,
                 font=ui_font(11, bold=True)).pack(anchor="w", pady=(0, 8))
        hardware = tk.Frame(container, bg=CARD_BG, highlightthickness=1, highlightbackground=BORDER)
        hardware.pack(fill="x", pady=(0, 16))
        self._gpu_label = tk.Label(hardware, bg=CARD_BG, fg=TEXT, anchor="w", font=ui_font(10, bold=True),
                                   padx=16, pady=10)
        self._gpu_label.pack(fill="x")
        self._hardware_labels = {}
        for kind, title in (("animejanai", "RIFE / AnimeJaNai"), ("vfg", "NVIDIA VFG")):
            def label_for(parent, kind=kind):
                label = tk.Label(parent, bg=CARD_BG, font=ui_font(9), anchor="e")
                self._hardware_labels[kind] = label
                return label
            self._settings_row(hardware, title, "", label_for)

        tk.Label(container, text="模型与播放", bg=CANVAS_BG, fg=TEXT,
                 font=ui_font(11, bold=True)).pack(anchor="w", pady=(0, 8))
        c1 = tk.Frame(container, bg=CARD_BG, highlightthickness=1, highlightbackground=BORDER)
        c1.pack(fill="x", pady=(0, 16))

        def make_combo(parent, setting_key):
            box = ttk.Combobox(parent, state="readonly", width=26, style="Fluent.TCombobox")
            self._setting_boxes[setting_key] = box

            def save(_):
                idx = box.current()
                if idx >= 0:
                    self.store.update_setting(setting_key, self._setting_choices[setting_key][idx])

            box.bind("<<ComboboxSelected>>", save)
            return box

        self._settings_row(
            c1, "新建插帧节点的模型", "",
            lambda p: make_combo(p, "rife"), first=True,
        )
        self._settings_row(
            c1, "自动超分的 HD 模型", "",
            lambda p: make_combo(p, "upscale"),
        )
        def make_startup_toggle(parent):
            self._startup_toggle = FluentToggle(
                parent, value=starts_with_windows(), command=self._set_startup, bg=CARD_BG,
            )
            return self._startup_toggle

        self._settings_row(
            c1, "登录 Windows 时启动", "启动后收起到托盘",
            make_startup_toggle,
        )

        tk.Label(container, text="外部滤镜与文件", bg=CANVAS_BG, fg=TEXT,
                 font=ui_font(11, bold=True)).pack(anchor="w", pady=(0, 8))
        c2 = tk.Frame(container, bg=CARD_BG, highlightthickness=1, highlightbackground=BORDER)
        c2.pack(fill="x", pady=(0, 8))

        def filter_buttons(parent):
            actions = tk.Frame(parent, bg=CARD_BG)
            FluentButton(actions, "注册", self._change_filter_registration,
                         variant="standard", font_size=9, padx=12, pady=5).pack(side="left")
            FluentButton(actions, "注销", lambda: self._change_filter_registration(unregister=True),
                         variant="standard", font_size=9, padx=12, pady=5).pack(side="left", padx=(8, 0))
            return actions

        self._filter_status_label = self._settings_row(
            c2, "Frelio 滤镜", self.store.filter_note,
            filter_buttons, first=True,
        )
        self._settings_row(
            c2, "mpv-AnimeJaNai", "将脚本配置加入 mpv.conf",
            lambda p: FluentButton(p, "复制配置", self._copy_mpv_config,
                                   variant="standard", font_size=9, padx=12, pady=5),
        )
        self._settings_row(
            c2, "统一流程配置", str(RULES),
            lambda p: FluentButton(p, "打开文件", lambda: os.startfile(RULES),
                                   variant="standard", font_size=9, padx=12, pady=5),
        )
        self._settings_row(
            c2, "个人数据", "升级时将 userdata 文件夹复制到新解压的 Frelio 目录",
            lambda p: FluentButton(p, "打开目录", lambda: os.startfile(USERDATA),
                                   variant="standard", font_size=9, padx=12, pady=5),
        )

    def _copy_mpv_config(self):
        script = (ROOT / "mpv" / "frelio.lua").as_posix()
        self.root.clipboard_clear()
        self.root.clipboard_append(f'script="{script}"')
        self._show_toast("已复制脚本配置")

    def _change_filter_registration(self, *, unregister=False):
        action = "注销" if unregister else "注册"
        try:
            if change_system_filter_registration(self.root.winfo_id(), unregister=unregister):
                self._show_toast(f"等待 Windows 确认滤镜{action}")
        except OSError as error:
            messagebox.showerror(f"无法{action} Frelio 滤镜", str(error), parent=self.root)

    def _render_settings(self):
        choices = {
            "rife": self._installed_models("rife"),
            "upscale": self._installed_models("upscale", exclude={"sd"}),
        }
        for key, box in self._setting_boxes.items():
            entries = choices[key]
            keys = list(entries)
            self._setting_choices[key] = keys
            labels = tuple(entries.values())
            if box.cget("values") != labels:
                box.configure(values=labels)
            selected = self.store.settings.get(key, DEFAULTS[key])
            value = entries.get(selected)
            if value is None:
                model = self.store.doc["models"][key].get(selected, {})
                value = f"{model.get('label', selected)}（未安装）"
            if box.get() != value:
                box.set(value)

        self._startup_toggle.set(starts_with_windows())
        self._filter_status_label.configure(text=self.store.filter_note)

    def _render_hardware(self):
        devices = cuda_devices()
        self._gpu_label.configure(text="\n".join(device.name for device in devices) or "未检测到 NVIDIA CUDA 设备",
                                  justify="left")
        for kind, label in self._hardware_labels.items():
            issue = backend_issue(kind)
            ready = cuda_device(kind).name if not issue and len(devices) > 1 else "显卡和运行库就绪"
            label.configure(text=issue or ready, fg=WARN if issue else SUCCESS)

    def _set_startup(self, enabled):
        try:
            set_startup(enabled)
        except OSError as error:
            messagebox.showerror("无法更新开机启动", str(error), parent=self.root)
            return False
        return True

    # ── Navigation & Polling ─────────────────────────────────────────────────

    def switch_page(self, page_key):
        if page_key not in self.pages:
            return
        if self.pages[page_key] is None:
            self.pages[page_key] = PerformancePage(self.canvas_host)
        previous = self.current_page
        self.current_page = page_key
        for k, item in self.nav_items.items():
            item.set_selected(k == page_key)
        self._refresh_current_page()
        page = self.pages[page_key]
        page.grid(row=0, column=0, sticky="nsew")
        page.tkraise()
        if previous != page_key:
            self.pages[previous].grid_remove()
        self.toast_lbl.lift()

    def _on_store_changed(self):
        self._refresh_current_page()

    def _refresh_current_page(self):
        if self.current_page == "home":
            self._render_home()
        elif self.current_page == "pipelines":
            self.pages["pipelines"].refresh()
        elif self.current_page == "diag":
            self._render_diag()
        elif self.current_page == "settings":
            self._render_settings()
            self._render_hardware()

    def _show_toast(self, message):
        if self._toast_after:
            self.root.after_cancel(self._toast_after)
        self.toast_lbl.configure(text=f"✓ {message}")
        self.toast_lbl.place(relx=1.0, y=6, anchor="ne")
        self.toast_lbl.lift()
        self._toast_after = self.root.after(1800, self.toast_lbl.place_forget)

    def raise_window(self):
        if self.closing:
            return
        self.tray.remove()
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def _on_unmap(self, event):
        if event.widget == self.root and self.root.state() == "iconic":
            self.root.after_idle(self._hide_minimized)

    def _hide_minimized(self):
        if self.root.state() == "iconic":
            self.hide_to_tray()

    def hide_to_tray(self, retries=0):
        if self.closing:
            return
        if self.tray.add():
            if self.root.state() != "withdrawn":
                self.root.withdraw()
        elif retries and self.root.state() == "withdrawn":
            self.root.after(250, self.hide_to_tray, retries - 1)
        elif self.root.state() == "withdrawn":
            self.root.deiconify()

    def _refresh_snapshots(self):
        self.pot_snapshot = read_potplayer_snapshot()
        self.mpv_snapshot = read_mpv_snapshot()
        self.store.filter_ready = self.pot_snapshot.get("filter_ready", self.store.filter_ready)
        self.store.filter_note = self.pot_snapshot.get("filter_note", self.store.filter_note)

    def poll(self):
        if self.closing:
            return
        self.tray.dispatch()
        if self.closing:
            return
        visible = self.root.state() != "withdrawn"
        if visible and self.current_page in {"home", "settings"}:
            self._poll_counter += 1
            if self._poll_counter >= 12:
                self._poll_counter = 0
                if self.current_page == "home":
                    self._refresh_snapshots()
                    self._render_home()
                else:
                    self.store.filter_ready, note = filter_status()
                    if note != self.store.filter_note:
                        self.store.filter_note = note
                        self._filter_status_label.configure(text=note)
        else:
            self._poll_counter = 12  # Refresh as soon as the playback view returns.
        self.root.after(60 if visible else 200, self.poll)

    def close(self):
        if self.closing:
            return
        self.closing = True
        self.tray.close()
        self.root.destroy()


def main():
    parser = argparse.ArgumentParser(prog="Frelio")
    parser.add_argument("--tray", action="store_true")
    parser.add_argument("--mpv-plan", nargs=5, metavar=("SESSION", "WIDTH", "HEIGHT", "FPS", "HZ"),
                        help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.mpv_plan:
        from mpv_direct import write_plan

        write_plan(*args.mpv_plan)
        return
    instance = DesktopInstance(ROOT)
    try:
        if instance.exists:
            if not args.tray:
                instance.activate()
            return
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        root = tk.Tk()
        if args.tray:
            root.withdraw()
        window = Window(root, instance.activate_message)
        if args.tray:
            root.after_idle(window.hide_to_tray, 16)
        root.mainloop()
    finally:
        instance.close()


if __name__ == "__main__":
    main()
