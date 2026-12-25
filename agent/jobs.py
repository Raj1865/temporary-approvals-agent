"""Background scans."""
import threading
import time
import traceback
from contextvars import copy_context

from . import ai as ai_models
from . import company, scan, settings
from .terms import many

PER_MESSAGE = 4.5               # average seconds per message with the local model
_lock, _jobs = threading.Lock(), {}


class Job:
    """Status of a scan."""

    def __init__(self, place):
        self.place, self.started = place, time.time()
        self.text, self.share = "Starting", 0.0
        self.found = self.problem = None
        # Copy the context, so that the thread uses the same company.
        self.thread = threading.Thread(target=copy_context().run, args=(self._work,), daemon=True)

    def _work(self):
        try:
            self.found = len(scan.run(self.ai, self._progress)["approvals"])
        except ai_models.AIProblem as problem:
            self.problem = str(problem)
        except Exception as problem:
            traceback.print_exc()
            self.problem = f"The scan stopped because of a mistake in the program ({type(problem).__name__})."

    def _progress(self, text, share):
        self.text, self.share = text, share

    @property
    def is_running(self):
        return self.found is None and self.problem is None


def start(ai):
    """Start a scan of the current company. Only one scan runs at a time."""
    with _lock:
        if job := running():
            return job
        job = _jobs[settings.here()] = Job(settings.here())
        job.ai = ai
        job.thread.start()
        return job


def running():
    return next((job for job in list(_jobs.values()) if job.is_running), None)


def last():
    """Return the last scan of the current company, or None."""
    return _jobs.get(settings.here())


def forget(place):
    """Reset the status after the data has changed."""
    _jobs.pop(place, None)


def how_long():
    """Estimate the duration of a full scan in minutes."""
    minutes = len(company.messages()[0]) * PER_MESSAGE / 60
    return "less than a minute" if minutes < 1 else f"about {many(round(minutes), 'minute')}"
