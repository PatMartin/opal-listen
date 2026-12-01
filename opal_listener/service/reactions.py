"""File-provisioned intent reactions: match conditions -> shell commands.

Reactions live in ``config_dir/reactions.yaml`` — deliberately outside the database and
ConfigBundle so the REST API can never write executable commands (API-mutable shell
commands would be a remote-code-execution vector). The file's content fingerprint is
checked on every dispatch, so edits hot-reload without a watcher.

The shape mirrors opal-event's rule/action model (``{path, operator, value}``
conditions, ``stdin: event_json`` delivery) so reactions migrate to opal-event rules
unchanged if the suite is later adopted.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import queue
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, get_args

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

log = logging.getLogger(__name__)

Operator = Literal["eq", "ne", "gt", "gte", "lt", "lte", "in", "not_in", "exists", "contains"]
OPERATORS = frozenset(get_args(Operator))

# reaction_log.jsonl carries the full result payload (including transcript text); it is a
# bounded journal — appends beyond this size truncate the oldest lines first
DEFAULT_LOG_MAX_BYTES = 1024 * 1024


class ReactionCondition(BaseModel):
    """One predicate over the recognition-result payload; opal-event condition grammar."""

    model_config = ConfigDict(extra="forbid")

    path: str  # dotted, e.g. "intent_name" or "slot_values.room"
    operator: Operator
    value: Any = None


class ReactionAction(BaseModel):
    """A subprocess invocation. argv form only — no shell, so payloads can't inject."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["command"] = "command"
    argv: list[str] = Field(min_length=1)
    timeout_s: float = Field(default=15.0, ge=1.0, le=3600.0)
    cwd: str | None = None
    env: dict[str, str] | None = None


class Reaction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    enabled: bool = True
    conditions: list[ReactionCondition] = Field(default_factory=list)
    actions: list[ReactionAction] = Field(min_length=1)


class ReactionsFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reactions: list[Reaction] = Field(default_factory=list)


def _resolve_path(payload: dict[str, Any], path: str) -> tuple[bool, Any]:
    """Walk a dotted path ('a.b.c') through dicts/lists. Returns (present, value)."""
    node: Any = payload
    for part in path.split("."):
        if isinstance(node, dict) and part in node:
            node = node[part]
        elif isinstance(node, list) and part.isdigit() and int(part) < len(node):
            node = node[int(part)]
        else:
            return False, None
    return True, node


def check_condition(cond: ReactionCondition, payload: dict[str, Any]) -> bool:
    present, left = _resolve_path(payload, cond.path)
    op = cond.operator
    if op == "exists":
        return present
    if not present:
        return False
    right = cond.value
    if op == "eq":
        return left == right
    if op == "ne":
        return left != right
    if op in ("gt", "gte", "lt", "lte"):
        try:
            lf, rf = float(left), float(right)
        except (TypeError, ValueError):
            return False
        return {"gt": lf > rf, "gte": lf >= rf, "lt": lf < rf, "lte": lf <= rf}[op]
    if op == "in":
        return left in right if isinstance(right, (list, str)) else False
    if op == "not_in":
        return left not in right if isinstance(right, (list, str)) else False
    if op == "contains":
        return right in left if isinstance(left, (list, str)) else False
    return False


def _parse_reactions(raw: bytes, path: Path) -> list[Reaction]:
    try:
        data = yaml.safe_load(raw) or {}
        return ReactionsFile.model_validate(data).reactions
    except (ValidationError, yaml.YAMLError) as exc:
        log.warning("reactions file %s is invalid, no reactions will fire: %s", path, exc)
        return []


def load_reactions(path: Path) -> list[Reaction]:
    """Parse reactions.yaml; missing file -> empty set, invalid file -> log + empty set."""
    if not path.is_file():
        return []
    try:
        return _parse_reactions(path.read_bytes(), path)
    except OSError as exc:
        log.warning("reactions file %s cannot be read, no reactions will fire: %s", path, exc)
        return []


@dataclass
class _RunnerStats:
    fired: int = 0
    failed: int = 0
    dropped: int = 0
    last_error: str | None = None


