-- Schema Name: transcript_classification
-- Description: Stores all processed segments and their classification metadata from an audio recording.
-- Transcription (Whisper) se guarda con classification='PENDING'.
-- LLM analysis actualiza la misma fila con la clasificación real.

CREATE TABLE IF NOT EXISTS recordings (
    recording_id TEXT PRIMARY KEY,
    original_filename VARCHAR(255) NOT NULL,
    audio_duration_seconds REAL,
    process_timestamp TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS segments (
    segment_id INTEGER PRIMARY KEY AUTOINCREMENT,
    recording_id TEXT NOT NULL REFERENCES recordings(recording_id) ON DELETE CASCADE,
    start_time REAL NOT NULL,
    end_time REAL NOT NULL,
    text_content TEXT NOT NULL,
    classification TEXT NOT NULL DEFAULT 'PENDING'
        CHECK(classification IN ('RELEVANT','REDUNDANT','CONTEXTUAL','PENDING')),
    llm_confidence REAL,
    llm_reasoning TEXT
);

CREATE INDEX IF NOT EXISTS idx_segments_recording ON segments(recording_id);