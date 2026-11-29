import mlx_whisper
from typing import List, Dict, Optional

MLX_MODEL_MAP = {
    "tiny": "mlx-community/whisper-tiny-mlx",
    "base": "mlx-community/whisper-base-mlx",
    "small": "mlx-community/whisper-small-mlx",
    "medium": "mlx-community/whisper-medium-mlx",
    "large": "mlx-community/whisper-large-v3-mlx",
    "large-v3": "mlx-community/whisper-large-v3-mlx",
    "large-v3-turbo": "mlx-community/whisper-large-v3-turbo-mlx",
}

DETECT_WINDOWS = 8      # ventanas de 30 s repartidas por el audio para detectar el idioma


class WhisperService:
    def __init__(self, model_name: str = "base"):
        full_name = MLX_MODEL_MAP.get(model_name, model_name)
        self.model_name = full_name
        self.device = "mlx"
        self.language: Optional[str] = None
        print(f"Loading Whisper model: {full_name} (MLX acceleration)")

    def detect_language(self, audio) -> str:
        """Idioma hablado, votando en varias ventanas a lo largo del audio.

        Whisper por sí solo mira únicamente los primeros 30 s. Si el audio empieza
        con silencio o música (muy común en grabaciones de servicios o eventos),
        suele "detectar" inglés y transcribe todo en inglés, inventando frases.
        Aquí se suman las probabilidades de varias ventanas, dando más peso a las
        que tienen una detección clara (las que contienen voz).
        """
        import mlx.core as mx
        from mlx_whisper.audio import (N_FRAMES, N_SAMPLES, SAMPLE_RATE,
                                       log_mel_spectrogram, pad_or_trim)
        from mlx_whisper.transcribe import ModelHolder

        model = ModelHolder.get_model(self.model_name, mx.float16)
        if not model.is_multilingual:
            return "en"
        n = len(audio)
        if n <= N_SAMPLES:
            starts = [0]
        else:
            # Se salta el primer minuto si hay audio de sobra (suele ser intro/música)
            first = SAMPLE_RATE * 60 if n > SAMPLE_RATE * 300 else 0
            span = max(0, n - N_SAMPLES - first)
            k = DETECT_WINDOWS
            starts = [first + span * i // max(1, k - 1) for i in range(k)]

        totals: Dict[str, float] = {}
        for s in starts:
            chunk = audio[s:s + N_SAMPLES]
            mel = log_mel_spectrogram(chunk, n_mels=model.dims.n_mels, padding=0)
            mel = pad_or_trim(mel, N_FRAMES, axis=-2).astype(mx.float16)
            _, probs = model.detect_language(mel)
            best = max(probs.values())
            for lang, p in probs.items():
                totals[lang] = totals.get(lang, 0.0) + p * best
        return max(totals, key=totals.get)

    def transcribe_and_segment(self, audio_path: str) -> List[Dict]:
        print(f"Starting transcription for {audio_path}...")
        try:
            from mlx_whisper.audio import load_audio
            audio = load_audio(audio_path)
            self.language = self.detect_language(audio)
            print(f"Detected language: {self.language}")
            result = mlx_whisper.transcribe(
                audio,
                path_or_hf_repo=self.model_name,
                language=self.language,     # transcribir en el idioma original
                task="transcribe",          # nunca traducir
                word_timestamps=True,
                # Evita bucles de frases repetidas y texto inventado en silencios
                condition_on_previous_text=False,
                hallucination_silence_threshold=2.0,
                verbose=False,
            )
            segments = []
            for segment in result["segments"]:
                segments.append({
                    "start_time": segment['start'],
                    "end_time": segment['end'],
                    "text": segment['text']
                })
            print(f"Transcription complete: {len(segments)} segments (MLX)")
            return segments
        except Exception as e:
            print(f"An error occurred during transcription: {e}")
            return []
