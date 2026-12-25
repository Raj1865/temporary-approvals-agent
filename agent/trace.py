"""Tracing of runs: steps, times, tokens and errors. Message texts are never stored.

LangSmith can be enabled with LANGSMITH_TRACING and LANGSMITH_API_KEY.
"""
import threading
import time
from contextlib import contextmanager

from langchain_core.callbacks import BaseCallbackHandler
from langgraph.errors import GraphBubbleUp

from . import database

KEEP_RUNS = 10          # per run type


class Recorder(BaseCallbackHandler):
    def __init__(self, run):
        self.run = run
        self.lines, self._open, self._lock = [], {}, threading.Lock()

    def _start(self, kind, name, run_id, parent_run_id, metadata):
        with self._lock:
            # Name of the workflow step, or of its parent.
            around = self._open.get(parent_run_id)
            step = name if kind == "step" else (around or {}).get("step") or (metadata or {}).get("langgraph_node")
            self._open[run_id] = {"kind": kind, "name": name, "step": step, "started": time.time()}

    def _end(self, run_id, problem=None, tokens=None):
        with self._lock:
            line = self._open.pop(run_id, None)
            if line and line["kind"]:
                self.lines.append((self.run, line["step"], line["kind"], line["name"], line["started"],
                                   time.time() - line["started"], *(tokens or (0, 0)), problem))

    def on_chain_start(self, serialized, inputs, *, run_id, parent_run_id=None, metadata=None, name=None, **_):
        is_step = name and name == (metadata or {}).get("langgraph_node")
        self._start("step" if is_step else None, name, run_id, parent_run_id, metadata)

    def on_chat_model_start(self, serialized, messages, *, run_id, parent_run_id=None, metadata=None, **_):
        self._start("AI", (metadata or {}).get("ls_model_name", "AI"), run_id, parent_run_id, metadata)

    def on_tool_start(self, serialized, input_str, *, run_id, parent_run_id=None, metadata=None, **_):
        self._start("tool", serialized.get("name", "tool"), run_id, parent_run_id, metadata)

    def on_llm_end(self, response, *, run_id, **_):
        usage = getattr(response.generations[0][0].message, "usage_metadata", None) or {}
        self._end(run_id, tokens=(usage.get("input_tokens", 0), usage.get("output_tokens", 0)))

    def on_chain_end(self, outputs, *, run_id, **_):
        self._end(run_id)

    def on_tool_end(self, output, *, run_id, **_):
        self._end(run_id)

    def on_llm_error(self, error, *, run_id, **_):
        # A pause is not an error.
        self._end(run_id, None if isinstance(error, GraphBubbleUp) else type(error).__name__)

    on_chain_error = on_tool_error = on_llm_error


@contextmanager
def record(what):
    """Record a run. Also saved if the run fails."""
    recorder = Recorder(f"{what} {time.time():.3f}")
    try:
        yield recorder
    finally:
        with database.open_database() as db:
            db.executemany("INSERT INTO trace VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", recorder.lines)
            db.execute("""DELETE FROM trace WHERE run IN (SELECT run FROM (
                              SELECT run, ROW_NUMBER() OVER (PARTITION BY substr(run, 1, instr(run, ' '))
                                                             ORDER BY MIN(started) DESC) AS place
                              FROM trace GROUP BY run) WHERE place > ?)""", (KEEP_RUNS,))


def runs():
    """Return the last runs with totals, newest first."""
    return database.rows("""SELECT run, MIN(started) AS started, MAX(started + seconds) - MIN(started) AS seconds,
                            SUM(kind = 'AI') AS questions, SUM(kind = 'tool') AS tools, SUM(tokens_in) AS tokens_in,
                            SUM(tokens_out) AS tokens_out, COUNT(problem) AS problems
                            FROM trace GROUP BY run ORDER BY MIN(started) DESC""")


def steps(run):
    """Return the count and duration of each step in a run."""
    return {row["step"]: (row["times"], row["seconds"]) for row in database.rows(
        "SELECT step, COUNT(*) AS times, SUM(seconds) AS seconds FROM trace WHERE run = ? AND kind = 'step' GROUP BY step", run)}
