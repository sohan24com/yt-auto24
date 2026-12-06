"""Helper: make footage.gather_shot offline by stubbing every network provider to return nothing."""
from contextlib import ExitStack, contextmanager
from unittest.mock import patch

from src import footage

PROVIDERS = ("_commons_videos", "_commons_maps", "_chronicling", "_smithsonian", "_europeana", "_dvids",
             "_openverse", "_wellcome", "_met", "_artic", "_cleveland", "_rijksmuseum")


@contextmanager
def offline_providers():
    with ExitStack() as stack:
        for name in PROVIDERS:
            stack.enter_context(patch.object(footage, name, return_value=[]))
        yield
