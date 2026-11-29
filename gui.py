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
import subprocess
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

# ─── tema y componentes ──────────────────────────────────────────────────────
# Los colores (BG, PANEL, TEXT, BLUE = acento…) son variables de módulo que
# apply_theme() reemplaza con la paleta clara u oscura de theme.py. Todo el
# código los lee en el momento de dibujar, así el cambio de tema funciona en vivo.

import sys
import theme as theme_mod
import ui
from ui import F, Card, Pill, GradientBar, rounded_entry

THEME = {}

def apply_theme(name):
    t = theme_mod.THEMES.get(name, theme_mod.DARK)
    globals().update({k: v for k, v in t.items() if k.isupper()})
    THEME.clear(); THEME.update(t)
    return t

apply_theme(ui.load_settings().get("theme") or ui.system_theme())

_rounded_rect = ui.rounded_rect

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

# ─── casilla de verificación (selectcolor no funciona con el tema Aqua) ─────

class DarkCheck(tk.Frame):
    def __init__(self, parent, text, variable, bg=None, **kw):
        bg = bg or PANEL
        super().__init__(parent, bg=bg, cursor="hand2", **kw)
        self._var = variable
        self._box = tk.Canvas(self, width=20, height=20, bg=bg, highlightthickness=0,
                              cursor="hand2")
        self._box.pack(side="left")
        self._lbl = tk.Label(self, text=text, font=F(8), fg=TEXT2, bg=bg,
                             padx=8, cursor="hand2")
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
        _rounded_rect(c, 1, 1, 19, 19, 7, fill=BLUE if on else PANEL2,
                      outline=BLUE if on else BORDER)
        if on:
            c.create_line(5.5, 10.5, 8.5, 13.5, 14.5, 6.5, fill=ON_ACCENT, width=2,
                          capstyle="round", joinstyle="round")

# ─── botón redondeado (forma de píldora) ─────────────────────────────────────

