"""Background work for the dashboard.

Every browser job (connect, search, apply, profile refresh) goes through one
queue and runs one at a time, so two jobs never fight over the same browser
profile. Log lines written while a job runs are attached to that job, so the
dashboard can show what is happening.
"""

from __future__ import annotations

import asyncio
import itertools
import logging
import queue
import threading
import traceback
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Awaitable, Callable

MAX_LOG_LINES = 400
MAX_TASKS_KEPT = 40


@dataclass
class Task:
    id: int
    kind: str
    title: str
    factory: Callable[[], Awaitable[Any]]
    on_done: Callable[["Task"], None] | None = None
    status: str = "queued"          # queued | running | done | failed
    created: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    started: str | None = None
    finished: str | None = None
    log: list[str] = field(default_factory=list)
    result: Any = None
    error: str | None = None

    def public(self, with_log: bool = False) -> dict[str, Any]:
        data = {
            "id": self.id, "kind": self.kind, "title": self.title,
            "status": self.status, "created": self.created,
            "started": self.started, "finished": self.finished,
            "error": self.error, "last_line": self.log[-1] if self.log else "",
        }
        if with_log:
            data["log"] = self.log
            data["result"] = self.result
        return data


class _TaskLogHandler(logging.Handler):
    def __init__(self, runner: "TaskRunner") -> None:
        super().__init__(logging.INFO)
        self.runner = runner
        self.setFormatter(logging.Formatter("%(asctime)s  %(message)s", "%H:%M:%S"))

    def emit(self, record: logging.LogRecord) -> None:
        task = self.runner.current
        if task is None:
            return
        try:
            task.log.append(self.format(record))
            del task.log[:-MAX_LOG_LINES]
        except Exception:  # noqa: BLE001 - logging must never break a job
            pass


class TaskRunner:
    def __init__(self) -> None:
        self._queue: queue.Queue[Task] = queue.Queue()
        self._ids = itertools.count(1)
        self._lock = threading.Lock()
        self.tasks: OrderedDict[int, Task] = OrderedDict()
        self.current: Task | None = None
        root = logging.getLogger()
        root.setLevel(logging.INFO)
        root.addHandler(_TaskLogHandler(self))
        threading.Thread(target=self._worker, name="task-worker", daemon=True).start()

    def submit(
        self, kind: str, title: str, factory: Callable[[], Awaitable[Any]],
        on_done: Callable[[Task], None] | None = None,
    ) -> Task:
        with self._lock:
            task = Task(next(self._ids), kind, title, factory, on_done)
            self.tasks[task.id] = task
            while len(self.tasks) > MAX_TASKS_KEPT:
                oldest = next(iter(self.tasks.values()))
                if oldest.status in ("queued", "running"):
                    break
                self.tasks.popitem(last=False)
        self._queue.put(task)
        return task

    def busy_with(self, kind: str) -> bool:
        return any(t.kind == kind and t.status in ("queued", "running") for t in self.tasks.values())

    def list(self) -> list[dict[str, Any]]:
        return [t.public() for t in reversed(self.tasks.values())]

    def get(self, task_id: int) -> Task | None:
        return self.tasks.get(task_id)

    def _worker(self) -> None:
        loop = asyncio.new_event_loop()   # Proactor loop on Windows: Playwright needs it
        asyncio.set_event_loop(loop)
        while True:
            task = self._queue.get()
            self.current = task
            task.status = "running"
            task.started = datetime.now().isoformat(timespec="seconds")
            try:
                task.result = loop.run_until_complete(task.factory())
                task.status = "done"
            except Exception as exc:  # noqa: BLE001
                task.status = "failed"
                task.error = f"{type(exc).__name__}: {exc}"
                task.log.append(traceback.format_exc(limit=3))
            finally:
                task.finished = datetime.now().isoformat(timespec="seconds")
                self.current = None
                if task.on_done:
                    try:
                        task.on_done(task)
                    except Exception:  # noqa: BLE001
                        logging.getLogger(__name__).exception("on_done failed")
