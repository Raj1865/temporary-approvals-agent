"""Paths and model settings."""
import os
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Place:
    """Data and workspace folder of a company."""
    name: str
    data: Path                  # staff, messages, rules and tables
    workspace: Path             # search index, last scan, decisions and audit log

    @property
    def database(self):
        return self.workspace / "agent.db"

    @property
    def last_scan(self):
        return self.workspace / "last_scan.json"


DEMO = Place("demo", Path(os.getenv("AGENT_DATA", PROJECT / "data")), Path(os.getenv("AGENT_WORKSPACE", PROJECT / "workspace")))
MINE = Place("mine", PROJECT / "my_data", PROJECT / "my_data" / "workspace")            # uploaded data
SAMPLE = Place("sample", PROJECT / "samples", PROJECT / "samples" / "workspace")        # sample company

# The open company is stored per browser window.
_open = ContextVar("open", default=None)


def here():
    """Return the open company."""
    return _open.get() or DEMO


def use(place):
    _open.set(place)


@contextmanager
def at(place):
    """Switch to another company temporarily."""
    before = _open.set(place)
    try:
        yield place
    finally:
        _open.reset(before)


# Results of "python -m tests.quality".
QUALITY = PROJECT / "tests" / "quality.json"

# Local model. 127.0.0.1 is faster than localhost on Windows.
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434")
LOCAL_MODEL = os.getenv("LOCAL_MODEL", "qwen3:8b")
SEARCH_MODEL = "nomic-embed-text"

# Claude model.
CLAUDE_MODEL = "claude-opus-5-6"
