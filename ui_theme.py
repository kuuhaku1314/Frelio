"""Windows 11 Fluent Dark design system modeled after Magpie."""

import ctypes
import time
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk


# Exact WinUI 3 / Magpie Fluent Dark neutral charcoal palette
NAV_BG = "#202020"
CANVAS_BG = "#272727"
CARD_BG = "#323232"
CARD_HOVER = "#393939"
ROW_BG = "#2b2b2b"
ROW_HOVER = "#333333"
INPUT_BG = "#242424"
BTN_BG = "#3a3a3a"
BTN_HOVER = "#454545"

BORDER = "#3d3d3d"
BORDER_SUBTLE = "#363636"
BORDER_STRONG = "#4d4d4d"
DIVIDER = "#383838"

TEXT = "#f3f3f3"
MUTED = "#a6a6a6"
DIM = "#7d7d7d"

ACCENT = "#60cdff"
ACCENT_HOVER = "#78d5ff"
ACCENT_TEXT = "#000000"
ACCENT_SOFT = "#213642"

SUCCESS = "#6ccb5f"
SUCCESS_SOFT = "#253524"
SUCCESS_BORDER = "#375235"

WARN = "#f5c242"
WARN_SOFT = "#38301e"
WARN_BORDER = "#57492a"

DANGER = "#ff99a4"
DANGER_SOFT = "#3d2528"
DANGER_BORDER = "#5d353a"

UI_FONT = "Microsoft YaHei UI"
MONO_FONT = "Consolas"


def detect_fonts(root):
    global UI_FONT, MONO_FONT
    try:
        available = set(tkfont.families(root))
    except tk.TclError:
        return
    for candidate in ("Microsoft YaHei UI", "Segoe UI", "Microsoft YaHei"):
        if candidate in available:
            UI_FONT = candidate
            break
    for candidate in ("Cascadia Mono", "Consolas"):
        if candidate in available:
            MONO_FONT = candidate
            break


def ui_font(size=10, bold=False):
    return (UI_FONT, size, "bold" if bold else "normal")


def mono_font(size=10, bold=False):
    return (MONO_FONT, size, "bold" if bold else "normal")


def dpi_scale(root):
    try:
        return max(1.0, float(root.winfo_fpixels("1i")) / 96.0)
    except tk.TclError:
        return 1.0


def scaled_geometry(root, logical_w, logical_h, min_w, min_h):
    scale = dpi_scale(root)
    sw = max(800, root.winfo_screenwidth())
    sh = max(600, root.winfo_screenheight())
    w = min(int(round(logical_w * scale)), int(sw * 0.90))
    h = min(int(round(logical_h * scale)), int(sh * 0.86))
    mw = min(int(round(min_w * scale)), w)
    mh = min(int(round(min_h * scale)), h)
    root.geometry(f"{w}x{h}")
    root.minsize(mw, mh)


def apply_dark_titlebar(window):
    try:
        window.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(window.winfo_id()) or window.winfo_id()
        value = ctypes.c_int(1)
        for attribute in (20, 19):
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, attribute, ctypes.byref(value), ctypes.sizeof(value)
            ) == 0:
                break
        # Windows 11 caption color (#202020 -> COLORREF 0x00202020)
        caption = ctypes.c_int(0x00202020)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(caption), ctypes.sizeof(caption))
    except Exception:
        pass


