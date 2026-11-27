"""Live conversion progress for the UI and the developer console.

Long image conversions (preview, generate, batch) used to give no signal until
the response arrived. This module keeps a lightweight, process-local registry of
conversion progress keyed by a client-supplied id, fed by per-item JSONL files
that the worker processes append to. Two consumers read the registry:

* ``GET /api/convert/progress/{id}`` returns a JSON snapshot that the frontend
  polls while a request is in flight.
* A terminal renderer draws tqdm-style bars on ``stderr`` (when it is a TTY) so
  ``python api_server.py`` shows nested batch progress without a UI.

The API server runs a single process, so an in-memory registry is enough. Each
worker owns one item file, so no cross-process locking is required; readers
parse each file and keep the last valid line.
"""

from __future__ import annotations

import atexit
import json
import os
import re
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

PROGRESS_HEADER = "X-Lumina-Progress-Id"
_MAX_PROGRESS_ID_LENGTH = 64
_SESSION_TTL_SECONDS = 300.0
_STAGE_PATTERN = re.compile(r"^([SP]\d{2})\b")
_BAR_FILL = "#"
_BAR_EMPTY = "-"
_MAX_RENDER_ITEMS = 4


def normalize_progress_id(raw: str | None) -> str | None:
    """Return a safe progress id, or ``None`` for missing/invalid input."""

    if not raw:
        return None
    trimmed = raw.strip()
    if not trimmed or len(trimmed) > _MAX_PROGRESS_ID_LENGTH:
        return None
    if not all(char.isalnum() or char in "-_." for char in trimmed):
        return None
    return trimmed


def stage_from_desc(desc: str) -> str:
    """Extract an ``S01``/``P03`` style stage code from a progress description."""

    match = _STAGE_PATTERN.match(desc.strip())
    return match.group(1) if match else ""


def progress_dir() -> Path:
    from config import TEMP_DIR

    path = Path(TEMP_DIR) / "progress"
    path.mkdir(parents=True, exist_ok=True)
    return path


def progress_item_path(progress_id: str, index: int) -> str:
    return str(progress_dir() / f"{progress_id}-{index}.jsonl")


class ProgressFileWriter:
    """Worker-side ``progress(value, desc=...)`` callback writing to one file.

    The callback is intentionally cheap: it appends a small JSON line at a
    bounded rate so the parent can poll without measurable overhead.
    """

    def __init__(self, path: str, *, min_interval: float = 0.08) -> None:
        self._path = path
        self._min_interval = min_interval
        self._lock = threading.Lock()
        self._last_write = 0.0
        self._last_value = -1.0
        self._last_stage = ""

    def __call__(self, value: float, desc: str = "") -> None:
        try:
            fraction = float(value)
        except (TypeError, ValueError):
            return
        fraction = min(max(fraction, 0.0), 1.0)
        stage = stage_from_desc(desc)
        now = time.monotonic()
        with self._lock:
            unchanged = (
                stage == self._last_stage
                and abs(fraction - self._last_value) < 0.005
            )
            if unchanged and now - self._last_write < self._min_interval:
                return
            self._last_value = fraction
            self._last_stage = stage
            self._last_write = now
        payload = {
            "value": round(fraction, 4),
            "stage": stage,
            "desc": desc,
            "ts": time.time(),
        }
        try:
            with open(self._path, "a", encoding="utf-8") as handle:
                handle.write(json.dumps(payload, ensure_ascii=False) + "\n")
        except OSError:
            # Progress is best-effort: never fail a conversion over telemetry.
            pass


@dataclass
class _ItemState:
    index: int
    label: str
    path: str
    value: float = 0.0
    desc: str = ""
    stage: str = ""
    status: str = "pending"

    def as_dict(self) -> dict[str, object]:
        return {
            "index": self.index,
            "label": self.label,
            "value": round(self.value, 4),
            "stage": self.stage,
            "desc": self.desc,
            "status": self.status,
        }