class RoundedButton(tk.Canvas):
    def __init__(self, parent, text, command=None, width=140, height=36,
                 radius=8, bg_color=None, bg_hover=None,
                 fg_color=None, font_size=10, font_weight="bold",
                 border_color=None, bg_disabled=None, fg_disabled=None,
                 parent_bg=None, **kwargs):
        super().__init__(parent, width=width, height=height,
                         bg=parent_bg or PANEL, highlightthickness=0, **kwargs)
        self._text = text
        self._command = command
        self._bg = bg_color or BLUE
        self._bg_hover = bg_hover or BLUE_DIM
        self._fg = fg_color or ON_ACCENT
        self._font_size = font_size
        self._font_weight = font_weight
        self._border = border_color
        self._bg_disabled = bg_disabled or DISABLED_BG
        self._fg_disabled = fg_disabled or DISABLED_FG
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
        # Forma de píldora: radio = media altura.
        _rounded_rect(self, 1, 1, w - 1, h - 1, h / 2,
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


def secondary_button(parent, text, command, width=140, height=36, outer=None, fg=None,
                     font_size=9, font_weight="normal"):
    """Botón secundario neutro (superficie elevada con borde suave)."""
    return RoundedButton(parent, text, command, width, height,
                         bg_color=PANEL2, bg_hover=BORDER, fg_color=fg or TEXT,
                         border_color=BORDER, font_size=font_size,
                         font_weight=font_weight, parent_bg=outer or PANEL)


# ─── animación del encabezado (barras con los colores del degradado) ────────

class WaveformCanvas(tk.Canvas):
    def __init__(self, parent, width=280, height=38, bg=None, **kwargs):
        kwargs["bg"] = bg or BG
        kwargs.setdefault("highlightthickness", 0)
        super().__init__(parent, width=width, height=height, **kwargs)
        self._bars = [random.uniform(0.1, 0.9) for _ in range(36)]
        self._phase = 0.0
        self._active = False
        self._after_id = None
        self._items = []
        n = len(self._bars)
        g = theme_mod.GRADIENT
        self._colors = [ui._blend(g[min(int(i / (n - 1) * (len(g) - 1)), len(g) - 2)],
                                  g[min(int(i / (n - 1) * (len(g) - 1)), len(g) - 2) + 1],
                                  (i / (n - 1) * (len(g) - 1)) % 1 if i < n - 1 else 1)
                        for i in range(n)]
        self.bind("<Configure>", lambda e: self._draw(rebuild=True))
        self._draw(rebuild=True)

    def _draw(self, rebuild=False):
        w, h = self.winfo_width(), self.winfo_height()
        if w <= 1 or h <= 1:
            w, h = int(self["width"]), int(self["height"])
        n = len(self._bars)
        step = w / n
        bw = max(2, step * 0.55)
        cy = h / 2
        if rebuild or len(self._items) != n:
            self.delete("all")
            self._items = [self.create_line(0, 0, 0, 0, capstyle="round") for _ in range(n)]
        # Se actualizan coordenadas en lugar de borrar/crear: sin parpadeo.
        for i, amp in enumerate(self._bars):
            x = i * step + step / 2
            bh = max(2, amp * h * 0.8)
            self.coords(self._items[i], x, cy - bh / 2, x, cy + bh / 2)
            self.itemconfigure(self._items[i], fill=self._colors[i], width=bw)

    def start_animation(self):
        self._active = True
        self._animate()

    def stop_animation(self):
        self._active = False
        if self._after_id:
            try: self.after_cancel(self._after_id)
            except: pass
        self._bars = [random.uniform(0.1, 0.5) for _ in range(36)]
        try: self._draw()
        except tk.TclError: pass

    def _animate(self):
        if not self._active:
            return
        self._phase += 0.2
        for i in range(len(self._bars)):
            self._bars[i] = max(0.05, min(1.0,
                0.5 + 0.4 * math.sin(self._phase + i * 0.45)
                + random.uniform(-0.08, 0.08)))
        try: self._draw()
        except tk.TclError: return
        self._after_id = self.after(55, self._animate)


# ─── main app ────────────────────────────────────────────────────────────────

class AudioResumApp:
    def __init__(self):
        if HAS_DND:
            self.root = TkinterDnD.Tk()
        else:
            self.root = tk.Tk()

        self.root.title("AUDIO_RESUM")
        self.root.minsize(1240, 960)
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
        self._header_kind, self._header_text = "ready", None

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
        names = {"cloud": "Cloud", "lm_studio": "LM Studio", "bedrock": "Bedrock",
                 "local": "Local", "claude_cli": "Claude",
                 **{v["model_type"]: v["badge"][0] for v in providers.PROVIDERS.values()}}
        fg, bg = BADGES.get(mtype, BADGES["local"])
        self.model_type_label.config(text=names.get(mtype, "Local"), fg=fg, bg=bg)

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
        # La tabla va dentro de una tarjeta redondeada: sin bordes propios, y
        # lightcolor/darkcolor iguales al fondo para que "clam" no dibuje biseles.
        s.configure("Dark.Treeview", background=PANEL, fieldbackground=PANEL,
                    foreground=TEXT, rowheight=40, font=F(9),
                    bordercolor=PANEL, lightcolor=PANEL, darkcolor=PANEL,
                    borderwidth=0, relief="flat")
        s.layout("Dark.Treeview", [("Treeview.field", {"sticky": "nswe", "border": 0,
                 "children": [("Treeview.padding", {"sticky": "nswe",
                 "children": [("Treeview.treearea", {"sticky": "nswe"})]})]})])
        s.configure("Dark.Treeview.Heading", background=PANEL, foreground=TEXT3,
                    font=F(8, "bold"), relief="flat", borderwidth=0,
                    bordercolor=PANEL, lightcolor=PANEL, darkcolor=PANEL,
                    padding=(10, 10))
        s.map("Dark.Treeview",
              background=[("selected", SEL_BG)], foreground=[("selected", TEXT)])
        s.map("Dark.Treeview.Heading",
              background=[("pressed", PANEL2), ("active", PANEL2)],
              foreground=[("active", TEXT)],
              relief=[("pressed", "flat"), ("active", "flat")])
        for orient in ("Vertical", "Horizontal"):
            st = f"Dark.{orient}.TScrollbar"
            # Barra visible pero discreta: guía de color SCROLL sobre el fondo de
            # la tarjeta; las flechas se pintan del color del fondo (invisibles).
            s.configure(st, background=SCROLL, troughcolor=PANEL,
                        bordercolor=PANEL, lightcolor=SCROLL, darkcolor=SCROLL,
                        arrowcolor=PANEL, gripcount=0, relief="flat",
                        width=10, arrowsize=10)
            s.map(st, background=[("pressed", BLUE), ("active", BLUE), ("disabled", PANEL)],
                  lightcolor=[("active", BLUE), ("pressed", BLUE)],
                  darkcolor=[("active", BLUE), ("pressed", BLUE)],
                  arrowcolor=[("active", PANEL), ("disabled", PANEL)])
        s.configure("Wave.Horizontal.TProgressbar",
                    background=BLUE, troughcolor=PANEL2,
                    bordercolor=BG, lightcolor=BLUE, darkcolor=BLUE, thickness=6)
        # El combobox va dentro de un campo redondeado del mismo color, así que
        # su propio borde se iguala al fondo del campo.
        s.configure("Dark.TCombobox",
                    background=PANEL2, foreground=TEXT, fieldbackground=PANEL2,
                    arrowcolor=TEXT2, bordercolor=PANEL2, arrowsize=14,
                    lightcolor=PANEL2, darkcolor=PANEL2, padding=(4, 4),
                    selectbackground=PANEL2, selectforeground=TEXT)
        s.map("Dark.TCombobox",
              fieldbackground=[("readonly", PANEL2), ("disabled", PANEL)],
              foreground=[("disabled", DISABLED_FG), ("readonly", TEXT)],
              background=[("active", PANEL2), ("pressed", PANEL2)],
              bordercolor=[("focus", PANEL2), ("active", PANEL2)],
              lightcolor=[("focus", PANEL2)], darkcolor=[("focus", PANEL2)],
              arrowcolor=[("active", BLUE), ("disabled", DISABLED_FG)],
              selectbackground=[("readonly", PANEL2)],
              selectforeground=[("readonly", TEXT)])
        # La lista desplegable del combobox es un tk.Listbox.
        self.root.option_add("*TCombobox*Listbox.background", PANEL)
        self.root.option_add("*TCombobox*Listbox.foreground", TEXT)
        self.root.option_add("*TCombobox*Listbox.selectBackground", BLUE)
        self.root.option_add("*TCombobox*Listbox.selectForeground", ON_ACCENT)
        self.root.option_add("*TCombobox*Listbox.font", F(9))
        self.root.option_add("*TCombobox*Listbox.borderWidth", 0)
        self.root.option_add("*TCombobox*Listbox.relief", "flat")

    # ── UI builder ────────────────────────────────────────────────────────────

    def _build_ui(self):
        self.whisper_var = tk.StringVar(value="base")
        self.llm_var     = tk.StringVar(value=self._llm_default)
        self.target_var  = tk.StringVar(value="")
        self.deep_var    = tk.BooleanVar(value=False)
        self.root.configure(bg=BG)

        # ── Encabezado ──────────────────────────────────────────────────────
        hdr = tk.Frame(self.root, bg=BG, height=72)
        hdr.pack(fill="x")
        hdr.pack_propagate(False)

        logo = tk.Frame(hdr, bg=BG)
        logo.pack(side="left", padx=(26, 0))
        icon = tk.Canvas(logo, width=40, height=40, bg=BG, highlightthickness=0)
        icon.pack(side="left")
        _rounded_rect(icon, 1, 1, 39, 39, 12, fill=BLUE, outline=BLUE)
        for i, (hgt, col) in enumerate(zip((10, 20, 14, 24, 12), theme_mod.GRADIENT[1:] + ["#FFFFFF"])):
            x = 10 + i * 5
            icon.create_line(x, 20 - hgt / 2, x, 20 + hgt / 2, fill="#FFFFFF" if i % 2 else col,
                             width=3, capstyle="round")
        title = tk.Frame(logo, bg=BG); title.pack(side="left", padx=(12, 0))
        tk.Label(title, text="AUDIO_RESUM", font=F(14, "bold"), fg=TEXT, bg=BG).pack(anchor="w")
        tk.Label(title, text="Transcripción y edición con IA", font=F(8), fg=TEXT3,
                 bg=BG).pack(anchor="w")

        hdr_right = tk.Frame(hdr, bg=BG)
        hdr_right.pack(side="right", padx=(0, 26))
        is_dark = THEME.get("NAME") == "dark"
        self.theme_btn = Pill(hdr_right, "☀  Modo claro" if is_dark else "☾  Modo oscuro",
                              self._toggle_theme, outer=BG, bg=PANEL2, fg=TEXT,
                              hover_bg=BORDER, font=F(8, "bold"), padx=14, pady=7)
        self.theme_btn.pack(side="right", padx=(12, 0))
        self.header_status = Pill(hdr_right, "Listo", outer=BG, bg=GREEN_BG, fg=GREEN_TEXT,
                                  font=F(8, "bold"), padx=14, pady=7, minwidth=120)
        self.header_status.pack(side="right", padx=(16, 0))
        self._waveform = WaveformCanvas(hdr_right, width=220, height=38, bg=BG)
        self._waveform.pack(side="right")

        GradientBar(self.root, theme_mod.GRADIENT, height=3).pack(fill="x")

        # ── Cuerpo ──────────────────────────────────────────────────────────
        body = tk.Frame(self.root, bg=BG)
        body.pack(fill="both", expand=True)

        sidebar = tk.Frame(body, bg=BG, width=350)
        sidebar.pack(side="left", fill="y", padx=(22, 0), pady=(18, 16))
        sidebar.pack_propagate(False)

        content = tk.Frame(body, bg=BG)
        content.pack(side="left", fill="both", expand=True)

        self._build_sidebar(sidebar)
        self._build_content(content)
        self._set_header(self._header_kind, self._header_text)

    # Estados del indicador del encabezado (colores del tema activo)
    def _set_header(self, kind, text=None):
        self._header_kind = kind
        self._header_text = text or {"ready": "Listo", "processing": "Procesando…",
                                     "error": "Error", "cancel": "Cancelado",
                                     "done": "Completado", "history": "Historial"}[kind]
        fg, bg = {"ready": (GREEN_TEXT, GREEN_BG), "done": (GREEN_TEXT, GREEN_BG),
                  "processing": (YELLOW_TEXT, YELLOW_BG), "cancel": (YELLOW_TEXT, YELLOW_BG),
                  "error": (RED_TEXT, RED_BG), "history": (SKY, SKY_BG)}[kind]
        self.header_status.config(text=self._header_text, fg=fg, bg=bg)

    def _card(self, parent, title=None, outer=None, **kw):
        """Tarjeta redondeada con título opcional; devuelve el contenedor interior."""
        c = Card(parent, fill=PANEL, outer=outer or BG, radius=18, padx=18, pady=14, **kw)
        if title:
            tk.Label(c.body, text=title, font=F(9, "bold"), fg=TEXT, bg=PANEL,
                     anchor="w").pack(fill="x", pady=(0, 10))
        return c

    def _combo(self, parent, var, values, width=8):
        """Combobox dentro de un campo redondeado."""
        field = Card(parent, fill=PANEL2, outer=PANEL, radius=12, padx=8, pady=2)
        cb = ttk.Combobox(field.body, textvariable=var, values=values, width=width,
                          style="Dark.TCombobox", state="readonly" if values else "normal",
                          font=F(9))
        cb.pack(fill="x")
        cb.bind("<<ComboboxSelected>>", lambda e: e.widget.selection_clear(), add="+")
        return field, cb

    # ── Barra lateral ─────────────────────────────────────────────────────────

    def _build_sidebar(self, p):
        # -- Archivo --
        c = self._card(p, "Archivo de audio")
        c.pack(fill="x")
        dz = c.body
        self.drop_canvas = tk.Canvas(dz, height=100, bg=PANEL, highlightthickness=0,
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
                                    wraplength=290, anchor="w", justify="left")
        self.file_label.pack(anchor="w", pady=(8, 0))

        # -- Configuración --
        c = self._card(p, "Configuración")
        c.pack(fill="x", pady=(14, 0))
        cfg = c.body

        def caption(parent, text):
            return tk.Label(parent, text=text, font=F(8), fg=TEXT2, bg=PANEL, anchor="w")

        caption(cfg, "Whisper").pack(fill="x")
        f, self.whisper_combo = self._combo(cfg, self.whisper_var,
                                            ["tiny", "base", "small", "medium", "large", "large-v3-turbo"])
        f.pack(fill="x", pady=(4, 12))

        r2 = tk.Frame(cfg, bg=PANEL); r2.pack(fill="x")
        caption(r2, "Modelo LLM").pack(side="left")
        Pill(r2, "↻", self._refresh_models, outer=PANEL, bg=PANEL, fg=TEXT2,
             hover_bg=PANEL2, hover_fg=BLUE, font=F(10, "bold"), padx=8, pady=1).pack(side="right")
        self.model_type_label = Pill(r2, " ", outer=PANEL, bg=GREEN_BG, fg=GREEN_TEXT,
                                     font=F(7, "bold"), padx=9, pady=2)
        self.model_type_label.pack(side="right", padx=(0, 6))
        f, self.llm_combo = self._combo(cfg, self.llm_var, self._llm_models, width=6)
        f.pack(fill="x", pady=(4, 12))
        self.llm_combo.bind("<<ComboboxSelected>>", self._update_model_type_label, add="+")

        r3 = tk.Frame(cfg, bg=PANEL); r3.pack(fill="x", pady=(0, 12))
        caption(r3, "Duración objetivo").pack(side="left")
        tk.Label(r3, text="min", font=F(8), fg=TEXT3, bg=PANEL).pack(side="right", padx=(6, 0))
        tf, self.target_entry = rounded_entry(r3, PANEL, PANEL2, PANEL2, BLUE, TEXT,
                                              var=self.target_var, font=F(9), ipady=4)
        self.target_entry.configure(width=6, justify="center")
        tf.pack(side="right")

        DarkCheck(cfg, "Análisis profundo", self.deep_var, bg=PANEL).pack(anchor="w")
        Pill(cfg, "⚙  Proveedores y API keys", self._show_providers_dialog, outer=PANEL,
             bg=PANEL, fg=BLUE, hover_bg=PANEL2, font=F(8, "bold"), padx=8, pady=4
             ).pack(anchor="w", pady=(10, 0))

        # -- Acciones --
        bf = tk.Frame(p, bg=BG)
        bf.pack(fill="x", pady=(14, 0))
        self.process_btn = RoundedButton(
            bf, "✦  Analizar con IA", self._start_processing, width=300, height=46,
            font_size=10, font_weight="bold", parent_bg=BG)
        self.process_btn.pack(fill="x", pady=(0, 10))
        self.process_btn.config_state("disabled")

        self.transcribe_btn = secondary_button(bf, "Solo transcribir", self._start_transcription_only,
                                               300, 40, outer=BG)
        self.transcribe_btn.pack(fill="x", pady=(0, 10))
        self.transcribe_btn.config_state("disabled")

        row_btns = tk.Frame(bf, bg=BG)
        row_btns.pack(fill="x")
        row_btns.columnconfigure(0, weight=1, uniform="rb")
        row_btns.columnconfigure(1, weight=1, uniform="rb")
        self.history_btn = secondary_button(row_btns, "Historial", self._show_history, 140, 38, outer=BG)
        self.history_btn.grid(row=0, column=0, sticky="ew", padx=(0, 5))
        self.export_btn = secondary_button(row_btns, "Exportar", self._export_transcript, 140, 38, outer=BG)
        self.export_btn.grid(row=0, column=1, sticky="ew", padx=(5, 0))
        self.export_btn.config_state("disabled")

        # Fila: texto plano | audio recortado (oculta mientras se procesa)
        self.export_row = tk.Frame(bf, bg=BG)
        self.export_row.pack(fill="x", pady=(10, 0))
        self.export_row.columnconfigure(0, weight=1, uniform="ex")
        self.export_row.columnconfigure(1, weight=1, uniform="ex")
        self.plain_btn = secondary_button(self.export_row, "Texto plano", self._export_plain_text,
                                          140, 38, outer=BG)
        self.plain_btn.grid(row=0, column=0, sticky="ew", padx=(0, 5))
        self.plain_btn.config_state("disabled")
        self.cut_audio_btn = RoundedButton(
            self.export_row, "✂  Audio recortado", self._export_cut_audio, 140, 38,
            bg_color=PINK, bg_hover=BLUE, fg_color=ON_ACCENT, font_size=9,
            font_weight="bold", parent_bg=BG)
        self.cut_audio_btn.grid(row=0, column=1, sticky="ew", padx=(5, 0))
        self.cut_audio_btn.config_state("disabled")

        self.cancel_btn = RoundedButton(
            bf, "Cancelar", self._cancel_processing, width=300, height=38,
            bg_color=CANCEL_BG, bg_hover=CANCEL_HOVER, fg_color=RED_TEXT,
            font_size=9, font_weight="bold", parent_bg=BG)
        # oculto hasta que se procesa

        # -- Estadísticas --
        self.stats_outer = tk.Frame(p, bg=BG)
        self.stats_outer.pack(fill="x", pady=(14, 0))
        self._build_stats()

    def _build_stats(self):
        for w in self.stats_outer.winfo_children():
            w.destroy()
        row = tk.Frame(self.stats_outer, bg=BG)
        row.pack(fill="x")
        self._stat_vars = {}
        for i, (lbl, val, color, bg) in enumerate([
            ("Total",   "—", BLUE,       PANEL),
            ("Relev.",  "—", GREEN_TEXT, GREEN_BG),
            ("Redund.", "—", RED_TEXT,   RED_BG),
        ]):
            row.columnconfigure(i, weight=1, uniform="stat")
            card = Card(row, fill=bg, outer=BG, radius=16, padx=8, pady=10)
            card.grid(row=0, column=i, sticky="nsew",
                      padx=(0 if i == 0 else 4, 0 if i == 2 else 4))
            v = tk.StringVar(value=val)
            self._stat_vars[lbl] = v
            tk.Label(card.body, textvariable=v, font=F(16, "bold"),
                     fg=color, bg=bg).pack()
            tk.Label(card.body, text=lbl, font=F(7, "bold"),
                     fg=TEXT2, bg=bg).pack()

    def _update_stats(self, result):
        if not self._stat_vars: return
        self._stat_vars.get("Total",  tk.StringVar()).set(str(result.get("total",0)))
        self._stat_vars.get("Relev.", tk.StringVar()).set(str(result.get("relevant",0)))
        self._stat_vars.get("Redund.",tk.StringVar()).set(str(result.get("redundant",0)))

    # ── Contenido ─────────────────────────────────────────────────────────────

    def _build_content(self, p):
        PADX = 26
        # Estado y progreso
        prog = tk.Frame(p, bg=BG, padx=PADX)
        prog.pack(fill="x", pady=(18, 0))
        pt = tk.Frame(prog, bg=BG)
        pt.pack(fill="x", pady=(0, 8))
        self.status_label = tk.Label(pt, text="Carga un audio para comenzar",
                                      font=F(10, "bold"), fg=TEXT, bg=BG, anchor="w")
        self.status_label.pack(side="left", fill="x", expand=True)
        self.elapsed_label = tk.Label(pt, text="", font=F(10, "bold"), fg=BLUE, bg=BG)
        self.elapsed_label.pack(side="right")
        self.progress_bar = ttk.Progressbar(prog, mode="determinate",
                                             style="Wave.Horizontal.TProgressbar")
        self.progress_bar.pack(fill="x")

        # Filtros: clasificación de la IA y sugerencias de edición, con conteos.
        fb = tk.Frame(p, bg=BG, padx=PADX, pady=14)
        fb.pack(fill="x")
        self._filter_btns = {}
        self._filter_labels = {}
        GROUPS = [
            ("Clasificación", [
                ("Todos",           "TODOS",      ON_ACCENT,   BLUE),
                ("Relevantes",      "RELEVANT",   GREEN_TEXT,  GREEN_BG),
                ("Redundantes",     "REDUNDANT",  RED_TEXT,    RED_BG),
                ("Contextuales",    "CONTEXTUAL", YELLOW_TEXT, YELLOW_BG),
            ]),
            ("Sugerencias", [
                ("▶ Desde el inicio", "FROM_START", SKY,       SKY_BG),
                ("★ Mayor impacto",   "IMPACT",     GOLD,      GOLD_BG),
                ("✕ Prescindibles",   "SKIP",       RED_TEXT,  RED_BG),
                ("✂ Cortes",          "CUT",        TEXT,      PANEL2),
            ]),
        ]
        for g, (caption, items) in enumerate(GROUPS):
            row = tk.Frame(fb, bg=BG)
            row.pack(fill="x", pady=(0 if g == 0 else 8, 0))
            tk.Label(row, text=caption, font=F(8, "bold"), fg=TEXT3, bg=BG,
                     width=12, anchor="w").pack(side="left")
            for lbl, val, fg, abg in items:
                btn = Pill(row, lbl, lambda v=val: self._apply_filter(v), outer=BG,
                           bg=PANEL, fg=TEXT2, hover_bg=PANEL2, hover_fg=TEXT,
                           font=F(8, "bold"), padx=14, pady=6)
                btn.pack(side="left", padx=(0, 8))
                self._filter_btns[val] = (btn, fg, abg)
                self._filter_labels[val] = lbl
            if g == 0:
                self._build_search(row)
        self._paint_filters()

        # Resumen (tema central, conteos)
        self.summary_var = tk.StringVar(value="")
        sm = tk.Frame(p, bg=BG, padx=PADX)
        sm.pack(fill="x")
        self.summary_label = tk.Label(sm, textvariable=self.summary_var, font=F(8),
                                      fg=TEXT2, bg=BG, anchor="w", justify="left")
        self.summary_label.pack(fill="x", pady=(0, 12))
        sm.bind("<Configure>", lambda e: self.summary_label.config(
            wraplength=max(200, e.width - 2 * PADX)))

        # Sugerencias de edición (se muestra cuando hay resultados)
        self._build_suggestions_panel(p)

        # Forma de onda + reproductor (se muestra al cargar un audio)
        self.wave = WaveformPanel(p, dict(THEME), F, on_seek=self._on_wave_seek,
                                  on_locate=self._locate_audio_dialog, padx=PADX)
        self._wave_rec_id = None
        self._wave_from_click = False

        # Tabla en una tarjeta redondeada
        tcard = Card(p, fill=PANEL, outer=BG, radius=18, padx=12, pady=10, stretch=True)
        tcard.pack(fill="both", expand=True, padx=PADX, pady=(0, 12))
        self._table_frame = tcard
        tf = tcard.body
        cols = ("time","text","classification","confidence","reasoning")
        self.tree = ttk.Treeview(tf, columns=cols, show="headings",
                                  style="Dark.Treeview", selectmode="extended")
        for col, hd, w, mw, stretch, anch in [
            ("time",           "TIEMPO",        120, 90,  False, "center"),
            ("text",           "TEXTO",         520, 160, True,  "w"),
            ("classification", "CLASIFICACIÓN", 170, 100, False, "center"),
            ("confidence",     "CONFIANZA",     100, 70,  False, "center"),
            ("reasoning",      "RAZÓN",         300, 90,  False, "w"),
        ]:
            self.tree.heading(col, text=hd, anchor=anch)
            self.tree.column(col, width=w, minwidth=mw, stretch=stretch, anchor=anch)

        self.tree.tag_configure("RELEVANT",  background=GREEN_BG,  foreground=GREEN_TEXT)
        self.tree.tag_configure("REDUNDANT", background=RED_BG,    foreground=RED_TEXT)
        self.tree.tag_configure("CONTEXTUAL",background=YELLOW_BG, foreground=YELLOW_TEXT)
        self.tree.tag_configure("PENDING",   background=PANEL,     foreground=TEXT2)
        # Segmentos marcados para cortar: etiqueta propia por clase.
        for k, bg in (("RELEVANT", CUT_RELEVANT), ("REDUNDANT", CUT_REDUNDANT),
                      ("CONTEXTUAL", CUT_CONTEXTUAL), ("PENDING", PANEL)):
            self.tree.tag_configure(f"{k}_CUT", background=bg, foreground=TEXT3)
        vsb = ttk.Scrollbar(tf, orient="vertical", command=self.tree.yview,
                             style="Dark.Vertical.TScrollbar")
        hsb = ttk.Scrollbar(tf, orient="horizontal", command=self.tree.xview,
                             style="Dark.Horizontal.TScrollbar")
        self.tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        tf.rowconfigure(0, weight=1); tf.columnconfigure(0, weight=1)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns", padx=(6, 0))
        hsb.grid(row=1, column=0, sticky="ew", pady=(6, 0))
        self.tree.bind("<Double-1>", self._on_tree_double_click)
        self.tree.bind("<<TreeviewSelect>>", self._on_tree_select)

        # Barra inferior
        bot = tk.Frame(p, bg=BG, padx=PADX)
        bot.pack(fill="x", pady=(0, 16))
        self.print_btn = secondary_button(bot, "Ver reporte HTML", self._print_report,
                                          190, 38, outer=BG)
        self.print_btn.pack(side="left")
        self.print_btn.config_state("disabled")
        self.logic_btn = RoundedButton(
            bot, "🎛  Abrir edición en Logic Pro", self._export_logic, 270, 38,
            bg_color=BLUE, bg_hover=BLUE_DIM, fg_color=ON_ACCENT, font_size=9,
            font_weight="bold", parent_bg=BG)
        self.logic_btn.pack(side="left", padx=(10, 0))
        self.logic_btn.config_state("disabled")

    # ── Sugerencias de edición ────────────────────────────────────────────────

    def _sugg_card_defs(self):
        return [("inicio",        "▶  Punto de inicio", SKY),
                ("impacto",       "★  Mayor impacto",   GOLD),
                ("prescindibles", "✕  Prescindibles",   RED_TEXT)]

    def _build_suggestions_panel(self, p):
        self.sugg_panel = tk.Frame(p, bg=BG, padx=26)
        head = tk.Frame(self.sugg_panel, bg=BG)
        head.pack(fill="x", pady=(0, 8))
        tk.Label(head, text="Sugerencias de edición", font=F(9, "bold"),
                 fg=TEXT, bg=BG).pack(side="left")
        self.sugg_source = Pill(head, " ", outer=BG, bg=PANEL2, fg=TEXT2,
                                font=F(7, "bold"), padx=10, pady=3)
        self.sugg_source.pack(side="left", padx=(10, 0))
        self.sugg_toggle = Pill(head, "Ocultar", self._toggle_suggestions, outer=BG,
                                bg=PANEL, fg=TEXT2, hover_bg=PANEL2, hover_fg=TEXT,
                                font=F(7, "bold"), padx=12, pady=4)
        self.sugg_toggle.pack(side="right")
        tk.Label(head, text="Clic en una sugerencia para verla en la tabla y en la onda",
                 font=F(7), fg=TEXT3, bg=BG).pack(side="right", padx=(0, 10))

        self.sugg_body = tk.Frame(self.sugg_panel, bg=BG)
        self.sugg_body.pack(fill="x", pady=(0, 14))
        self._sugg_cards = {}
        for i, (key, title, accent) in enumerate(self._sugg_card_defs()):
            self.sugg_body.columnconfigure(i, weight=1, uniform="sugg")
            c = Card(self.sugg_body, fill=PANEL, outer=BG, radius=18, padx=16, pady=14)
            c.grid(row=0, column=i, sticky="nsew",
                   padx=(0 if i == 0 else 6, 0 if i == 2 else 6))
            card = c.body
            top = tk.Frame(card, bg=PANEL)
            top.pack(fill="x", pady=(0, 6))
            tk.Label(top, text=title, font=F(8, "bold"), fg=accent, bg=PANEL).pack(side="left")
            meta = tk.Label(top, text="", font=F(7, "bold"), fg=TEXT2, bg=PANEL)
            meta.pack(side="right")
            txt = tk.Text(card, height=5, wrap="word", bg=PANEL, fg=TEXT, font=F(8),
                          relief="flat", borderwidth=0, highlightthickness=0,
                          padx=0, pady=0, cursor="arrow", spacing1=3, spacing3=3,
                          selectbackground=PANEL, selectforeground=TEXT,
                          inactiveselectbackground=PANEL, insertwidth=0)
            txt.pack(fill="both", expand=True)
            txt.tag_configure("time", foreground=accent, font=F(8, "bold"))
            txt.tag_configure("big", foreground=accent, font=F(18, "bold"), spacing3=4)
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
        self.sugg_source.config(text="✦ IA" if ia else "Estimación automática",
                                fg=ON_ACCENT if ia else TEXT2, bg=BLUE if ia else PANEL2)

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
        # Zona redondeada con borde punteado; se tiñe de violeta al pasar el mouse.
        _rounded_rect(c, 1, 1, w-2, h-2, 16, fill=DROP_HOVER if hover else PANEL2,
                      outline=bc, dash=(6, 4), width=2 if hover else 1)
        if loaded:
            c.create_text(cx,cy-22, text="✓", font=F(18,"bold"),
                           fill=GREEN_TEXT, anchor="center")
            # Recorte por ancho real en píxeles (no por número de letras).
            fnt = tkfont.Font(font=F(8)); short = fname
            while short and fnt.measure(short + "…") > w - 40:
                short = short[:-1]
            if short != fname: short = short.rstrip() + "…"
            c.create_text(cx,cy+6, text=short, font=F(8, "bold"),
                           fill=TEXT, anchor="center")
            c.create_text(cx,cy+26, text="Clic para cambiar",
                           font=F(7), fill=TEXT2, anchor="center")
        elif hover:
            c.create_text(cx,cy-12, text="⬇", font=F(18, "bold"),
                           fill=BLUE, anchor="center")
            c.create_text(cx,cy+16, text="Suelta el archivo aquí",
                           font=F(8, "bold"), fill=BLUE, anchor="center")
        else:
            c.create_text(cx,cy-22, text="↑", font=F(18, "bold"),
                           fill=BLUE, anchor="center")
            c.create_text(cx,cy+4, text="Arrastra o haz clic para elegir",
                           font=F(8, "bold"), fill=TEXT, anchor="center")
            c.create_text(cx,cy+26, text="MP3 · WAV · M4A · FLAC · OGG",
                           font=F(7), fill=TEXT2, anchor="center")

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
        self.cut_audio_btn.config_state("disabled")
        self.logic_btn.config_state("disabled")
        self._clear_results()
        self.progress_bar["value"] = 0
        self._set_header("processing")
        self.cancel_btn.config_text("Cancelar")
        # Ocupa el lugar de "Extraer texto plano" (desactivado mientras se
        # procesa) para que el panel de estadísticas no se salga de la ventana.
        self.export_row.pack_forget()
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
        self.export_row.pack(fill="x", pady=(10, 0))
        has_audio = "normal" if self.audio_path else "disabled"
        self.process_btn.config_state(has_audio)
        self.transcribe_btn.config_state(has_audio)
        self.history_btn.config_state("normal")
        self.elapsed_label.config(text="")
        self.progress_bar["value"] = 0

        if result is None:
            self._set_header("error")
            self._set_status("Error durante el procesamiento")
            messagebox.showerror("Error","No se pudo completar el procesamiento.")
            return
        if result.get("error"):
            self._set_header("error")
            self._set_status("Error en el análisis IA")
            messagebox.showerror("Error en el análisis IA", result["error"])
            return
        if result.get("cancelled"):
            self._set_header("cancel")
            self._set_status("Procesamiento cancelado")
            return

        self.print_btn.config_state("normal")
        self.export_btn.config_state("normal")
        self.plain_btn.config_state("normal")
        self._update_cut_audio_btn(result)
        self._set_header("done")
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
                # Activo: píldora del color de su categoría, con borde del mismo tono.
                btn.set_colors(abg, fg, abg, fg, border=fg if val != "TODOS" else abg)
            else:
                btn.set_colors(PANEL, TEXT2, PANEL2, TEXT)

    def _build_search(self, parent):
        self.search_var = tk.StringVar()
        self._search_after = None
        # Campo de búsqueda redondeado; el borde se pinta de violeta con el foco.
        card = Card(parent, fill=PANEL, outer=BG, radius=20, padx=14, pady=4, border=BORDER)
        card.pack(side="right", fill="x", expand=True, padx=(14, 0))
        box = card.body
        tk.Label(box, text="⌕", font=F(12, "bold"), fg=BLUE, bg=PANEL).pack(side="left")
        self.search_entry = tk.Entry(box, textvariable=self.search_var, font=F(9),
                                     bg=PANEL, fg=TEXT, insertbackground=TEXT,
                                     relief="flat", highlightthickness=0, bd=0, width=12)
        self.search_entry.pack(side="left", fill="x", expand=True, ipady=3, padx=(8, 0))
        self._search_hint = tk.Label(box, text="", font=F(7, "bold"), fg=TEXT2, bg=PANEL)
        self._search_hint.pack(side="left", padx=(4, 0))
        self._search_clear = Pill(box, "✕", self._clear_search, outer=PANEL, bg=PANEL2,
                                  fg=TEXT2, hover_bg=BORDER, hover_fg=TEXT, font=F(7, "bold"),
                                  padx=7, pady=1)
        # Texto de ayuda dentro del campo cuando está vacío
        self._placeholder = tk.Label(self.search_entry, text="Buscar en el texto…",
                                     font=F(9), fg=TEXT3, bg=PANEL, cursor="xterm")
        self._placeholder.place(x=1, rely=0.5, anchor="w")
        self._placeholder.bind("<Button-1>", lambda e: self.search_entry.focus_set())
        self.search_entry.bind("<FocusIn>", lambda e: card.set_border(BLUE))
        self.search_entry.bind("<FocusOut>", lambda e: card.set_border(BORDER))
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
                self._search_clear.pack(side="left", padx=(6, 0))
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
        clr, cbg = ((GREEN_TEXT, GREEN_BG) if "RELEVANT" in cls else
                    (RED_TEXT, RED_BG) if "REDUNDANT" in cls else
                    (YELLOW_TEXT, YELLOW_BG) if "CONTEXTUAL" in cls else (TEXT2, PANEL2))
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

    # ── audio recortado ───────────────────────────────────────────────────────

    def _update_cut_audio_btn(self, result):
        has_cut = bool(result and result.get("cut") and result["cut"].get("segments_to_cut"))
        self.cut_audio_btn.config_state("normal" if has_cut else "disabled")
        self.logic_btn.config_state("normal" if result and result.get("segments") else "disabled")

    def _export_cut_audio(self):
        import audio_export as ax
        result = self._last_result
        cut = (result or {}).get("cut")
        if not cut or not cut.get("segments_to_cut"):
            messagebox.showinfo("Audio recortado",
                "Esta grabación no tiene cortes.\n\nEscribe una «Duración objetivo» en minutos "
                "y pulsa «Analizar con IA»: la app decide qué tramos quitar y aquí podrás "
                "exportar el audio con ese largo.")
            return
        src = self.audio_path or self.wave.path
        if not src or not os.path.exists(src):
            messagebox.showinfo("Audio recortado",
                "No se encontró el archivo de audio original. Ubícalo con «Ubicar audio…» "
                "en el panel de la forma de onda y vuelve a intentarlo.")
            return
        ext = os.path.splitext(src)[1].lower()
        base = os.path.splitext(os.path.basename(src))[0]
        tgt = result.get("target_minutes")
        suffix = f" (recortado a {tgt:g} min)" if tgt else " (recortado)"
        dst = filedialog.asksaveasfilename(
            title="Guardar audio recortado", defaultextension=ext,
            initialdir=os.path.dirname(src), initialfile=f"{base}{suffix}{ext}",
            filetypes=[(f"Audio {ext[1:].upper()}", f"*{ext}")])
        if not dst:
            return
        segs = self._all_segments
        cut_ids = {id(s) for s in cut["segments_to_cut"]}
        try:
            src_dur = ax.probe(src)["duration"] or segs[-1]["end_time"]
        except Exception as e:
            messagebox.showerror("Audio recortado", str(e)); return
        remove = ax.cut_ranges(segs, lambda s: id(s) in cut_ids, src_dur)
        keep = ax.keep_ranges(remove, src_dur)

        self.cut_audio_btn.config_state("disabled")
        self.progress_bar["value"] = 0
        self._set_status(f"Exportando audio recortado ({ext[1:].upper()})…")
        box = {}

        def work():
            try:
                box["res"] = ax.export(src, dst, keep,
                                       progress=lambda f: box.__setitem__("p", f))
            except Exception as e:
                box["err"] = str(e)
        th = threading.Thread(target=work, daemon=True); th.start()

        def poll():
            if "p" in box:
                self.progress_bar["value"] = box["p"] * 100
            if th.is_alive():
                self.root.after(120, poll); return
            self.progress_bar["value"] = 0
            self.cut_audio_btn.config_state("normal")
            if "err" in box:
                self._set_status("No se pudo exportar el audio")
                messagebox.showerror("Audio recortado", box["err"]); return
            out, dur = box["res"]
            msg = f"Audio recortado guardado: {os.path.basename(out)}  ·  {_fmt_time(dur)}"
            if tgt:
                msg += f" (objetivo {_fmt_time(tgt * 60)})"
            self._set_status(msg)
            if messagebox.askyesno("Audio recortado",
                    f"Listo. Se quitaron {len(remove)} tramos ({_fmt_time(src_dur - dur)}).\n\n"
                    f"Archivo: {os.path.basename(out)}\nDuración: {_fmt_time(dur)}"
                    + (f" (objetivo {_fmt_time(tgt * 60)})" if tgt else "")
                    + f"\nFormato: {ext[1:].upper()}, igual que el original.\n\n"
                    "¿Mostrarlo en el Finder?"):
                subprocess.run(["open", "-R", out])
        self.root.after(120, poll)

    # ── edición para Logic Pro (FCPXML) ───────────────────────────────────────

    def _export_logic(self):
        """Guarda la edición como Final Cut Pro XML: regiones ajustables que
        apuntan al audio original, con marcadores de las sugerencias."""
        import audio_export as ax, fcpxml_export as fx
        result = self._last_result
        if not result or not result.get("segments"):
            return
        src = self.audio_path or self.wave.path
        if not src or not os.path.exists(src):
            messagebox.showinfo("Logic Pro",
                "No se encontró el archivo de audio original. Ubícalo con «Ubicar audio…» "
                "en el panel de la forma de onda y vuelve a intentarlo.")
            return
        try:
            info = ax.probe(src)
        except Exception as e:
            messagebox.showerror("Logic Pro", str(e)); return
        cut = result.get("cut") or {}
        cut_ids = {id(s) for s in cut.get("segments_to_cut", [])}
        remove = ax.cut_ranges(self._all_segments, lambda s: id(s) in cut_ids, info["duration"])
        keep = ax.keep_ranges(remove, info["duration"])
        base = os.path.splitext(os.path.basename(src))[0]
        tgt = result.get("target_minutes")
        title = f"{base} (recortado a {tgt:g} min)" if (tgt and remove) else f"{base} (edición)"
        dst = filedialog.asksaveasfilename(
            title="Guardar edición para Logic Pro", defaultextension=".fcpxml",
            initialdir=os.path.dirname(src), initialfile=f"{title}.fcpxml",
            filetypes=[("Final Cut Pro XML", "*.fcpxml")])
        if not dst:
            return
        try:
            out = fx.write(dst, src, keep, info, title,
                           fx.suggestion_markers(result.get("suggestions") or self._suggestions))
        except Exception as e:
            messagebox.showerror("Logic Pro", f"No se pudo guardar el XML: {e}"); return
        total = sum(b - a for a, b in keep)
        self._set_status(f"Edición para Logic guardada: {os.path.basename(out)}  ·  "
                         f"{len(keep)} regiones  ·  {_fmt_time(total)}")
        if messagebox.askyesno("Logic Pro",
                f"Se guardó «{os.path.basename(out)}»: {len(keep)} regiones, {_fmt_time(total)} en total"
                + (f" ({len(remove)} cortes)" if remove else " (sin cortes)") + ".\n\n"
                "Cada región apunta al audio original, así que en Logic puedes estirar sus "
                "bordes para recuperar audio cortado o recortar más.\n\n¿Abrirlo ahora en Logic Pro?"):
            for args in (["open", "-b", "com.apple.mobilelogic", out],
                         ["open", "-b", "com.apple.logic10", out],
                         ["open", "-a", "Logic Pro", out]):
                if subprocess.run(args, capture_output=True).returncode == 0:
                    break
            else:
                messagebox.showinfo("Logic Pro", "No se encontró Logic Pro. Abre el archivo desde "
                                    "Logic con Archivo › Importar › Final Cut Pro XML.")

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
        # Cortes guardados de esa edición (antes se perdían al abrir el Historial)
        edit = db.get_edit(recording_id)
        if edit and edit.get("remove"):
            rem = edit["remove"]
            to_cut = [sg for sg in segs
                      if any(a - 0.01 <= sg["start_time"] < b - 0.01 for a, b in rem)]
            removed = sum(b - a for a, b in rem)
            result["cut"] = {"segments_to_cut": to_cut, "can_cut": round(removed, 1),
                             "result_duration": edit.get("result_duration") or round(dur - removed, 1)}
            result["target_minutes"] = edit.get("target_minutes")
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
        self._set_status(f"Cargado del historial: {_local_ts(rec['process_timestamp'])}")
        self.print_btn.config_state("normal")
        self.export_btn.config_state("normal")
        self.plain_btn.config_state("normal")
        self._update_cut_audio_btn(result)
        self._set_header("history")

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
        RoundedButton(bf,"Cargar",load_sel,110,36,6,BLUE,BLUE_DIM,ON_ACCENT,font_size=9,font_weight="bold",parent_bg=PANEL).pack(side="left",padx=(0,8))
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
        Pill(foot, "AWS Bedrock…", lambda: (win.destroy(), self._show_aws_config_dialog()),
             outer=PANEL, bg=PANEL, fg=BLUE, hover_bg=PANEL2, font=F(8, "bold"),
             padx=10, pady=5).pack(side="left")
        RoundedButton(foot, "Cerrar", win.destroy, 100, 32, 6, PANEL2, BORDER, TEXT2,
                      border_color=BORDER, font_size=9, font_weight="normal",
                      parent_bg=PANEL).pack(side="right")

        body = tk.Frame(win, bg=PANEL, padx=20, pady=10); body.pack(fill="both", expand=True)
        for prov, info in providers.PROVIDERS.items():
            self._provider_card(body, prov, info)

    def _provider_card(self, parent, prov, info):
        cw = Card(parent, fill=PANEL2, outer=PANEL, radius=18, padx=16, pady=14)
        cw.pack(fill="x", pady=(0, 12))
        card = cw.body
        top = tk.Frame(card, bg=PANEL2); top.pack(fill="x")
        tk.Label(top, text=info["name"], font=F(10, "bold"), fg=TEXT, bg=PANEL2).pack(side="left")
        status = tk.Label(top, text="", font=F(8, "bold"), bg=PANEL2); status.pack(side="right")

        row = tk.Frame(card, bg=PANEL2); row.pack(fill="x", pady=(8, 4))
        var = tk.StringVar()
        ef, entry = rounded_entry(row, PANEL2, PANEL, BORDER, BLUE, TEXT, var=var, show="•",
                                  font=F(9), ipady=5)
        ef.pack(side="left", fill="x", expand=True)
        msg = tk.Label(card, text=info["hint"], font=F(7), fg=TEXT2, bg=PANEL2,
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

        save_btn = RoundedButton(row, "Guardar", save, 96, 36, 6, BLUE, BLUE_DIM, ON_ACCENT,
                                 font_size=9, font_weight="bold", parent_bg=PANEL2)
        save_btn.pack(side="left", padx=(8, 0))
        remove_btn = RoundedButton(row, "Quitar", remove, 84, 36, 6, PANEL, BORDER, RED_TEXT,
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
            tk.Label(fm, text=lbl, font=F(8), fg=TEXT2, bg=PANEL, anchor="w").pack(fill="x", pady=(6,3))
            ef, e = rounded_entry(fm, PANEL, PANEL2, PANEL2, BLUE, TEXT, var=var, show=show,
                                  font=F(9), ipady=5)
            ef.pack(fill="x")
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
        RoundedButton(bf,"Guardar",save,120,36,6,BLUE,BLUE_DIM,ON_ACCENT,font_size=9,font_weight="bold",parent_bg=PANEL).pack(side="left",padx=(0,6))
        RoundedButton(bf,"Cerrar",win.destroy,100,32,6,PANEL2,BORDER,TEXT2,border_color=BORDER,font_size=9,font_weight="normal",parent_bg=PANEL).pack(side="right")

    # ── window ────────────────────────────────────────────────────────────────

    def _center_window(self):
        # Ventana un 50 % más grande que antes (1400×1000 → 2100×1500), limitada
        # al tamaño de la pantalla. Se usa el tamaño pedido porque winfo_width()
        # vale 1 antes de mostrar la ventana.
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        w, h = min(2100, sw - 40), min(1500, sh - 70)
        self.root.geometry(f"{w}x{h}+{max(0,(sw-w)//2)}+{max(0,(sh-h)//2 - 15)}")

    # ── tema claro / oscuro ───────────────────────────────────────────────────

    def _toggle_theme(self):
        """Cambia de tema reconstruyendo la interfaz y restaurando lo cargado."""
        if self.processing:
            messagebox.showinfo("Cambiar tema", "Espera a que termine el procesamiento.")
            return
        new = "light" if THEME.get("NAME") == "dark" else "dark"
        ui.save_settings(theme=new)
        state = dict(
            audio=self.audio_path, result=self._last_result,
            wave_path=self.wave.path, wave_title=self.wave.title_lbl.cget("text"),
            rec_id=self._wave_rec_id,
            whisper=self.whisper_var.get(), llm=self.llm_var.get(),
            target=self.target_var.get(), deep=self.deep_var.get(),
            filt=self._filter_active, search=self.search_var.get(),
            collapsed=self._sugg_collapsed, status=self.status_label.cget("text"),
            file_text=self.file_label.cget("text"),
        )
        try: self.wave.stop()
        except Exception: pass
        for w in self.root.winfo_children():
            w.destroy()
        apply_theme(new)
        self._configure_ttk()
        self._build_ui()
        # Restaurar
        self.whisper_var.set(state["whisper"]); self.llm_var.set(state["llm"])
        self.target_var.set(state["target"]); self.deep_var.set(state["deep"])
        self._update_model_type_label()
        self._filter_active = state["filt"]
        if state["audio"] and os.path.exists(state["audio"]):
            self._set_audio(state["audio"])
        elif state["wave_path"]:
            self._wave_rec_id = state["rec_id"]
            self._show_wave(state["wave_path"], title=state["wave_title"])
        if state["result"]:
            self._populate_results(state["result"])
            for b in (self.print_btn, self.export_btn, self.plain_btn):
                b.config_state("normal")
            self._update_cut_audio_btn(state["result"])
        self.file_label.config(text=state["file_text"],
                               fg=TEXT2 if state["audio"] or state["result"] else TEXT3)
        if state["collapsed"]:
            self._sugg_collapsed = False
            self._toggle_suggestions()
        self.search_var.set(state["search"])
        self._set_status(state["status"])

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
