"""Componentes visuales compartidos: fuentes, tarjetas redondeadas, botones
tipo píldora, campos redondeados, barra degradada y preferencias de la app.

Los componentes reciben sus colores al crearse (no leen variables globales),
así funcionan igual con el tema claro y el oscuro."""
import json
import os
import subprocess
import sys
import tkinter as tk
from tkinter import font as tkfont

# ── fuentes ──────────────────────────────────────────────────────────────────
# "Segoe UI" solo existe en Windows. En macOS se usa Helvetica Neue, dos puntos
# más grande: con la ventana más amplia los tamaños 7–8 quedaban pequeños.
if sys.platform == "darwin":
    FONT_FAMILY, FONT_DELTA = "Helvetica Neue", 2
elif sys.platform.startswith("win"):
    FONT_FAMILY, FONT_DELTA = "Segoe UI", 1
else:
    FONT_FAMILY, FONT_DELTA = "DejaVu Sans", 1


def F(size, weight="normal"):
    return (FONT_FAMILY, size + FONT_DELTA, weight)


def rounded_rect(c, x1, y1, x2, y2, r, **kw):
    """Rectángulo redondeado limpio (cada esquina duplicada para que el
    suavizado no deforme los lados)."""
    r = max(0, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
    pts = [x1+r, y1,  x1+r, y1,  x2-r, y1,  x2-r, y1,  x2, y1,
           x2, y1+r,  x2, y1+r,  x2, y2-r,  x2, y2-r,  x2, y2,
           x2-r, y2,  x2-r, y2,  x1+r, y2,  x1+r, y2,  x1, y2,
           x1, y2-r,  x1, y2-r,  x1, y1+r,  x1, y1+r,  x1, y1]
    return c.create_polygon(pts, smooth=True, **kw)


def _blend(c1, c2, t):
    a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
    return "#%02X%02X%02X" % tuple(round(x + (y - x) * t) for x, y in zip(a, b))


class Card(tk.Canvas):
    """Contenedor con esquinas redondeadas. Los widgets van en `.body`.
    stretch=False: la tarjeta toma la altura de su contenido.
    stretch=True: el contenido ocupa toda la altura que le dé el layout."""

    def __init__(self, parent, fill, outer, radius=16, padx=16, pady=14,
                 border=None, stretch=False, height=None):
        super().__init__(parent, bg=outer, highlightthickness=0, bd=0, height=height or 24)
        self.fill, self.border, self.radius = fill, border, radius
        self.padx, self.pady, self.stretch = padx, pady, stretch
        self.body = tk.Frame(self, bg=fill)
        self._win = self.create_window(padx, pady, window=self.body, anchor="nw")
        self.bind("<Configure>", self._on_cfg)
        if not stretch:
            self.body.bind("<Configure>", self._fit_height, add="+")

    def _fit_height(self, e=None):
        want = self.body.winfo_reqheight() + 2 * self.pady
        if int(float(self.cget("height"))) != want:
            tk.Canvas.configure(self, height=want)

    def _on_cfg(self, e):
        self.itemconfigure(self._win, width=max(1, e.width - 2 * self.padx))
        if self.stretch:
            self.itemconfigure(self._win, height=max(1, e.height - 2 * self.pady))
        self._paint(e.width, e.height)

    def _paint(self, w=None, h=None):
        w = w or self.winfo_width(); h = h or self.winfo_height()
        self.delete("bgshape")
        if w <= 2 or h <= 2:
            return
        rounded_rect(self, 0.5, 0.5, w - 1, h - 1, self.radius, fill=self.fill,
                     outline=self.border or self.fill, width=1, tags="bgshape")
        self.tag_lower("bgshape")

    def set_border(self, color):
        self.border = color
        self._paint()


class Pill(tk.Canvas):
    """Botón o etiqueta con forma de píldora que se ajusta a su texto.
    Acepta .config(text=…, fg=…, bg=…) como una etiqueta."""

    def __init__(self, parent, text, command=None, *, outer, bg, fg,
                 hover_bg=None, hover_fg=None, font=None, padx=12, pady=5,
                 minwidth=0, border=None):
        tk.Canvas.__init__(self, parent, bg=outer, highlightthickness=0, bd=0,
                           cursor="hand2" if command else "")
        self._text, self._command = text, command
        self._bg, self._fg = bg, fg
        self._hbg = hover_bg or bg
        self._hfg = hover_fg or fg
        self._font = font or F(8, "bold")
        self._padx, self._pady, self._minw = padx, pady, minwidth
        self._border = border
        self._inside = False
        self.bind("<Configure>", lambda e: self._draw())
        if command:
            self.bind("<Enter>", lambda e: self._hover(True))
            self.bind("<Leave>", lambda e: self._hover(False))
            self.bind("<ButtonRelease-1>", self._release)
        self._resize()

    def _resize(self):
        f = tkfont.Font(font=self._font)
        w = max(self._minw, f.measure(self._text) + 2 * self._padx)
        h = f.metrics("linespace") + 2 * self._pady
        tk.Canvas.configure(self, width=w, height=h)
        self._draw()

    def _draw(self):
        self.delete("all")
        w = self.winfo_width() if self.winfo_width() > 1 else int(float(self.cget("width")))
        h = self.winfo_height() if self.winfo_height() > 1 else int(float(self.cget("height")))
        bg, fg = (self._hbg, self._hfg) if self._inside else (self._bg, self._fg)
        rounded_rect(self, 0.5, 0.5, w - 1, h - 1, h / 2, fill=bg,
                     outline=self._border or bg, width=1)
        self.create_text(w / 2, h / 2, text=self._text, fill=fg, font=self._font)

    def _hover(self, inside):
        self._inside = inside
        self._draw()

    def _release(self, e):
        if self._command and 0 <= e.x < self.winfo_width() and 0 <= e.y < self.winfo_height():
            self._command()

    def set_colors(self, bg, fg, hover_bg=None, hover_fg=None, border=None):
        self._bg, self._fg = bg, fg
        self._hbg, self._hfg = hover_bg or bg, hover_fg or fg
        self._border = border
        self._draw()

    def configure(self, cnf=None, **kw):
        redraw = False
        if "text" in kw:
            self._text = str(kw.pop("text")); self._resize(); redraw = True
        if "fg" in kw:
            self._fg = self._hfg = kw.pop("fg"); redraw = True
        if "bg" in kw:
            self._bg = self._hbg = kw.pop("bg"); redraw = True
        out = tk.Canvas.configure(self, cnf, **kw) if (cnf or kw) else None
        if redraw:
            self._draw()
        return out

    config = configure

    def cget(self, key):
        if key == "text":
            return self._text
        return tk.Canvas.cget(self, key)


def rounded_entry(parent, outer, fill, border, focus, fg, var=None, show="", font=None,
                  radius=12, ipady=6):
    """Campo de texto redondeado. Devuelve (tarjeta, entry)."""
    card = Card(parent, fill=fill, outer=outer, radius=radius, padx=12, pady=2, border=border)
    entry = tk.Entry(card.body, textvariable=var, show=show, font=font or F(9),
                     bg=fill, fg=fg, insertbackground=fg, relief="flat",
                     highlightthickness=0, bd=0)
    entry.pack(fill="x", ipady=ipady)
    entry.bind("<FocusIn>", lambda e: card.set_border(focus), add="+")
    entry.bind("<FocusOut>", lambda e: card.set_border(border), add="+")
    return card, entry


class GradientBar(tk.Canvas):
    """Barra horizontal con degradado de varios colores."""

    def __init__(self, parent, colors, height=3, outer=None):
        super().__init__(parent, height=height, highlightthickness=0, bd=0,
                         bg=outer or colors[0])
        self.colors = colors
        self.bind("<Configure>", lambda e: self._draw(e.width, e.height))

    def _draw(self, w, h):
        self.delete("all")
        n = len(self.colors) - 1
        for x in range(0, max(1, w), 2):
            p = x / max(1, w - 1) * n
            i = min(int(p), n - 1)
            self.create_line(x, 0, x, h, width=2, fill=_blend(self.colors[i], self.colors[i + 1], p - i))


# ── preferencias de la app (tema, etc.) ──────────────────────────────────────

def _settings_path():
    d = (os.path.expanduser("~/Library/Application Support/AUDIO_RESUM")
         if sys.platform == "darwin" else os.path.join(os.path.expanduser("~"), ".audio_resum"))
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, "settings.json")


def load_settings():
    try:
        with open(_settings_path()) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_settings(**changes):
    s = load_settings(); s.update(changes)
    with open(_settings_path(), "w") as f:
        json.dump(s, f, indent=1)


def system_theme():
    """'dark' o 'light' según la apariencia de macOS."""
    if sys.platform == "darwin":
        r = subprocess.run(["defaults", "read", "-g", "AppleInterfaceStyle"],
                           capture_output=True, text=True)
        return "dark" if "Dark" in r.stdout else "light"
    return "dark"