@dataclass
class ProgressSession:
    """Parent-side state for one conversion request."""

    progress_id: str
    kind: str
    items: list[_ItemState]
    created_at: float = field(default_factory=time.monotonic)
    finished_at: float | None = None
    failed: int = 0

    def item_path(self, index: int) -> str:
        return self.items[index].path

    def mark_started(self, index: int) -> None:
        if 0 <= index < len(self.items):
            self.items[index].status = "running"

    def mark_finished(self, index: int, *, failed: bool = False) -> None:
        if not (0 <= index < len(self.items)):
            return
        item = self.items[index]
        item.status = "failed" if failed else "done"
        if failed:
            self.failed += 1
        else:
            item.value = 1.0

    def finish(self) -> None:
        if self.finished_at is None:
            self.finished_at = time.monotonic()

    def _refresh_item(self, item: _ItemState) -> None:
        try:
            with open(item.path, "r", encoding="utf-8") as handle:
                lines = handle.readlines()
        except OSError:
            return
        for raw in reversed(lines):
            try:
                payload = json.loads(raw)
            except (ValueError, TypeError):
                continue
            if not isinstance(payload, dict):
                continue
            value = payload.get("value")
            if isinstance(value, (int, float)):
                item.value = min(max(float(value), 0.0), 1.0)
            desc = payload.get("desc")
            if isinstance(desc, str):
                item.desc = desc
                item.stage = str(payload.get("stage") or stage_from_desc(desc))
            if item.status == "pending":
                item.status = "running"
            return

    def refresh(self) -> None:
        for item in self.items:
            self._refresh_item(item)

    def snapshot(self) -> dict[str, object]:
        self.refresh()
        total = len(self.items)
        completed = sum(1 for item in self.items if item.status in ("done", "failed"))
        value_sum = sum(
            1.0 if item.status == "done" else (0.0 if item.status == "failed" else item.value)
            for item in self.items
        )
        overall = value_sum / total if total else 0.0
        active = next(
            (item for item in self.items if item.status == "running"),
            None,
        )
        if active is None and self.kind == "single" and self.items:
            active = self.items[0]
        return {
            "progress_id": self.progress_id,
            "kind": self.kind,
            "total": total,
            "completed": completed,
            "failed": self.failed,
            "value": round(overall, 4),
            "stage": active.stage if active else "",
            "desc": active.desc if active else "",
            "items": [item.as_dict() for item in self.items],
            "finished": self.finished_at is not None,
            "elapsed_seconds": round(
                (self.finished_at or time.monotonic()) - self.created_at, 3
            ),
        }


_SESSIONS: dict[str, ProgressSession] = {}
_SESSIONS_LOCK = threading.Lock()
_RENDERER: "_TerminalRenderer | None" = None


def _purge_locked(now: float) -> None:
    for progress_id, session in list(_SESSIONS.items()):
        reference = session.finished_at if session.finished_at is not None else session.created_at
        if now - reference > _SESSION_TTL_SECONDS:
            _SESSIONS.pop(progress_id, None)
            for item in session.items:
                try:
                    os.unlink(item.path)
                except OSError:
                    pass


def begin_progress(
    progress_id: str | None,
    *,
    kind: str,
    labels: Iterable[str],
) -> ProgressSession | None:
    """Register a conversion session (no-op when the client sent no id)."""

    if progress_id is None:
        return None
    names = [str(label or "image") for label in labels]
    if not names:
        return None
    items = [
        _ItemState(index=index, label=name, path=progress_item_path(progress_id, index))
        for index, name in enumerate(names)
    ]
    session = ProgressSession(progress_id=progress_id, kind=kind, items=items)
    with _SESSIONS_LOCK:
        _purge_locked(time.monotonic())
        _SESSIONS[progress_id] = session
    _ensure_renderer()
    return session


def get_progress(progress_id: str) -> ProgressSession | None:
    with _SESSIONS_LOCK:
        return _SESSIONS.get(progress_id)


def progress_snapshot(progress_id: str) -> dict[str, object] | None:
    session = get_progress(progress_id)
    return session.snapshot() if session is not None else None


