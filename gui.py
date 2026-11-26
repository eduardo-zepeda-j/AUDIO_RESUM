import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from tkinter import font as tkfont
import threading
import os
import re
import time
import math
import random
import webbrowser
import tempfile
import unicodedata
from urllib.parse import unquote
from typing import Optional

AUDIO_EXTENSIONS = {".mp3", ".wav", ".m4a", ".ogg", ".flac", ".aac", ".wma", ".webm"}

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
    HAS_DND = True
except ImportError:
    HAS_DND = False

import db
import suggestions as sugg_mod
import providers
from waveform import WaveformPanel
from main import main_pipeline

# ─── helpers ─────────────────────────────────────────────────────────────────

def _fmt_time(seconds: float) -> str:
    m = int(seconds // 60)
    s = int(seconds % 60)
    return f"{m:02d}:{s:02d}"

def _norm(text: str) -> str:
    """Minúsculas y sin acentos, para buscar 'oracion' y encontrar 'Oración'."""
    t = unicodedata.normalize("NFD", (text or "").lower())
    return "".join(c for c in t if unicodedata.category(c) != "Mn")

def _local_ts(utc_text: str) -> str:
    """SQLite guarda datetime('now') en UTC; se muestra en hora local."""
    from datetime import datetime, timezone
    try:
        dt = datetime.strptime(utc_text, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
        return dt.astimezone().strftime("%d/%m/%Y %H:%M")
    except (ValueError, TypeError):
        return utc_text or ""

def _fmt_conf(value) -> str:
    if isinstance(value, (int, float)):
        return f"{value:.0%}"
    return "—"

# ─── design tokens ───────────────────────────────────────────────────────────

BG          = "#0F172A"   # deep navy
PANEL       = "#111827"   # card bg
PANEL2      = "#1E293B"   # elevated surface
BORDER      = "#334155"   # subtle border

TEXT        = "#F8FAFC"
TEXT2       = "#CBD5E1"
TEXT3       = "#64748B"

BLUE        = "#3B82F6"
BLUE_DIM    = "#1D4ED8"

RED_DIM     = "#7F1D1D"
RED_TEXT    = "#FCA5A5"
GREEN_DIM   = "#14532D"
GREEN_TEXT  = "#86EFAC"
YELLOW_DIM  = "#713F12"
YELLOW_TEXT = "#FDE047"

# ─── fonts ───────────────────────────────────────────────────────────────────
# "Segoe UI" solo existe en Windows; en macOS Tk caía a una fuente de reemplazo
# con métricas distintas (textos cortados o desalineados). Se usa la fuente del
# sistema y, en macOS, un punto más porque los tamaños 7–8 quedaban ilegibles.

import sys
if sys.platform == "darwin":
    FONT_FAMILY, FONT_DELTA = "Helvetica Neue", 1
elif sys.platform.startswith("win"):
    FONT_FAMILY, FONT_DELTA = "Segoe UI", 0
else:
    FONT_FAMILY, FONT_DELTA = "DejaVu Sans", 0

def F(size, weight="normal"):
    return (FONT_FAMILY, size + FONT_DELTA, weight)

def _center_on(win, parent, w, h):
    """Centra una ventana (o Toplevel) sobre su padre / la pantalla."""
    win.update_idletasks()
    if parent is not None and parent.winfo_ismapped():
        x = parent.winfo_rootx() + (parent.winfo_width() - w) // 2
        y = parent.winfo_rooty() + (parent.winfo_height() - h) // 3
    else:
        x = (win.winfo_screenwidth() - w) // 2
        y = (win.winfo_screenheight() - h) // 3
    win.geometry(f"{w}x{h}+{max(0, x)}+{max(0, y)}")

def _rounded_rect(c, x1, y1, x2, y2, r, **kw):
    """Rectángulo redondeado limpio (cada esquina duplicada para que el
    suavizado no deforme los lados)."""
    r = max(0, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
    pts = [x1+r, y1,  x1+r, y1,  x2-r, y1,  x2-r, y1,  x2, y1,
           x2, y1+r,  x2, y1+r,  x2, y2-r,  x2, y2-r,  x2, y2,
           x2-r, y2,  x2-r, y2,  x1+r, y2,  x1+r, y2,  x1, y2,
           x1, y2-r,  x1, y2-r,  x1, y1+r,  x1, y1+r,  x1, y1]
    return c.create_polygon(pts, smooth=True, **kw)

# ─── flat label button (tk.Button ignora bg en macOS) ────────────────────────

class FlatButton(tk.Label):
    def __init__(self, parent, text, command=None, bg=PANEL, fg=TEXT3,
                 hover_bg=PANEL2, hover_fg=TEXT, font=None, padx=8, pady=3, **kw):
        super().__init__(parent, text=text, bg=bg, fg=fg, font=font or F(8),
                         padx=padx, pady=pady, cursor="hand2", **kw)
        self._command = command
        self._colors = (bg, fg)
        self._hover = (hover_bg, hover_fg)
        self._inside = False
        self.bind("<Enter>", self._enter)
        self.bind("<Leave>", self._leave)
        self.bind("<ButtonRelease-1>", self._release)

    def set_colors(self, bg, fg, hover_bg=None, hover_fg=None):
        self._colors = (bg, fg)
        if hover_bg: self._hover = (hover_bg, hover_fg or fg)
        self._paint()

    def _paint(self):
        bg, fg = self._hover if self._inside else self._colors
        self.config(bg=bg, fg=fg)

    def _enter(self, e): self._inside = True; self._paint()
    def _leave(self, e): self._inside = False; self._paint()

    def _release(self, e):
        if self._command and 0 <= e.x < self.winfo_width() and 0 <= e.y < self.winfo_height():
            self._command()

# ─── dark checkbox (selectcolor no funciona con el tema Aqua) ────────────────

class DarkCheck(tk.Frame):
    def __init__(self, parent, text, variable, bg=PANEL, **kw):
        super().__init__(parent, bg=bg, cursor="hand2", **kw)
        self._var = variable
        self._box = tk.Canvas(self, width=16, height=16, bg=bg, highlightthickness=0,
                              cursor="hand2")
        self._box.pack(side="left")
        self._lbl = tk.Label(self, text=text, font=F(8), fg=TEXT2, bg=bg,
                             padx=6, cursor="hand2")
        self._lbl.pack(side="left")
        for w in (self, self._box, self._lbl):
            w.bind("<Button-1>", self._toggle)
        variable.trace_add("write", lambda *a: self._draw())
        self._draw()

    def _toggle(self, e=None):
        self._var.set(not self._var.get())

    def _draw(self):
        c = self._box; c.delete("all")
        on = bool(self._var.get())
        _rounded_rect(c, 1, 1, 15, 15, 4, fill=BLUE if on else PANEL2,
                      outline=BLUE if on else BORDER)
        if on:
            c.create_line(4.5, 8.5, 7, 11, 11.5, 5, fill=TEXT, width=2,
                          capstyle="round", joinstyle="round")

# ─── custom rounded button ───────────────────────────────────────────────────

class RoundedButton(tk.Canvas):
    def __init__(self, parent, text, command=None, width=140, height=36,
                 radius=8, bg_color=BLUE, bg_hover=BLUE_DIM,
                 fg_color=TEXT, font_size=10, font_weight="bold",
                 border_color=None, bg_disabled="#334155", fg_disabled=TEXT3,
                 parent_bg=None, **kwargs):
        pbg = parent_bg or PANEL
        super().__init__(parent, width=width, height=height,
                         bg=pbg, highlightthickness=0, **kwargs)
        self._text = text
        self._command = command
        self._radius = radius
        self._bg = bg_color
        self._bg_hover = bg_hover
        self._fg = fg_color
        self._font_size = font_size
        self._font_weight = font_weight
        self._border = border_color
        self._bg_disabled = bg_disabled
        self._fg_disabled = fg_disabled
        self._state = "normal"
        self._hover = False
        self._pressed = False
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)
        # Redibujar cuando el widget toma su tamaño real (antes de mostrarse
        # winfo_width() vale 1 y el botón se dibujaba deforme).
        self.bind("<Configure>", lambda e: self._draw())
        self._draw()

    def _size(self):
        w, h = self.winfo_width(), self.winfo_height()
        if w <= 1 or h <= 1:
            w, h = int(self["width"]), int(self["height"])
        return w, h

    def _draw(self):
        self.delete("all")
        w, h = self._size()
        disabled = self._state == "disabled"
        fill = (self._bg_disabled if disabled
                else self._bg_hover if (self._hover or self._pressed) else self._bg)
        fg = self._fg_disabled if disabled else self._fg
        outline = self._border if (self._border and not disabled) else fill
        # Inset de 1 px: antes el contorno quedaba recortado en el borde
        # derecho/inferior del canvas.
        _rounded_rect(self, 1, 1, w - 1, h - 1, self._radius,
                      fill=fill, outline=outline, width=1)
        dy = 1 if self._pressed else 0
        self.create_text(w / 2, h / 2 + dy, text=self._text, fill=fg,
                         font=F(self._font_size, self._font_weight),
                         anchor="center")

    def _on_enter(self, e):
        self._hover = True
        if self._state == "normal":
            self._draw()

    def _on_leave(self, e):
        self._hover = False
        self._pressed = False
        self._draw()

    def _on_press(self, e):
        if self._state == "normal":
            self._pressed = True
            self._draw()

    def _on_release(self, e):
        was = self._pressed
        self._pressed = False
        inside = 0 <= e.x < self.winfo_width() and 0 <= e.y < self.winfo_height()
        self._draw()
        if was and inside and self._state == "normal" and self._command:
            self._command()

    def config_state(self, state):
        self._state = state
        self._pressed = False
        self.configure(cursor="hand2" if state == "normal" else "arrow")
        self._draw()

    def config_text(self, text):
        self._text = text
        self._draw()


# ─── animated waveform ───────────────────────────────────────────────────────

class WaveformCanvas(tk.Canvas):
    def __init__(self, parent, width=280, height=38, bg=BG, **kwargs):
        kwargs["bg"] = bg
        kwargs.setdefault("highlightthickness", 0)
        super().__init__(parent, width=width, height=height, **kwargs)
        self._bars = [random.uniform(0.1, 0.9) for _ in range(36)]
        self._phase = 0.0
        self._active = False
        self._after_id = None
        self._items = []
        self.bind("<Configure>", lambda e: self._draw(rebuild=True))
        self._draw(rebuild=True)

    def _draw(self, rebuild=False):
        w, h = self.winfo_width(), self.winfo_height()
        if w <= 1 or h <= 1:
            w, h = int(self["width"]), int(self["height"])
        n = len(self._bars)
        # Barras y separaciones uniformes centradas (antes quedaban amontonadas
        # a la izquierda porque el ancho se leía antes de mostrar la ventana).
        step = w / n
        bw = max(2, step * 0.55)
        cy = h / 2
        if rebuild or len(self._items) != n:
            self.delete("all")
            self._items = [self.create_rectangle(0, 0, 0, 0, outline="") for _ in range(n)]
        # Se actualizan coordenadas en lugar de borrar/crear 36 rectángulos por
        # cuadro: elimina el parpadeo de la animación.
        for i, amp in enumerate(self._bars):
            x = i * step + (step - bw) / 2
            bh = max(2, amp * h * 0.85)
            color = BLUE if amp > 0.6 else "#60A5FA" if amp > 0.35 else "#1E40AF"
            self.coords(self._items[i], x, cy - bh / 2, x + bw, cy + bh / 2)
            self.itemconfigure(self._items[i], fill=color)

    def start_animation(self):
        self._active = True
        self._animate()

    def stop_animation(self):
        self._active = False
        if self._after_id:
            try: self.after_cancel(self._after_id)
            except: pass
        self._bars = [random.uniform(0.1, 0.5) for _ in range(36)]
        self._draw()

    def _animate(self):
        if not self._active:
            return
        self._phase += 0.2
        for i in range(len(self._bars)):
            self._bars[i] = max(0.05, min(1.0,
                0.5 + 0.4 * math.sin(self._phase + i * 0.45)
                + random.uniform(-0.08, 0.08)))
        self._draw()
        self._after_id = self.after(55, self._animate)


# ─── main app ────────────────────────────────────────────────────────────────

class AudioResumApp:
    def __init__(self):
        if HAS_DND:
            self.root = TkinterDnD.Tk()
        else:
            self.root = tk.Tk()

        self.root.title("AUDIO_RESUM")
        self.root.minsize(1080, 790)
        self.root.configure(bg=BG)

        self.audio_path: Optional[str] = None
        self.processing = False
        self._anim_id = None
        self._elapsed_id = None
        self._elapsed_start = 0.0
        self._last_result: Optional[dict] = None
        self._transcription_only = False
        self._cancel_requested = False
        self._cached_segments = None
        self._all_segments = []
        self._cut_indices = set()
        self._filter_active = "TODOS"
        self._suggestions = None
        self._mark_start = None
        self._mark_impact = set()
        self._mark_skip = set()
        self._sugg_collapsed = False
        self._stat_vars = {}
        self._spinner_idx = 0

        result = self._detect_models()
        self._llm_models        = result["display_names"]
        self._display_to_model  = result["display_to_model"]
        self._model_type_map    = result["model_type_map"]
        raw_default = result["default"]
        self._llm_default = raw_default
        for disp, raw in self._display_to_model.items():
            if raw == raw_default:
                self._llm_default = disp
                break

        self._configure_ttk()
        self._build_ui()
        self._center_window()
        self.root.after(120, self._update_model_type_label)

    # ── model detection ───────────────────────────────────────────────────────

    CLOUD_MODELS = {
        "llama3.2:latest","llama3.2:1b","llama3.2:3b",
        "llama3.1:latest","llama3.1:8b",
        "mistral:latest","mistral:7b",
        "phi4:latest","phi4:14b",
        "gemma4:latest","gemma4:2b","gemma4:9b","gemma4:27b",
        "gemma3:latest","gemma3:1b","gemma3:12b",
        "qwen2.5:latest","qwen2.5:7b","qwen2.5:14b",
        "deepseek-r1:latest","deepseek-r1:7b","deepseek-r1:14b",
    }
    CLAUDE_CLI_MODELS = {
        "claude-cli:sonnet": "Claude Sonnet (tu cuenta)",
        "claude-cli:opus":   "Claude Opus (tu cuenta)",
        "claude-cli:haiku":  "Claude Haiku (tu cuenta)",
    }
    BEDROCK_MODELS = {
        "anthropic.claude-3-5-sonnet-20241022-v2:0": "Claude 3.5 Sonnet v2",
        "anthropic.claude-3-5-haiku-20241022-v1:0": "Claude 3.5 Haiku",
        "anthropic.claude-3-haiku-20240307-v1:0": "Claude 3 Haiku",
        "meta.llama3-1-8b-instruct-v1:0": "Llama 3.1 8B",
        "amazon.nova-pro-v1:0": "Nova Pro",
        "amazon.nova-lite-v1:0": "Nova Lite",
    }

    def _detect_lm_studio_models(self):
        try:
            import urllib.request, json
            url = os.environ.get("LM_STUDIO_BASE_URL", "http://127.0.0.1:1234")
            with urllib.request.urlopen(f"{url}/v1/models", timeout=2) as r:
                data = json.loads(r.read())
                return {m.get("id"): "lm_studio" for m in data.get("data", []) if m.get("id")}
        except:
            return {}

    # Credenciales de AWS en el Llavero de macOS (antes en .aws_config.json)
    def _load_aws_config(self):
        try:
            return providers.load_aws()
        except Exception:
            return {"access_key":"","secret_key":"","region":"us-east-1","api_key":""}

    def _save_aws_config(self, ak, sk, region, api_key=""):
        providers.save_aws(ak, sk, region, api_key)

    def _fetch_bedrock_models(self, ak, sk, region):
        try:
            import boto3 as b3
            kw = {"region_name": region}
            if ak and sk:
                kw["aws_access_key_id"] = ak
                kw["aws_secret_access_key"] = sk
            resp = b3.client("bedrock", **kw).list_foundation_models()
            seen, models = set(), []
            for m in resp.get("modelSummaries", []):
                if "TEXT" in m.get("outputModalities",[]) and "TEXT" in m.get("inputModalities",[]):
                    cid = re.sub(r':\d+k$', '', m["modelId"])
                    if cid not in seen:
                        seen.add(cid)
                        models.append({"id":cid,"name":m.get("modelName",cid),"provider":m.get("providerName","")})
            return (sorted(models, key=lambda x:(x["provider"],x["name"])), None) if models else (None,"No models")
        except Exception as e:
            return None, str(e)

    def _detect_bedrock_models(self):
        cfg = self._load_aws_config()
        if cfg.get("access_key") and cfg.get("secret_key"):
            models, _ = self._fetch_bedrock_models(cfg["access_key"], cfg["secret_key"], cfg.get("region","us-east-1"))
            if models:
                return {m["id"]:m["name"] for m in models}
        return dict(self.BEDROCK_MODELS)

    def _detect_models(self):
        local = set()
        try:
            import ollama
            resp = ollama.list()
            local = {m.model for m in resp.models if m.model}
        except: pass
        lm = self._detect_lm_studio_models()
        dn, tm, dtm = [], {}, {}
        # Claude vía Claude Code (usa tu cuenta de Claude, sin API key)
        for mid, mname in self.CLAUDE_CLI_MODELS.items():
            d = mname; dn.append(d); dtm[d]=mid; tm[mid]="claude_cli"
        # Modelos por API key (Claude, OpenAI, Gemini) configurados por el usuario
        for prov, models in providers.configured_providers().items():
            mt = providers.PROVIDERS[prov]["model_type"]
            for m in models:
                d = f"{m['name']}  · API"
                if d in dtm: d = f"{m['name']} ({m['id']})  · API"
                dn.append(d); dtm[d]=m["id"]; tm[m["id"]]=mt
        for m in sorted(local):
            d = m; dn.append(d); dtm[d]=m; tm[m]="local"
        for m in sorted(lm):
            if m not in local:
                d = m; dn.append(d); dtm[d]=m; tm[m]="lm_studio"
        for m in sorted(self.CLOUD_MODELS):
            if m not in local and m not in lm:
                d = m; dn.append(d); dtm[d]=m; tm[m]="cloud"
        for mid, mname in sorted(self._detect_bedrock_models().items(), key=lambda x:x[1]):
            if mid not in local and mid not in lm:
                d = mname; dn.append(d); dtm[d]=mid; tm[mid]="bedrock"
        default = "claude-cli:sonnet"  # Claude Sonnet (tu cuenta)
        if default not in tm:
            default = next(iter(sorted(local))) if local else (dn[0] if dn else "gemma4:latest")
        return {"default":default,"display_names":dn,"display_to_model":dtm,"model_type_map":tm}

    def _get_actual_model(self, d): return self._display_to_model.get(d, d)
    def _get_model_type(self, m): return self._model_type_map.get(m, "local")

    def _update_model_type_label(self, event=None):
        mtype = self._get_model_type(self._get_actual_model(self.llm_var.get()))
        # Fondo acorde a cada color (antes el fondo verde quedaba fijo y el
        # texto naranja/azul se veía sobre verde).
        lbl = {"cloud":("Cloud","#60A5FA","#172554"),
               "lm_studio":("LM Studio","#FB923C","#431407"),
               "bedrock":("Bedrock","#FBBF24","#422006"),
               "local":("Local","#4ADE80","#052E16"),
               "claude_cli":("Claude","#E8957A","#3B1A10"),
               **{v["model_type"]: v["badge"] for v in providers.PROVIDERS.values()},
               }.get(mtype,("Local","#4ADE80","#052E16"))
        self.model_type_label.config(text=lbl[0], fg=lbl[1], bg=lbl[2])

    def _refresh_models(self, fetch_remote=True):
        if fetch_remote:
            # Las listas de los proveedores por API se consultan en segundo plano.
            self._set_status("Actualizando modelos…")
            box = {}
            th = threading.Thread(target=lambda: (providers.refresh_models(), box.setdefault("ok", 1)),
                                  daemon=True)
            th.start()
            def wait():
                if th.is_alive(): self.root.after(150, wait)
                else: self._refresh_models(fetch_remote=False)
            self.root.after(150, wait)
            return
        r = self._detect_models()
        if r["display_names"]:
            self._display_to_model = r["display_to_model"]
            self._model_type_map   = r["model_type_map"]
            cur = self.llm_var.get()
            self.llm_combo["values"] = r["display_names"]
            if cur not in r["display_names"]:
                self.llm_var.set(r["display_names"][0])
            self._update_model_type_label()
        self._set_status("Modelos actualizados")

    # ── TTK styles ────────────────────────────────────────────────────────────

    def _configure_ttk(self):
        s = ttk.Style()
        s.theme_use("clam")
        s.configure(".", background=BG, foreground=TEXT, font=F(10), fieldbackground=PANEL2,
                    bordercolor=BORDER, lightcolor=PANEL2, darkcolor=PANEL2,
                    focuscolor=BLUE, troughcolor=PANEL)
        # En "clam" lightcolor/darkcolor dibujan un bisel claro alrededor de
        # treeview, scrollbars y combobox: se igualan al fondo para que no
        # aparezcan líneas grises/blancas sueltas.
        s.configure("Dark.Treeview", background=PANEL, fieldbackground=PANEL,
                    foreground=TEXT2, rowheight=34, font=F(9),
                    bordercolor=BORDER, lightcolor=PANEL, darkcolor=PANEL,
                    borderwidth=1, relief="flat")
        s.layout("Dark.Treeview", [("Treeview.field", {"sticky": "nswe", "border": 1,
                 "children": [("Treeview.padding", {"sticky": "nswe",
                 "children": [("Treeview.treearea", {"sticky": "nswe"})]})]})])
        s.configure("Dark.Treeview.Heading", background=PANEL2, foreground=TEXT3,
                    font=F(8,"bold"), relief="flat", borderwidth=0,
                    bordercolor=PANEL2, lightcolor=PANEL2, darkcolor=PANEL2,
                    padding=(8, 6))
        s.map("Dark.Treeview",
              background=[("selected","#1E3A5F")], foreground=[("selected",TEXT)])
        s.map("Dark.Treeview.Heading",
              background=[("pressed",BORDER),("active",BORDER)],
              foreground=[("active",TEXT2)],
              relief=[("pressed","flat"),("active","flat")])
        for orient in ("Vertical", "Horizontal"):
            st = f"Dark.{orient}.TScrollbar"
            s.configure(st, background=PANEL2, troughcolor=PANEL,
                        bordercolor=PANEL, lightcolor=PANEL2, darkcolor=PANEL2,
                        arrowcolor=TEXT3, gripcount=0, relief="flat",
                        width=10, arrowsize=10)
            s.map(st, background=[("pressed",BORDER),("active",BORDER),("disabled",PANEL)],
                  arrowcolor=[("disabled",PANEL2),("active",TEXT2)],
                  lightcolor=[("active",BORDER)], darkcolor=[("active",BORDER)])
        s.configure("Wave.Horizontal.TProgressbar",
                    background=BLUE, troughcolor=PANEL2,
                    bordercolor=BG, lightcolor=BLUE, darkcolor=BLUE, thickness=4)
        s.configure("Dark.TCombobox",
                    background=PANEL2, foreground=TEXT, fieldbackground=PANEL2,
                    arrowcolor=TEXT3, bordercolor=BORDER,
                    lightcolor=PANEL2, darkcolor=PANEL2, padding=(6, 3),
                    selectbackground=PANEL2, selectforeground=TEXT)
        s.map("Dark.TCombobox",
              fieldbackground=[("readonly",PANEL2),("disabled",PANEL)],
              foreground=[("disabled",TEXT3),("readonly",TEXT)],
              background=[("active",BORDER),("pressed",BORDER)],
              bordercolor=[("focus",BLUE),("active",BORDER)],
              arrowcolor=[("active",TEXT),("disabled",TEXT3)],
              selectbackground=[("readonly",PANEL2)],
              selectforeground=[("readonly",TEXT)])
        # La lista desplegable del combobox es un tk.Listbox: sin esto salía
        # blanca sobre la interfaz oscura.
        self.root.option_add("*TCombobox*Listbox.background", PANEL2)
        self.root.option_add("*TCombobox*Listbox.foreground", TEXT)
        self.root.option_add("*TCombobox*Listbox.selectBackground", BLUE_DIM)
        self.root.option_add("*TCombobox*Listbox.selectForeground", TEXT)
        self.root.option_add("*TCombobox*Listbox.font", F(9))
        self.root.option_add("*TCombobox*Listbox.borderWidth", 0)
        self.root.option_add("*TCombobox*Listbox.relief", "flat")

    # ── UI builder ────────────────────────────────────────────────────────────

    def _build_ui(self):
        self.whisper_var = tk.StringVar(value="base")
        self.llm_var     = tk.StringVar(value=self._llm_default)
        self.target_var  = tk.StringVar(value="")
        self.deep_var    = tk.BooleanVar(value=False)

        # ── Header ──────────────────────────────────────────────────────────
        hdr = tk.Frame(self.root, bg=BG, height=56)
        hdr.pack(fill="x")
        hdr.pack_propagate(False)
        tk.Frame(self.root, bg=BORDER, height=1).pack(fill="x")

        # Logo
        logo = tk.Frame(hdr, bg=BG)
        logo.pack(side="left", padx=(22,0))
        tk.Label(logo, text="◈", font=F(20), fg=BLUE, bg=BG).pack(side="left")
        tk.Label(logo, text="AUDIO_RESUM", font=F(14,"bold"),
                 fg=TEXT, bg=BG).pack(side="left", padx=(6,0))
        tk.Frame(logo, bg=BORDER, width=1, height=18).pack(side="left", padx=(14,0))
        tk.Label(logo, text="Transcripción & Análisis IA",
                 font=F(9), fg=TEXT3, bg=BG).pack(side="left", padx=(14,0))

        # Right side of header
        hdr_right = tk.Frame(hdr, bg=BG)
        hdr_right.pack(side="right", padx=(0,20))
        self.header_status = tk.Label(hdr_right, text="Listo",
                                       font=F(8,"bold"), width=12,
                                       fg=GREEN_TEXT, bg=GREEN_DIM, padx=10, pady=4)
        self.header_status.pack(side="right", padx=(14,0))
        self._waveform = WaveformCanvas(hdr_right, width=240, height=38, bg=BG)
        self._waveform.pack(side="right")

        # ── Body ─────────────────────────────────────────────────────────────
        body = tk.Frame(self.root, bg=BG)
        body.pack(fill="both", expand=True)

        # Sidebar
        sidebar = tk.Frame(body, bg=PANEL, width=310)
        sidebar.pack(side="left", fill="y")
        sidebar.pack_propagate(False)
        tk.Frame(body, bg=BORDER, width=1).pack(side="left", fill="y")

        # Content
        content = tk.Frame(body, bg=BG)
        content.pack(side="left", fill="both", expand=True)

        self._build_sidebar(sidebar)
        self._build_content(content)

    # ── Sidebar ───────────────────────────────────────────────────────────────

    def _build_sidebar(self, p):
        # -- Drop zone --
        dz = tk.Frame(p, bg=PANEL, padx=16, pady=16)
        dz.pack(fill="x")
        tk.Label(dz, text="ARCHIVO DE AUDIO", font=F(7,"bold"),
                 fg=TEXT3, bg=PANEL, anchor="w").pack(fill="x", pady=(0,8))

        self.drop_canvas = tk.Canvas(dz, height=96, bg=PANEL2,
                                      highlightthickness=1,
                                      highlightbackground=BORDER,
                                      cursor="hand2", relief="flat")
        self.drop_canvas.pack(fill="x")
        if HAS_DND:
            self.drop_canvas.drop_target_register(DND_FILES)
            self.drop_canvas.dnd_bind("<<Drop>>", self._on_drop)
        self.drop_canvas.bind("<Button-1>", lambda e: self._browse_file())
        self.drop_canvas.bind("<Enter>", self._drop_hover_on)
        self.drop_canvas.bind("<Leave>", self._drop_hover_off)
        self._drop_state = {"hover": False, "loaded": False, "fname": ""}
        self.drop_canvas.bind("<Configure>", lambda e: self._draw_drop_zone(**self._drop_state))

        self.file_label = tk.Label(dz, text="Ningún archivo seleccionado",
                                    font=F(8), fg=TEXT3, bg=PANEL,
                                    wraplength=265, anchor="w", justify="left")
        self.file_label.pack(anchor="w", pady=(5,0))

        tk.Frame(p, bg=BORDER, height=1).pack(fill="x", padx=16)

        # -- Config --
        cfg = tk.Frame(p, bg=PANEL, padx=16, pady=12)
        cfg.pack(fill="x")
        tk.Label(cfg, text="CONFIGURACIÓN", font=F(7,"bold"),
                 fg=TEXT3, bg=PANEL).pack(anchor="w", pady=(0,10))

        # Whisper
        r1 = tk.Frame(cfg, bg=PANEL)
        r1.pack(fill="x", pady=(0,6))
        tk.Label(r1, text="Whisper", font=F(8), fg=TEXT3,
                 bg=PANEL, width=10, anchor="w").pack(side="left")
        self.whisper_combo = ttk.Combobox(r1, textvariable=self.whisper_var,
                                           values=["tiny","base","small","medium","large","large-v3-turbo"],
                                           width=8, style="Dark.TCombobox", state="readonly",
                                           font=F(9))
        self.whisper_combo.pack(side="left", fill="x", expand=True)

        # LLM — etiqueta, tipo y ↻ en una línea; el combobox debajo a todo el
        # ancho (en una sola fila el nombre del modelo quedaba cortado).
        r2 = tk.Frame(cfg, bg=PANEL)
        r2.pack(fill="x", pady=(4,4))
        tk.Label(r2, text="Modelo LLM", font=F(8), fg=TEXT3,
                 bg=PANEL, anchor="w").pack(side="left")
        FlatButton(r2, "↻", self._refresh_models, bg=PANEL, fg=TEXT3,
                   hover_bg=PANEL2, hover_fg=TEXT, font=F(11),
                   padx=5, pady=0).pack(side="right")
        self.model_type_label = tk.Label(r2, text="", font=F(7,"bold"),
                                          bg=GREEN_DIM, fg=GREEN_TEXT, padx=6, pady=1)
        self.model_type_label.pack(side="right", padx=(0,4))
        self.llm_combo = ttk.Combobox(cfg, textvariable=self.llm_var,
                                       values=self._llm_models, width=6,
                                       style="Dark.TCombobox", font=F(9),
                                       state="readonly" if self._llm_models else "normal")
        self.llm_combo.pack(fill="x", pady=(0,8))
        self.llm_combo.bind("<<ComboboxSelected>>", self._update_model_type_label)
        # Evita el texto resaltado (selección azul) que quedaba en el campo
        # después de elegir una opción.
        for cb in (self.whisper_combo, self.llm_combo):
            cb.bind("<<ComboboxSelected>>", lambda e: e.widget.selection_clear(), add="+")

        # Target
        r3 = tk.Frame(cfg, bg=PANEL)
        r3.pack(fill="x", pady=(0,6))
        tk.Label(r3, text="Dur. objetivo", font=F(8), fg=TEXT3,
                 bg=PANEL, width=10, anchor="w").pack(side="left")
        self.target_entry = tk.Entry(r3, textvariable=self.target_var, width=6,
                                      font=F(9), bg=PANEL2, fg=TEXT,
                                      insertbackground=TEXT, relief="flat",
                                      highlightthickness=1, highlightbackground=BORDER,
                                      highlightcolor=BLUE)
        self.target_entry.pack(side="left", ipady=3)
        tk.Label(r3, text="min", font=F(8), fg=TEXT3,
                 bg=PANEL, padx=4).pack(side="left")

        # Deep analysis
        r4 = tk.Frame(cfg, bg=PANEL)
        r4.pack(fill="x", pady=(0,4))
        DarkCheck(r4, "Análisis profundo", self.deep_var, bg=PANEL).pack(anchor="w", pady=(2,0))

        # AWS
        FlatButton(cfg, "⚙  Proveedores y API keys", self._show_providers_dialog,
                   bg=PANEL, fg=TEXT3, hover_bg=PANEL2, hover_fg=TEXT2,
                   font=F(8), padx=4, pady=3).pack(anchor="w", pady=(6,0))

        tk.Frame(p, bg=BORDER, height=1).pack(fill="x", padx=16)

        # -- Buttons --
        bf = tk.Frame(p, bg=PANEL, padx=16, pady=14)
        bf.pack(fill="x")

        self.process_btn = RoundedButton(
            bf, "Analizar con IA", self._start_processing,
            width=276, height=42, radius=8,
            bg_color=BLUE, bg_hover=BLUE_DIM, fg_color=TEXT,
            font_size=10, font_weight="bold", parent_bg=PANEL)
        self.process_btn.pack(fill="x", pady=(0,8))
        self.process_btn.config_state("disabled")

        self.transcribe_btn = RoundedButton(
            bf, "Solo Transcribir", self._start_transcription_only,
            width=276, height=36, radius=8,
            bg_color=PANEL2, bg_hover=BORDER, fg_color=TEXT2,
            border_color=BORDER, font_size=9, font_weight="normal", parent_bg=PANEL)
        self.transcribe_btn.pack(fill="x", pady=(0,8))
        self.transcribe_btn.config_state("disabled")

        row_btns = tk.Frame(bf, bg=PANEL)
        row_btns.pack(fill="x")
        row_btns.columnconfigure(0, weight=1, uniform="rb")
        row_btns.columnconfigure(1, weight=1, uniform="rb")
        self.history_btn = RoundedButton(
            row_btns, "Historial", self._show_history,
            width=132, height=32, radius=6,
            bg_color=PANEL2, bg_hover=BORDER, fg_color=TEXT2,
            border_color=BORDER, font_size=8, font_weight="normal", parent_bg=PANEL)
        self.history_btn.grid(row=0, column=0, sticky="ew", padx=(0,4))

        self.export_btn = RoundedButton(
            row_btns, "Exportar", self._export_transcript,
            width=132, height=32, radius=6,
            bg_color=PANEL2, bg_hover=BORDER, fg_color=TEXT2,
            border_color=BORDER, font_size=8, font_weight="normal", parent_bg=PANEL)
        self.export_btn.grid(row=0, column=1, sticky="ew", padx=(4,0))
        self.export_btn.config_state("disabled")

        self.plain_btn = RoundedButton(
            bf, "Extraer texto plano", self._export_plain_text,
            width=276, height=32, radius=6,
            bg_color=PANEL2, bg_hover=BORDER, fg_color=TEXT2,
            border_color=BORDER, font_size=8, font_weight="normal", parent_bg=PANEL)
        self.plain_btn.pack(fill="x", pady=(8,0))
        self.plain_btn.config_state("disabled")

        self.cancel_btn = RoundedButton(
            bf, "Cancelar", self._cancel_processing,
            width=276, height=32, radius=6,
            bg_color="#7F1D1D", bg_hover="#991B1B", fg_color=RED_TEXT,
            font_size=9, font_weight="bold", parent_bg=PANEL)
        # hidden until processing

        tk.Frame(p, bg=BORDER, height=1).pack(fill="x", padx=16)

        # -- Stats mini panel --
        self.stats_outer = tk.Frame(p, bg=PANEL, padx=16, pady=10)
        self.stats_outer.pack(fill="x")
        self._build_stats()

    def _build_stats(self):
        for w in self.stats_outer.winfo_children():
            w.destroy()
        tk.Label(self.stats_outer, text="ESTADÍSTICAS", font=F(7,"bold"),
                 fg=TEXT3, bg=PANEL).pack(anchor="w", pady=(0,6))
        row = tk.Frame(self.stats_outer, bg=PANEL)
        row.pack(fill="x")
        self._stat_vars = {}
        # grid con columnas uniformes: con pack las tarjetas tenían anchos
        # distintos según el número y sobraba margen a la derecha.
        for i, (lbl, val, color, bg) in enumerate([
            ("Total",   "—", TEXT2,       PANEL2),
            ("Relev.",  "—", GREEN_TEXT,  "#052E16"),
            ("Redund.", "—", RED_TEXT,    "#450A0A"),
        ]):
            row.columnconfigure(i, weight=1, uniform="stat")
            card = tk.Frame(row, bg=bg, padx=6, pady=6)
            card.grid(row=0, column=i, sticky="nsew",
                      padx=(0 if i == 0 else 3, 0 if i == 2 else 3))
            v = tk.StringVar(value=val)
            self._stat_vars[lbl] = v
            tk.Label(card, textvariable=v, font=F(15,"bold"),
                     fg=color, bg=bg).pack()
            tk.Label(card, text=lbl, font=F(7),
                     fg=TEXT3, bg=bg).pack()

    def _update_stats(self, result):
        if not self._stat_vars: return
        self._stat_vars.get("Total",  tk.StringVar()).set(str(result.get("total",0)))
        self._stat_vars.get("Relev.", tk.StringVar()).set(str(result.get("relevant",0)))
        self._stat_vars.get("Redund.",tk.StringVar()).set(str(result.get("redundant",0)))

    # ── Content ───────────────────────────────────────────────────────────────

    def _build_content(self, p):
        # Progress bar area
        prog = tk.Frame(p, bg=BG, padx=22)
        prog.pack(fill="x", pady=(14, 0))
        pt = tk.Frame(prog, bg=BG)
        pt.pack(fill="x", pady=(0,5))
        self.status_label = tk.Label(pt, text="Carga un audio para comenzar",
                                      font=F(9), fg=TEXT3, bg=BG, anchor="w")
        self.status_label.pack(side="left", fill="x", expand=True)
        self.elapsed_label = tk.Label(pt, text="", font=F(9,"bold"),
                                       fg=BLUE, bg=BG)
        self.elapsed_label.pack(side="right")
        self.progress_bar = ttk.Progressbar(prog, mode="determinate",
                                             style="Wave.Horizontal.TProgressbar")
        self.progress_bar.pack(fill="x")

        # Filter bar — dos filas: clasificación de la IA y sugerencias de edición.
        # Cada botón muestra cuántos segmentos tiene.
        fb = tk.Frame(p, bg=BG, padx=22, pady=8)
        fb.pack(fill="x")
        self._filter_btns = {}
        self._filter_labels = {}
        GROUPS = [
            ("CLASIFICACIÓN", [
                ("Todos",           "TODOS",      TEXT2,       PANEL2),
                ("Relevantes",      "RELEVANT",   GREEN_TEXT,  "#052E16"),
                ("Redundantes",     "REDUNDANT",  RED_TEXT,    "#450A0A"),
                ("Contextuales",    "CONTEXTUAL", YELLOW_TEXT, "#422006"),
            ]),
            ("SUGERENCIAS", [
                ("▶ Desde el inicio", "FROM_START", "#93C5FD",  "#172554"),
                ("★ Mayor impacto",   "IMPACT",     "#FBBF24",  "#3A2A06"),
                ("✕ Prescindibles",   "SKIP",       RED_TEXT,   "#450A0A"),
                ("✂ Cortes",          "CUT",        TEXT2,      PANEL2),
            ]),
        ]
        for g, (caption, items) in enumerate(GROUPS):
            row = tk.Frame(fb, bg=BG)
            row.pack(fill="x", pady=(0 if g == 0 else 4, 0))
            tk.Label(row, text=caption, font=F(7,"bold"), fg=TEXT3, bg=BG,
                     width=14, anchor="w").pack(side="left")
            for lbl, val, fg, abg in items:
                btn = FlatButton(row, lbl, lambda v=val: self._apply_filter(v),
                                 bg=BG, fg=TEXT3, hover_bg=PANEL2, hover_fg=TEXT,
                                 font=F(8,"bold"), padx=10, pady=4)
                btn.pack(side="left", padx=(0,6))
                self._filter_btns[val] = (btn, fg, abg)
                self._filter_labels[val] = lbl
            if g == 0:
                self._build_search(row)
        self._paint_filters()

        # El resumen va en su propia fila: antes compartía la barra de filtros
        # y, al traer "Tema: …" en dos líneas, empujaba/cortaba los botones.
        self.summary_var = tk.StringVar(value="")
        sm = tk.Frame(p, bg=BG, padx=22)
        sm.pack(fill="x")
        self.summary_label = tk.Label(sm, textvariable=self.summary_var, font=F(8),
                                      fg=TEXT3, bg=BG, anchor="w", justify="left")
        self.summary_label.pack(fill="x", pady=(0,8))
        sm.bind("<Configure>", lambda e: self.summary_label.config(
            wraplength=max(200, e.width - 44)))

        # Sugerencias de edición (se muestra cuando hay resultados)
        self._build_suggestions_panel(p)

        # Forma de onda + reproductor (se muestra al cargar un audio)
        theme = dict(BG=BG, PANEL=PANEL, PANEL2=PANEL2, BORDER=BORDER, TEXT=TEXT,
                     TEXT2=TEXT2, TEXT3=TEXT3, BLUE=BLUE, BLUE_DIM=BLUE_DIM)
        self.wave = WaveformPanel(p, theme, F, on_seek=self._on_wave_seek,
                                  on_locate=self._locate_audio_dialog, padx=22)
        self._wave_rec_id = None
        self._wave_from_click = False

        # Table
        tf = tk.Frame(p, bg=BG, padx=22)
        tf.pack(fill="both", expand=True, pady=(0, 12))
        self._table_frame = tf
        cols = ("time","text","classification","confidence","reasoning")
        self.tree = ttk.Treeview(tf, columns=cols, show="headings",
                                  style="Dark.Treeview", selectmode="extended")
        for col, hd, w, mw, stretch, anch in [
            ("time",           "Tiempo",        108, 80,  False, "center"),
            ("text",           "Texto",         480, 140, True,  "w"),
            ("classification", "Clasificación", 150, 90,  False, "center"),
            ("confidence",     "Confianza",     80,  55,  False, "center"),
            ("reasoning",      "Razón",         260, 80,  False, "w"),
        ]:
            self.tree.heading(col, text=hd, anchor=anch)
            self.tree.column(col, width=w, minwidth=mw, stretch=stretch, anchor=anch)

        self.tree.tag_configure("RELEVANT",  background="#052E16", foreground=GREEN_TEXT)
        self.tree.tag_configure("REDUNDANT", background="#450A0A", foreground=RED_TEXT)
        self.tree.tag_configure("CONTEXTUAL",background="#422006", foreground=YELLOW_TEXT)
        self.tree.tag_configure("PENDING",   background=PANEL,     foreground=TEXT3)
        # Segmentos marcados para cortar: etiqueta propia por clase (una tag
        # genérica "CUT" competía con la del color y no siempre se aplicaba).
        for k, bg in (("RELEVANT","#0A2016"),("REDUNDANT","#2A0E0E"),
                      ("CONTEXTUAL","#2A1A08"),("PENDING",PANEL)):
            self.tree.tag_configure(f"{k}_CUT", background=bg, foreground=TEXT3)
        vsb = ttk.Scrollbar(tf, orient="vertical", command=self.tree.yview,
                             style="Dark.Vertical.TScrollbar")
        hsb = ttk.Scrollbar(tf, orient="horizontal", command=self.tree.xview,
                             style="Dark.Horizontal.TScrollbar")
        self.tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        # grid: con pack, la barra horizontal quedaba en un hueco de ancho
        # cero entre la tabla y la barra vertical (invisible / parpadeante).
        tf.rowconfigure(0, weight=1); tf.columnconfigure(0, weight=1)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        self.tree.bind("<Double-1>", self._on_tree_double_click)
        self.tree.bind("<<TreeviewSelect>>", self._on_tree_select)

        # Bottom toolbar
        bot = tk.Frame(p, bg=BG, padx=22)
        bot.pack(fill="x", pady=(0, 10))
        self.print_btn = RoundedButton(
            bot, "Ver Reporte HTML", self._print_report,
            width=170, height=30, radius=6,
            bg_color=PANEL2, bg_hover=BORDER, fg_color=TEXT2,
            border_color=BORDER, font_size=8, font_weight="normal", parent_bg=BG)
        self.print_btn.pack(side="left")
        self.print_btn.config_state("disabled")

    # ── Sugerencias de edición ────────────────────────────────────────────────

    SUGG_CARDS = [
        ("inicio",        "▶  PUNTO DE INICIO", BLUE),
        ("impacto",       "★  MAYOR IMPACTO",   "#FBBF24"),
        ("prescindibles", "✕  PRESCINDIBLES",   RED_TEXT),
    ]

    def _build_suggestions_panel(self, p):
        self.sugg_panel = tk.Frame(p, bg=BG, padx=22)
        head = tk.Frame(self.sugg_panel, bg=BG)
        head.pack(fill="x", pady=(0, 6))
        tk.Label(head, text="SUGERENCIAS DE EDICIÓN", font=F(7, "bold"),
                 fg=TEXT3, bg=BG).pack(side="left")
        self.sugg_source = tk.Label(head, text="", font=F(7, "bold"),
                                    fg=TEXT2, bg=PANEL2, padx=6, pady=1)
        self.sugg_source.pack(side="left", padx=(8, 0))
        self.sugg_toggle = FlatButton(head, "Ocultar", self._toggle_suggestions,
                                      bg=BG, fg=TEXT3, hover_bg=PANEL2, hover_fg=TEXT,
                                      font=F(7, "bold"), padx=8, pady=1)
        self.sugg_toggle.pack(side="right")
        tk.Label(head, text="Clic en una sugerencia para verla en la tabla",
                 font=F(7), fg=TEXT3, bg=BG).pack(side="right", padx=(0, 8))

        self.sugg_body = tk.Frame(self.sugg_panel, bg=BG)
        self.sugg_body.pack(fill="x", pady=(0, 10))
        self._sugg_cards = {}
        for i, (key, title, accent) in enumerate(self.SUGG_CARDS):
            self.sugg_body.columnconfigure(i, weight=1, uniform="sugg")
            card = tk.Frame(self.sugg_body, bg=PANEL, highlightthickness=1,
                            highlightbackground=BORDER, padx=12, pady=9)
            card.grid(row=0, column=i, sticky="nsew",
                      padx=(0 if i == 0 else 5, 0 if i == 2 else 5))
            top = tk.Frame(card, bg=PANEL)
            top.pack(fill="x", pady=(0, 4))
            tk.Label(top, text=title, font=F(7, "bold"), fg=accent, bg=PANEL).pack(side="left")
            meta = tk.Label(top, text="", font=F(7, "bold"), fg=TEXT3, bg=PANEL)
            meta.pack(side="right")
            txt = tk.Text(card, height=5, wrap="word", bg=PANEL, fg=TEXT2, font=F(8),
                          relief="flat", borderwidth=0, highlightthickness=0,
                          padx=0, pady=0, cursor="arrow", spacing1=2, spacing3=2,
                          selectbackground=PANEL, selectforeground=TEXT2,
                          inactiveselectbackground=PANEL, insertwidth=0)
            txt.pack(fill="both", expand=True)
            txt.tag_configure("time", foreground=accent, font=F(8, "bold"))
            txt.tag_configure("big", foreground=accent, font=F(17, "bold"), spacing3=4)
            txt.tag_configure("dim", foreground=TEXT3)
            txt.tag_configure("hover", background=PANEL2)
            # Evita que el texto se pueda editar o seleccionar (parpadeo de cursor).
            txt.bind("<Key>", lambda e: "break")
            txt.bind("<B1-Motion>", lambda e: "break")
            txt.bind("<Double-1>", lambda e: "break")
            self._sugg_cards[key] = (txt, meta, accent)

    def _toggle_suggestions(self):
        self._sugg_collapsed = not self._sugg_collapsed
        if self._sugg_collapsed:
            self.sugg_body.pack_forget()
            self.sugg_toggle.config(text="Mostrar")
        else:
            self.sugg_body.pack(fill="x", pady=(0, 10))
            self.sugg_toggle.config(text="Ocultar")

    def _clickable(self, txt, n, start, end, *parts):
        """Inserta una línea clicable (partes = (texto, tag)) que salta a la tabla."""
        tag = f"item{n}"
        idx0 = txt.index("end-1c")
        for text, t in parts:
            txt.insert("end", text, (t, tag) if t else (tag,))
        txt.insert("end", "\n", (tag,))
        txt.tag_bind(tag, "<Enter>", lambda e, t=tag: (txt.config(cursor="hand2"),
                     txt.tag_add("hover", f"{t}.first", f"{t}.last")))
        txt.tag_bind(tag, "<Leave>", lambda e, t=tag: (txt.config(cursor="arrow"),
                     txt.tag_remove("hover", "1.0", "end")))
        txt.tag_bind(tag, "<Button-1>", lambda e: (self._jump_to(start, end), "break")[1])
        return idx0

    def _show_suggestions(self, sugg):
        self._suggestions = sugg
        segs = self._all_segments
        self._mark_start, self._mark_impact, self._mark_skip = None, set(), set()
        if not sugg or not segs:
            self.sugg_panel.pack_forget()
            return
        idx = lambda t: sugg_mod.index_at(segs, t)
        def rng(a, b):
            return range(idx(a), idx(max(a, b - 0.05)) + 1)

        if sugg.get("inicio"):
            self._mark_start = idx(sugg["inicio"]["time"])
        for m in sugg.get("impacto", []):
            self._mark_impact.update(rng(m["start"], m["end"]))
        for p in sugg.get("prescindibles", []):
            self._mark_skip.update(rng(p["start"], p["end"]))

        ia = sugg.get("fuente") == "ia"
        self.sugg_source.config(text="IA" if ia else "Estimación automática",
                                fg=TEXT if ia else TEXT2, bg=BLUE_DIM if ia else PANEL2)

        for key, (txt, meta, accent) in self._sugg_cards.items():
            txt.config(state="normal"); txt.delete("1.0", "end")
            for t in txt.tag_names():
                if t.startswith("item"): txt.tag_delete(t)
        # Inicio
        txt, meta, _ = self._sugg_cards["inicio"]
        ini = sugg.get("inicio")
        if ini:
            t = ini["time"]
            meta.config(text=f"se omiten {_fmt_time(t)}" if t >= 1 else "")
            self._clickable(txt, 0, t, t + 0.1, (_fmt_time(t), "big"))
            txt.insert("end", ini.get("razon") or "Inicio del contenido principal")
        else:
            meta.config(text="")
            txt.insert("end", "Sin sugerencia", "dim")
        # Impacto
        txt, meta, _ = self._sugg_cards["impacto"]
        imp = sugg.get("impacto", [])
        meta.config(text=f"{len(imp)} momentos" if imp else "")
        for n, m in enumerate(imp):
            label = m.get("titulo") or m.get("razon") or ""
            self._clickable(txt, n, m["start"], m["end"],
                            (f"{_fmt_time(m['start'])}–{_fmt_time(m['end'])}", "time"),
                            (f"  {label}", None))
        if not imp: txt.insert("end", "Sin momentos destacados", "dim")
        # Prescindibles
        txt, meta, _ = self._sugg_cards["prescindibles"]
        pres = sugg.get("prescindibles", [])
        meta.config(text=f"ahorra {_fmt_time(sugg.get('ahorro', 0))}" if pres else "")
        for n, pr in enumerate(pres):
            self._clickable(txt, n, pr["start"], pr["end"],
                            (f"{_fmt_time(pr['start'])}–{_fmt_time(pr['end'])}", "time"),
                            (f"  {pr.get('razon', '')}", None))
        if not pres: txt.insert("end", "Nada prescindible", "dim")
        for txt, _, _ in self._sugg_cards.values():
            if txt.get("end-2c") == "\n": txt.delete("end-2c")
            txt.config(state="disabled")
        if not self.sugg_panel.winfo_manager():
            anchor = self.wave if self.wave.winfo_manager() else self._table_frame
            self.sugg_panel.pack(fill="x", before=anchor)

    def _jump_to(self, start, end):
        segs = self._all_segments
        if not segs: return
        i0 = sugg_mod.index_at(segs, start)
        i1 = max(i0, sugg_mod.index_at(segs, max(start, end - 0.05)))
        if not self.tree.exists(str(i0)):
            if self.search_var.get():
                self.search_var.set(""); self._refresh_tree()
            if not self.tree.exists(str(i0)):
                self._apply_filter("TODOS")
        ids = [str(i) for i in range(i0, i1 + 1) if self.tree.exists(str(i))]
        if not ids: return
        self.tree.selection_set(ids)
        self.tree.focus(ids[0])
        self.tree.see(ids[-1]); self.tree.see(ids[0])
        self._set_status(f"Mostrando {_fmt_time(start)}"
                         + (f" – {_fmt_time(end)}" if end - start > 1 else ""))

    # ── Forma de onda ─────────────────────────────────────────────────────────

    def _show_wave(self, path, title=None):
        if not self.wave.winfo_manager():
            self.wave.pack(fill="x", pady=(0, 10), before=self._table_frame)
        self.wave.set_audio(path, title=title)

    def _find_audio(self, rec):
        """Ruta del audio de una grabación del historial: la guardada o, en
        grabaciones antiguas, se busca por nombre en carpetas habituales."""
        import unicodedata
        p = rec.get("audio_path")
        if p and os.path.exists(p):
            return p
        name = unicodedata.normalize("NFC", rec["original_filename"])
        home = os.path.expanduser("~")
        roots = [os.path.join(home, d) for d in ("Desktop", "Downloads", "Music", "Movies", "Documents")]
        roots.insert(0, os.path.dirname(os.path.abspath(__file__)))
        budget = [20000]
        for root in roots:
            for dirpath, dirnames, files in os.walk(root):
                budget[0] -= 1
                if budget[0] <= 0: return None
                depth = dirpath[len(root):].count(os.sep)
                dirnames[:] = [] if depth >= 4 else [d for d in dirnames
                               if not d.startswith(".") and d not in ("Library", "node_modules", ".venv")]
                for f in files:
                    if unicodedata.normalize("NFC", f) == name:
                        found = os.path.join(dirpath, f)
                        try: db.set_audio_path(rec["recording_id"], found)
                        except Exception: pass
                        return found
        return None

    def _locate_audio_dialog(self):
        path = filedialog.askopenfilename(
            title="Ubicar el archivo de audio",
            filetypes=[("Audio", " ".join(f"*{e}" for e in AUDIO_EXTENSIONS)), ("Todos", "*.*")])
        if not path: return
        if self._wave_rec_id:
            try: db.set_audio_path(self._wave_rec_id, path)
            except Exception: pass
        self.wave.set_audio(path)
        if self._all_segments:
            self.wave.set_analysis(self._all_segments, self._suggestions,
                                   self.wave._cut_ids if hasattr(self.wave, "_cut_ids") else None)

    def _on_wave_seek(self, t):
        """Clic en la onda → seleccionar en la tabla el segmento de ese momento."""
        segs = self._all_segments
        if not segs: return
        i = sugg_mod.index_at(segs, t)
        if not self.tree.exists(str(i)): return
        self._wave_from_click = True
        self.tree.selection_set(str(i)); self.tree.focus(str(i)); self.tree.see(str(i))

    def _on_tree_select(self, e=None):
        """Selección en la tabla → marcar ese tramo en la onda."""
        sel = self.tree.selection()
        from_click = self._wave_from_click
        self._wave_from_click = False
        if not sel or not self._all_segments: return
        idx = sorted(int(x) for x in sel if x.isdigit())
        if not idx: return
        segs = self._all_segments
        a = segs[idx[0]]["start_time"]
        last = idx[-1]
        b = segs[last + 1]["start_time"] if last + 1 < len(segs) else segs[last]["end_time"]
        self.wave.set_selection(a, b, ensure_visible=not from_click, move_playhead=not from_click)

    # ── Drop zone ─────────────────────────────────────────────────────────────

    def _draw_drop_zone(self, hover=False, loaded=False, fname=""):
        self._drop_state = {"hover": hover, "loaded": loaded, "fname": fname}
        c = self.drop_canvas
        w, h = c.winfo_width(), c.winfo_height()
        if w <= 1 or h <= 1:
            return  # aún sin tamaño real; <Configure> volverá a llamar
        c.delete("all")
        cx, cy = w//2, h//2
        bc = BLUE if hover or loaded else BORDER
        c.configure(bg="#172036" if hover else PANEL2,
                    highlightbackground=bc if (hover or loaded) else BORDER)
        # Borde punteado redondeado (antes eran líneas sueltas cuyos guiones
        # se encimaban en las esquinas).
        _rounded_rect(c, 8, 8, w-8, h-8, 8, fill="", outline=bc,
                      dash=(6, 4), width=1)
        if loaded:
            c.create_text(cx,cy-16, text="✓", font=F(18,"bold"),
                           fill=GREEN_TEXT, anchor="center")
            # Recorte por ancho real en píxeles (no por número de letras).
            fnt = tkfont.Font(font=F(8)); short = fname
            while short and fnt.measure(short + "…") > w - 40:
                short = short[:-1]
            if short != fname: short = short.rstrip() + "…"
            c.create_text(cx,cy+8, text=short, font=F(8),
                           fill=TEXT2, anchor="center")
            c.create_text(cx,cy+22, text="Clic para cambiar",
                           font=F(7), fill=TEXT3, anchor="center")
        elif hover:
            c.create_text(cx,cy-10, text="⬇", font=F(16),
                           fill=BLUE, anchor="center")
            c.create_text(cx,cy+12, text="Suelta el archivo aquí",
                           font=F(8), fill=BLUE, anchor="center")
        else:
            c.create_text(cx,cy-16, text="↑", font=F(18),
                           fill=TEXT3, anchor="center")
            c.create_text(cx,cy+4, text="Arrastra o haz clic para seleccionar",
                           font=F(8), fill=TEXT3, anchor="center")
            c.create_text(cx,cy+20, text="MP3 · WAV · M4A · FLAC · OGG",
                           font=F(7), fill=TEXT3, anchor="center")

    def _drop_hover_on(self, e):
        self._draw_drop_zone(**{**self._drop_state, "hover": True})

    def _drop_hover_off(self, e):
        self._draw_drop_zone(**{**self._drop_state, "hover": False})

    # ── file handling ─────────────────────────────────────────────────────────

    def _is_audio(self, path): return os.path.splitext(path)[1].lower() in AUDIO_EXTENSIONS

    def _on_drop(self, event):
        raw = event.data or ""
        if raw.startswith("{") and raw.endswith("}"): raw = raw[1:-1]
        if raw.startswith("file://"): raw = raw[7:]
        raw = unquote(raw).strip()
        if self._is_audio(raw): self._set_audio(raw)
        else: self._set_status("Formato no soportado")

    def _browse_file(self):
        path = filedialog.askopenfilename(
            title="Seleccionar archivo de audio",
            filetypes=[("Audio"," ".join(f"*{e}" for e in AUDIO_EXTENSIONS)),("Todos","*.*")])
        if path: self._set_audio(path)

    def _set_audio(self, path):
        self.audio_path = path
        fname = os.path.basename(path)
        sz = os.path.getsize(path)
        szs = (f"{sz} B" if sz<1024 else f"{sz/1024:.1f} KB" if sz<1048576 else f"{sz/1048576:.1f} MB")
        self._draw_drop_zone(loaded=True, fname=fname)
        self.file_label.config(text=f"{fname}  ·  {szs}", fg=TEXT2)
        self.process_btn.config_state("normal")
        self.transcribe_btn.config_state("normal")
        self._show_wave(path)
        self._set_status("Listo — elige una acción")

    # ── pipeline ──────────────────────────────────────────────────────────────

    def _start_processing(self): self._launch_pipeline(False)
    def _start_transcription_only(self): self._launch_pipeline(True)

    def _launch_pipeline(self, transcription_only=False):
        if self.processing or not self.audio_path: return
        if not os.path.exists(self.audio_path):
            messagebox.showerror("Error","El archivo ya no existe."); return

        fname = os.path.basename(self.audio_path)
        cached_rec = db.find_by_filename(fname)
        self._cached_segments = None
        self._transcription_only = transcription_only

        def clean_cache(rid):
            # Solo tiempo y texto: si la transcripción guardada ya tenía una
            # clasificación anterior, no debe arrastrarse al nuevo análisis.
            segs = db.get_transcription(rid)
            return [{"start_time": x["start_time"], "end_time": x["end_time"],
                     "text": x["text"]} for x in segs] or None

        if cached_rec and db.has_transcription(cached_rec["recording_id"]):
            if transcription_only:
                self._cached_segments = clean_cache(cached_rec["recording_id"])
            else:
                ans = messagebox.askyesnocancel(
                    "Archivo ya transcrito",
                    f"«{fname}» ya tiene una transcripción guardada "
                    f"({_local_ts(cached_rec.get('process_timestamp', ''))}).\n\n"
                    "Sí — Reutilizarla y solo volver a analizar con IA (rápido)\n"
                    "No — Transcribir de nuevo con Whisper\n"
                    "Cancelar — No hacer nada\n\n"
                    "Los análisis anteriores se conservan en el Historial.",
                    parent=self.root)
                if ans is None: return
                if ans:
                    self._cached_segments = clean_cache(cached_rec["recording_id"])

        self.processing = True
        self._elapsed_start = time.time()
        self._cancel_requested = False
        self.process_btn.config_state("disabled")
        self.transcribe_btn.config_state("disabled")
        self.history_btn.config_state("disabled")
        self.print_btn.config_state("disabled")
        self.export_btn.config_state("disabled")
        self.plain_btn.config_state("disabled")
        self._clear_results()
        self.progress_bar["value"] = 0
        self.header_status.config(text="Procesando...", fg=YELLOW_TEXT, bg=YELLOW_DIM)
        self.cancel_btn.config_text("Cancelar")
        # Ocupa el lugar de "Extraer texto plano" (desactivado mientras se
        # procesa) para que el panel de estadísticas no se salga de la ventana.
        self.plain_btn.pack_forget()
        self.cancel_btn.pack(fill="x", pady=(8,0))
        self.cancel_btn.config_state("normal")
        self._waveform.start_animation()
        self._elapsed_id = self.root.after(1000, self._update_elapsed)
        threading.Thread(target=self._run_pipeline, daemon=True).start()

    def _run_pipeline(self):
        def prog(pct, msg): self.root.after(0, self._update_progress, pct, msg)
        target_minutes = None
        if not self._transcription_only:
            raw = self.target_var.get().strip()
            if raw:
                try:
                    v = float(raw)
                    if v > 0: target_minutes = v
                except ValueError:
                    self.root.after(0, lambda: messagebox.showerror("Error","Duración inválida"))
                    self.root.after(0, self._on_pipeline_done, None)
                    return
        lld = self.llm_var.get()
        lla = self._get_actual_model(lld)
        llt = self._get_model_type(lla)
        result = main_pipeline(
            self.audio_path,
            progress_callback=prog,
            whisper_model=self.whisper_var.get(),
            llm_model=lla, llm_model_type=llt,
            target_minutes=target_minutes,
            cancel_check=lambda: self._cancel_requested,
            cached_segments=self._cached_segments,
            deep_analysis=self.deep_var.get(),
            transcription_only=self._transcription_only,
        )
        self.root.after(0, self._on_pipeline_done, result)

    def _update_elapsed(self):
        if not self.processing: self.elapsed_label.config(text=""); return
        self.elapsed_label.config(text=_fmt_time(time.time()-self._elapsed_start))
        self._elapsed_id = self.root.after(1000, self._update_elapsed)

    def _update_progress(self, pct, msg):
        self.progress_bar["value"] = pct
        self._set_status(msg.rsplit("(",1)[0].strip())

    def _cancel_processing(self):
        self._cancel_requested = True
        self.cancel_btn.config_state("disabled")
        self.cancel_btn.config_text("Cancelando...")

    def _on_pipeline_done(self, result):
        self.processing = False
        self._waveform.stop_animation()
        if self._elapsed_id:
            try: self.root.after_cancel(self._elapsed_id)
            except: pass
        self.cancel_btn.pack_forget()
        self.plain_btn.pack(fill="x", pady=(8,0))
        has_audio = "normal" if self.audio_path else "disabled"
        self.process_btn.config_state(has_audio)
        self.transcribe_btn.config_state(has_audio)
        self.history_btn.config_state("normal")
        self.elapsed_label.config(text="")
        self.progress_bar["value"] = 0

        if result is None:
            self.header_status.config(text="Error", fg=RED_TEXT, bg=RED_DIM)
            self._set_status("Error durante el procesamiento")
            messagebox.showerror("Error","No se pudo completar el procesamiento.")
            return
        if result.get("error"):
            self.header_status.config(text="Error", fg=RED_TEXT, bg=RED_DIM)
            self._set_status("Error en el análisis IA")
            messagebox.showerror("Error en el análisis IA", result["error"])
            return
        if result.get("cancelled"):
            self.header_status.config(text="Cancelado", fg=YELLOW_TEXT, bg=YELLOW_DIM)
            self._set_status("Procesamiento cancelado")
            return

        self.print_btn.config_state("normal")
        self.export_btn.config_state("normal")
        self.plain_btn.config_state("normal")
        self.header_status.config(text="Completado", fg=GREEN_TEXT, bg=GREEN_DIM)
        elapsed = result.get("elapsed",0)
        if result.get("cached"):
            self._set_status("Cargado desde historial")
        elif result.get("transcription_only"):
            self._set_status(f"Transcripción completada en {_fmt_time(elapsed)}")
        else:
            self._set_status(f"Análisis completado en {_fmt_time(elapsed)}")
        self._populate_results(result)
        self._last_result = result

    # ── results ───────────────────────────────────────────────────────────────

    def _clear_results(self):
        self.tree.delete(*self.tree.get_children())
        self._all_segments = []
        self._cut_indices = set()
        self._show_suggestions(None)
        self._update_filter_counts()
        self.summary_var.set("")
        self._update_stats({"total":0,"relevant":0,"redundant":0})

    def _populate_results(self, result):
        self._all_segments = result["segments"]
        cut = result.get("cut")
        self._cut_indices = {id(s) for s in cut["segments_to_cut"]} if cut else set()
        sugg = result.get("suggestions")
        if sugg is None and not result.get("transcription_only"):
            sugg = sugg_mod.heuristic(self._all_segments, result.get("duration", 0))
            result["suggestions"] = sugg
        self._show_suggestions(sugg)
        self._update_filter_counts()
        self._apply_filter(self._filter_active)
        cut_ids = {id(x) for x in cut["segments_to_cut"]} if cut else set()
        self.wave.set_analysis(self._all_segments, sugg, cut_ids)
        self._update_stats(result)
        t = result["total"]
        dur = _fmt_time(result.get("duration",0))
        elapsed = _fmt_time(result.get("elapsed",0))
        if result.get("transcription_only"):
            self.summary_var.set(f"{t} segmentos  ·  {dur}  ·  {elapsed}  ·  IA pendiente")
        else:
            r = result.get("relevant",0); d = result.get("redundant",0); c = result.get("contextual",0)
            summary = f"{t} segs  ·  {r} relev.  ·  {d} redund.  ·  {c} ctx  ·  {dur}"
            if cut and result.get("target_minutes"):
                segs = result["segments"]
                n_cuts = sum(1 for i, sg in enumerate(segs)
                             if id(sg) in self._cut_indices
                             and (i == 0 or id(segs[i-1]) not in self._cut_indices))
                summary += (f"  ·  ✂ {n_cuts} cortes → queda {_fmt_time(cut['result_duration'])}"
                            f" (objetivo {_fmt_time(result['target_minutes']*60)})")
            info = result.get("edit_info") or {}
            if info.get("tema"):
                tema = info["tema"] if len(info["tema"]) <= 90 else info["tema"][:87] + "…"
                summary += f"\nTema: {tema}"
            if info.get("notas"):
                summary += f"  ·  {', '.join(info['notas'])}"
            self.summary_var.set(summary)

    def _apply_filter(self, value):
        self._filter_active = value
        self._paint_filters()
        self._refresh_tree()

    def _paint_filters(self):
        for val, (btn, fg, abg) in self._filter_btns.items():
            if val == self._filter_active:
                on_bg, on_fg = (PANEL2, TEXT) if val == "TODOS" else (abg, fg)
                btn.set_colors(on_bg, on_fg, on_bg, on_fg)
            else:
                btn.set_colors(BG, TEXT3, PANEL2, TEXT)

    def _build_search(self, parent):
        self.search_var = tk.StringVar()
        self._search_after = None
        box = tk.Frame(parent, bg=PANEL2, highlightthickness=1,
                       highlightbackground=BORDER, highlightcolor=BLUE)
        box.pack(side="right", fill="x", expand=True, padx=(12, 0))
        tk.Label(box, text="⌕", font=F(11), fg=TEXT3, bg=PANEL2, padx=6).pack(side="left")
        self.search_entry = tk.Entry(box, textvariable=self.search_var, font=F(9),
                                     bg=PANEL2, fg=TEXT, insertbackground=TEXT,
                                     relief="flat", highlightthickness=0, bd=0, width=12)
        self.search_entry.pack(side="left", fill="x", expand=True, ipady=4)
        self._search_hint = tk.Label(box, text="", font=F(7, "bold"), fg=TEXT3, bg=PANEL2)
        self._search_hint.pack(side="left", padx=(4, 0))
        self._search_clear = FlatButton(box, "✕", self._clear_search, bg=PANEL2, fg=TEXT3,
                                        hover_bg=BORDER, hover_fg=TEXT, font=F(8), padx=6, pady=1)
        # Texto de ayuda dentro del campo cuando está vacío
        self._placeholder = tk.Label(self.search_entry, text="Buscar en el texto…",
                                     font=F(9), fg=TEXT3, bg=PANEL2, cursor="xterm")
        self._placeholder.place(x=1, rely=0.5, anchor="w")
        self._placeholder.bind("<Button-1>", lambda e: self.search_entry.focus_set())
        box.bind("<FocusIn>", lambda e: box.config(highlightbackground=BLUE))
        self.search_entry.bind("<FocusIn>", lambda e: box.config(highlightbackground=BLUE))
        self.search_entry.bind("<FocusOut>", lambda e: box.config(highlightbackground=BORDER))
        self.search_entry.bind("<Escape>", lambda e: self._clear_search())
        self.search_entry.bind("<Return>", lambda e: self._search_next())
        self.search_var.trace_add("write", lambda *a: self._on_search_change())
        # Cmd+F / Ctrl+F enfoca la búsqueda
        for seq in ("<Command-f>", "<Control-f>"):
            self.root.bind(seq, lambda e: (self.search_entry.focus_set(),
                                           self.search_entry.select_range(0, "end")))

    def _on_search_change(self):
        has = bool(self.search_var.get())
        if has:
            self._placeholder.place_forget()
            if not self._search_clear.winfo_ismapped():
                self._search_clear.pack(side="left", padx=(2, 2))
        else:
            self._placeholder.place(x=1, rely=0.5, anchor="w")
            self._search_clear.pack_forget()
        # Pequeña espera para no rehacer la tabla con cada tecla
        if self._search_after:
            self.root.after_cancel(self._search_after)
        self._search_after = self.root.after(180, self._refresh_tree)

    def _clear_search(self):
        self.search_var.set("")
        self.search_entry.focus_set()

    def _search_next(self):
        """Enter: selecciona el siguiente resultado de la búsqueda."""
        rows = self.tree.get_children()
        if not rows or not self.search_var.get().strip(): return
        cur = self.tree.focus()
        nxt = rows[(rows.index(cur) + 1) % len(rows)] if cur in rows else rows[0]
        self.tree.selection_set(nxt); self.tree.focus(nxt); self.tree.see(nxt)

    def _search_terms(self):
        return [t for t in _norm(self.search_var.get()).split() if t] \
            if hasattr(self, "search_var") else []

    def _matches(self, f, i, seg):
        cls = seg.get("classification", "PENDING")
        if f == "TODOS":      return True
        if f == "IMPACT":     return i in self._mark_impact
        if f == "SKIP":       return i in self._mark_skip
        if f == "CUT":        return id(seg) in self._cut_indices
        if f == "FROM_START": return self._mark_start is not None and i >= self._mark_start
        return cls == f

    def _update_filter_counts(self):
        segs = self._all_segments
        for val, (btn, _, _) in self._filter_btns.items():
            lbl = self._filter_labels[val]
            if not segs:
                btn.config(text=lbl); continue
            n = sum(1 for i, sg in enumerate(segs) if self._matches(val, i, sg))
            btn.config(text=f"{lbl}  {n}")
        # Si el filtro activo quedó vacío (p. ej. "Cortes" sin duración objetivo), volver a Todos.
        if segs and self._filter_active != "TODOS" and not any(
                self._matches(self._filter_active, i, sg) for i, sg in enumerate(segs)):
            self._filter_active = "TODOS"

    def _refresh_tree(self):
        self._search_after = None
        self.tree.delete(*self.tree.get_children())
        f = self._filter_active
        terms = self._search_terms()
        shown = 0
        for i, seg in enumerate(self._all_segments):
            cls = seg.get("classification","PENDING")
            if not self._matches(f, i, seg): continue
            if terms:
                hay = _norm(seg.get("text", "") + " " + (seg.get("llm_reasoning") or ""))
                if not all(t in hay for t in terms): continue
            shown += 1
            ts = f"{_fmt_time(seg['start_time'])} – {_fmt_time(seg['end_time'])}"
            if cls == "PENDING": cl = "Pendiente"
            elif id(seg) in self._cut_indices: cl = f"✂ {cls}"
            else: cl = cls
            marks = ("▶" if i == self._mark_start else "") + \
                    ("★" if i in self._mark_impact else "") + \
                    ("✕" if i in self._mark_skip else "")
            if marks: cl = f"{marks} {cl}"
            tags = [f"{cls}_CUT" if id(seg) in self._cut_indices else cls]
            self.tree.insert("","end", iid=str(i), values=(
                ts, seg["text"].strip(), cl,
                _fmt_conf(seg.get("llm_confidence")),
                seg.get("llm_reasoning",""),
            ), tags=tuple(tags))
        if terms:
            self._search_hint.config(text=f"{shown} resultado{'s' if shown != 1 else ''}",
                                     fg=TEXT2 if shown else RED_TEXT)
        else:
            self._search_hint.config(text="")

    # ── helpers ───────────────────────────────────────────────────────────────

    def _set_status(self, msg): self.status_label.config(text=msg)

    def _on_tree_double_click(self, event):
        row = self.tree.identify_row(event.y) if event is not None else ""
        sel = [row] if row else list(self.tree.selection())
        if not sel: return
        vals = self.tree.item(sel[0],"values")
        if len(vals) < 5: return
        win = tk.Toplevel(self.root)
        win.title("Segmento")
        win.configure(bg=PANEL); win.transient(self.root)
        win.minsize(480, 260)
        _center_on(win, self.root, 680, 340)
        # Botón primero con side="bottom": con pack, lo último empacado es lo
        # primero que se recorta cuando falta espacio (antes "Cerrar" no se veía).
        foot = tk.Frame(win, bg=PANEL, padx=20, pady=12); foot.pack(side="bottom", fill="x")
        RoundedButton(foot, "Cerrar", win.destroy, 100, 30, 6,
                      PANEL2, BORDER, TEXT2, border_color=BORDER,
                      font_size=9, font_weight="normal", parent_bg=PANEL
                      ).pack(side="right")
        hf = tk.Frame(win, bg=PANEL, padx=20, pady=12); hf.pack(fill="x")
        tk.Label(hf, text=vals[0], font=F(11,"bold"),
                 fg=BLUE, bg=PANEL).pack(side="left")
        cls = vals[2]
        clr, cbg = ((GREEN_TEXT, "#052E16") if "RELEVANT" in cls else
                    (RED_TEXT, "#450A0A") if "REDUNDANT" in cls else
                    (YELLOW_TEXT, "#422006") if "CONTEXTUAL" in cls else (TEXT3, PANEL2))
        tk.Label(hf, text=f"{cls}  ·  {vals[3]}", font=F(8,"bold"),
                 fg=clr, bg=cbg, padx=8, pady=2).pack(side="left", padx=(12,0))
        tk.Frame(win, bg=BORDER, height=1).pack(fill="x", padx=20)
        bf = tk.Frame(win, bg=PANEL, padx=20, pady=12); bf.pack(fill="both", expand=True)
        tw = tk.Text(bf, wrap="word", font=F(11), bg=PANEL2, fg=TEXT, height=6,
                     relief="flat", highlightthickness=0, padx=12, pady=10,
                     spacing2=3, borderwidth=0)
        tw.tag_configure("reason", foreground=TEXT3, font=F(9), spacing1=10)
        tw.insert("1.0", vals[1])
        if vals[4]: tw.insert("end", f"\n{vals[4]}", "reason")
        tw.configure(state="disabled"); tw.pack(fill="both", expand=True)
        win.bind("<Escape>", lambda e: win.destroy())
        win.after(10, win.grab_set)

    # ── report / export ───────────────────────────────────────────────────────

    def _print_report(self):
        result = self._last_result
        if not result: return
        from html import escape as _esc   # el texto viene del audio/IA: escaparlo
        rows = ""
        for seg in result["segments"]:
            s0 = _fmt_time(seg["start_time"]); s1 = _fmt_time(seg["end_time"])
            cls = seg.get("classification","PENDING")
            conf = _fmt_conf(seg.get("llm_confidence"))
            bg = {"RELEVANT":"#052E16","REDUNDANT":"#450A0A","CONTEXTUAL":"#422006"}.get(cls,"#1E293B")
            fg2 = {"RELEVANT":GREEN_TEXT,"REDUNDANT":RED_TEXT,"CONTEXTUAL":YELLOW_TEXT}.get(cls,"#94A3B8")
            rows += (f'<tr style="background:{bg}">'
                     f'<td style="color:{fg2};font-weight:bold;white-space:nowrap">{s0} – {s1}</td>'
                     f'<td style="color:#F8FAFC">{_esc(seg["text"].strip())}</td>'
                     f'<td style="color:{fg2};font-weight:bold">{cls}</td>'
                     f'<td style="color:{fg2}">{conf}</td>'
                     f'<td style="color:#94A3B8">{_esc(seg.get("llm_reasoning") or "")}</td></tr>\n')
        import html as _h
        sg = result.get("suggestions") or {}
        sugg_html = ""
        if sg:
            def li(items, fmt):
                return "".join(f"<li>{fmt(x)}</li>" for x in items) or "<li class='dim'>—</li>"
            ini = sg.get("inicio")
            ini_html = (f"<div class='big'>{_fmt_time(ini['time'])}</div>{_h.escape(ini.get('razon',''))}"
                        if ini else "<span class='dim'>—</span>")
            imp = li(sg.get("impacto", []), lambda m: f"<b>{_fmt_time(m['start'])}–{_fmt_time(m['end'])}</b> "
                     f"{_h.escape(m.get('titulo') or '')}<br><span class='dim'>{_h.escape(m.get('razon') or '')}</span>")
            pre = li(sg.get("prescindibles", []), lambda m: f"<b>{_fmt_time(m['start'])}–{_fmt_time(m['end'])}</b> "
                     f"{_h.escape(m.get('razon') or '')}")
            src = "IA" if sg.get("fuente") == "ia" else "Estimación automática"
            sugg_html = (f"<h2>Sugerencias de edición <span class='src'>{src}</span></h2><div class='cards'>"
                         f"<div class='card'><h3 style='color:#3B82F6'>▶ Punto de inicio</h3>{ini_html}</div>"
                         f"<div class='card'><h3 style='color:#FBBF24'>★ Mayor impacto</h3><ul>{imp}</ul></div>"
                         f"<div class='card'><h3 style='color:#FCA5A5'>✕ Prescindibles · ahorra "
                         f"{_fmt_time(sg.get('ahorro',0))}</h3><ul>{pre}</ul></div></div>")
        html = f"""<!DOCTYPE html><html lang="es"><head><meta charset="utf-8">
<title>AUDIO_RESUM – Reporte</title>
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;600&display=swap');
body{{font-family:Inter,sans-serif;font-size:11pt;background:#0F172A;color:#F8FAFC;padding:24px;margin:0}}
h1{{color:#3B82F6;margin:0 0 4px 0;font-size:18pt}}
.meta{{color:#64748B;font-size:10pt;margin-bottom:20px}}
table{{width:100%;border-collapse:collapse;font-size:10pt}}
th{{background:#1E293B;color:#64748B;padding:10px 8px;text-align:left;font-weight:600;border-bottom:1px solid #334155}}
td{{padding:8px;border-bottom:1px solid #1E293B;vertical-align:top}}
.sum{{margin-top:20px;padding:12px;background:#111827;border-radius:8px;color:#CBD5E1}}
.pb{{margin-top:16px;padding:10px 24px;background:#3B82F6;color:white;border:none;border-radius:6px;font-size:11pt;cursor:pointer;font-family:inherit}}
@media print{{.np{{display:none}}}}
h2{{font-size:12pt;color:#CBD5E1;margin:8px 0 10px}}
h3{{font-size:9pt;margin:0 0 8px;letter-spacing:.04em}}
.src{{font-size:8pt;background:#1D4ED8;color:#fff;padding:1px 6px;border-radius:4px;margin-left:6px;vertical-align:middle}}
.cards{{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin-bottom:22px}}
.card{{background:#111827;border:1px solid #334155;border-radius:8px;padding:12px;font-size:10pt;color:#CBD5E1}}
.card ul{{margin:0;padding-left:16px}} .card li{{margin-bottom:6px}}
.big{{font-size:20pt;font-weight:600;color:#3B82F6}} .dim{{color:#64748B}}
</style></head><body>
<h1>AUDIO_RESUM — Reporte</h1>
<div class="meta">Archivo: <strong>{_esc(result.get("filename",""))}</strong> &nbsp;|&nbsp;
Duración: <strong>{_fmt_time(result.get("duration",0))}</strong> &nbsp;|&nbsp;
Procesado en: <strong>{_fmt_time(result.get("elapsed",0))}</strong></div>
{sugg_html}
<table><thead><tr>
<th style="width:100px">Tiempo</th><th>Texto</th>
<th style="width:110px">Clasificación</th><th style="width:80px">Confianza</th>
<th style="width:140px">Razón</th></tr></thead>
<tbody>{rows}</tbody></table>
<div class="sum">📊 {result["total"]} segmentos · Duración: {_fmt_time(result.get("duration",0))}</div>
<button class="np pb" onclick="window.print()">Imprimir / Guardar PDF</button>
</body></html>"""
        path = os.path.join(tempfile.gettempdir(), "audio_resum_reporte.html")
        with open(path,"w",encoding="utf-8") as f: f.write(html)
        webbrowser.open(f"file://{path}")

    def _export_transcript(self):
        result = self._last_result
        if not result: return
        raw = result.get("raw_segments") or result.get("segments") or []
        fname = result.get("filename","audio")
        base = os.path.splitext(fname)[0]
        lines = [f"# Transcripción: {fname}","",
                 f"**Duración:** {_fmt_time(result.get('duration',0))}",
                 f"**Fecha:** {time.strftime('%Y-%m-%d %H:%M')}",
                 f"**Segmentos:** {len(raw)}","","---",""]
        for s in raw:
            lines.append(f"**[{_fmt_time(s['start_time'])} – {_fmt_time(s['end_time'])}]** {s['text'].strip()}")
            lines.append("")
        path = filedialog.asksaveasfilename(
            defaultextension=".md",
            filetypes=[("Markdown","*.md"),("Texto","*.txt"),("Todos","*.*")],
            initialfile=f"{base}_transcripcion.md", title="Guardar transcripción")
        if not path: return
        with open(path,"w",encoding="utf-8") as f: f.write("\n".join(lines))
        self._set_status(f"Exportado: {os.path.basename(path)}")

    @staticmethod
    def _plain_text(segments) -> str:
        """Solo el texto, sin tiempos. Se abre un párrafo nuevo cuando una
        oración termina y hay una pausa de 2 s o más en el audio."""
        paragraphs, current = [], []
        prev_end = None
        for s in segments:
            text = re.sub(r"\s+", " ", (s.get("text") or "")).strip()
            if not text:
                continue
            if (current and prev_end is not None
                    and s["start_time"] - prev_end >= 2.0
                    and current[-1][-1] in ".!?…»\""):
                paragraphs.append(" ".join(current)); current = []
            current.append(text)
            prev_end = s["end_time"]
        if current:
            paragraphs.append(" ".join(current))
        return "\n\n".join(paragraphs) + "\n"

    def _export_plain_text(self):
        result = self._last_result
        if not result: return
        raw = result.get("raw_segments") or result.get("segments") or []
        if not raw:
            messagebox.showinfo("Sin texto", "No hay transcripción para extraer."); return
        base = os.path.splitext(result.get("filename","audio"))[0]
        path = filedialog.asksaveasfilename(
            defaultextension=".txt",
            filetypes=[("Texto plano","*.txt"),("Todos","*.*")],
            initialfile=f"{base}.txt", title="Guardar transcripción en texto plano")
        if not path: return
        with open(path,"w",encoding="utf-8") as f: f.write(self._plain_text(raw))
        self._set_status(f"Texto plano guardado: {os.path.basename(path)}")

    # ── history ───────────────────────────────────────────────────────────────

    def _load_from_history(self, recording_id):
        rec = db.get_recording(recording_id)
        if not rec: messagebox.showerror("Error","La grabación no existe."); return
        segs = db.get_segments(recording_id)
        if not segs: messagebox.showinfo("Sin datos","Sin segmentos clasificados."); return
        for s in segs: s["text"] = s.pop("text_content","")
        dur = rec.get("audio_duration_seconds", segs[-1]["end_time"] if segs else 0)
        result = {
            "recording_id":recording_id,"filename":rec["original_filename"],
            "duration":dur,"raw_segments":[{"start_time":s["start_time"],"end_time":s["end_time"],"text":s["text"]} for s in segs],
            "segments":segs,"total":len(segs),
            "relevant":sum(1 for s in segs if s["classification"]=="RELEVANT"),
            "redundant":sum(1 for s in segs if s["classification"]=="REDUNDANT"),
            "contextual":sum(1 for s in segs if s["classification"]=="CONTEXTUAL"),
            "elapsed":0,"cut":None,"target_minutes":None,"cached":True,
            "suggestions": db.get_suggestions(recording_id),
        }
        self.audio_path = None
        # Antes la zona de carga seguía mostrando el audio anterior con ✓
        # y "Analizar" quedaba activo sin archivo.
        self._draw_drop_zone()
        self.process_btn.config_state("disabled")
        self.transcribe_btn.config_state("disabled")
        self._last_result = result
        self._wave_rec_id = recording_id
        self._show_wave(self._find_audio(rec), title=rec["original_filename"])
        self._populate_results(result)
        self.file_label.config(text=f"{rec['original_filename']} (historial)", fg=TEXT2)
        self._set_status(f"Cargado del historial: {rec['process_timestamp']}")
        self.print_btn.config_state("normal")
        self.export_btn.config_state("normal")
        self.plain_btn.config_state("normal")
        self.header_status.config(text="Historial", fg=TEXT2, bg=PANEL2)

    def _show_history(self):
        win = tk.Toplevel(self.root)
        win.title("Historial")
        win.configure(bg=PANEL); win.transient(self.root)
        win.minsize(600, 360)
        _center_on(win, self.root, 820, 520)
        tk.Label(win, text="Historial de procesamientos",
                 font=F(12,"bold"), fg=TEXT, bg=PANEL,
                 padx=20, pady=12).pack(anchor="w")
        tk.Frame(win, bg=BORDER, height=1).pack(fill="x", padx=20)
        # Barra de botones empacada antes que la tabla (side="bottom"): antes
        # quedaba en un hueco de ancho cero entre tabla y scrollbar y no se veía.
        bf = tk.Frame(win, bg=PANEL, padx=20, pady=12); bf.pack(side="bottom", fill="x")
        tk.Frame(win, bg=BORDER, height=1).pack(side="bottom", fill="x", padx=20)
        tbl = tk.Frame(win, bg=PANEL, padx=20, pady=12); tbl.pack(fill="both", expand=True)
        tbl.rowconfigure(0, weight=1); tbl.columnconfigure(0, weight=1)
        cols = ("fecha","archivo","duracion","segmentos")
        tree = ttk.Treeview(tbl, columns=cols, show="headings", style="Dark.Treeview",
                            selectmode="browse")
        for col, hd, w, st in [("fecha","Fecha",160,False),("archivo","Archivo",320,True),
                               ("duracion","Duración",90,False),("segmentos","Segs",70,False)]:
            anch = "center" if col!="archivo" else "w"
            tree.heading(col, text=hd, anchor=anch)
            tree.column(col, width=w, minwidth=60, stretch=st, anchor=anch)
        vsb = ttk.Scrollbar(tbl, orient="vertical", command=tree.yview,
                             style="Dark.Vertical.TScrollbar")
        tree.configure(yscrollcommand=vsb.set)
        tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        for i, rec in enumerate(db.get_history(50)):
            d = rec.get("audio_duration_seconds",0)
            tree.insert("","end", iid=rec["recording_id"], tags=("odd" if i % 2 else "even",),
                        values=(rec["process_timestamp"], rec["original_filename"],
                                _fmt_time(d) if d else "—",
                                len(db.get_segments(rec["recording_id"]))))
        tree.tag_configure("odd", background=PANEL2)
        def load_sel():
            sel = tree.selection()
            if not sel: return
            win.grab_release(); win.destroy()
            self._load_from_history(sel[0])
        def del_sel():
            sel = tree.selection()
            if sel and messagebox.askyesno("Confirmar","¿Eliminar esta grabación?", parent=win):
                db.delete_recording(sel[0]); tree.delete(sel[0])
        RoundedButton(bf,"Cargar",load_sel,110,32,6,BLUE,BLUE_DIM,TEXT,font_size=9,font_weight="bold",parent_bg=PANEL).pack(side="left",padx=(0,8))
        RoundedButton(bf,"Eliminar",del_sel,110,32,6,PANEL2,BORDER,RED_TEXT,border_color=BORDER,font_size=9,font_weight="normal",parent_bg=PANEL).pack(side="left")
        RoundedButton(bf,"Cerrar",win.destroy,100,32,6,PANEL2,BORDER,TEXT2,border_color=BORDER,font_size=9,font_weight="normal",parent_bg=PANEL).pack(side="right")
        tree.bind("<Double-1>", lambda e: load_sel())
        win.bind("<Escape>", lambda e: win.destroy())
        win.after(10, win.grab_set)

    # ── Proveedores con API key ───────────────────────────────────────────────

    def _show_providers_dialog(self):
        win = tk.Toplevel(self.root)
        win.title("Proveedores de IA")
        win.configure(bg=PANEL); win.transient(self.root)
        _center_on(win, self.root, 600, 640)
        win.minsize(520, 560)
        win.after(10, win.grab_set)
        win.bind("<Escape>", lambda e: win.destroy())

        tk.Label(win, text="Proveedores de IA", font=F(13,"bold"), fg=TEXT, bg=PANEL,
                 padx=20, pady=12).pack(anchor="w")
        tk.Label(win, text="Pega la API key del proveedor y pulsa Guardar. La clave se verifica "
                 "y se guarda en el Llavero de macOS; sus modelos aparecen en «Modelo LLM» con «· API».",
                 font=F(8), fg=TEXT3, bg=PANEL, padx=20, justify="left", wraplength=540
                 ).pack(anchor="w", pady=(0, 8))
        tk.Frame(win, bg=BORDER, height=1).pack(fill="x", padx=20)

        foot = tk.Frame(win, bg=PANEL, padx=20, pady=12); foot.pack(side="bottom", fill="x")
        FlatButton(foot, "AWS Bedrock…", lambda: (win.destroy(), self._show_aws_config_dialog()),
                   bg=PANEL, fg=TEXT3, hover_bg=PANEL2, hover_fg=TEXT2, font=F(8),
                   padx=6, pady=4).pack(side="left")
        RoundedButton(foot, "Cerrar", win.destroy, 100, 32, 6, PANEL2, BORDER, TEXT2,
                      border_color=BORDER, font_size=9, font_weight="normal",
                      parent_bg=PANEL).pack(side="right")

        body = tk.Frame(win, bg=PANEL, padx=20, pady=10); body.pack(fill="both", expand=True)
        for prov, info in providers.PROVIDERS.items():
            self._provider_card(body, prov, info)

    def _provider_card(self, parent, prov, info):
        card = tk.Frame(parent, bg=PANEL2, padx=14, pady=10, highlightthickness=1,
                        highlightbackground=BORDER)
        card.pack(fill="x", pady=(0, 10))
        top = tk.Frame(card, bg=PANEL2); top.pack(fill="x")
        tk.Label(top, text=info["name"], font=F(10, "bold"), fg=TEXT, bg=PANEL2).pack(side="left")
        status = tk.Label(top, text="", font=F(8, "bold"), bg=PANEL2); status.pack(side="right")

        row = tk.Frame(card, bg=PANEL2); row.pack(fill="x", pady=(8, 4))
        var = tk.StringVar()
        entry = tk.Entry(row, textvariable=var, show="•", font=F(9), bg=PANEL, fg=TEXT,
                         insertbackground=TEXT, relief="flat", highlightthickness=1,
                         highlightbackground=BORDER, highlightcolor=BLUE)
        entry.pack(side="left", fill="x", expand=True, ipady=4)
        msg = tk.Label(card, text=info["hint"], font=F(7), fg=TEXT3, bg=PANEL2,
                       anchor="w", justify="left", wraplength=500)
        msg.pack(fill="x")

        def paint():
            key = providers.get_key(prov)
            if key:
                n = len(providers.configured_providers().get(prov, []))
                status.config(text=f"✓ Configurada  ·  {providers.mask(key)}  ·  {n} modelos", fg=GREEN_TEXT)
                remove_btn.pack(side="left", padx=(6, 0))
            else:
                status.config(text="Sin clave", fg=TEXT3)
                remove_btn.pack_forget()

        def save():
            key = var.get().strip()
            if not key:
                msg.config(text="Pega primero la API key.", fg=YELLOW_TEXT); return
            msg.config(text="Verificando la clave…", fg=TEXT2)
            save_btn.config_state("disabled")
            box = {}
            def work():
                try: box["models"] = providers.save_provider(prov, key)
                except Exception as e: box["err"] = str(e)
            th = threading.Thread(target=work, daemon=True); th.start()
            def done():
                if th.is_alive():
                    card.after(150, done); return
                save_btn.config_state("normal")
                if "err" in box:
                    msg.config(text=f"✕ {box['err']}", fg=RED_TEXT); return
                var.set("")
                models = box["models"]
                msg.config(text=f"✓ Clave guardada. Se agregaron {len(models)} modelos a la lista.",
                           fg=GREEN_TEXT)
                paint()
                self._refresh_models(fetch_remote=False)
                # Seleccionar el primer modelo del proveedor recién agregado
                first = models[0]["id"]
                for d, mid in self._display_to_model.items():
                    if mid == first:
                        self.llm_var.set(d); self._update_model_type_label(); break
            card.after(150, done)

        def remove():
            if not messagebox.askyesno("Quitar clave",
                    f"¿Quitar la API key de {info['name']}? Sus modelos dejarán de aparecer.",
                    parent=card.winfo_toplevel()):
                return
            providers.delete_key(prov)
            msg.config(text="Clave eliminada del Llavero.", fg=TEXT3)
            paint()
            self._refresh_models(fetch_remote=False)

        save_btn = RoundedButton(row, "Guardar", save, 90, 30, 6, BLUE, BLUE_DIM, TEXT,
                                 font_size=9, font_weight="bold", parent_bg=PANEL2)
        save_btn.pack(side="left", padx=(8, 0))
        remove_btn = RoundedButton(row, "Quitar", remove, 80, 30, 6, PANEL, BORDER, RED_TEXT,
                                   border_color=BORDER, font_size=9, font_weight="normal",
                                   parent_bg=PANEL2)
        entry.bind("<Return>", lambda e: save())
        paint()

    # ── AWS config ────────────────────────────────────────────────────────────

    def _show_aws_config_dialog(self):
        win = tk.Toplevel(self.root)
        win.title("AWS Bedrock")
        win.configure(bg=PANEL); win.transient(self.root)
        _center_on(win, self.root, 520, 500)
        win.after(10, win.grab_set)
        win.bind("<Escape>", lambda e: win.destroy())
        tk.Label(win, text="AWS Bedrock", font=F(13,"bold"),
                 fg=BLUE, bg=PANEL, padx=20, pady=12).pack(anchor="w")
        tk.Frame(win, bg=BORDER, height=1).pack(fill="x", padx=20)
        bf = tk.Frame(win, bg=PANEL, padx=20, pady=14); bf.pack(side="bottom", fill="x")
        cfg = self._load_aws_config()
        fm = tk.Frame(win, bg=PANEL, padx=20, pady=14); fm.pack(fill="x")
        def field(lbl, var, show=""):
            tk.Label(fm, text=lbl, font=F(8), fg=TEXT3, bg=PANEL, anchor="w").pack(fill="x", pady=(4,2))
            e = tk.Entry(fm, textvariable=var, show=show, font=F(9),
                         bg=PANEL2, fg=TEXT, insertbackground=TEXT, relief="flat",
                         highlightthickness=1, highlightbackground=BORDER, highlightcolor=BLUE)
            e.pack(fill="x", ipady=4)
        ak = tk.StringVar(value=cfg.get("access_key",""))
        sk = tk.StringVar(value=cfg.get("secret_key",""))
        rg = tk.StringVar(value=cfg.get("region","us-east-1"))
        ap = tk.StringVar(value=cfg.get("api_key",""))
        field("AWS Access Key ID", ak)
        field("AWS Secret Access Key", sk, "*")
        field("Región", rg)
        tk.Frame(fm, bg=BORDER, height=1).pack(fill="x", pady=(10,4))
        field("API Key (alternativa)", ap, "*")
        st = tk.Label(win, text="", font=F(8), fg=TEXT3, bg=PANEL, padx=20, anchor="w")
        st.pack(fill="x")
        def save():
            self._save_aws_config(ak.get(),sk.get(),rg.get(),ap.get())
            st.config(text="Guardado correctamente", fg=GREEN_TEXT)
            self._refresh_models()
        RoundedButton(bf,"Guardar",save,120,32,6,BLUE,BLUE_DIM,TEXT,font_size=9,font_weight="bold",parent_bg=PANEL).pack(side="left",padx=(0,6))
        RoundedButton(bf,"Cerrar",win.destroy,100,32,6,PANEL2,BORDER,TEXT2,border_color=BORDER,font_size=9,font_weight="normal",parent_bg=PANEL).pack(side="right")

    # ── window ────────────────────────────────────────────────────────────────

    def _center_window(self):
        # winfo_width() vale 1 antes de mostrar la ventana: la ventana
        # aparecía en una posición y luego "saltaba". Se usa el tamaño pedido.
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        w, h = min(1400, sw - 40), min(1000, sh - 80)
        self.root.geometry(f"{w}x{h}+{max(0,(sw-w)//2)}+{max(0,(sh-h)//2 - 20)}")

    def run(self):
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        # Barra espaciadora: reproducir/pausar (salvo si se está escribiendo)
        self.root.bind("<space>", self._on_space)
        self.root.mainloop()

    def _on_close(self):
        try: self.wave.stop()
        except Exception: pass
        self.root.destroy()

    def _on_space(self, e):
        if isinstance(e.widget, (tk.Entry, tk.Text, ttk.Entry, ttk.Combobox)):
            return
        if self.wave.winfo_manager():
            self.wave.toggle_play()
            return "break"


if __name__ == "__main__":
    db.init_db()
    AudioResumApp().run()
