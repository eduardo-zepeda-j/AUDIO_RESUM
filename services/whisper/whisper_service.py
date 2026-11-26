import mlx_whisper
from typing import List, Dict

MLX_MODEL_MAP = {
    "tiny": "mlx-community/whisper-tiny-mlx",
    "base": "mlx-community/whisper-base-mlx",
    "small": "mlx-community/whisper-small-mlx",
    "medium": "mlx-community/whisper-medium-mlx",
    "large": "mlx-community/whisper-large-v3-mlx",
    "large-v3": "mlx-community/whisper-large-v3-mlx",
    "large-v3-turbo": "mlx-community/whisper-large-v3-turbo-mlx",
}


class WhisperService:
    def __init__(self, model_name: str = "base"):
        full_name = MLX_MODEL_MAP.get(model_name, model_name)
        self.model_name = full_name
        self.device = "mlx"
        print(f"Loading Whisper model: {full_name} (MLX acceleration)")

    def transcribe_and_segment(self, audio_path: str) -> List[Dict]:
        print(f"Starting transcription for {audio_path}...")
        try:
            result = mlx_whisper.transcribe(
                audio_path,
                path_or_hf_repo=self.model_name,
                word_timestamps=True,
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
