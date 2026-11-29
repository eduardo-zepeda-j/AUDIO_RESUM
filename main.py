import os
import time
import hashlib
from typing import Dict, Optional, Callable

from services.whisper.whisper_service import WhisperService
from services.llm.llm_service import LLMClassificationService, ClaudeCancelled
import db
import suggestions


def generate_recording_id(filepath: str) -> str:
    raw = filepath + str(time.time())
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def compute_cut_recommendations(segments, target_minutes: float, audio_duration: float):
    target_seconds = target_minutes * 60
    if target_seconds >= audio_duration:
        return {"can_cut": 0, "segments_to_cut": [], "result_duration": audio_duration}

    excess = audio_duration - target_seconds
    to_cut = []
    cut_duration = 0.0

    priority = (
        sorted(
            [s for s in segments if s["classification"] == "REDUNDANT"],
            key=lambda x: x.get("llm_confidence", 0), reverse=True
        ) +
        sorted(
            [s for s in segments if s["classification"] == "CONTEXTUAL"],
            key=lambda x: x.get("llm_confidence", 0), reverse=True
        ) +
        sorted(
            [s for s in segments if s["classification"] == "RELEVANT"],
            key=lambda x: x.get("llm_confidence", 0)
        )
    )

    for s in priority:
        if cut_duration >= excess:
            break
        d = s["end_time"] - s["start_time"]
        to_cut.append(s)
        cut_duration += d

    # Si sobreamos, quitamos el último segmento y buscamos uno que ajuste mejor
    if cut_duration > excess + 0.5 and len(to_cut) > 1:
        last = to_cut.pop()
        cut_duration -= last["end_time"] - last["start_time"]
        gap = excess - cut_duration
        if gap > 0.5:
            best, best_d = None, 0.0
            for s in segments:
                if s in to_cut or s is last:
                    continue
                d = s["end_time"] - s["start_time"]
                if d <= gap and d > best_d:
                    best, best_d = s, d
            if best:
                to_cut.append(best)
                cut_duration += best_d

    # Si aún no llegamos, busca el mejor segmento individual que llene el gap
    if cut_duration < excess - 0.5:
        gap = excess - cut_duration
        best, best_d = None, 0.0
        for s in segments:
            if s in to_cut:
                continue
            d = s["end_time"] - s["start_time"]
            if d <= gap and d > best_d:
                best, best_d = s, d
        if best:
            to_cut.append(best)
            cut_duration += best_d

    return {
        "can_cut": round(cut_duration, 1),
        "segments_to_cut": to_cut,
        "result_duration": round(audio_duration - cut_duration, 1),
        "target_excess": round(excess, 1),
    }


def cut_from_ai(segments, target_minutes: float, audio_duration: float):
    """Usa los bloques que Claude decidió cortar. La duración de cada tramo cortado
    va del inicio de su primer segmento al inicio del siguiente segmento conservado."""
    target_seconds = target_minutes * 60
    to_cut, cut_duration = [], 0.0
    for i, s in enumerate(segments):
        if s.get("ai_cut"):
            to_cut.append(s)
            nxt = segments[i + 1]["start_time"] if i + 1 < len(segments) else audio_duration
            cut_duration += max(0.0, nxt - s["start_time"])
    return {
        "can_cut": round(cut_duration, 1),
        "segments_to_cut": to_cut,
        "result_duration": round(audio_duration - cut_duration, 1),
        "target_excess": round(max(0.0, audio_duration - target_seconds), 1),
        "by_ai": True,
    }


