"""Frelio — Unified Magpie-style Fluent Dark configuration studio (frontend-agnostic)."""

import argparse
import copy
import ctypes
import json
import os
from pathlib import Path
from queue import Empty
import tkinter as tk
from tkinter import messagebox, ttk

from controller import Controller, OPTIONS, RULES
from engine import ASSETS, DATA, MODELS, RIFE, ROOT, atomic_text
from pipeline_editor import PipelinesPage
from policy import DEFAULTS, MODES, Policy, rife_filename
from potplayer.setup import change_system_filter_registration, filter_status
from potplayer.telemetry import STATE_DIR as POTPLAYER_STATE_DIR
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

    def __init__(self, args):
        self.args = args
        self.error = ""
        self.on_change = []
        self.on_toast = None

        DATA.mkdir(exist_ok=True)
        if not RULES.exists():
            atomic_text(RULES, (ASSETS / "rules.json").read_text(encoding="utf-8"))
        try:
            self.policy = Policy(RULES)
        except (ValueError, TypeError, KeyError, OSError, AttributeError) as err:
            self.policy = Policy(ASSETS / "rules.json")
            self.error = f"自定义配置读取失败，已回退内置模板：{err}"
        self.doc = copy.deepcopy(self.policy.document)

        self.settings = dict(DEFAULTS)
        try:
            saved = json.loads(OPTIONS.read_text(encoding="utf-8"))
            for key, default in DEFAULTS.items():
                if key in saved and type(saved[key]) is type(default):
                    self.settings[key] = saved[key]
            if type(saved.get("screen")) is int and 0 <= saved["screen"] <= 32:
                self.settings["screen"] = saved["screen"]
        except (ValueError, TypeError, OSError):
            pass
        self.settings["volume"] = min(100, max(0, self.settings["volume"]))

        self.filter_ready, self.filter_note = filter_status()

        self.controller = Controller(self.policy, self.settings, args)

    def _notify(self, message="已自动保存"):
        for callback in self.on_change:
            callback()
        if self.on_toast and message:
            self.on_toast(message)

    def save_config(self, toast="已自动保存"):
        try:
            raw = json.dumps(self.doc, ensure_ascii=False, indent=2) + "\n"
            temp = RULES.with_name(f".{RULES.name}.validate.tmp")
            try:
                temp.write_text(raw, encoding="utf-8")
                validated = Policy(temp)
            finally:
                temp.unlink(missing_ok=True)
            atomic_text(RULES, raw)
            self.policy = validated
            self.error = ""
            self.controller.send("settings", validated, dict(self.settings))
            self._notify(toast)
            return True
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as err:
            messagebox.showerror("配置校验失败", str(err))
            return False

    def update_setting(self, key, value, *, apply_live=False):
        self.settings[key] = value
        if apply_live:
            self.controller.send("settings", self.policy, dict(self.settings))
        else:
            self.controller.send("prefs", {key: value})
        self._notify("")

    def set_enabled(self, enabled):
        previous = self.doc.get("enabled", True)
        self.doc["enabled"] = enabled
        if self.save_config(""):
            return True
        self.doc["enabled"] = previous
        return False

    def set_active_pipeline(self, pid):
        self.doc["active_pipeline"] = pid or "auto"
        self.save_config("执行方式已更新")

    def reload_config(self):
        try:
            reloaded = Policy(RULES)
            self.policy = reloaded
            self.doc = copy.deepcopy(reloaded.document)
            self.error = ""
            self.controller.send("settings", reloaded, dict(self.settings))
            self._notify("已重新读取磁盘配置")
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as err:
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

    def set_wrap(self, width):
        if not self._numeric:
            self.value_lbl.configure(wraplength=max(160, width))
        self.sub_lbl.configure(wraplength=max(160, width))


