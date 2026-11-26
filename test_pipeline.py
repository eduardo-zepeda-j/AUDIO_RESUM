import sys
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from services.whisper.whisper_service import WhisperService
from services.llm.llm_service import LLMClassificationService
import db


def test_llm_classification():
    print("=" * 50)
    print("Test: LLM Classification Service")
    print("=" * 50)

    mock_segments = [
        {"start_time": 0.0, "end_time": 2.5, "text": "Hello and welcome to this meeting."},
        {"start_time": 2.5, "end_time": 5.0, "text": "Today we are going to discuss the quarterly results."},
        {"start_time": 5.0, "end_time": 8.0, "text": "As I mentioned earlier, the numbers are looking good."},
        {"start_time": 8.0, "end_time": 12.0, "text": "So yeah, um, basically the revenue is up 20 percent."},
        {"start_time": 12.0, "end_time": 15.0, "text": "Let me just reiterate what I said before."},
    ]

    full_context = " ".join(s["text"] for s in mock_segments)

    llm = LLMClassificationService(model_name="gemma4:latest")
    classified = llm.classify_segments(mock_segments, full_context)

    assert len(classified) == len(mock_segments), "Mismatch in segment count"
    assert all("classification" in s for s in classified), "Missing classification"
    assert all("llm_confidence" in s for s in classified), "Missing confidence"
    assert all("llm_reasoning" in s for s in classified), "Missing reasoning"

    classifications = set(s["classification"] for s in classified)
    valid = {"RELEVANT", "REDUNDANT", "CONTEXTUAL"}
    assert classifications.issubset(valid), f"Invalid classifications: {classifications}"

    print(f"Passed: {len(classified)} segments classified correctly")
    for s in classified:
        print(f"  [{s['classification']:10}] {s['start_time']:.1f}-{s['end_time']:.1f}s | {s['text'][:50]}")

    return classified


def test_database():
    print("\n" + "=" * 50)
    print("Test: SQLite Database")
    print("=" * 50)

    db.init_db()

    rid = "test_unit_" + str(hash("test"))
    db.save_recording(rid, "test.wav", 30.0)
    rec = db.get_recording(rid)
    assert rec is not None
    assert rec["original_filename"] == "test.wav"
    print(f"Recording saved/read: {rec['original_filename']} ({rec.get('audio_duration_seconds')}s)")

    mock_classified = [
        {"start_time": 0.0, "end_time": 2.5, "text": "Hello.", "classification": "RELEVANT", "llm_confidence": 0.95, "llm_reasoning": "Opening"},
        {"start_time": 2.5, "end_time": 5.0, "text": "Um yeah so like.", "classification": "REDUNDANT", "llm_confidence": 0.80, "llm_reasoning": "Filler"},
    ]

    db.save_segments(rid, mock_classified)
    segs = db.get_segments(rid)
    assert len(segs) == 2
    assert segs[0]["classification"] == "RELEVANT"
    assert segs[1]["classification"] == "REDUNDANT"

    history = db.get_history(5)
    assert any(h["recording_id"] == rid for h in history)

    print(f"Segments saved/read: {len(segs)} segments")
    print(f"History entries: {len(history)}")

    conn = db.get_connection()
    conn.execute("DELETE FROM segments WHERE recording_id = ?", (rid,))
    conn.execute("DELETE FROM recordings WHERE recording_id = ?", (rid,))
    conn.commit()
    conn.close()
    print("Test data cleaned up")
    print("Passed: All database operations validated")


def test_pipeline_imports():
    print("\n" + "=" * 50)
    print("Test: Pipeline module imports")
    print("=" * 50)

    from main import main_pipeline, generate_recording_id
    assert callable(main_pipeline), "main_pipeline is not callable"
    rid = generate_recording_id("/path/to/test.wav")
    assert isinstance(rid, str) and len(rid) == 16
    print(f"Passed: Pipeline functions importable (sample ID: {rid})")


def test_gui_imports():
    print("\n" + "=" * 50)
    print("Test: GUI module imports")
    print("=" * 50)

    from gui import AudioResumApp
    print("Passed: AudioResumApp class importable")


if __name__ == "__main__":
    print("AUDIO_RESUM Pipeline Test Suite")
    print("=" * 50)
    test_pipeline_imports()
    test_database()
    test_llm_classification()
    test_gui_imports()

    print("\n" + "=" * 50)
    print("All tests passed!")
    print("=" * 50)
