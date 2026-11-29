import sqlite3
import os
from typing import List, Dict, Optional

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "audio_resum.db")


def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db():
    conn = get_connection()
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS recordings (
            recording_id TEXT PRIMARY KEY,
            original_filename TEXT NOT NULL,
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

        CREATE TABLE IF NOT EXISTS edits (
            recording_id TEXT PRIMARY KEY REFERENCES recordings(recording_id) ON DELETE CASCADE,
            data TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS suggestions (
            recording_id TEXT PRIMARY KEY REFERENCES recordings(recording_id) ON DELETE CASCADE,
            data TEXT NOT NULL
        );
    """)
    conn.commit()

    # Ruta completa del audio (para la forma de onda al abrir desde el Historial)
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(recordings)")}
    if "audio_path" not in cols:
        conn.execute("ALTER TABLE recordings ADD COLUMN audio_path TEXT")
        conn.commit()

    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='segments'"
    ).fetchone()
    if row and "'RELEVANT','REDUNDANT','CONTEXTUAL')" in row["sql"] and "'PENDING'" not in row["sql"]:
        conn.executescript("""
            CREATE TABLE segments_new (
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
            INSERT INTO segments_new SELECT * FROM segments;
            DROP TABLE segments;
            ALTER TABLE segments_new RENAME TO segments;
            CREATE INDEX IF NOT EXISTS idx_segments_recording ON segments(recording_id);
        """)
    conn.commit()
    conn.close()


def save_recording(recording_id: str, filename: str, duration: Optional[float] = None,
                   audio_path: Optional[str] = None):
    conn = get_connection()
    conn.execute(
        "INSERT OR REPLACE INTO recordings (recording_id, original_filename, audio_duration_seconds, audio_path) "
        "VALUES (?, ?, ?, ?)",
        (recording_id, filename, duration, os.path.abspath(audio_path) if audio_path else None),
    )
    conn.commit()
    conn.close()


def save_transcription(recording_id: str, segments: List[Dict]):
    conn = get_connection()
    for seg in segments:
        conn.execute(
            """INSERT INTO segments
               (recording_id, start_time, end_time, text_content, classification, llm_confidence, llm_reasoning)
               VALUES (?, ?, ?, ?, 'PENDING', NULL, NULL)""",
            (recording_id, seg["start_time"], seg["end_time"], seg["text"]),
        )
    conn.commit()
    conn.close()


def update_classifications(recording_id: str, segments: List[Dict]):
    conn = get_connection()
    conn.execute("DELETE FROM segments WHERE recording_id = ? AND classification = 'PENDING'", (recording_id,))
    for seg in segments:
        conn.execute(
            """INSERT INTO segments
               (recording_id, start_time, end_time, text_content, classification, llm_confidence, llm_reasoning)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (
                recording_id,
                seg["start_time"],
                seg["end_time"],
                seg["text"],
                seg["classification"],
                seg.get("llm_confidence"),
                seg.get("llm_reasoning"),
            ),
        )
    conn.commit()
    conn.close()


def save_segments(recording_id: str, segments: List[Dict]):
    conn = get_connection()
    for seg in segments:
        conn.execute(
            """INSERT INTO segments
               (recording_id, start_time, end_time, text_content, classification, llm_confidence, llm_reasoning)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (
                recording_id,
                seg["start_time"],
                seg["end_time"],
                seg["text"],
                seg["classification"],
                seg.get("llm_confidence"),
                seg.get("llm_reasoning"),
            ),
        )
    conn.commit()
    conn.close()


def get_recording(recording_id: str) -> Optional[Dict]:
    conn = get_connection()
    row = conn.execute("SELECT * FROM recordings WHERE recording_id = ?", (recording_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def get_segments(recording_id: str) -> List[Dict]:
    conn = get_connection()
    rows = conn.execute(
        "SELECT * FROM segments WHERE recording_id = ? AND classification != 'PENDING' ORDER BY start_time",
        (recording_id,),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_transcription(recording_id: str) -> List[Dict]:
    conn = get_connection()
    rows = conn.execute(
        "SELECT * FROM segments WHERE recording_id = ? ORDER BY start_time",
        (recording_id,),
    ).fetchall()
    conn.close()
    result = []
    for r in rows:
        d = dict(r)
        d["text"] = d.pop("text_content")
        result.append(d)
    return result


def find_by_filename(filename: str) -> Optional[Dict]:
    """Grabación más reciente con ese nombre que tenga transcripción guardada.
    Compara en Unicode NFC: macOS entrega nombres como "SUEÑA" descompuestos
    (N + tilde) y no coincidían con lo guardado."""
    import unicodedata
    target = unicodedata.normalize("NFC", filename)
    conn = get_connection()
    rows = conn.execute(
        """SELECT r.*, (SELECT COUNT(*) FROM segments s WHERE s.recording_id = r.recording_id) AS n
           FROM recordings r ORDER BY r.process_timestamp DESC"""
    ).fetchall()
    conn.close()
    for row in rows:
        if row["n"] and unicodedata.normalize("NFC", row["original_filename"]) == target:
            d = dict(row); d.pop("n", None)
            return d
    return None


def has_transcription(recording_id: str) -> bool:
    conn = get_connection()
    row = conn.execute(
        # Cualquier segmento cuenta: antes solo los PENDING, así que después de
        # analizar con IA la app ya no ofrecía reutilizar la transcripción.
        "SELECT COUNT(*) as cnt FROM segments WHERE recording_id = ?",
        (recording_id,),
    ).fetchone()
    conn.close()
    return row["cnt"] > 0


def delete_recording(recording_id: str):
    conn = get_connection()
    conn.execute("DELETE FROM segments WHERE recording_id = ?", (recording_id,))
    conn.execute("DELETE FROM suggestions WHERE recording_id = ?", (recording_id,))
    conn.execute("DELETE FROM edits WHERE recording_id = ?", (recording_id,))
    conn.execute("DELETE FROM recordings WHERE recording_id = ?", (recording_id,))
    conn.commit()
    conn.close()


def get_history(limit: int = 20) -> List[Dict]:
    conn = get_connection()
    rows = conn.execute(
        "SELECT * FROM recordings ORDER BY process_timestamp DESC LIMIT ?", (limit,)
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def save_suggestions(recording_id: str, data: Optional[Dict]):
    """Guarda las sugerencias de edición (inicio, impacto, prescindibles) en JSON."""
    import json
    conn = get_connection()
    if data:
        conn.execute("INSERT OR REPLACE INTO suggestions (recording_id, data) VALUES (?, ?)",
                     (recording_id, json.dumps(data, ensure_ascii=False)))
    else:
        conn.execute("DELETE FROM suggestions WHERE recording_id = ?", (recording_id,))
    conn.commit()
    conn.close()


def get_suggestions(recording_id: str) -> Optional[Dict]:
    import json
    conn = get_connection()
    row = conn.execute("SELECT data FROM suggestions WHERE recording_id = ?",
                       (recording_id,)).fetchone()
    conn.close()
    if not row:
        return None
    try:
        return json.loads(row["data"])
    except (ValueError, TypeError):
        return None


def set_audio_path(recording_id: str, audio_path: str):
    conn = get_connection()
    conn.execute("UPDATE recordings SET audio_path = ? WHERE recording_id = ?",
                 (os.path.abspath(audio_path), recording_id))
    conn.commit()
    conn.close()


def save_edit(recording_id: str, data: Optional[Dict]):
    """Guarda los cortes de la edición (tramos a quitar, duración objetivo)."""
    import json
    conn = get_connection()
    if data:
        conn.execute("INSERT OR REPLACE INTO edits (recording_id, data) VALUES (?, ?)",
                     (recording_id, json.dumps(data)))
    else:
        conn.execute("DELETE FROM edits WHERE recording_id = ?", (recording_id,))
    conn.commit()
    conn.close()


def get_edit(recording_id: str) -> Optional[Dict]:
    import json
    conn = get_connection()
    row = conn.execute("SELECT data FROM edits WHERE recording_id = ?", (recording_id,)).fetchone()
    conn.close()
    try:
        return json.loads(row["data"]) if row else None
    except (ValueError, TypeError):
        return None