def apply_theme(root):
    detect_fonts(root)
    style = ttk.Style(root)
    style.theme_use("clam")

    root.option_add("*TCombobox*Listbox.background", CARD_BG)
    root.option_add("*TCombobox*Listbox.foreground", TEXT)
    root.option_add("*TCombobox*Listbox.selectBackground", ACCENT_SOFT)
    root.option_add("*TCombobox*Listbox.selectForeground", TEXT)
    root.option_add("*TCombobox*Listbox.font", ui_font(10))
    root.option_add("*TCombobox*Listbox.borderWidth", 0)

    style.configure(
        "Fluent.TCombobox",
        fieldbackground=BTN_BG,
        background=BTN_BG,
        foreground=TEXT,
        arrowcolor=MUTED,
        bordercolor=BORDER_STRONG,
        lightcolor=BORDER_STRONG,
        darkcolor=BORDER_STRONG,
        padding=(10, 5),
        arrowsize=12,
    )
    style.map(
        "Fluent.TCombobox",
        fieldbackground=[("readonly", BTN_BG), ("disabled", ROW_BG)],
        foreground=[("readonly", TEXT), ("disabled", DIM)],
        background=[("active", BTN_HOVER), ("readonly", BTN_BG)],
        bordercolor=[("focus", ACCENT), ("hover", "#5c5c5c")],
        arrowcolor=[("active", TEXT), ("disabled", DIM)],
        selectbackground=[("readonly", BTN_BG)],
        selectforeground=[("readonly", TEXT)],
    )

    style.layout(
        "Fluent.Vertical.TScrollbar",
        [("Vertical.Scrollbar.trough", {
            "sticky": "ns",
            "children": [("Vertical.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"})],
        })],
    )
    style.configure(
        "Fluent.Vertical.TScrollbar",
        troughcolor=CANVAS_BG,
        background="#4a4a4a",
        bordercolor=CANVAS_BG,
        lightcolor="#4a4a4a",
        darkcolor="#4a4a4a",
        gripcount=0,
        width=6,
    )
    style.map("Fluent.Vertical.TScrollbar", background=[("active", "#666666"), ("pressed", "#808080")])


def build_logo(parent, bg=NAV_BG, size=22):
    """Minimal Fluent F mark for the top-left sidebar header."""
    canvas = tk.Canvas(parent, width=size, height=size, bg=bg, highlightthickness=0, bd=0)
    s = size / 22.0
    canvas.create_rectangle(3 * s, 2 * s, 7 * s, 20 * s, fill=ACCENT, outline="")
    canvas.create_rectangle(7 * s, 2 * s, 19 * s, 6 * s, fill=ACCENT, outline="")
    canvas.create_rectangle(7 * s, 9.5 * s, 15.5 * s, 13 * s, fill=ACCENT, outline="")
    return canvas


class FluentButton(tk.Button):
    """Calm WinUI 3 button supporting standard, subtle, ghost, icon, and accent variants."""

    VARIANTS = {
        "standard": (BTN_BG, TEXT, BTN_HOVER, TEXT, BORDER_STRONG),
        "accent": (ACCENT, ACCENT_TEXT, ACCENT_HOVER, ACCENT_TEXT, ACCENT),
        "ghost": (CANVAS_BG, TEXT, CARD_BG, TEXT, CANVAS_BG),
        "card_ghost": (CARD_BG, MUTED, BTN_HOVER, TEXT, CARD_BG),
        "row_ghost": (ROW_BG, TEXT, BTN_BG, TEXT, ROW_BG),
        "icon": (BTN_BG, TEXT, BTN_HOVER, TEXT, BORDER_STRONG),
        "icon_danger": (BTN_BG, MUTED, DANGER_SOFT, DANGER, BORDER_STRONG),
    }

    def __init__(self, parent, text, command=None, *, variant="standard",
                 font_size=10, bold=False, padx=12, pady=5, bg_override=None, **options):
        self._variant = variant
        self._bg_override = bg_override
        bg, fg, hover_bg, hover_fg, border = self._colors()
        super().__init__(
            parent,
            text=text,
            command=command,
            bg=bg,
            fg=fg,
            activebackground=hover_bg,
            activeforeground=hover_fg,
            disabledforeground=DIM,
            highlightthickness=1 if border != bg else 0,
            highlightbackground=border,
            highlightcolor=border,
            relief="flat",
            bd=0,
            cursor="hand2",
            padx=padx,
            pady=pady,
            font=ui_font(font_size, bold=bold),
            **options,
        )
        self._hover = False
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)

    def _colors(self):
        bg, fg, hover_bg, hover_fg, border = self.VARIANTS[self._variant]
        if self._bg_override is not None:
            if border == bg:
                border = self._bg_override
            bg = self._bg_override
        return bg, fg, hover_bg, hover_fg, border

    def _apply(self):
        bg, fg, hover_bg, hover_fg, border = self._colors()
        enabled = str(self.cget("state")) != "disabled"
        hovered = self._hover and enabled
        self.configure(
            bg=hover_bg if hovered else bg,
            fg=hover_fg if hovered else fg,
            highlightthickness=1 if border != bg else 0,
            highlightbackground=border,
            cursor="hand2" if enabled else "arrow",
        )

    def _on_enter(self, _):
        self._hover = True
        self._apply()

    def _on_leave(self, _):
        self._hover = False
        self._apply()


