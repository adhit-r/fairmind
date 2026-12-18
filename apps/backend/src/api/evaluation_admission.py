"""Serialize new evaluations with the single-host Lightsail deployment timer."""

import os
from contextlib import contextmanager
from typing import Iterator

from fastapi import HTTPException


class EvaluationAdmissionPaused(HTTPException):
    def __init__(self) -> None:
        super().__init__(503, "Evaluation admission paused during maintenance", headers={"Retry-After": "30"})


@contextmanager
def evaluation_admission() -> Iterator[None]:
    """Keep the shared lock until the new job or lease is visible in PostgreSQL."""
    path = os.getenv("FAIRMIND_DRAIN_LOCK")
    if path is None:
        yield
        return

    # Only the single-host Linux deployment opts in. Losing the required mount
    # must stop new admissions, while existing jobs can still finish.
    import fcntl

    try:
        lock = open(path, "rb")
    except OSError as exc:
        raise EvaluationAdmissionPaused from exc
    with lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except OSError as exc:
            raise EvaluationAdmissionPaused from exc
        yield
