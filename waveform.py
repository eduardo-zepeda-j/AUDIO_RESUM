"""Forma de onda interactiva con reproducción, para decidir dónde cortar.

- La onda se obtiene con ffmpeg (mono, 8 kHz) y se reduce a una envolvente de
  100 valores por segundo, que se guarda en caché (.waveform_cache/).
- La reproducción usa ffplay (incluido con ffmpeg de Homebrew), lanzado desde
  el punto exacto; la posición se calcula con el reloj.

Controles:
  clic                → mover el cabezal (y seleccionar el segmento en la tabla)
  arrastrar           → seleccionar un tramo (se ajusta a los bordes de frase)
  rueda / pellizco    → zoom alrededor del cursor
  Shift+rueda / 2 dedos horizontal → desplazarse
  barra espaciadora   → reproducir / pausar
"""
import hashlib
import os
import shutil
import subprocess
import threading
import time
import tkinter as tk
from bisect import bisect_right

import numpy as np

from ui import Card, Pill

ENV_RATE = 100          # valores de envolvente por segundo
DECODE_RATE = 8000
PLAY_LATENCY = 0.12     # arranque aproximado de ffplay
CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".waveform_cache")

# Los colores vienen del tema (theme.py): CLS_*, CUT_WAVE, WAVE_SEL, PLAYHEAD…


def _which(name):
    p = shutil.which(name)
    if p:
        return p
    for d in ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin"):
        c = os.path.join(d, name)
        if os.path.exists(c):
            return c
    return None


def fmt_t(sec, tenths=True):
    sec = max(0.0, sec)
    m, s = divmod(sec, 60)
    if m >= 60:
        h, m = divmod(int(m), 60)
        return f"{h}:{int(m):02d}:{int(s):02d}"
    return f"{int(m):02d}:{s:04.1f}" if tenths else f"{int(m):02d}:{int(s):02d}"


def load_envelope(path):
    """Devuelve (envolvente normalizada 0–1, duración en s). Usa caché."""
    st = os.stat(path)
    key = hashlib.sha1(f"{os.path.abspath(path)}|{st.st_size}|{st.st_mtime}".encode()).hexdigest()
    cp = os.path.join(CACHE_DIR, key + ".npy")
    if os.path.exists(cp):
        env = np.load(cp)
        return env, len(env) / ENV_RATE
    ffmpeg = _which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("No se encontró ffmpeg (instálalo con: brew install ffmpeg)")
    proc = subprocess.run(
        [ffmpeg, "-v", "error", "-nostdin", "-i", path, "-ac", "1",
         "-ar", str(DECODE_RATE), "-f", "s16le", "-"],
        capture_output=True)
    if proc.returncode != 0 or not proc.stdout:
        raise RuntimeError("ffmpeg no pudo leer el audio: " +
                           proc.stderr.decode(errors="ignore")[:300])
    a = np.frombuffer(proc.stdout, dtype=np.int16)
    w = DECODE_RATE // ENV_RATE
    n = len(a) // w
    blocks = np.abs(a[: n * w].reshape(n, w).astype(np.int32))
    env = blocks.max(axis=1).astype(np.float32)
    ref = float(np.percentile(env, 99.5)) or 1.0
    env = np.clip(env / ref, 0, 1) ** 0.8          # un poco de compresión visual
    env = env.astype(np.float32)
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        np.save(cp, env)
    except OSError:
        pass
    return env, n / ENV_RATE


class AudioPlayer:
    """Reproduce con ffplay una lista de tramos [(inicio, fin|None), …]."""

    def __init__(self):
        self.ffplay = _which("ffplay")
        self.proc = None
        self.path = None
        self._queue = []
        self._start = 0.0
        self._end = None
        self._t0 = 0.0

    @property
    def available(self):
        return self.ffplay is not None

    def play(self, path, ranges):
        self.stop()
        self.path = path
        self._queue = list(ranges)
        self._next()

    def _next(self):
        if not self._queue:
            self.proc = None
            return False
        start, end = self._queue.pop(0)
        args = [self.ffplay, "-nodisp", "-autoexit", "-loglevel", "quiet",
                "-ss", f"{max(0.0, start):.3f}"]
        if end is not None:
            args += ["-t", f"{max(0.05, end - start):.3f}"]
        args += ["-i", self.path]
        self.proc = subprocess.Popen(args, stdin=subprocess.DEVNULL,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self._start, self._end = max(0.0, start), end
        self._t0 = time.monotonic() + PLAY_LATENCY
        return True

    def poll(self):
        """Posición actual, o None si terminó todo."""
        if self.proc is None:
            return None
        if self.proc.poll() is not None:
            if not self._next():
                return None
        pos = self._start + max(0.0, time.monotonic() - self._t0)
        if self._end is not None:
            pos = min(pos, self._end)
        return pos

    def playing(self):
        return self.proc is not None and self.proc.poll() is None

    def stop(self):
        self._queue = []
        if self.proc is not None:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=1)
            except Exception:
                try: self.proc.kill()
                except Exception: pass
        self.proc = None