class FluentToggle(tk.Frame):
    """Windows 11 Fluent ToggleSwitch."""

    def __init__(self, parent, value=True, command=None, *, text_on="", text_off="", bg=CARD_BG):
        super().__init__(parent, bg=bg, cursor="hand2")
        self._value = bool(value)
        self._command = command
        self._text_on = text_on
        self._text_off = text_off

        self.label = None
        if text_on or text_off:
            self.label = tk.Label(self, text="", bg=bg, fg=TEXT, font=ui_font(9), cursor="hand2")
            self.label.pack(side="left", padx=(0, 10))
            self.label.bind("<Button-1>", self._toggle)

        self.canvas = tk.Canvas(self, width=40, height=20, bg=bg, highlightthickness=0, bd=0, cursor="hand2")
        self.canvas.pack(side="left")
        self.canvas.bind("<Button-1>", self._toggle)
        self.bind("<Button-1>", self._toggle)
        self._redraw()

    def get(self):
        return self._value

    def set(self, value):
        value = bool(value)
        if value != self._value:
            self._value = value
            self._redraw()

    def _toggle(self, _=None):
        previous = self._value
        self.set(not previous)
        if self._command and self._command(self._value) is False:
            self.set(previous)

    def _redraw(self):
        c = self.canvas
        c.delete("all")
        if self._value:
            c.create_oval(0, 0, 20, 20, fill=ACCENT, outline="")
            c.create_oval(20, 0, 40, 20, fill=ACCENT, outline="")
            c.create_rectangle(10, 0, 30, 20, fill=ACCENT, outline="")
            c.create_oval(24, 4, 36, 16, fill=ACCENT_TEXT, outline="")
        else:
            c.create_oval(1, 1, 19, 19, fill=ROW_BG, outline="#8c8c8c", width=1)
            c.create_oval(21, 1, 39, 19, fill=ROW_BG, outline="#8c8c8c", width=1)
            c.create_rectangle(10, 1, 30, 19, fill=ROW_BG, outline="")
            c.create_line(10, 1, 30, 1, fill="#8c8c8c")
            c.create_line(10, 19, 30, 19, fill="#8c8c8c")
            c.create_oval(4, 4, 16, 16, fill="#cfcfcf", outline="")
        if self.label is not None:
            self.label.configure(
                text=self._text_on if self._value else self._text_off,
                fg=TEXT if self._value else MUTED,
            )


class NavItem(tk.Frame):
    """WinUI 3 NavigationView item with crisp 3px left accent indicator pill."""

    def __init__(self, parent, icon, text, command):
        super().__init__(parent, bg=NAV_BG, cursor="hand2")
        self._command = command
        self._selected = False
        self._hover = False

        self.inner = tk.Frame(self, bg=NAV_BG, pady=8, cursor="hand2")
        self.inner.pack(fill="x", padx=8, pady=1)

        self.pill = tk.Frame(self.inner, bg=NAV_BG, width=3, height=16)
        self.pill.pack(side="left", padx=(2, 10))
        self.pill.pack_propagate(False)

        self.icon_lbl = tk.Label(self.inner, text=icon, bg=NAV_BG, fg=MUTED,
                                 font=ui_font(11), width=2, anchor="center", cursor="hand2")
        self.icon_lbl.pack(side="left", padx=(0, 6))

        self.text_lbl = tk.Label(self.inner, text=text, bg=NAV_BG, fg=TEXT,
                                 font=ui_font(10), anchor="w", cursor="hand2")
        self.text_lbl.pack(side="left", fill="x", expand=True)

        for widget in (self, self.inner, self.pill, self.icon_lbl, self.text_lbl):
            widget.bind("<Button-1>", lambda _: self._command())
            widget.bind("<Enter>", self._on_enter)
            widget.bind("<Leave>", self._on_leave)

    def set_selected(self, selected):
        self._selected = bool(selected)
        self._refresh()

    def _on_enter(self, _):
        self._hover = True
        self._refresh()

    def _on_leave(self, _):
        self._hover = False
        self._refresh()

    def _refresh(self):
        bg = "#2d2d2d" if self._selected else ("#292929" if self._hover else NAV_BG)
        self.inner.configure(bg=bg)
        self.pill.configure(bg=ACCENT if self._selected else bg)
        self.icon_lbl.configure(bg=bg, fg=ACCENT if self._selected else MUTED)
        self.text_lbl.configure(bg=bg, fg=TEXT if self._selected else "#dcdcdc")


