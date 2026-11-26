"""Sugerencias de edición: punto de inicio, momentos de mayor impacto y tramos
prescindibles.

Con Claude las sugerencias vienen de la IA (misma llamada de la edición). Con
otros modelos, o en grabaciones antiguas del historial, se calculan aquí a
partir de la clasificación de los segmentos (fuente "auto").

Formato (todo en segundos, para que no dependa de índices de segmentos):
{
  "fuente": "ia" | "auto",
  "inicio": {"time": 312.4, "razon": "..."} | None,
  "impacto": [{"start": .., "end": .., "titulo": "..", "razon": ".."}],
  "prescindibles": [{"start": .., "end": .., "razon": ".."}],
  "ahorro": 401.0,
}
"""
from bisect import bisect_right
from typing import Dict, List, Optional

MIN_IMPACT_S = 10.0
MAX_IMPACT = 6
MIN_SKIP_S = 5.0


def _span(segments, i0, i1, duration):
    """Inicio del primer segmento → inicio del siguiente (o fin del audio)."""
    start = segments[i0]["start_time"]
    end = segments[i1 + 1]["start_time"] if i1 + 1 < len(segments) else (
        duration or segments[i1]["end_time"])
    return start, max(start, end)


def _clip_range(d, h, n):
    try:
        d, h = int(d), int(h)
    except (TypeError, ValueError):
        return None
    d, h = max(0, d), min(n - 1, h)
    return (d, h) if d <= h else None


def _merge(ranges):
    out = []
    for r in sorted(ranges, key=lambda r: r["start"]):
        if out and r["start"] <= out[-1]["end"] + 0.5:
            prev = out[-1]
            prev["end"] = max(prev["end"], r["end"])
            if r.get("razon") and r["razon"] not in prev.get("razon", ""):
                prev["razon"] = "; ".join(x for x in (prev.get("razon"), r["razon"]) if x)
        else:
            out.append(dict(r))
    return out


def from_ai(raw: Optional[Dict], segments: List[Dict], duration: float) -> Optional[Dict]:
    """Convierte la respuesta de Claude (índices de segmento) a tiempos."""
    if not raw or not segments:
        return None
    n = len(segments)
    out = {"fuente": "ia", "inicio": None, "impacto": [], "prescindibles": []}

    ini = raw.get("inicio_sugerido")
    if isinstance(ini, dict):
        try:
            k = min(max(int(ini.get("segmento")), 0), n - 1)
            out["inicio"] = {"time": segments[k]["start_time"],
                             "razon": str(ini.get("razon", "")).strip()}
        except (TypeError, ValueError):
            pass

    for m in raw.get("momentos_impacto") or []:
        if not isinstance(m, dict):
            continue
        rng = _clip_range(m.get("desde"), m.get("hasta"), n)
        if rng:
            s, e = _span(segments, *rng, duration)
            out["impacto"].append({"start": s, "end": e,
                                   "titulo": str(m.get("titulo", "")).strip(),
                                   "razon": str(m.get("razon", "")).strip()})
    out["impacto"] = sorted(out["impacto"], key=lambda r: r["start"])[:MAX_IMPACT * 2]

    for p in raw.get("prescindibles") or []:
        if not isinstance(p, dict):
            continue
        rng = _clip_range(p.get("desde"), p.get("hasta"), n)
        if rng:
            s, e = _span(segments, *rng, duration)
            out["prescindibles"].append({"start": s, "end": e,
                                         "razon": str(p.get("razon", "")).strip()})
    out["prescindibles"] = _merge(out["prescindibles"])

    if not (out["inicio"] or out["impacto"] or out["prescindibles"]):
        return None
    return _finish(out)


