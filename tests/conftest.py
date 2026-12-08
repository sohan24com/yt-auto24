import pytest


@pytest.fixture(autouse=True)
def _no_open_archive_network(monkeypatch):
    """Tests never reach Wikimedia, Smithsonian or Europeana; individual tests patch what they need."""
    from src import footage
    footage._REAL_GET = footage._get
    monkeypatch.setattr(footage, "_get", lambda *a, **k: {})