class ScopeSwitch(tk.Frame):
    """Minimal two-option Fluent scope pill (PotPlayer | mpv)."""

    def __init__(self, parent, items, on_select, *, bg=CANVAS_BG):
        super().__init__(parent, bg=INPUT_BG, padx=2, pady=2,
                         highlightthickness=1, highlightbackground=BORDER)
        self._on_select = on_select
        self._selected = None
        self._buttons = {}
        for idx, (key, label) in enumerate(items):
            btn = tk.Button(
                self, text=label, command=lambda k=key: self._click(k),
                bg=INPUT_BG, fg=MUTED, activebackground=BTN_BG, activeforeground=TEXT,
                relief="flat", bd=0, highlightthickness=0, cursor="hand2",
                padx=12, pady=4, font=ui_font(9),
            )
            btn.pack(side="left", padx=(0 if idx == 0 else 2, 0))
            self._buttons[key] = btn
        if items:
            self.select(items[0][0])

    def _click(self, key):
        if key == self._selected:
            return
        self.select(key)
        if self._on_select:
            self._on_select(key)

    def select(self, key):
        self._selected = key
        for k, btn in self._buttons.items():
            active = k == key
            btn.configure(
                bg=BTN_BG if active else INPUT_BG,
                fg=TEXT if active else MUTED,
                font=ui_font(9, bold=active),
            )


class ScrollFrame(tk.Frame):
    """Pixel scrolling with a stable gutter as content expands and contracts."""

    def __init__(self, parent, *, bg=CANVAS_BG):
        super().__init__(parent, bg=bg)
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0, yscrollincrement=1)
        self.scrollbar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview,
                                       style="Fluent.Vertical.TScrollbar")
        self.inner = tk.Frame(self.canvas, bg=bg)
        self._window = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.canvas.configure(yscrollcommand=self.scrollbar.set)
        self.scrollbar.pack(side="right", fill="y", padx=(4, 0))
        self.canvas.pack(side="left", fill="both", expand=True)
        self.inner.bind("<Configure>", self._sync_scrollregion)
        self.canvas.bind("<Configure>", self._sync_width)
        self._top = self.winfo_toplevel()
        self._wheel_binding = self._top.bind("<MouseWheel>", self._on_wheel, add=True)
        self.bind("<Destroy>", self._on_destroy)
        self._scroll_job = None
        self._goal = 0

    def _sync_scrollregion(self, _=None):
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def _sync_width(self, event):
        self.canvas.itemconfigure(self._window, width=event.width)
        self._sync_scrollregion()

    def _on_wheel(self, event):
        widget = self.winfo_containing(event.x_root, event.y_root)
        if widget is None or isinstance(widget, tk.Text) or not str(widget).startswith(str(self) + "."):
            return
        if self.inner.winfo_height() <= self.canvas.winfo_height():
            return
        origin = self._goal if self._scroll_job else self.canvas.canvasy(0)
        self.scroll_to(origin - event.delta * 0.55, smooth=True)
        return "break"

    def scroll_to(self, y, *, smooth=False):
        maximum = max(0, self.inner.winfo_height() - self.canvas.winfo_height())
        self._goal = round(min(maximum, max(0, y)))
        if smooth:
            if not self._scroll_job:
                self._step_scroll()
        else:
            if self._scroll_job:
                self.after_cancel(self._scroll_job)
                self._scroll_job = None
            self.canvas.yview_moveto(self._goal / max(1, self.inner.winfo_height()))

    def _step_scroll(self):
        self._scroll_job = None
        maximum = max(0, self.inner.winfo_height() - self.canvas.winfo_height())
        goal = min(self._goal, maximum)
        remaining = goal - self.canvas.canvasy(0)
        if abs(remaining) <= 2:
            self.scroll_to(goal)
        else:
            self.canvas.yview_scroll(round(remaining * 0.29), "units")
            self._scroll_job = self.after(15, self._step_scroll)

    def reveal(self, widget, *, leading=None):
        top = widget.winfo_rooty() - self.canvas.winfo_rooty()
        height = self.canvas.winfo_height()
        bottom = top + widget.winfo_height()
        if leading is not None:
            top = leading.winfo_rooty() - self.canvas.winfo_rooty()
        if top < 0 or bottom - top > height:
            delta = top
        else:
            delta = max(0, bottom - height)
        if delta:
            self.scroll_to(self.canvas.canvasy(0) + delta, smooth=True)

    def _on_destroy(self, event):
        if event.widget == self:
            self._top.unbind("<MouseWheel>", self._wheel_binding)
            if self._scroll_job:
                self.after_cancel(self._scroll_job)


