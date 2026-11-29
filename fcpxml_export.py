"""Exporta la edición como Final Cut Pro XML (.fcpxml) para abrirla en Logic Pro
(Archivo › Importar › Final Cut Pro XML), Final Cut Pro o DaVinci Resolve.

Cada tramo conservado es una región que apunta al archivo de audio ORIGINAL
completo, colocadas una tras otra. Así la edición sigue siendo ajustable: en
Logic se puede estirar el borde de una región para recuperar audio cortado o
recortar más. Los tiempos se expresan en muestras del audio original
(precisión de muestra). Se agregan marcadores para el punto de inicio, los
momentos de impacto y los tramos prescindibles que quedaron sin cortar.

Formato: FCPXML 1.13 (validado contra la DTD de Final Cut Pro).
"""
import os
from urllib.parse import quote
from xml.sax.saxutils import quoteattr

FCPXML_VERSION = "1.13"
_AUDIO_HZ = {32000: "32k", 44100: "44.1k", 48000: "48k", 88200: "88.2k",
             96000: "96k", 176400: "176.4k", 192000: "192k"}


def _fmt_clock(sec):
    sec = int(round(sec))
    m, s = divmod(sec, 60)
    return f"{m:02d}:{s:02d}"


def build(src_path, keep, info, title, markers=()):
    """Devuelve el texto FCPXML.

    keep:    [(inicio, fin)] en segundos del original, en orden.
    info:    resultado de audio_export.probe() (sample_rate, channels, duration).
    markers: [(segundo_en_original, texto)].
    """
    rate = info.get("sample_rate") or 48000
    chans = info.get("channels") or 2

    def t(sec):
        n = max(0, int(round(sec * rate)))
        return "0s" if n == 0 else f"{n}/{rate}s"

    src_url = "file://" + quote(os.path.abspath(src_path))
    name = os.path.basename(src_path)
    asset_dur = info.get("duration") or (keep[-1][1] if keep else 0)
    total = 0
    clips = []
    offset_samples = 0
    for n, (a, b) in enumerate(keep, 1):
        a_s, b_s = int(round(a * rate)), int(round(b * rate))
        dur_s = b_s - a_s
        if dur_s <= 0:
            continue
        inside = [(m, txt) for m, txt in markers if a <= m < b]
        attrs = (f'ref="r2" offset="{_r(offset_samples, rate)}" start="{_r(a_s, rate)}" '
                 f'duration="{_r(dur_s, rate)}" audioRole="dialogue" '
                 f'name={quoteattr(f"Tramo {n} · {_fmt_clock(a)}–{_fmt_clock(b)}")}')
        if inside:
            body = "".join(
                f'\n              <marker start="{t(m)}" duration="{_r(1, rate)}" value={quoteattr(txt)}/>'
                for m, txt in sorted(inside))
            clips.append(f"            <asset-clip {attrs}>{body}\n            </asset-clip>")
        else:
            clips.append(f"            <asset-clip {attrs}/>")
        offset_samples += dur_s
    total = offset_samples

    layout = "mono" if chans == 1 else "stereo" if chans == 2 else "surround"
    seq_hz = _AUDIO_HZ.get(rate, "48k")
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE fcpxml>
<fcpxml version="{FCPXML_VERSION}">
  <resources>
    <format id="r1" name="FFVideoFormat1080p25" frameDuration="100/2500s" width="1920" height="1080"/>
    <asset id="r2" name={quoteattr(name)} start="0s" duration="{t(asset_dur)}" hasAudio="1" audioSources="1" audioChannels="{chans}" audioRate="{rate}">
      <media-rep kind="original-media" src={quoteattr(src_url)}/>
    </asset>
  </resources>
  <library>
    <event name="AUDIO_RESUM">
      <project name={quoteattr(title)}>
        <sequence format="r1" duration="{_r(total, rate)}" tcStart="0s" tcFormat="NDF" audioLayout="{layout}" audioRate="{seq_hz}">
          <spine>
{chr(10).join(clips)}
          </spine>
        </sequence>
      </project>
    </event>
  </library>
</fcpxml>
'''


def _r(samples, rate):
    return "0s" if samples == 0 else f"{samples}/{rate}s"


def suggestion_markers(sugg):
    """Marcadores a partir de las sugerencias de edición."""
    out = []
    if not sugg:
        return out
    if sugg.get("inicio"):
        out.append((sugg["inicio"]["time"], "▶ Inicio sugerido"))
    for m in sugg.get("impacto", []):
        out.append((m["start"], "★ " + (m.get("titulo") or "Momento de impacto")))
    for p in sugg.get("prescindibles", []):
        out.append((p["start"], "✕ Prescindible: " + (p.get("razon") or "")[:80]))
    return out


def write(dst, src_path, keep, info, title, markers=()):
    if not dst.lower().endswith(".fcpxml"):
        dst += ".fcpxml"
    with open(dst, "w", encoding="utf-8") as f:
        f.write(build(src_path, keep, info, title, markers))
    return dst