def main_pipeline(
    audio_path: str,
    progress_callback: Optional[Callable[[int, str], None]] = None,
    whisper_model: str = "base",
    llm_model: str = "gemma4:latest",
    llm_model_type: str = "local",
    target_minutes: Optional[float] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
    cached_segments: Optional[list] = None,
    deep_analysis: bool = False,
    transcription_only: bool = False,
) -> Optional[Dict]:
    filename = os.path.basename(audio_path)
    recording_id = generate_recording_id(audio_path)
    start_time = time.time()

    def cancelled() -> bool:
        return cancel_check is not None and cancel_check()

    db.init_db()

    def progress(pct, msg):
        elapsed = time.time() - start_time
        if progress_callback:
            progress_callback(pct, f"{msg} ({elapsed:.0f}s)")

    def abort(msg) -> Dict:
        progress(0, msg)
        return {"cancelled": True}

    if cached_segments is not None:
        segments = cached_segments
        duration = segments[-1]["end_time"] if segments else 0
        progress(10, f"Usando transcripción cacheada ({len(segments)} segmentos)")
        # Registrar este re-análisis para que aparezca en el Historial
        db.save_recording(recording_id, filename, duration, audio_path)
        progress(40, "Transcripción recuperada de base de datos")
    else:
        progress(0, "Inicializando Whisper...")
        if cancelled():
            return abort("Cancelado por el usuario")

        try:
            whisper_service = WhisperService(model_name=whisper_model)
        except Exception as e:
            progress(0, f"Error al cargar Whisper: {e}")
            return None

        if whisper_service.device in ("mps", "cuda"):
            progress(5, f"Whisper acelerado por {whisper_service.device.upper()}")
        else:
            progress(5, "Whisper en CPU (modo fp32)")

        progress(10, "Transcribiendo audio con Whisper...")
        if cancelled():
            return abort("Cancelado por el usuario")
        segments = whisper_service.transcribe_and_segment(audio_path)

        if not segments:
            progress(0, "La transcripción falló o el audio está vacío")
            return None

        duration = segments[-1]["end_time"] if segments else 0
        progress(40, f"Transcripción completada: {len(segments)} segmentos")

        if cancelled():
            return abort("Cancelado por el usuario")
        db.save_recording(recording_id, filename, duration, audio_path)
        db.save_transcription(recording_id, segments)
        progress(45, "Transcripción guardada en base de datos")

    # ── modo solo-transcripción: saltar LLM ──
    if transcription_only:
        pending_segments = [
            {
                "start_time": s["start_time"],
                "end_time": s["end_time"],
                "text": s["text"],
                "classification": "PENDING",
                "llm_confidence": None,
                "llm_reasoning": "",
            }
            for s in segments
        ]
        duration = segments[-1]["end_time"] if segments else 0
        progress(100, "Transcripción completada (sin análisis IA)")
        return {
            "recording_id": recording_id,
            "filename": filename,
            "duration": duration,
            "raw_segments": pending_segments,
            "segments": pending_segments,
            "total": len(pending_segments),
            "relevant": 0,
            "redundant": 0,
            "contextual": 0,
            "pending": len(pending_segments),
            "elapsed": round(time.time() - start_time, 1),
            "transcription_only": True,
            "cut": None,
            "target_minutes": None,
        }

    # snapshot pre-IA (raw transcription, no classifications)
    raw_segments = [
        {"start_time": s["start_time"], "end_time": s["end_time"], "text": s["text"]}
        for s in segments
    ]

    full_context = " ".join(s["text"] for s in segments)

    progress(50, f"Cargando modelo LLM ({llm_model})...")
    if cancelled():
        return abort("Cancelado por el usuario")
    llm_service = LLMClassificationService(model_name=llm_model, model_type=llm_model_type)
    llm_service.cancel_check = cancelled

    progress(55, f"Analizando {len(segments)} segmentos con IA...")
    if cancelled():
        return abort("Cancelado por el usuario")
    try:
        classified = llm_service.classify_segments(
            segments, full_context,
            duration=duration,
            target_minutes=target_minutes or 0,
            deep_analysis=deep_analysis,
            progress_callback=progress,
        )
    except ClaudeCancelled:
        return abort("Cancelado por el usuario")
    except Exception as e:
        progress(0, f"Error en el análisis IA: {e}")
        return {"error": str(e)}
    progress(85, "Clasificación con IA completada")

    if cancelled():
        return abort("Cancelado por el usuario")
    db.update_classifications(recording_id, classified)
    edit_info = getattr(llm_service, "last_edit", None) or {}
    sugg = suggestions.build(classified, duration, edit_info.get("sugerencias"))
    try:
        db.save_suggestions(recording_id, sugg)
    except Exception as e:
        print(f"[DB] No se pudieron guardar las sugerencias: {e}")
    progress(95, "Resultados guardados en base de datos")

    progress(100, "Procesamiento completado")

    result = {
        "recording_id": recording_id,
        "filename": filename,
        "duration": duration,
        "raw_segments": raw_segments,
        "segments": classified,
        "total": len(classified),
        "relevant": sum(1 for s in classified if s["classification"] == "RELEVANT"),
        "redundant": sum(1 for s in classified if s["classification"] == "REDUNDANT"),
        "contextual": sum(1 for s in classified if s["classification"] == "CONTEXTUAL"),
        "elapsed": round(time.time() - start_time, 1),
        "edit_info": getattr(llm_service, "last_edit", None),
        "suggestions": sugg,
    }

    if target_minutes is not None and target_minutes > 0:
        if any("ai_cut" in seg for seg in classified):
            result["cut"] = cut_from_ai(classified, target_minutes, duration)
        else:
            result["cut"] = compute_cut_recommendations(classified, target_minutes, duration)
        result["target_minutes"] = target_minutes
        # Guardar los tramos cortados para poder exportar el audio desde el Historial
        try:
            from audio_export import cut_ranges
            cut_ids = {id(x) for x in result["cut"]["segments_to_cut"]}
            db.save_edit(recording_id, {
                "target_minutes": target_minutes,
                "remove": cut_ranges(classified, lambda s: id(s) in cut_ids, duration),
                "result_duration": result["cut"]["result_duration"],
            })
        except Exception as e:
            print(f"[DB] No se pudieron guardar los cortes: {e}")
    else:
        result["cut"] = None
        result["target_minutes"] = None

    return result