class Disclosure(tk.Frame):
    """Keep controls mounted and reveal them through a height-constrained parent."""

    def __init__(self, parent, *, bg, expanded=False):
        super().__init__(parent, bg=bg, height=1, takefocus=False)
        self.pack_propagate(False)
        self.content = tk.Frame(self, bg=bg)
        self.content.bind("<Configure>", self._measure)
        self.expanded = False
        self._job = None
        self._height = 0
        self._done = None
        if expanded:
            self.set_expanded(True, animate=False)

    def _measure(self, _):
        if self.expanded and self._job is None:
            self._resize(self.content.winfo_reqheight())

    def _resize(self, height):
        self._height = height
        self.configure(height=max(1, height))
        if height == 0 and not self.expanded:
            self.pack_forget()

    def set_expanded(self, expanded, *, animate=True, done=None):
        if self._job:
            self.after_cancel(self._job)
            self._job = None
        self.expanded = expanded
        if expanded and not self.winfo_manager():
            self.pack(fill="x")
            self.content.place(x=0, y=0, relwidth=1)
        self._done = done
        if animate:
            self._start_height = self._height
            self._started = time.perf_counter()
            self._job = self.after_idle(self._step)
        else:
            self._resize(self.content.winfo_reqheight() if expanded else 0)

    def _step(self):
        progress = min(1.0, (time.perf_counter() - self._started) / 0.17)
        end = self.content.winfo_reqheight() if self.expanded else 0
        eased = 1 - (1 - progress) ** 3
        self._resize(round(self._start_height + (end - self._start_height) * eased))
        if progress < 1:
            self._job = self.after(15, self._step)
        else:
            self._job = None
            if self._done:
                self._done()
                self._done = None

    def destroy(self):
        if self._job:
            self.after_cancel(self._job)
        super().destroy()


def fluent_entry(parent, textvariable=None, width=14, mono=False):
    return tk.Entry(
        parent,
        textvariable=textvariable,
        width=width,
        bg=INPUT_BG,
        fg=TEXT,
        insertbackground=ACCENT,
        selectbackground=ACCENT_SOFT,
        selectforeground=TEXT,
        relief="flat",
        bd=0,
        highlightthickness=1,
        highlightbackground=BORDER_STRONG,
        highlightcolor=ACCENT,
        font=mono_font(10) if mono else ui_font(10),
    )


def fluent_menu(parent):
    return tk.Menu(
        parent, tearoff=0, bg=CARD_BG, fg=TEXT,
        activebackground=BTN_HOVER, activeforeground=TEXT,
        disabledforeground=DIM, bd=1, relief="flat", font=ui_font(10),
    )


def format_hz(refresh):
    if not refresh:
        return "—"
    return f"{float(refresh):.2f}".rstrip("0").rstrip(".") + " Hz"


def format_scale(in_w, in_h, out_w, out_h):
    if not (in_w and in_h and out_w and out_h):
        return ""
    if out_w == in_w and out_h == in_h:
        return "原分辨率"
    ratio = out_w / in_w
    if abs(ratio - round(ratio)) < 0.03 and ratio >= 1.5:
        return f"{int(round(ratio))}× 超分"
    if ratio > 1.02:
        return f"{ratio:.2f}× 放大"
    return f"{ratio:.2f}× 缩放"
