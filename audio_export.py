"""Exporta el audio con los cortes aplicados, en el mismo formato que el original.

- Se quitan los tramos marcados para cortar (de inicio del segmento al inicio
  del siguiente conservado) y se unen los tramos que quedan.
- En cada unión se aplica un fundido muy corto (12 ms) para que no se oigan
  clics al pegar dos partes del audio.
- El archivo nuevo conserva el formato del original: mismo contenedor y códec,
  misma frecuencia de muestreo, canales y profundidad de bits (WAV/FLAC) o
  tasa de bits (MP3/AAC/Opus/WMA). También copia los metadatos y, en MP3/M4A,
  la portada.
"""
import json
import os
import subprocess
import threading
import time

import shutil


def _which(name):
    p = shutil.which(name)
    if p:
        return p
    for d in ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin"):
        c = os.path.join(d, name)
        if os.path.exists(c):
            return c
    return None

FADE = 0.012          # segundos de fundido en cada unión
MIN_PIECE = 0.05      # tramos conservados más cortos que esto se descartan


class ExportCancelled(Exception):
    pass


# ── tramos ───────────────────────────────────────────────────────────────────

def cut_ranges(segments, is_cut, duration):
    """Tramos a quitar [(inicio, fin)] a partir de los segmentos marcados.
    Cada segmento cortado va de su inicio al inicio del siguiente segmento."""
    out = []
    for i, s in enumerate(segments):
        if not is_cut(s):
            continue
        a = s["start_time"]
        b = segments[i + 1]["start_time"] if i + 1 < len(segments) else duration
        if out and a <= out[-1][1] + 0.01:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def keep_ranges(remove, duration):
    """Complemento de los tramos a quitar dentro de [0, duración]."""
    keep, t = [], 0.0
    for a, b in sorted(remove):
        if a - t > MIN_PIECE:
            keep.append((t, a))
        t = max(t, b)
    if duration - t > MIN_PIECE:
        keep.append((t, duration))
    return keep


# ── formato del original ─────────────────────────────────────────────────────

