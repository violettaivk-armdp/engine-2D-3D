"""Opt-in JSONL frame diagnostics for gameplay profiling.

Disabled by default on every platform. Set TRUEVIOLET_FRAME_DIAGNOSTICS=1 to
enable. Timings are CPU wall-clock timings, not GPU timings.
"""
from __future__ import annotations

import gc
import json
import os
import platform
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping


def _gl_string(gl: Any, constant_name: str) -> str | None:
    try:
        value = gl.glGetString(getattr(gl, constant_name))
        if isinstance(value, bytes):
            return value.decode("utf-8", "replace")
        return str(value) if value is not None else None
    except Exception:
        return None


class FrameDiagnostics:
    """Collect per-frame CPU timings and workload counters into a bounded JSONL log."""

    SCHEMA_VERSION = 2
    MAX_LOG_BYTES = 4 * 1024 * 1024
    FLUSH_EVERY_FRAMES = 60

    def __init__(
        self,
        profile: Any,
        gl: Any,
        output_path: str | Path | None = None,
        *,
        gl_info: Mapping[str, str | None] | None = None,
    ) -> None:
        override = os.environ.get("TRUEVIOLET_FRAME_DIAGNOSTICS")
        self.enabled = (
            override.strip().lower() in {"1", "true", "on", "yes"}
            if override is not None
            else False
        )
        self.path = (
            Path(output_path)
            if output_path is not None
            else Path("logs/frame_diagnostics.jsonl")
        )
        self._pending: list[dict[str, Any]] = []
        self._frame: dict[str, Any] | None = None
        self._frames_since_flush = 0
        self._closed = False
        self._gc_started_ns: int | None = None
        self._gc_pause_ns = 0
        self._gc_collections = 0
        self._gc_callback_registered = False
        if not self.enabled:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            self.enabled = False
            return
        gc.callbacks.append(self._gc_callback)
        self._gc_callback_registered = True
        self._write({
            "event": "session_start",
            "schema_version": self.SCHEMA_VERSION,
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "python": sys.version,
            "platform": platform.platform(),
            "platform_name": getattr(profile, "name", "unknown"),
            "graphics_api": getattr(profile, "graphics_api", "unknown"),
            "gl_vendor": gl_info.get("vendor") if gl_info is not None else _gl_string(gl, "GL_VENDOR"),
            "gl_renderer": gl_info.get("renderer") if gl_info is not None else _gl_string(gl, "GL_RENDERER"),
            "gl_version": gl_info.get("version") if gl_info is not None else _gl_string(gl, "GL_VERSION"),
            "timing_semantics": "CPU wall-clock; GPU execution time is not measured",
            "fixed_step_timing_semantics": "Per-step phases are nested where applicable; do not sum parent and child phases.",
            "frame_budget_ms": 1000.0 / 60.0,
        })

    def _gc_callback(self, phase: str, info: dict[str, Any]) -> None:
        if not self.enabled or self._closed:
            return
        if phase == "start":
            self._gc_started_ns = time.perf_counter_ns()
        elif phase == "stop" and self._gc_started_ns is not None:
            self._gc_pause_ns += max(0, time.perf_counter_ns() - self._gc_started_ns)
            self._gc_collections += 1
            self._gc_started_ns = None

    def begin_frame(self, index: int, dt_seconds: float) -> None:
        if not self.enabled or self._closed:
            return
        self._gc_pause_ns = 0
        self._gc_collections = 0
        self._frame = {
            "event": "frame",
            "frame": int(index),
            "dt_ms": round(max(0.0, float(dt_seconds)) * 1000.0, 4),
            "phases_ms": {},
            "metrics": {},
            "fixed_steps": [],
        }

    def phase(self, name: str, elapsed_ns: int) -> None:
        if self._frame is not None:
            self._frame["phases_ms"][name] = round(max(0, int(elapsed_ns)) / 1_000_000, 4)

    def metric(self, name: str, value: int | float | str | bool | None) -> None:
        if self._frame is not None:
            self._frame["metrics"][name] = value

    def fixed_steps(self, records: list[dict[str, Any]]) -> None:
        """Attach each fixed simulation step separately to the current frame."""
        if self._frame is not None and records:
            self._frame["fixed_steps"].extend(records)

    def end_frame(self, work_elapsed_ns: int, loop_elapsed_ns: int) -> None:
        if not self.enabled or self._closed or self._frame is None:
            return
        work_ms = max(0, int(work_elapsed_ns)) / 1_000_000
        loop_ms = max(0, int(loop_elapsed_ns)) / 1_000_000
        self._frame["gc_pause_ms"] = round(self._gc_pause_ns / 1_000_000, 4)
        self._frame["gc_collections"] = self._gc_collections
        self._frame["work_ms"] = round(work_ms, 4)
        self._frame["loop_ms"] = round(loop_ms, 4)
        self._frame["sleep_and_scheduler_ms"] = round(max(0.0, loop_ms - work_ms), 4)
        self._frame["over_60fps_budget"] = loop_ms > (1000.0 / 60.0)
        self._pending.append(self._frame)
        self._frame = None
        self._frames_since_flush += 1
        if self._frames_since_flush >= self.FLUSH_EVERY_FRAMES:
            self.flush()

    def _rotate_if_needed(self, incoming_bytes: int) -> None:
        try:
            if (
                self.path.exists()
                and self.path.stat().st_size + incoming_bytes > self.MAX_LOG_BYTES
            ):
                backup = self.path.with_suffix(self.path.suffix + ".1")
                try:
                    backup.unlink(missing_ok=True)
                except OSError:
                    pass
                self.path.replace(backup)
        except OSError:
            # Diagnostics must never crash the game due to filesystem restrictions.
            return

    def _write(self, record: dict[str, Any]) -> None:
        if not self.enabled or self._closed:
            return
        try:
            line = (
                json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
            ).encode("utf-8")
            self._rotate_if_needed(len(line))
            with self.path.open("ab") as stream:
                stream.write(line)
        except OSError:
            # Android storage can be unavailable or become read-only at runtime.
            self.enabled = False

    def flush(self) -> None:
        if not self.enabled or self._closed or not self._pending:
            return
        pending, self._pending = self._pending, []
        self._frames_since_flush = 0
        try:
            payload = b"".join(
                (json.dumps(item, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
                for item in pending
            )
            self._rotate_if_needed(len(payload))
            with self.path.open("ab") as stream:
                stream.write(payload)
                stream.flush()
        except OSError:
            self.enabled = False

    def close(self) -> None:
        if self._closed:
            return
        if self._gc_callback_registered:
            try:
                gc.callbacks.remove(self._gc_callback)
            except ValueError:
                pass
            self._gc_callback_registered = False
        self.flush()
        self._closed = True


__all__ = ["FrameDiagnostics"]