class Window:
    def __init__(self, root, args, activation=0):
        self.root = root
        self.args = args
        self.closing = False
        self.latest_mpv = {}
        self.pot_snapshot = {}
        self.current_page = "home"
        self._poll_counter = 0
        self._toast_after = None

        self.store = ConfigStore(args)
        self.store.on_toast = self._show_toast
        self.store.on_change.append(self._on_store_changed)

        self.build()
        apply_dark_titlebar(self.root)
        self.tray = TrayIcon(self.raise_window, self.close, activation, icon_path=ASSETS / "assets" / "frelio.ico")
        root.bind("<Unmap>", self._on_unmap, add=True)

        if args.report_session:
            self.seek = tk.Canvas(self.root, width=200, height=16, bg=CANVAS_BG, highlightthickness=0)
            self.seek.place(x=-400, y=-400)
            root.update_idletasks()
            args.seek_hwnd = self.seek.winfo_id()

        self._refresh_pot_snapshot()
        self.switch_page("home")
        self.root.after(60, self.poll)
        if args.video is not None:
            self.root.after(0, self.store.controller.send, "open", args.video, args.start)

    # ── Magpie 4-Item Left Navigation + Content Canvas ───────────────────────

    def build(self):
        root = self.root
        root.title("Frelio")
        scaled_geometry(root, 900, 640, 760, 540)
        root.configure(bg=CANVAS_BG)
        root.iconbitmap(default=str(ASSETS / "assets" / "frelio.ico"))
        apply_theme(root)

        root.protocol("WM_DELETE_WINDOW", self.close)
        root.bind("<F10>", lambda _: self.raise_window())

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
        if not ready:
            self.home_ready_lbl.configure(text="▲ 滤镜未就绪", fg=WARN)
            self.filter_warn_lbl.configure(text=note)
            if not self.filter_warn.winfo_manager():
                self.filter_warn.pack(fill="x", pady=(0, 14), before=self.st_head)
        else:
            self.filter_warn.pack_forget()
            self.home_ready_lbl.configure(text="● 滤镜已就绪", fg=SUCCESS)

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

        # Live mpv takes precedence over the external filter.
        if self.latest_mpv.get("loaded"):
            self._render_home_mpv()
        else:
            self._render_home_filter_data()

    def _render_home_filter_data(self):
        snap = self.pot_snapshot
        if not snap.get("available") or not snap.get("running"):
            self._show_playback_state("")
            return

        self._show_playback_state("PotPlayer")
        inp = snap.get("input") or {}
        out = snap.get("output") or {}
        out_w, out_h = out.get("width"), out.get("height")
        in_w, in_h = inp.get("width"), inp.get("height")
        if out_w and out_h:
            scale = format_scale(in_w, in_h, out_w, out_h)
            upscaled = bool(in_w and out_w > in_w)
            sub = f"源视频 {in_w}×{in_h} · {scale}" if (in_w and scale) else ""
            self.card_res.set(f"{out_w} × {out_h}", sub, fg=ACCENT if upscaled else TEXT)
        else:
            self.card_res.set("—", "未获取到滤镜输出尺寸", fg=DIM)

        out_fps = out.get("fps") or 0.0
        in_fps = inp.get("fps") or 0.0
        if out_fps > 0:
            ratio = out_fps / in_fps if in_fps > 0 else 1.0
            interp = ratio > 1.02
            ratio_txt = f"{int(round(ratio))}× 插帧" if (interp and abs(ratio - round(ratio)) < 0.05) else (
                f"{ratio:.2f}×" if interp else "原帧率"
            )
            sub_fps = f"源 {in_fps:.2f} fps · {ratio_txt} · {format_hz(snap.get('refresh'))}"
            self.card_fps.set(f"{out_fps:.2f} fps", sub_fps, fg=ACCENT if interp else TEXT)
        else:
            self.card_fps.set("—", "未获取到滤镜输出帧率", fg=DIM)

        prof_name = self.store.pipeline_name(snap.get("profile", ""))
        self.card_rule.set(prof_name, snap["rule"], fg=MUTED if snap.get("pass_through") else TEXT)

        tone_color = {"accent": SUCCESS, "cyan": ACCENT, "amber": WARN, "rose": DANGER, "muted": MUTED}.get(
            snap.get("backend_tone"), TEXT
        )
        self.card_backend.set(snap["backend_summary"], snap.get("error") or snap.get("gpu", ""), fg=tone_color)

        stages = snap.get("stages") or []
        chain_str = "  →  ".join(s.get("display_title", s.get("node", "")) for s in stages)
        self.home_chain_lbl.configure(text=chain_str)

    def _render_home_mpv(self):
        self._show_playback_state("mpv")
        st = self.latest_mpv
        p = st.get("playback") or {}
        src = st.get("source")
        plan = st.get("plan")
        out_p = p.get("video-out-params") or {}
        out_w, out_h = out_p.get("w"), out_p.get("h")
        if out_w and out_h:
            scale = format_scale(src.width, src.height, out_w, out_h) if src else ""
            self.card_res.set(
                f"{out_w} × {out_h}",
                f"源 {src.width}×{src.height} → {scale}" if src else "输出尺寸",
                fg=ACCENT if (src and out_w > src.width) else TEXT,
            )
        else:
            self.card_res.set("—", "等待输出帧", fg=DIM)

        fps = p.get("estimated-vf-fps")
        if fps:
            ratio_f = float(plan.ratio) if plan else 1.0
            sub = f"源 {src.fps:.2f} fps · {format_hz(src.refresh)}" if src else ""
            self.card_fps.set(f"{fps:.2f} fps", sub, fg=ACCENT if ratio_f > 1.02 else TEXT)
        else:
            self.card_fps.set("—", "等待采样", fg=DIM)

        if plan:
            self.card_rule.set(self.store.pipeline_name(plan.profile), plan.reason, fg=TEXT)
        else:
            self.card_rule.set("—", "", fg=DIM)

        backends = set(st.get("backends") or ())
        if st.get("failed"):
            self.card_backend.set("增强失败", "可在诊断页查看详情", fg=DANGER)
        elif not (plan and plan.stages):
            self.card_backend.set("原画直通", fg=MUTED)
        elif backends == {"cuda-native"}:
            self.card_backend.set("CUDA 原生", fg=SUCCESS)
        elif "inactive" in backends:
            self.card_backend.set("原生 CUDA 不可用", fg=WARN)
        else:
            self.card_backend.set("正在确认处理方式", fg=WARN)

        chain_str = " > ".join(s.label for s in plan.stages) if (plan and plan.stages) else "未生效（原画直通）"
        drops = p.get("frame-drop-count")
        av = p.get("avsync")
        av_txt = f"{av * 1000:+.1f} ms" if av is not None else "—"
        self.home_chain_lbl.configure(
            text=f"处理链：{chain_str}   ·   掉帧 {drops if drops is not None else '—'}   ·   音画差 {av_txt}"
        )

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
        blocks = [
            f"外部滤镜状态：{snap.get('filter_note')}（就绪：{snap.get('filter_ready')}）",
            f"统一配置文件：{RULES}",
            "",
            "=== PotPlayer 原生 CUDA 日志 ===",
            snap.get("libaji_log") or "暂无原生内核日志。",
            "",
            "=== Frelio 滤镜状态快照 (data/potplayer/status.json) ===",
            json.dumps(snap.get("raw_status") or {}, indent=2, ensure_ascii=False),
        ]
        if self.latest_mpv.get("loaded") or self.latest_mpv.get("stats") or self.latest_mpv.get("warning"):
            st = self.latest_mpv
            props = {k: v for k, v in (st.get("playback") or {}).items() if k != "video-out-params"}
            blocks += [
                "",
                "=== 活跃原生会话统计 ===",
                st.get("warning") or "",
                (st.get("stats") or "").strip(),
                json.dumps(props, indent=2, ensure_ascii=False),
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
                f = (RIFE / rife_filename(int(model["code"]))) if kind == "rife" else (MODELS / model["file"])
            except (KeyError, ValueError, TypeError):
                continue
            if f.is_file():
                entries[key] = model.get("label", key)
        return entries or {k: m.get("label", k) for k, m in models.items() if k not in exclude}

    def _build_settings_controls(self, container):
        self._setting_boxes = {}
        self._setting_choices = {}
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
                    self.store.update_setting(setting_key, self._setting_choices[setting_key][idx], apply_live=True)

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
        self._settings_row(
            c1, "显示同步", "",
            lambda p: make_combo(p, "sync"),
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

        self._settings_row(
            c2, "Frelio 滤镜", "注册后，在 PotPlayer 中添加 Frelio VapourSynth Filter",
            filter_buttons, first=True,
        )
        self._settings_row(
            c2, "统一流程配置", str(RULES),
            lambda p: FluentButton(p, "打开文件", lambda: os.startfile(RULES),
                                   variant="standard", font_size=9, padx=12, pady=5),
        )
        self._settings_row(
            c2, "本地 ONNX / RIFE 模型目录", str(MODELS.parent),
            lambda p: FluentButton(p, "打开目录", lambda: os.startfile(MODELS.parent),
                                   variant="standard", font_size=9, padx=12, pady=5),
        )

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
            "sync": {
                "auto": "自动（高刷重采样 / 音频时钟）",
                "audio": "音频时钟",
                "display-resample": "显示时钟 + 重采样",
            },
        }
        for key, box in self._setting_boxes.items():
            entries = choices[key]
            keys = list(entries)
            self._setting_choices[key] = keys
            labels = tuple(entries.values())
            if box.cget("values") != labels:
                box.configure(values=labels)
            selected = self.store.settings.get(key, DEFAULTS[key])
            value = entries.get(selected, next(iter(labels), ""))
            if box.get() != value:
                box.set(value)

        self._startup_toggle.set(starts_with_windows())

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

    def _refresh_pot_snapshot(self):
        self.pot_snapshot = read_potplayer_snapshot()
        self.store.filter_ready = self.pot_snapshot.get("filter_ready", self.store.filter_ready)
        self.store.filter_note = self.pot_snapshot.get("filter_note", self.store.filter_note)

    def poll(self):
        if self.closing:
            return
        self.tray.dispatch()
        if self.closing:
            return
        latest = None
        while True:
            try:
                update = self.store.controller.updates.get_nowait()
            except Empty:
                break
            if update.get("action") == "controls":
                self.raise_window()
            elif "action" not in update:
                latest = update
        if latest is not None:
            self.latest_mpv = latest
            if self.current_page == "home":
                self._render_home()

        self._poll_counter += 1
        if self._poll_counter >= 12:
            self._poll_counter = 0
            self._refresh_pot_snapshot()
            if self.current_page == "home" and not self.latest_mpv.get("loaded"):
                self._render_home()

        self.root.after(60, self.poll)

    def close(self):
        if self.closing:
            return
        self.closing = True
        self.tray.close()
        self.store.controller.stop.set()
        self.root.withdraw()

        def finish():
            if self.store.controller.closed.is_set():
                self.root.destroy()
            else:
                self.root.after(40, finish)

        finish()


def main():
    parser = argparse.ArgumentParser(prog="Frelio")
    parser.add_argument("video", type=Path, nargs="?")
    parser.add_argument("--screen", type=int, choices=range(33), metavar="0–32")
    parser.add_argument("--fullscreen", action="store_true")
    parser.add_argument("--start", type=float)
    parser.add_argument("--mode", choices=MODES, default="auto")
    parser.add_argument("--tray", action="store_true")
    parser.add_argument("--report-session", type=lambda path: Path(path).resolve(), help=argparse.SUPPRESS)
    args = parser.parse_args()
    instance = DesktopInstance(ROOT) if args.video is None else None
    try:
        if instance and instance.exists:
            if not args.tray:
                instance.activate()
            return
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        root = tk.Tk()
        if args.tray:
            root.withdraw()
        window = Window(root, args, instance.activate_message if instance else 0)
        if args.tray:
            root.after_idle(window.hide_to_tray, 16)
        root.mainloop()
    finally:
        if instance:
            instance.close()


if __name__ == "__main__":
    main()
