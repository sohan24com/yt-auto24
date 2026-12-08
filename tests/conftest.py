import pytest


@pytest.fixture(autouse=True)
def _no_open_archive_network(monkeypatch):
    """Tests never reach Wikimedia, Smithsonian or Europeana; individual tests patch what they need."""
    from src import footage
    footage._REAL_GET = footage._get
    monkeypatch.setattr(footage, "_get", lambda *a, **k: {})


@pytest.fixture(autouse=True)
def _no_topic_queue(monkeypatch):
    """Existing topic tests exercise the Gemini path; the curated queue has its own tests."""
    from pathlib import Path
    from src import topic
    topic.REAL_QUEUE_FILE = topic.QUEUE_FILE
    monkeypatch.setattr(topic, "QUEUE_FILE", Path("/nonexistent/topics_queue.json"))
