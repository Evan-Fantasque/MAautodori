"""Small opt-in per-run diagnostics that stay out of the touch hot path."""

from collections import Counter
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import re
import threading
import time
from uuid import uuid4


_LOGGER = logging.getLogger("PlayDiagnostics")
_MAX_FILES = 20
_MAX_BYTES = 32 * 1024
_DIAGNOSTIC_ROOT = Path(__file__).resolve().parents[3] / "debug" / "play-runs"


def _compact_counts(values):
    counts = Counter(values)
    return dict(sorted(counts.items()))


class PlayDiagnostics:
    def __init__(self, state):
        self.state = state
        self.run_id = uuid4().hex
        self.started = time.monotonic()
        self._lock = threading.Lock()
        chart = state.current_chart
        actions = chart.actions if chart is not None else []
        metadata = {
            "run_id": self.run_id,
            "started_at": datetime.now(timezone.utc).isoformat(),
            "song_id": state.current_song_id,
            "song": state.current_song_name,
            "difficulty": state.current_difficulty or state.difficulty,
            "touch_backend": state.current_touch_backend,
            "app_version": self._app_version(),
            "action_count": len(actions),
            "action_types": _compact_counts(action["type"] for action in actions),
        }
        resolution = getattr(chart, "screen_resolution", None)
        if resolution:
            metadata["resolution"] = list(resolution)
        self._document = {"schema_version": 1, "run": metadata, "events": []}
        self.record("prepared")
        _LOGGER.info("Run %s: prepared %s-%s (%s)", self.run_id, state.current_song_id,
                     state.current_difficulty or state.difficulty, state.current_touch_backend)

    @classmethod
    def create_if_enabled(cls, state):
        if os.environ.get("MAAUTODORI_DEBUG_LOGS") != "1":
            return None
        try:
            return cls(state)
        except Exception:
            _LOGGER.warning("Could not initialize optional play diagnostics", exc_info=True)
            return None

    @staticmethod
    def _app_version():
        interface = Path(__file__).resolve().parents[3] / "interface.json"
        try:
            text = interface.read_text(encoding="utf-8")
            match = re.search(r'"version"\s*:\s*"([^"\\]+)"', text)
            return match.group(1) if match else None
        except OSError:
            return None

    def record(self, name, **details):
        try:
            with self._lock:
                if len(self._document["events"]) >= 16:
                    return
                self._document["events"].append({
                    "event": name,
                    "elapsed_ms": round((time.monotonic() - self.started) * 1000, 2),
                    **details,
                })
        except Exception:
            _LOGGER.warning("Run %s: could not collect optional event %s", self.run_id, name, exc_info=True)

    def finish(self, succeeded, error=None, legacy_events=None):
        try:
            if legacy_events is not None:
                self.record("minitouch_feedback", **self._summarize_legacy(legacy_events))
            self.record("playback_finished", succeeded=bool(succeeded), error=error)
            if self._write():
                _LOGGER.info("Run %s: diagnostics saved", self.run_id)
        except Exception:
            _LOGGER.warning("Run %s: optional diagnostics finalization failed", self.run_id, exc_info=True)

    @staticmethod
    def _summarize_legacy(events):
        buckets = {}
        for event in events:
            command = getattr(event, "cmd", "")
            command_type = command.split(maxsplit=1)[0] if isinstance(command, str) and command else "unknown"
            entry = buckets.setdefault(command_type, {"count": 0, "cost_total": 0.0, "cost_min": None,
                                                       "cost_max": None})
            cost = float(getattr(event, "cost", 0))
            entry["count"] += 1
            entry["cost_total"] += cost
            entry["cost_min"] = cost if entry["cost_min"] is None else min(entry["cost_min"], cost)
            entry["cost_max"] = cost if entry["cost_max"] is None else max(entry["cost_max"], cost)
        for entry in buckets.values():
            entry["cost_average"] = round(entry.pop("cost_total") / entry["count"], 3)
            entry["cost_min"] = round(entry["cost_min"], 3)
            entry["cost_max"] = round(entry["cost_max"], 3)
        return {"event_count": len(events), "commands": buckets}

    def _write(self):
        try:
            _DIAGNOSTIC_ROOT.mkdir(parents=True, exist_ok=True)
            target = _DIAGNOSTIC_ROOT / f"{self.run_id}.json"
            encoded = json.dumps(self._document, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            if len(encoded) > _MAX_BYTES:
                raise ValueError("play diagnostics exceeded the per-run size limit")
            temporary = target.with_suffix(".tmp")
            temporary.write_bytes(encoded)
            temporary.replace(target)
            self._trim_old_runs()
            return True
        except (OSError, ValueError):
            _LOGGER.warning("Run %s: could not save optional diagnostics", self.run_id, exc_info=True)
            return False

    @staticmethod
    def _trim_old_runs():
        files = sorted(_DIAGNOSTIC_ROOT.glob("*.json"), key=lambda path: path.stat().st_mtime, reverse=True)
        for stale in files[_MAX_FILES:]:
            try:
                stale.unlink()
            except OSError:
                _LOGGER.warning("Could not remove stale play diagnostics %s", stale.name)

    @classmethod
    def attach_result(cls, run_id, result):
        if not run_id or os.environ.get("MAAUTODORI_DEBUG_LOGS") != "1":
            return
        try:
            if not isinstance(run_id, str) or not all(c in "0123456789abcdef" for c in run_id):
                return
            target = _DIAGNOSTIC_ROOT / f"{run_id}.json"
            document = json.loads(target.read_text(encoding="utf-8"))
            if document.get("run", {}).get("run_id") != run_id:
                return
            document["result"] = result
            encoded = json.dumps(document, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            if len(encoded) > _MAX_BYTES:
                return
            temporary = target.with_suffix(".tmp")
            temporary.write_bytes(encoded)
            temporary.replace(target)
        except (OSError, ValueError, TypeError):
            _LOGGER.warning("Run %s: could not attach result to diagnostics", run_id, exc_info=True)