def probe(path):
    ffprobe = _which("ffprobe")
    if not ffprobe:
        raise RuntimeError("No se encontró ffprobe (instálalo con: brew install ffmpeg)")
    r = subprocess.run([ffprobe, "-v", "error", "-print_format", "json", "-show_format",
                        "-show_streams", path], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("No se pudo leer el formato del audio: " + r.stderr.strip()[:300])
    data = json.loads(r.stdout)
    audio = next((s for s in data.get("streams", []) if s.get("codec_type") == "audio"), None)
    if not audio:
        raise RuntimeError("El archivo no tiene pista de audio.")
    has_cover = any(s.get("codec_type") == "video" and
                    s.get("disposition", {}).get("attached_pic") for s in data.get("streams", []))
    fmt = data.get("format", {})
    br = int(audio.get("bit_rate") or fmt.get("bit_rate") or 0)
    return {
        "codec": audio.get("codec_name", ""),
        "sample_rate": int(audio.get("sample_rate") or 0),
        "channels": int(audio.get("channels") or 0),
        "sample_fmt": audio.get("sample_fmt", ""),
        "bits": int(audio.get("bits_per_raw_sample") or audio.get("bits_per_sample") or 0),
        "bit_rate": br,
        "duration": float(fmt.get("duration") or audio.get("duration") or 0),
        "has_cover": has_cover,
    }


def _nearest_bitrate(bps, options=(64, 96, 112, 128, 160, 192, 224, 256, 320)):
    kbps = bps / 1000 if bps else 192
    return f"{min(options, key=lambda o: abs(o - kbps))}k"


def encoder_args(info, ext):
    """Argumentos de ffmpeg para recodificar igual que el original."""
    ext = ext.lower()
    c = info["codec"]
    a = []
    if ext == ".wav" or c.startswith("pcm_"):
        a = ["-c:a", c if c.startswith("pcm_") else "pcm_s16le"]
    elif ext == ".mp3" or c == "mp3":
        a = ["-c:a", "libmp3lame", "-b:a", _nearest_bitrate(info["bit_rate"])]
    elif ext == ".flac" or c == "flac":
        a = ["-c:a", "flac"]
        if info["sample_fmt"]:
            a += ["-sample_fmt", info["sample_fmt"]]
        if info["bits"] in (16, 24):
            a += ["-bits_per_raw_sample", str(info["bits"])]
    elif c == "aac" or ext in (".m4a", ".aac"):
        a = ["-c:a", "aac", "-b:a", _nearest_bitrate(info["bit_rate"], (64, 96, 128, 160, 192, 256, 320))]
    elif c == "opus" or ext == ".webm":
        a = ["-c:a", "libopus", "-b:a", _nearest_bitrate(info["bit_rate"], (48, 64, 96, 128, 160, 192, 256))]
    elif c == "vorbis" or ext == ".ogg":
        # libvorbis no está en la compilación de Homebrew: codificador interno
        a = ["-c:a", "vorbis", "-strict", "-2"]
    elif c.startswith("wma") or ext == ".wma":
        a = ["-c:a", "wmav2", "-b:a", _nearest_bitrate(info["bit_rate"])]
    else:
        raise RuntimeError(f"Formato no soportado para exportar: {ext} ({c})")
    if info["sample_rate"]:
        a += ["-ar", str(info["sample_rate"])]
    if info["channels"]:
        a += ["-ac", str(info["channels"])]
    return a


# ── exportación ──────────────────────────────────────────────────────────────

def build_filter(keep):
    """atrim de cada tramo + fundido corto en las uniones + concat."""
    parts, labels = [], []
    n = len(keep)
    for i, (a, b) in enumerate(keep):
        f = f"[0:a]atrim=start={a:.3f}:end={b:.3f},asetpts=PTS-STARTPTS"
        d = b - a
        fade = min(FADE, d / 4)
        if i > 0:
            f += f",afade=t=in:st=0:d={fade:.3f}"
        if i < n - 1:
            f += f",afade=t=out:st={max(0.0, d - fade):.3f}:d={fade:.3f}"
        parts.append(f + f"[p{i}]")
        labels.append(f"[p{i}]")
    # aresample al final: entrega al codificador cuadros normales (sin esto
    # libmp3lame falla con "inadequate AVFrame plane padding" tras concat).
    if n == 1:
        parts[-1] = parts[-1].replace("[p0]", ",aresample=async=0[out]")
    else:
        parts.append("".join(labels) + f"concat=n={n}:v=0:a=1,aresample=async=0[out]")
    return ";".join(parts)


def export(src, dst, keep, progress=None, cancel=None):
    """Escribe `dst` con solo los tramos `keep`. Devuelve la duración final (s)."""
    if not keep:
        raise RuntimeError("No queda audio después de aplicar los cortes.")
    ffmpeg = _which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("No se encontró ffmpeg (instálalo con: brew install ffmpeg)")
    src_ext = os.path.splitext(src)[1].lower()
    if os.path.splitext(dst)[1].lower() != src_ext:
        dst = os.path.splitext(dst)[0] + src_ext      # nunca cambiar el formato
    if os.path.abspath(dst) == os.path.abspath(src):
        raise RuntimeError("Elige otro nombre: no se puede sobrescribir el audio original.")
    info = probe(src)
    total = sum(b - a for a, b in keep)

    # El filtro va en un archivo: con muchos cortes la línea de comandos sería enorme.
    import tempfile
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as tf:
        tf.write(build_filter(keep)); fpath = tf.name
    tmp = dst + ".parcial" + src_ext
    cmd = [ffmpeg, "-y", "-v", "error", "-nostdin", "-i", src,
           "-filter_complex_script", fpath, "-map", "[out]"]
    if info["has_cover"] and src_ext in (".mp3", ".m4a"):
        cmd += ["-map", "0:v?", "-c:v", "copy", "-disposition:v", "attached_pic"]
    cmd += ["-map_metadata", "0"] + encoder_args(info, src_ext)
    if src_ext == ".mp3":
        cmd += ["-id3v2_version", "3", "-write_xing", "1"]
    if src_ext == ".m4a":
        cmd += ["-movflags", "+faststart"]
    cmd += ["-progress", "pipe:1", "-nostats", tmp]

    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    err = []
    threading.Thread(target=lambda: err.extend(proc.stderr.readlines()), daemon=True).start()
    try:
        for line in proc.stdout:
            if cancel and cancel():
                proc.kill(); proc.wait()
                raise ExportCancelled()
            if line.startswith("out_time_us=") and progress:
                try:
                    done = int(line.split("=", 1)[1]) / 1e6
                    progress(min(1.0, done / max(0.1, total)))
                except ValueError:
                    pass
        proc.wait()
    except ExportCancelled:
        _rm(tmp); _rm(fpath)
        raise
    _rm(fpath)
    if proc.returncode != 0:
        _rm(tmp)
        raise RuntimeError("ffmpeg no pudo exportar el audio:\n" + "".join(err)[-600:])
    os.replace(tmp, dst)
    return dst, probe(dst)["duration"]


def _rm(p):
    try: os.remove(p)
    except OSError: pass
