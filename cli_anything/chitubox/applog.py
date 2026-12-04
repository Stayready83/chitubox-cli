"""CHITUBOX's own log: the image-free way to confirm an action finished.

Every operation runs as a named task and logs
    [TaskExection::ExecItem...] [id] begin exec task. name:Open Model
    [TaskExection::ExecItem...] [id] end exec task. name:Open Model
and saves log their path ("save as path: ..."). Logs live in
    %LOCALAPPDATA%/Temp/Chitubox_2025/log/<YYYY-MM-DD>/Chitubox_2025-HH-MM-SS.log
"""
from __future__ import annotations

import glob
import os
import re
import time
from pathlib import Path

TASK_RE = re.compile(r"(begin|end) exec task\. name:(.+)")
SAVE_RE = re.compile(r"save as path:\s*(.+)")


def log_dir() -> Path:
    return Path(os.environ.get("LOCALAPPDATA", "")) / "Temp" / "Chitubox_2025" / "log"


def current_log() -> Path:
    files = glob.glob(str(log_dir() / "*" / "*.log"))
    if not files:
        raise FileNotFoundError(f"No CHITUBOX log under {log_dir()}")
    return Path(max(files, key=os.path.getmtime))


class Mark:
    """Remember the log position before an action, then read only what came after."""

    def __init__(self):
        self.path = current_log()
        self.pos = self.path.stat().st_size

    def text(self) -> str:
        p = current_log()
        if p != self.path:  # CHITUBOX restarted and opened a new log
            self.path, self.pos = p, 0
        with open(self.path, "rb") as f:
            f.seek(self.pos)
            return f.read().decode("utf-8", "replace")

    def tasks(self) -> list[tuple[str, str]]:
        return [(b, n.strip()) for b, n in TASK_RE.findall(self.text())]

    def saves(self) -> list[str]:
        return [s.strip() for s in SAVE_RE.findall(self.text())]

    def wait_task(self, name: str | None = None, timeout: float = 30, poll: float = 0.25) -> dict:
        """Wait until a task (substring match, any task if None) has ended."""
        t0 = time.time()
        while True:
            ts = self.tasks()
            ended = [n for b, n in ts if b == "end" and (name is None or name.lower() in n.lower())]
            if ended:
                return dict(ok=True, task=ended[-1], tasks=ts, seconds=round(time.time() - t0, 2))
            if time.time() - t0 > timeout:
                return dict(ok=False, task=None, tasks=ts, seconds=round(time.time() - t0, 2))
            time.sleep(poll)


def tail(lines: int = 40, tasks_only: bool = False) -> list[str]:
    txt = current_log().read_text(encoding="utf-8", errors="replace").splitlines()
    if tasks_only:
        txt = [l for l in txt if TASK_RE.search(l) or SAVE_RE.search(l)]
    else:
        txt = [l for l in txt if not l.startswith(("[render]", "[algorithm]"))]
    return txt[-lines:]
