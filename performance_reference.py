"""Read-only reference measurements from the released PotPlayer processing path."""

import json
import tkinter as tk

from engine import ASSETS
from ui_theme import BORDER, CANVAS_BG, CARD_BG, DIVIDER, MUTED, TEXT, WARN, ScopeSwitch, ScrollFrame, mono_font, ui_font


class PerformancePage(tk.Frame):
    def __init__(self, parent):
        super().__init__(parent, bg=CANVAS_BG)
        tk.Label(self, text="性能参考", bg=CANVAS_BG, fg=TEXT, font=ui_font(20, bold=True)).pack(anchor="w")
        try:
            path = ASSETS / "assets" / "performance-rtx5090.json"
            self.reference = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            tk.Label(self, text="无法读取随附的性能参考数据", bg=CANVAS_BG, fg=MUTED,
                     font=ui_font(10)).pack(anchor="w", pady=16)
            return

        tk.Label(self, text=self.reference["conditions"], bg=CANVAS_BG, fg=MUTED,
                 font=ui_font(10)).pack(anchor="w", pady=(3, 12))
        modes = (("chains", "常用组合"), ("native4k", "原生 4K"), ("models", "单个模型"), ("playback", "实播记录"))
        self.tabs = ScopeSwitch(self, modes, self._show_table)
        self.tabs.pack(anchor="w")
        self.note = tk.Label(self, bg=CANVAS_BG, fg=MUTED, font=ui_font(9), anchor="w", justify="left")
        self.note.pack(fill="x", pady=(8, 10))
        self.note.bind("<Configure>", self._wrap)
        self.scroll = ScrollFrame(self)
        self.scroll.pack(fill="both", expand=True)
        self._show_table("chains")

    @staticmethod
    def _wrap(event):
        width = max(40, event.width - 20)
        if int(event.widget.cget("wraplength")) != width:
            event.widget.configure(wraplength=width)

    def _show_table(self, key):
        data = self.reference[key]
        self.note.configure(text=data["note"])
        for child in self.scroll.inner.winfo_children():
            child.destroy()
        for group in data["groups"]:
            self._add_table(group)
        self.scroll.scroll_to(0)

    def _add_table(self, group):
        title = tk.Label(self.scroll.inner, text=group["title"], bg=CANVAS_BG, fg=TEXT,
                         font=ui_font(10, bold=True), anchor="w", justify="left")
        title.pack(fill="x", pady=(2, 5))
        title.bind("<Configure>", self._wrap)
        if "note" in group:
            detail = tk.Label(self.scroll.inner, text=group["note"], bg=CANVAS_BG, fg=MUTED,
                              font=ui_font(9), anchor="w", justify="left")
            detail.pack(fill="x", pady=(0, 6))
            detail.bind("<Configure>", self._wrap)
        table = tk.Frame(self.scroll.inner, bg=CARD_BG, highlightthickness=1, highlightbackground=BORDER)
        table.pack(fill="x", pady=(0, 12))
        table.columnconfigure(0, weight=1)
        columns = group["columns"]
        for row, values in enumerate([columns, *group["rows"]]):
            for col, value in enumerate(values):
                font = ui_font(9, bold=True) if row == 0 else mono_font(9) if col else ui_font(10)
                color = TEXT if row else MUTED
                if row and col == 3 and group.get("throughput") and value < values[1]:
                    color = WARN
                if isinstance(value, float):
                    if col in (1, 2):
                        value = f"{value:.2f}"
                    else:
                        value = f"{value:.1f}"
                label = tk.Label(table, text=value, bg=CARD_BG, fg=color, font=font,
                                 anchor="e" if col else "w", justify="left", padx=10, pady=6)
                if not col:
                    label.configure(width=1, wraplength=180)
                    label.bind("<Configure>", self._wrap)
                label.grid(row=2 * row, column=col, sticky="nsew")
            if row < len(group["rows"]):
                tk.Frame(table, bg=DIVIDER, height=1).grid(row=2 * row + 1, column=0,
                                                          columnspan=len(values), sticky="ew")