class ReactionRunner:
    """Serial worker: dispatch() is non-blocking; matched actions run one at a time.

    A full queue drops the job (recognition must never wait on a shell command);
    every execution appends a JSON line to the reactions log file."""

    def __init__(
        self, config_path: Path, log_path: Path, capacity: int = 64, log_max_bytes: int = DEFAULT_LOG_MAX_BYTES
    ) -> None:
        self._config_path = config_path
        self._log_path = log_path
        self._log_max_bytes = log_max_bytes
        self._queue: queue.Queue[tuple[list[ReactionAction], dict[str, Any], str]] = queue.Queue(capacity)
        self._stats = _RunnerStats()
        self._stat_lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._loaded_fingerprint: bytes | None = None
        self._loaded: list[Reaction] = []

    def start(self) -> None:
        self._thread = threading.Thread(target=self._worker, name="reaction-runner", daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._stop.set()
        with contextlib.suppress(queue.Full):
            self._queue.put_nowait(([], {}, "__stop__"))
        if self._thread is not None:
            self._thread.join(timeout=5)

    def stats(self) -> dict[str, float]:
        with self._stat_lock:
            s = self._stats
            return {
                "reactions_fired": float(s.fired),
                "reactions_failed": float(s.failed),
                "reactions_dropped": float(s.dropped),
                "reaction_queue_depth": float(self._queue.qsize()),
            }

    def _reactions(self) -> list[Reaction]:
        """Reload when the file's content changes; unchanged files are not reparsed."""
        try:
            raw = self._config_path.read_bytes()
        except OSError:
            raw = None
        fingerprint = hashlib.sha256(raw).digest() if raw is not None else None
        if fingerprint != self._loaded_fingerprint:
            self._loaded_fingerprint = fingerprint
            self._loaded = _parse_reactions(raw, self._config_path) if raw is not None else []
        return self._loaded

    def dispatch(self, payload: dict[str, Any]) -> int:
        """Evaluate conditions and enqueue matching actions. Returns matches found.

        Runs on the recognition thread; must stay fast — condition eval only."""
        if self._stop.is_set():
            return 0  # post-shutdown dispatch: nothing is queued that would never execute
        matched: list[ReactionAction] = []
        names: list[str] = []
        for reaction in self._reactions():
            if not reaction.enabled:
                continue
            if all(check_condition(c, payload) for c in reaction.conditions):
                matched.extend(reaction.actions)
                names.append(reaction.name)
        if not matched:
            return 0
        try:
            self._queue.put_nowait((matched, payload, ",".join(names)))
        except queue.Full:
            with self._stat_lock:
                self._stats.dropped += 1
                self._stats.last_error = f"queue full, dropped reaction(s) {names}"
            log.warning("reaction queue full, dropped: %s", names)
        return len(names)

    def _worker(self) -> None:
        while not self._stop.is_set():
            try:
                actions, payload, names = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue
            if names == "__stop__":
                return
            for action in actions:
                self._execute(action, payload, names)

    def _execute(self, action: ReactionAction, payload: dict[str, Any], names: str) -> None:
        record = run_action(action, payload, names, self._log_path, origin="service", max_bytes=self._log_max_bytes)
        with self._stat_lock:
            if record["failed"]:
                self._stats.failed += 1
                self._stats.last_error = f"{action.argv[0]}: {record_outcome(record)}"
            else:
                self._stats.fired += 1
        log.info("reaction executed %s -> %s", names, record_outcome(record))


def record_outcome(record: dict[str, Any]) -> str:
    return record.get("error") or f"exit {record['exit_code']}"


def _append_journal(log_path: Path, line: str, max_bytes: int) -> None:
    """Append one JSON line; when the file would exceed ``max_bytes``, oldest lines are
    dropped first (the journal keeps the newest half of its budget)."""
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        if max_bytes > 0:
            try:
                oversize = log_path.stat().st_size + len(line.encode("utf-8")) > max_bytes
            except OSError:
                oversize = False
            if oversize:
                _truncate_oldest(log_path, max_bytes)
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(line)
    except OSError:
        log.warning("cannot write reaction log %s", log_path, exc_info=True)


def _truncate_oldest(log_path: Path, max_bytes: int) -> None:
    try:
        lines = log_path.read_text(encoding="utf-8").splitlines(keepends=True)
    except OSError:
        return
    budget = max_bytes // 2
    kept: list[str] = []
    size = 0
    for line in reversed(lines):
        n = len(line.encode("utf-8"))
        if size + n > budget:
            break
        kept.append(line)
        size += n
    log_path.write_text("".join(reversed(kept)), encoding="utf-8")


def run_action(
    action: ReactionAction,
    payload: dict[str, Any],
    names: str,
    log_path: Path,
    origin: str,
    max_bytes: int = DEFAULT_LOG_MAX_BYTES,
) -> dict[str, Any]:
    """Run one command action with the payload as JSON on stdin and journal the outcome.

    Shared by the service worker (origin="service") and `opal listen test reaction
    --execute` (origin="cli"), so both paths execute identically and land in the
    same journal; `origin` tells them apart."""
    started = time.monotonic()
    record: dict[str, Any] = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "origin": origin,
        "reactions": names,
        "argv": action.argv,
    }
    try:
        completed = subprocess.run(
            action.argv,
            input=json.dumps(payload, default=str),
            capture_output=True,
            text=True,
            timeout=action.timeout_s,
            cwd=action.cwd,
            env={**os.environ, **(action.env or {})},
        )
        record.update(exit_code=completed.returncode, stderr_tail=(completed.stderr or "")[-500:])
        failed = completed.returncode != 0
    except subprocess.TimeoutExpired:
        record.update(exit_code=None, error=f"timeout after {action.timeout_s}s")
        failed = True
    except OSError as exc:
        record.update(exit_code=None, error=str(exc))
        failed = True
    record["duration_ms"] = round((time.monotonic() - started) * 1000, 2)
    _append_journal(log_path, json.dumps(record, default=str) + "\n", max_bytes)
    record["failed"] = failed
    return record