def discard_progress(progress_id: str) -> None:
    """Drop one session and its item files (used when a request is rejected)."""

    with _SESSIONS_LOCK:
        session = _SESSIONS.pop(progress_id, None)
    if session is None:
        return
    for item in session.items:
        try:
            os.unlink(item.path)
        except OSError:
            pass


def _progress_bar(fraction: float, width: int = 22) -> str:
    fraction = min(max(fraction, 0.0), 1.0)
    filled = int(round(fraction * width))
    return _BAR_FILL * filled + _BAR_EMPTY * (width - filled)


def _terminal_enabled() -> bool:
    setting = os.environ.get("LUMINA_PROGRESS_BAR", "").strip().lower()
    if setting in ("0", "false", "off", "no"):
        return False
    if setting in ("1", "true", "on", "yes"):
        return True
    try:
        return bool(sys.stderr.isatty())
    except (AttributeError, ValueError):
        return False


class _TerminalRenderer:
    """Draw active sessions as tqdm-style bars on stderr."""

    def __init__(self, interval: float = 0.15) -> None:
        self._interval = interval
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self._run, name="lumina-progress-render", daemon=True
        )
        self._last_line_count = 0
        self._last_digest = ""

    def start(self) -> None:
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.wait(self._interval):
            try:
                self._render_once()
            except Exception:  # pragma: no cover - rendering is best effort
                pass

    def _lines(self) -> list[str]:
        now = time.monotonic()
        lines: list[str] = []
        sessions: list[ProgressSession] = []
        with _SESSIONS_LOCK:
            _purge_locked(now)
            sessions = [s for s in _SESSIONS.values() if s.finished_at is None]
        for session in sessions:
            snapshot = session.snapshot()
            if snapshot["kind"] == "single":
                item = snapshot["items"][0]
                lines.append(
                    f"[Lumina] {item['label']} [{_progress_bar(float(snapshot['value']))}]"
                    f" {float(snapshot['value']) * 100:5.1f}%  {_describe(item)}"
                )
                continue
            lines.append(
                f"[Lumina] batch {snapshot['completed']}/{snapshot['total']} "
                f"[{_progress_bar(float(snapshot['value']))}]"
                f" {float(snapshot['value']) * 100:5.1f}%"
            )
            active = [
                item for item in snapshot["items"] if item["status"] == "running"
            ]
            for item in active[:_MAX_RENDER_ITEMS]:
                lines.append(
                    f"  {item['label']} [{_progress_bar(float(item['value']), 18)}]"
                    f" {float(item['value']) * 100:5.1f}%  {_describe(item)}"
                )
            hidden = len(active) - _MAX_RENDER_ITEMS
            if hidden > 0:
                lines.append(f"  ... {hidden} more")
        return lines

    def _render_once(self) -> None:
        lines = self._lines()
        digest = "\n".join(lines)
        if digest == self._last_digest:
            return
        previous = self._last_line_count
        if previous:
            sys.stderr.write(f"\x1b[{previous}A")
        for line in lines:
            sys.stderr.write("\x1b[2K\r" + line + "\n")
        if len(lines) < previous:
            for _ in range(previous - len(lines)):
                sys.stderr.write("\x1b[2K\r\n")
            sys.stderr.write(f"\x1b[{previous - len(lines)}A")
        sys.stderr.flush()
        self._last_line_count = len(lines)
        self._last_digest = digest


def _describe(item: dict[str, object]) -> str:
    stage = str(item.get("stage") or "")
    desc = str(item.get("desc") or "")
    if stage and desc.startswith(stage):
        return desc
    return desc or stage or "working"


def _ensure_renderer() -> None:
    global _RENDERER
    if not _terminal_enabled():
        return
    if _RENDERER is not None:
        return
    _RENDERER = _TerminalRenderer()
    _RENDERER.start()


@atexit.register
def _restore_terminal() -> None:
    if _RENDERER is None:
        return
    _RENDERER._stop.set()
    try:
        sys.stderr.write("\n")
        sys.stderr.flush()
    except (OSError, ValueError):
        pass