def _runs(segments):
    """Tramos consecutivos con la misma clase (y el mismo bloque de Claude)."""
    runs, i0 = [], 0
    def key(s):
        reason = s.get("llm_reasoning") or ""
        block = reason.split(":", 1)[0] if reason.startswith("Bloque ") else ""
        return (s.get("classification"), block)
    for i in range(1, len(segments) + 1):
        if i == len(segments) or key(segments[i]) != key(segments[i0]):
            runs.append((i0, i - 1))
            i0 = i
    return runs


def _block_reason(seg):
    r = (seg.get("llm_reasoning") or "").strip()
    if r.startswith("Bloque ") and ":" in r:
        r = r.split(":", 1)[1].strip()
    return r


def heuristic(segments: List[Dict], duration: float) -> Optional[Dict]:
    """Estimación local a partir de RELEVANT / REDUNDANT / CONTEXTUAL."""
    if not segments or all(s.get("classification") in (None, "PENDING") for s in segments):
        return None
    out = {"fuente": "auto", "inicio": None, "impacto": [], "prescindibles": []}
    runs = _runs(segments)

    # Inicio: primer tramo RELEVANT de al menos 15 s; si no hay, el primer
    # segmento que no sea REDUNDANT.
    for i0, i1 in runs:
        s, e = _span(segments, i0, i1, duration)
        if segments[i0].get("classification") == "RELEVANT" and e - s >= 15:
            out["inicio"] = {"time": s, "razon": "Primer tramo medular: " + _block_reason(segments[i0])
                             if _block_reason(segments[i0]) else "Primer tramo medular del audio"}
            break
    if out["inicio"] is None:
        for seg in segments:
            if seg.get("classification") != "REDUNDANT":
                out["inicio"] = {"time": seg["start_time"],
                                 "razon": "Primer contenido después del preámbulo"}
                break

    # Impacto: tramos RELEVANT con mayor confianza (y que duren lo suficiente).
    cands = []
    for i0, i1 in runs:
        if segments[i0].get("classification") != "RELEVANT":
            continue
        s, e = _span(segments, i0, i1, duration)
        if e - s < MIN_IMPACT_S:
            continue
        confs = [x.get("llm_confidence") or 0.5 for x in segments[i0:i1 + 1]]
        score = sum(confs) / len(confs)
        text = " ".join((x.get("text") or "").strip() for x in segments[i0:i1 + 1])
        titulo = _block_reason(segments[i0]) or (text[:60] + ("…" if len(text) > 60 else ""))
        cands.append((score, e - s, {"start": s, "end": e, "titulo": titulo,
                                     "razon": f"Confianza {score:.0%}"}))
    # Un "momento" debe poder verse como clip: primero los de hasta 3 min.
    cands.sort(key=lambda c: (c[1] > 180, -c[0], c[1]))
    short = [c for c in cands if c[1] <= 180][:MAX_IMPACT]
    if len(short) < 3:   # tramos largos solo si no hay suficientes cortos
        short += [c for c in cands if c[1] > 180][:3 - len(short)]
    out["impacto"] = sorted((c[2] for c in short), key=lambda r: r["start"])

    # Prescindibles: tramos REDUNDANT.
    skips = []
    for i0, i1 in runs:
        if segments[i0].get("classification") != "REDUNDANT":
            continue
        s, e = _span(segments, i0, i1, duration)
        if e - s >= MIN_SKIP_S:
            skips.append({"start": s, "end": e, "razon": _block_reason(segments[i0]) or "Relleno o repetición"})
    out["prescindibles"] = _merge(skips)
    return _finish(out)


def _finish(out):
    out["ahorro"] = round(sum(p["end"] - p["start"] for p in out["prescindibles"]), 1)
    return out


def build(segments, duration, ai_raw=None) -> Optional[Dict]:
    return from_ai(ai_raw, segments, duration) or heuristic(segments, duration)


def index_at(segments, t: float) -> int:
    """Índice del segmento que contiene (o empieza más cerca antes de) t."""
    starts = [s["start_time"] for s in segments]
    return max(0, bisect_right(starts, t + 0.01) - 1)
