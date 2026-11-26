import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import threading
import os
import re
import time
import math
import random
import webbrowser
import tempfile
from urllib.parse import unquote
from typing import Optional

AUDIO_EXTENSIONS = {".mp3", ".wav", ".m4a", ".ogg", ".flac", ".aac", ".wma", ".webm"}

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
    HAS_DND = True
except ImportError:
    HAS_DND = False

import db
from main import main_pipeline

def _fmt_time(seconds: float) -> str:
    m = int(seconds // 60)
    s = int(seconds % 60)
    return f"{m:02d}:{s:02d}"

def _fmt_conf(value) -> str:
    if isinstance(value, (int, float)):
        return f"{value:.0%}"
    return "—"

BG       = "#0F172A"
PANEL    = "#111827"
PANEL2   = "#1E293B"
BORDER   = "#334155"
TEXT     = "#F8FAFC"
TEXT2    = "#CBD5E1"
TEXT3    = "#64748B"
BLUE     = "#3B82F6"
BLUE_DIM = "#1D4ED8"
RED_DIM  = "#7F1D1D"
RED_TEXT = "#FCA5A5"
GREEN_DIM  = "#14532D"
GREEN_TEXT = "#86EFAC"
YELLOW_DIM  = "#713F12"
YELLOW_TEXT = "#FDE047"