class WaveformPanel(tk.Frame):
    RULER_H = 16
    BAND_Y = (17, 23)
    WAVE_TOP = 25
    H = 112
    OV_H = 14

    def __init__(self, parent, theme, font, on_seek=None, on_locate=None, **kw):
        self.t = theme
        self.F = font
        super().__init__(parent, bg=theme["BG"], **kw)
        self.on_seek = on_seek          # callback(t): seleccionar segmento en la tabla
        self.on_locate = on_locate      # callback(): pedir el archivo de audio
        self.player = AudioPlayer()
        self.path = None
        self.env = None
        self.duration = 0.0
        self.view = (0.0, 1.0)
        self.playhead = 0.0
        self.sel = None                 # (a, b) en segundos
        self.follow = tk.BooleanVar(value=True)
        self._segments = []
        self._starts = []
        self._col_class = None          # clase por valor de envolvente
        self._cut_mask = None
        self._impact = []
        self._skip = []
        self._start_mark = None
        self._poll_id = None
        self._load_token = 0
        self._press = None
        self._dragging = False
        self._redraw_id = None
        self._build()

    # ── UI ───────────────────────────────────────────────────────────────────

    def _build(self):
        t, F = self.t, self.F
        head = tk.Frame(self, bg=t["BG"])
        head.pack(fill="x", pady=(0, 6))
        tk.Label(head, text="Audio", font=F(8, "bold"), fg=t["TEXT2"], bg=t["BG"]).pack(side="left")
        self.title_lbl = tk.Label(head, text="", font=F(8), fg=t["TEXT3"], bg=t["BG"])
        self.title_lbl.pack(side="left", padx=(8, 0))
        # Leyenda
        leg = tk.Frame(head, bg=t["BG"])
        leg.pack(side="right")
        for txt, col in (("Relevante", t["CLS_RELEVANT"]),
                         ("Contextual", t["CLS_CONTEXTUAL"]),
                         ("Redundante", t["CLS_REDUNDANT"]),
                         ("★ Impacto", t["GOLD_BAND"]), ("✕ Prescindible", t["SKIP_BAND"]),
                         ("Corte", t["CUT_WAVE"])):
            tk.Label(leg, text="●", font=F(8), fg=col, bg=t["BG"]).pack(side="left", padx=(10, 2))
            tk.Label(leg, text=txt, font=F(7), fg=t["TEXT3"], bg=t["BG"]).pack(side="left")

        # Tarjeta redondeada que contiene la onda y la vista general
        card = Card(self, fill=t["PANEL"], outer=t["BG"], radius=18, padx=14, pady=12)
        card.pack(fill="x")
        box = card.body
        self.cv = tk.Canvas(box, height=self.H, bg=t["PANEL"], highlightthickness=0,
                            cursor="crosshair")
        self.cv.pack(fill="x")
        self.ov = tk.Canvas(box, height=self.OV_H, bg=t["PANEL"], highlightthickness=0,
                            cursor="hand2")
        self.ov.pack(fill="x", pady=(6, 0))

        # Controles
        ctl = tk.Frame(self, bg=t["BG"])
        ctl.pack(fill="x", pady=(10, 0))
        mk = self._mkbtn
        self.btn_back = mk(ctl, "⏪ 5s", lambda: self.skip(-5))
        self.btn_play = mk(ctl, "▶  Reproducir", self.toggle_play, accent=True, width=128)
        self.btn_fwd = mk(ctl, "5s ⏩", lambda: self.skip(5))
        self.time_lbl = tk.Label(ctl, text="00:00.0 / 00:00", font=F(9, "bold"),
                                 fg=t["TEXT"], bg=t["BG"], width=16, anchor="w")
        self.time_lbl.pack(side="left", padx=(10, 0))

        right = tk.Frame(ctl, bg=t["BG"]); right.pack(side="right")
        self._mkbtn(right, "−", lambda: self.zoom(2.0), side="left", padx=(0, 6), width=34)
        self._mkbtn(right, "+", lambda: self.zoom(0.5), side="left", padx=(0, 6), width=34)
        self._mkbtn(right, "Todo", self.fit, side="left")
        self.follow_btn = self._mkbtn(right, "Seguir ✓", self._toggle_follow, side="left")

        self.sel_frame = tk.Frame(ctl, bg=t["BG"])
        self.sel_frame.pack(side="left", padx=(6, 0))
        self.sel_lbl = tk.Label(self.sel_frame, text="", font=F(8), fg=t["TEXT2"], bg=t["BG"])
        self.sel_lbl.pack(side="left")
        self.btn_sel = self._mkbtn(self.sel_frame, "▶ Selección", self.play_selection,
                                   side="left", padx=(8, 0))
        self.btn_cut = self._mkbtn(self.sel_frame, "✂ Probar corte", self.preview_cut,
                                   side="left", padx=(6, 0))
        self.sel_frame.pack_forget()

        # Línea inferior: texto del segmento bajo el cursor
        self.hover_lbl = tk.Label(self, text="", font=F(8), fg=t["TEXT3"], bg=t["BG"],
                                  anchor="w", justify="left")
        self.hover_lbl.pack(fill="x", pady=(4, 0))

        self.msg_frame = tk.Frame(self.cv, bg=t["PANEL"])
        self.msg_lbl = tk.Label(self.msg_frame, text="", font=F(9), fg=t["TEXT3"], bg=t["PANEL"])
        self.msg_lbl.pack(side="left")
        self.locate_btn = self._mkbtn(self.msg_frame, "Ubicar audio…",
                                      lambda: self.on_locate and self.on_locate(),
                                      side="left", padx=(10, 0))

        cv = self.cv
        cv.bind("<Configure>", lambda e: self.redraw())
        cv.bind("<ButtonPress-1>", self._on_press)
        cv.bind("<B1-Motion>", self._on_drag)
        cv.bind("<ButtonRelease-1>", self._on_release)
        cv.bind("<Motion>", self._on_motion)
        cv.bind("<Leave>", lambda e: (cv.delete("hover"), self._hover_text("")))
        cv.bind("<MouseWheel>", self._on_wheel)
        cv.bind("<Shift-MouseWheel>", self._on_hwheel)
        cv.bind("<Button-4>", lambda e: self.zoom(0.8, self._x2t(e.x)))
        cv.bind("<Button-5>", lambda e: self.zoom(1.25, self._x2t(e.x)))
        self.ov.bind("<Configure>", lambda e: self._draw_overview())
        self.ov.bind("<ButtonPress-1>", self._on_ov)
        self.ov.bind("<B1-Motion>", self._on_ov)
        self._show_msg("Carga un audio para ver su forma de onda")

    def _mkbtn(self, parent, text, cmd, accent=False, side="left", padx=(0, 6), width=None):
        """Botón tipo píldora (acento violeta para Reproducir)."""
        t = self.t
        outer = parent.cget("bg")
        if accent:
            b = Pill(parent, text, cmd, outer=outer, bg=t["BLUE"], fg=t["ON_ACCENT"],
                     hover_bg=t["BLUE_DIM"], font=self.F(8, "bold"), padx=14, pady=6,
                     minwidth=width or 0)
        else:
            b = Pill(parent, text, cmd, outer=outer, bg=t["PANEL2"], fg=t["TEXT"],
                     hover_bg=t["BORDER"], font=self.F(8, "bold"), padx=12, pady=6,
                     minwidth=width or 0)
        b.pack(side=side, padx=padx)
        return b

    def _show_msg(self, text, locate=False):
        self.msg_lbl.config(text=text)
        if locate: self.locate_btn.pack(side="left", padx=(10, 0))
        else: self.locate_btn.pack_forget()
        self.cv.delete("all")
        self.cv.create_window(16, self.H // 2, window=self.msg_frame, anchor="w", tags="msg")

    # ── datos ────────────────────────────────────────────────────────────────

    def set_audio(self, path, title=None):
        """Carga (en segundo plano) la onda del archivo."""
        if path and self.path and os.path.abspath(path) == os.path.abspath(self.path) and self.env is not None:
            return
        self.stop()
        self.path = path
        self.env = None
        self.sel = None
        self.playhead = 0.0
        self._update_sel_ui()
        self.title_lbl.config(text=title or (os.path.basename(path) if path else ""))
        if not path:
            self._show_msg("No se encontró el archivo de audio de esta grabación.", locate=True)
            return
        self._show_msg("Leyendo forma de onda…")
        self._load_token += 1
        tok = self._load_token

        # El hilo no toca Tk: deja el resultado en una caja que la interfaz revisa.
        box = {}

        def work():
            try:
                box["res"] = (*load_envelope(path), None)
            except Exception as e:
                box["res"] = (None, 0, str(e))
        threading.Thread(target=work, daemon=True).start()

        def check():
            if "res" in box:
                self._loaded(tok, *box["res"])
            elif tok == self._load_token:
                self.after(80, check)
        self.after(80, check)

    def _loaded(self, tok, env, dur, err):
        if tok != self._load_token:
            return
        if err:
            self._show_msg(f"No se pudo leer el audio: {err}", locate=True)
            return
        self.env, self.duration = env, dur
        self.view = (0.0, dur)
        self._rebuild_classes()
        self.cv.delete("all")
        self.redraw()
        self._update_time()

    def set_analysis(self, segments, sugg=None, cut_ids=None):
        """Colorea por clasificación y dibuja sugerencias y cortes."""
        self._segments = segments or []
        self._starts = [s["start_time"] for s in self._segments]
        self._impact = [(m["start"], m["end"]) for m in (sugg or {}).get("impacto", [])]
        self._skip = [(m["start"], m["end"]) for m in (sugg or {}).get("prescindibles", [])]
        ini = (sugg or {}).get("inicio")
        self._start_mark = ini["time"] if ini else None
        self._cut_ids = cut_ids or set()
        self._rebuild_classes()
        self.redraw()

    def _rebuild_classes(self):
        if self.env is None:
            return
        n = len(self.env)
        names = ["RELEVANT", "REDUNDANT", "CONTEXTUAL", "PENDING"]
        cls = np.full(n, 3, dtype=np.int8)
        cut = np.zeros(n, dtype=bool)
        segs = self._segments
        for k, s in enumerate(segs):
            a = int(s["start_time"] * ENV_RATE)
            b = int((segs[k + 1]["start_time"] if k + 1 < len(segs) else s["end_time"]) * ENV_RATE)
            c = s.get("classification") or "PENDING"
            cls[max(0, a):min(n, b)] = names.index(c) if c in names else 3
            if id(s) in getattr(self, "_cut_ids", set()):
                cut[max(0, a):min(n, b)] = True
        self._col_class = cls
        self._cut_mask = cut
        self._class_names = names
        self._draw_overview()

    # ── coordenadas ──────────────────────────────────────────────────────────

    def _cw(self):
        return max(10, self.cv.winfo_width())

    def _t2x(self, t):
        v0, v1 = self.view
        return (t - v0) / max(1e-6, v1 - v0) * self._cw()

    def _x2t(self, x):
        v0, v1 = self.view
        return v0 + x / self._cw() * (v1 - v0)

    def _set_view(self, v0, v1):
        span = max(4.0, min(self.duration, v1 - v0)) if self.duration else 1.0
        v0 = min(max(0.0, v0), max(0.0, self.duration - span))
        self.view = (v0, v0 + span)
        self.redraw()

    # ── dibujo ───────────────────────────────────────────────────────────────

    def redraw(self):
        if self._redraw_id:
            return
        self._redraw_id = self.after_idle(self._redraw_now)

    def _redraw_now(self):
        self._redraw_id = None
        cv = self.cv
        if self.env is None:
            return
        cv.delete("all")
        t = self.t
        W, H = self._cw(), self.H
        v0, v1 = self.view
        top, bot = self.WAVE_TOP, H - 2
        mid = (top + bot) / 2
        half = (bot - top) / 2 - 1

        # fondo de la regla
        cv.create_rectangle(0, 0, W, self.RULER_H, fill=t["PANEL"], outline="")
        cv.create_line(0, self.RULER_H, W, self.RULER_H, fill=t["BORDER"])
        # selección (detrás de la onda)
        cv.create_rectangle(0, 0, 0, 0, fill=t["WAVE_SEL"], outline="", tags="sel")
        # zonas sugeridas: bandas superiores
        y0, y1 = self.BAND_Y
        for a, b in self._skip:
            if b > v0 and a < v1:
                cv.create_rectangle(self._t2x(a), (y0 + y1) / 2, self._t2x(b), y1,
                                    fill=t["SKIP_BAND"], outline="")
        for a, b in self._impact:
            if b > v0 and a < v1:
                cv.create_rectangle(self._t2x(a), y0, self._t2x(b), (y0 + y1) / 2,
                                    fill=t["GOLD_BAND"], outline="")

        # onda: una línea por columna de píxel, coloreada por clase
        n = len(self.env)
        i0 = int(v0 * ENV_RATE); i1 = max(i0 + 1, int(v1 * ENV_RATE))
        edges = np.linspace(i0, i1, W + 1).astype(np.int64)
        edges = np.clip(edges, 0, n)
        env = self.env
        colors = [t["CLS_" + c] for c in self._class_names] if self._col_class is not None else None
        for x in range(W):
            a, b = edges[x], max(edges[x] + 1, edges[x + 1])
            if a >= n:
                break
            amp = float(env[a:b].max()) if b > a else 0.0
            h = max(0.5, amp * half)
            if colors is None:
                col = t["BLUE"]
            elif self._cut_mask[a]:
                col = t["CUT_WAVE"]
            else:
                col = colors[self._col_class[a]]
            cv.create_line(x + 0.5, mid - h, x + 0.5, mid + h, fill=col)

        # bordes de segmento cuando hay zoom (ayudan a cortar en frase completa)
        if v1 - v0 <= 120 and self._starts:
            k0 = max(0, bisect_right(self._starts, v0) - 1)
            for s in self._starts[k0:]:
                if s > v1: break
                x = self._t2x(s)
                cv.create_line(x, top, x, bot, fill=t["SEG_LINE"], dash=(2, 3))

        # regla de tiempo
        span = v1 - v0
        step = next((s for s in (0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800)
                     if s / span * W >= 70), 3600)
        tick = (int(v0 / step) + 1) * step if v0 % step else v0
        while tick <= v1:
            x = self._t2x(tick)
            cv.create_line(x, self.RULER_H - 4, x, self.RULER_H, fill=t["TEXT3"])
            cv.create_text(x + 3, 2, text=fmt_t(tick, tenths=step < 1), anchor="nw",
                           font=self.F(7), fill=t["TEXT3"])
            tick += step

        # marca de inicio sugerido
        if self._start_mark is not None and v0 <= self._start_mark <= v1:
            x = self._t2x(self._start_mark)
            cv.create_line(x, self.RULER_H, x, bot, fill=t["START_LINE"], width=2)
            cv.create_text(x + 4, self.RULER_H + 1, text="▶ Inicio", anchor="nw",
                           font=self.F(7, "bold"), fill=t["START_LINE"])

        # cabezal
        cv.create_line(0, 0, 0, H, fill=t["PLAYHEAD"], width=2, tags="playhead")
        cv.create_polygon(0, 0, 0, 0, 0, 0, fill=t["PLAYHEAD"], outline="", tags="playhead_tri")
        self._place_selection()
        self._place_playhead()
        self._draw_overview()

    def _place_selection(self):
        if not self.sel:
            self.cv.coords("sel", 0, 0, 0, 0)
            return
        a, b = self.sel
        self.cv.coords("sel", self._t2x(a), self.RULER_H, self._t2x(b), self.H)

    def _place_playhead(self):
        x = self._t2x(self.playhead)
        if -2 <= x <= self._cw() + 2:
            self.cv.coords("playhead", x, self.RULER_H, x, self.H)
            self.cv.coords("playhead_tri", x - 5, self.RULER_H - 6, x + 5, self.RULER_H - 6, x, self.RULER_H)
        else:
            self.cv.coords("playhead", -10, 0, -10, 0)
            self.cv.coords("playhead_tri", -20, 0, -20, 0, -20, 0)
        self.cv.tag_raise("playhead"); self.cv.tag_raise("playhead_tri")
        # cabezal en la vista general
        if self.duration:
            ox = self.playhead / self.duration * max(1, self.ov.winfo_width())
            self.ov.coords("ov_head", ox, 0, ox, self.OV_H)

    def _draw_overview(self):
        ov = self.ov
        ov.delete("all")
        if self.env is None or not self.duration:
            return
        W = max(10, ov.winfo_width())
        n = len(self.env)
        if self._col_class is not None:
            colors = [self.t["CLS_" + c] for c in self._class_names]
            idx = np.linspace(0, n - 1, W).astype(np.int64)
            run_start, prev = 0, None
            for x in range(W + 1):
                if x < W:
                    i = idx[x]
                    col = self.t["CUT_WAVE"] if self._cut_mask[i] else colors[self._col_class[i]]
                else:
                    col = None
                if col != prev:
                    if prev is not None:
                        ov.create_rectangle(run_start, 4, x, self.OV_H - 3, fill=prev, outline="")
                    run_start, prev = x, col
        v0, v1 = self.view
        ov.create_rectangle(v0 / self.duration * W, 1, v1 / self.duration * W, self.OV_H - 1,
                            outline=self.t["PLAYHEAD"], width=1)
        ox = self.playhead / self.duration * W
        ov.create_line(ox, 0, ox, self.OV_H, fill=self.t["PLAYHEAD"], width=2, tags="ov_head")

    # ── interacción ──────────────────────────────────────────────────────────

    def _snap(self, t):
        """Acerca t al borde de frase más cercano si está a menos de 8 px."""
        if not self._starts:
            return t
        k = bisect_right(self._starts, t)
        best = t
        for s in self._starts[max(0, k - 1):k + 1]:
            if abs(self._t2x(s) - self._t2x(t)) < 8:
                best = s
        return best

    def _on_press(self, e):
        if self.env is None: return
        self.cv.focus_set()
        self._press = (e.x, self._x2t(e.x))
        self._dragging = False

    def _on_drag(self, e):
        if self.env is None or not self._press: return
        if abs(e.x - self._press[0]) > 4:
            self._dragging = True
        if self._dragging:
            a = self._snap(self._press[1])
            b = self._snap(min(self.duration, max(0.0, self._x2t(e.x))))
            self.set_selection(min(a, b), max(a, b), ensure_visible=False)

    def _on_release(self, e):
        if self.env is None or not self._press: return
        if not self._dragging:
            t = min(self.duration, max(0.0, self._x2t(e.x)))
            self.seek(t)
            if self.on_seek: self.on_seek(t)
        self._press = None
        self._dragging = False

    def _on_motion(self, e):
        if self.env is None: return
        t = self._x2t(e.x)
        self.cv.delete("hover")
        self.cv.create_line(e.x, self.RULER_H, e.x, self.H, fill=self.t["HOVER_LINE"], tags="hover")
        self.cv.tag_raise("playhead")
        txt = fmt_t(t)
        if self._starts:
            k = max(0, bisect_right(self._starts, t) - 1)
            seg = self._segments[k]
            txt += "   ·   " + (seg.get("text") or "").strip()
        self._hover_text(txt)

    def _hover_text(self, txt):
        if len(txt) > 180: txt = txt[:179] + "…"
        self.hover_lbl.config(text=txt)

    def _on_wheel(self, e):
        if self.env is None: return
        d = e.delta
        if d == 0: return
        factor = 0.85 if d > 0 else 1 / 0.85
        self.zoom(factor, self._x2t(e.x))

    def _on_hwheel(self, e):
        if self.env is None: return
        v0, v1 = self.view
        span = v1 - v0
        step = span * 0.05 * (-1 if e.delta > 0 else 1)
        self._set_view(v0 + step, v1 + step)

    def _on_ov(self, e):
        if self.env is None: return
        W = max(10, self.ov.winfo_width())
        t = e.x / W * self.duration
        span = self.view[1] - self.view[0]
        self._set_view(t - span / 2, t + span / 2)

    def zoom(self, factor, center=None):
        if self.env is None: return
        v0, v1 = self.view
        c = center if center is not None else (
            self.playhead if v0 <= self.playhead <= v1 else (v0 + v1) / 2)
        span = (v1 - v0) * factor
        span = max(4.0, min(self.duration, span))
        rel = (c - v0) / max(1e-6, v1 - v0)
        self._set_view(c - rel * span, c - rel * span + span)

    def fit(self):
        if self.env is None: return
        self._set_view(0, self.duration)

    def ensure_visible(self, a, b):
        v0, v1 = self.view
        span = v1 - v0
        if a >= v0 and b <= v1 and (b - a) > span * 0.02:
            return
        if (b - a) > span * 0.9 or (b - a) < span * 0.02:
            span = min(self.duration, max(20.0, (b - a) * 1.6))
        c = (a + b) / 2
        self._set_view(c - span / 2, c + span / 2)

    def _toggle_follow(self):
        self.follow.set(not self.follow.get())
        self.follow_btn.config(text="Seguir ✓" if self.follow.get() else "Seguir")

    # ── selección ────────────────────────────────────────────────────────────

    def set_selection(self, a, b, ensure_visible=True, move_playhead=False):
        if self.env is None:
            self.sel = (a, b) if b > a else None
            return
        self.sel = (a, b) if b - a > 0.05 else None
        if self.sel and ensure_visible:
            self.ensure_visible(a, b)
        if self.sel and move_playhead and not self.player.playing():
            self.playhead = a
            self._update_time()
        self._place_selection()
        self._place_playhead()
        self._update_sel_ui()

    def _update_sel_ui(self):
        if self.sel:
            a, b = self.sel
            self.sel_lbl.config(text=f"Selección {fmt_t(a)} – {fmt_t(b)}  ({b - a:.1f} s)")
            if not self.sel_frame.winfo_ismapped():
                self.sel_frame.pack(side="left", padx=(6, 0))
        else:
            self.sel_frame.pack_forget()

    # ── reproducción ─────────────────────────────────────────────────────────

    def _need_player(self):
        if self.env is None or not self.path:
            return False
        if not self.player.available:
            self._hover_text("No se encontró ffplay (instálalo con: brew install ffmpeg)")
            return False
        return True

    def toggle_play(self):
        if self.player.playing():
            self.pause()
        else:
            self.play_from(self.playhead)

    def play_from(self, t):
        if not self._need_player(): return
        if t >= self.duration - 0.2: t = 0.0
        self.player.play(self.path, [(t, None)])
        self._start_polling()

    def play_selection(self):
        if not self.sel or not self._need_player(): return
        a, b = self.sel
        self.player.play(self.path, [(a, b)])
        self._start_polling()

    def preview_cut(self):
        """Escucha cómo queda el corte: 3 s antes de la selección y 4 s después."""
        if not self.sel or not self._need_player(): return
        a, b = self.sel
        self.player.play(self.path, [(max(0.0, a - 3.0), a), (b, min(self.duration, b + 4.0))])
        self._start_polling()
        self._hover_text("✂ Probando el corte: se escucha lo anterior a la selección y se salta al final de ella")

    def pause(self):
        pos = self.player.poll()
        self.player.stop()
        if pos is not None:
            self.playhead = pos
        self._stop_polling()

    def stop(self):
        self.player.stop()
        self._stop_polling()

    def skip(self, d):
        t = min(self.duration, max(0.0, self.playhead + d))
        self.seek(t)

    def seek(self, t):
        self.playhead = t
        if self.player.playing():
            self.player.play(self.path, [(t, None)])
        self._place_playhead()
        self._update_time()

    def _start_polling(self):
        self.btn_play.config(text="⏸  Pausa")
        if self._poll_id is None:
            self._poll()

    def _stop_polling(self):
        if self._poll_id is not None:
            try: self.after_cancel(self._poll_id)
            except Exception: pass
        self._poll_id = None
        self.btn_play.config(text="▶  Reproducir")
        self._place_playhead()
        self._update_time()

    def _poll(self):
        pos = self.player.poll()
        if pos is None:
            self._poll_id = None
            self._stop_polling()
            return
        self.playhead = pos
        if self.follow.get() and not self._dragging:
            v0, v1 = self.view
            if pos > v1 - (v1 - v0) * 0.05 or pos < v0:
                span = v1 - v0
                self._set_view(pos - span * 0.1, pos + span * 0.9)
        self._place_playhead()
        self._update_time()
        self._poll_id = self.after(40, self._poll)

    def _update_time(self):
        self.time_lbl.config(text=f"{fmt_t(self.playhead)} / {fmt_t(self.duration, False)}")
