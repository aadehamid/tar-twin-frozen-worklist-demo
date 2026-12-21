"""Persisted, thread-safe Relate Question Log with fail-closed synthetic redaction."""

from __future__ import annotations

from collections import OrderedDict
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from threading import Lock
import time
from typing import Any
import uuid

from twin.synthetic_input import require_synthetic_input

logger = logging.getLogger(__name__)

DEFAULT_QUESTION_LOG_DIR = Path("/var/lib/twin/question_log")
BLOCKED_PLACEHOLDER = "[blocked: non-synthetic input]"
BLOCKED_REASON = "non-synthetic input"
MAX_TURN_MAP_SIZE = 2048

ALLOWED_ROUTES: frozenset[str] = frozenset({"table", "cypher", "tool", "topic", "graph_query"})
ALLOWED_MODES: frozenset[str] = frozenset({"live", "cached", "local", "fallback", "clarified", "refused"})

_WRITE_CYPHER = """
MERGE (u:User {key: $p.user_key})
ON CREATE SET u.id = $p.user_id, u.email = $p.user_email, u.full_name = $p.user_name
WITH u
FOREACH (_ IN CASE WHEN $p.update_user THEN [1] ELSE [] END |
  SET u.id = $p.user_id, u.email = $p.user_email, u.full_name = $p.user_name
)
WITH u
CREATE (q:Question {
  id: $p.id,
  asked_at: $p.asked_at,
  exercise_id: $p.exercise_id,
  view: $p.view,
  panel: $p.panel,
  as_of_month: $p.as_of_month,
  shift: $p.shift,
  budget_usd: $p.budget_usd,
  route: $p.route,
  mode: $p.mode,
  row_count: $p.row_count,
  latency_ms: $p.latency_ms,
  rejected_reason: $p.rejected_reason,
  question_text: $p.question_text
})
MERGE (u)-[:ASKED]->(q)
WITH q
FOREACH (_ IN CASE WHEN $p.tag IS NOT NULL AND $p.tag <> "" THEN [1] ELSE [] END |
  MERGE (eq:Equipment {tag: $p.tag})
  MERGE (q)-[:ABOUT_TAG]->(eq)
)
WITH q
OPTIONAL MATCH (prev:Question {id: $p.prev_id})
FOREACH (_ IN CASE WHEN $p.prev_id IS NOT NULL AND $p.prev_id <> "" AND prev IS NOT NULL THEN [1] ELSE [] END |
  MERGE (q)-[:FOLLOWS]->(prev)
);
"""

_READ_CYPHER = """
MATCH (u:User)-[:ASKED]->(q:Question)
WHERE ($p.exercise_id IS NULL OR q.exercise_id = $p.exercise_id)
  AND ($p.view IS NULL OR q.view = $p.view)
  AND ($p.user IS NULL OR u.id = $p.user OR toLower(u.email) = toLower($p.user))
OPTIONAL MATCH (q)-[:ABOUT_TAG]->(eq:Equipment)
OPTIONAL MATCH (q)-[:FOLLOWS]->(prev:Question)
RETURN q.id AS id,
       q.asked_at AS asked_at,
       q.exercise_id AS exercise_id,
       q.view AS view,
       q.panel AS panel,
       q.as_of_month AS as_of_month,
       q.shift AS shift,
       q.budget_usd AS budget_usd,
       q.route AS route,
       q.mode AS mode,
       q.row_count AS row_count,
       q.latency_ms AS latency_ms,
       q.rejected_reason AS rejected_reason,
       q.question_text AS question_text,
       u.id AS user_id,
       u.email AS user_email,
       u.full_name AS user_name,
       eq.tag AS tag,
       prev.id AS follows_id
ORDER BY q.asked_at DESC
LIMIT $limit;
"""


def resolve_question_log_dir(explicit: Path | None = None) -> Path:
    """Resolve the Question Log store path from explicit argument, env var, or default."""
    if explicit is not None:
        return Path(explicit)
    raw = os.environ.get("TWIN_QUESTION_LOG_DIR", "").strip()
    if raw:
        return Path(raw)
    return DEFAULT_QUESTION_LOG_DIR


def normalize_mode(mode: str | None) -> str:
    """Map raw mode values into the allowed Question Log mode vocabulary."""
    raw = (mode or "").strip().lower()
    if raw in ALLOWED_MODES:
        return raw
    if raw in {"declined", "blocked", "rejected", "error", "unsupported", "denied"}:
        return "refused"
    if raw == "clarify":
        return "clarified"
    if raw == "external_ai":
        return "live"
    if raw == "local_deterministic":
        return "local"
    return "local"


def normalize_route(route: str | None) -> str:
    """Map raw route values into the allowed Question Log route vocabulary."""
    raw = (route or "").strip().lower()
    if raw in ALLOWED_ROUTES:
        return raw
    return "topic"


def classify_planning_mode(
    *,
    explanation: str | None,
    decision: str | None,
    has_facts: bool,
    has_tables: bool,
    has_clarifications: bool,
) -> str:
    """Classify an Ask the Twin response into the allowed mode vocabulary.

    Responses with no facts, no tables, and no clarifications are refusals.
    """
    if explanation == "refused":
        return "refused"
    if has_clarifications:
        return "clarified"
    if not has_facts and not has_tables:
        return "refused"
    if explanation == "clarified":
        return "clarified"
    if explanation in {"live", "cached", "fallback"}:
        return explanation
    if decision in {"live", "cached", "fallback", "refused"}:
        return decision
    return "local"


def redact_metadata_field(
    value: str | None,
    *,
    is_synthetic: bool,
    default: str | None = None,
) -> str | None:
    """Redact unsafe metadata text before persisting it to the Question Log."""
    raw = (value or "").strip()
    if not raw:
        return default
    if not is_synthetic:
        return BLOCKED_PLACEHOLDER
    return raw


def redact_question_and_reason(
    question_text: str,
    rejected_reason: str | None,
    *,
    question_is_synthetic: bool,
    reason_is_synthetic: bool = True,
) -> tuple[str, str | None]:
    """Redact blocked non-synthetic input and any unsafe rejection text before persistence."""
    if not question_is_synthetic:
        return BLOCKED_PLACEHOLDER, BLOCKED_REASON
    safe_reason = rejected_reason
    if safe_reason is not None and not reason_is_synthetic:
        safe_reason = BLOCKED_REASON
    return question_text, safe_reason


def _is_synthetic_safe(text: str | None) -> bool:
    """Run the synthetic-input guard unconditionally and fail closed on any exception."""
    if not text:
        return True
    try:
        require_synthetic_input(text)
    except Exception:  # noqa: BLE001 - Any filter error must fail closed and redact.
        return False
    return True


def _relate_env() -> dict[str, str]:
    env = dict(os.environ)
    env["RELATE_TELEMETRY"] = "0"
    return env


def _parse_jsonl(stdout: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line in stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        obj = json.loads(line)
        if isinstance(obj, dict) and not ("rows" in obj and "elapsedMs" in obj and len(obj) <= 3):
            rows.append(obj)
    return rows


class QuestionLog:
    """Thread-safe Relate-backed append and admin read log for Twin questions."""

    def __init__(self, db_dir: Path | None = None) -> None:
        self.db_dir = resolve_question_log_dir(db_dir)
        self._lock = Lock()
        self._turn_to_question_id: OrderedDict[tuple[str, str, str], str] = OrderedDict()

    def _relate_bin(self) -> str | None:
        found = shutil.which("relate")
        if not found:
            logger.warning("Question Log unavailable: relate CLI not found on PATH.")
            return None
        return found

    def _run_relate(
        self,
        cypher: str,
        payload: dict[str, Any],
        *,
        read_only: bool,
        extra_params: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str] | None:
        relate_bin = self._relate_bin()
        if relate_bin is None:
            return None
        tmp_path: Path | None = None
        try:
            if not read_only:
                self.db_dir.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="w", suffix=".json", prefix="twin-qlog-", delete=False, encoding="utf-8"
            ) as fh:
                tmp_path = Path(fh.name)
                json.dump(payload, fh, ensure_ascii=False)
            cmd = [
                relate_bin,
                "query",
                "--database",
                str(self.db_dir),
                "--fetch-params",
                f"p={tmp_path}",
                "--timeout",
                "5s",
                "--no-agent-mode",
                "--mode",
                "jsonl",
            ]
            if read_only:
                cmd.extend(["--read-only", "--max-rows", "500"])
            if extra_params:
                for key, val in extra_params.items():
                    cmd.extend(["--param", f"{key}={val}"])
            max_attempts = 1 if read_only else 5
            proc: subprocess.CompletedProcess[str] | None = None
            for attempt in range(1, max_attempts + 1):
                proc = subprocess.run(
                    cmd,
                    input=cypher,
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=8,
                    env=_relate_env(),
                )
                if proc.returncode != 5 or attempt == max_attempts:
                    break
                time.sleep(0.1 * attempt)
            if proc is None:
                return None
            if proc.returncode != 0:
                logger.warning(
                    "Question Log Relate query failed (exit %s): %s",
                    proc.returncode,
                    (proc.stderr or proc.stdout).strip()[:300],
                )
                return None
            return proc
        except Exception as exc:  # noqa: BLE001 - Logging must never break request handling.
            logger.warning("Question Log operation failed safely: %s", type(exc).__name__)
            return None
        finally:
            if tmp_path is not None:
                tmp_path.unlink(missing_ok=True)

    def record(
        self,
        *,
        exercise_id: str,
        view: str,
        panel: str | None,
        as_of_month: str | None,
        shift: int | None,
        budget_usd: int | None,
        route: str,
        mode: str,
        row_count: int,
        latency_ms: int,
        rejected_reason: str | None,
        question_text: str,
        user_id: str,
        user_email: str,
        user_name: str,
        tag: str | None = None,
        prev_turn_token: str | None = None,
        new_turn_token: str | None = None,
        follows_question_id: str | None = None,
    ) -> str | None:
        """Append one Question node and its relationships, redacting non-synthetic input unconditionally."""
        # Always run synthetic check on every persisted string field before touching disk.
        q_ok = _is_synthetic_safe(question_text)
        r_ok = _is_synthetic_safe(rejected_reason) if rejected_reason else True
        safe_question, safe_reason = redact_question_and_reason(
            question_text,
            rejected_reason,
            question_is_synthetic=q_ok,
            reason_is_synthetic=r_ok,
        )
        ex_raw = str(exercise_id) if exercise_id is not None else None
        ex_ok = _is_synthetic_safe(ex_raw)
        safe_exercise_id = redact_metadata_field(ex_raw, is_synthetic=ex_ok, default="EX-DEMO") or "EX-DEMO"

        view_raw = str(view) if view is not None else None
        safe_view = redact_metadata_field(view_raw, is_synthetic=_is_synthetic_safe(view_raw), default="plot") or "plot"

        panel_raw = str(panel) if panel is not None else None
        safe_panel = redact_metadata_field(panel_raw, is_synthetic=_is_synthetic_safe(panel_raw), default=None)

        month_raw = str(as_of_month) if as_of_month is not None else None
        safe_month = redact_metadata_field(month_raw, is_synthetic=_is_synthetic_safe(month_raw), default=None)

        uid_raw = str(user_id) if user_id is not None else None
        uid_ok = _is_synthetic_safe(uid_raw)
        uid_clean = (uid_raw or "").strip()
        safe_user_id = redact_metadata_field(uid_raw, is_synthetic=uid_ok, default="guest") or "guest"

        email_raw = str(user_email) if user_email is not None else None
        email_ok = _is_synthetic_safe(email_raw)
        safe_user_email = redact_metadata_field(email_raw, is_synthetic=email_ok, default="guest@local") or "guest@local"

        name_raw = str(user_name) if user_name is not None else None
        name_ok = _is_synthetic_safe(name_raw)
        safe_user_name = redact_metadata_field(name_raw, is_synthetic=name_ok, default="Guest") or "Guest"

        is_identified = bool(uid_ok and uid_clean and safe_user_id != "guest")
        if is_identified:
            user_key = f"id:{safe_user_id}"
            update_user = bool(email_ok and name_ok)
        else:
            prefix = "redacted" if not uid_ok else "guest"
            user_key = f"{prefix}:{safe_user_email.lower()}:{safe_user_name.lower()}"
            update_user = False

        tag_raw = (str(tag) if tag is not None else "").strip() or None
        clean_tag = tag_raw if (tag_raw is not None and _is_synthetic_safe(tag_raw)) else None

        safe_route = normalize_route(route)
        safe_mode = normalize_mode(mode)
        qid = f"q-{uuid.uuid4().hex}"
        asked_at = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        scope_ok = ex_ok and email_ok
        scope_key = (safe_user_email.lower(), safe_exercise_id)

        with self._lock:
            prev_id = follows_question_id
            if not prev_id and prev_turn_token and scope_ok:
                prev_id = self._turn_to_question_id.get((scope_key[0], scope_key[1], prev_turn_token))
            payload = {
                "id": qid,
                "asked_at": asked_at,
                "exercise_id": safe_exercise_id,
                "view": safe_view,
                "panel": safe_panel,
                "as_of_month": safe_month,
                "shift": int(shift) if shift is not None else None,
                "budget_usd": int(budget_usd) if budget_usd is not None else None,
                "route": safe_route,
                "mode": safe_mode,
                "row_count": max(0, int(row_count)),
                "latency_ms": max(0, int(latency_ms)),
                "rejected_reason": safe_reason,
                "question_text": safe_question,
                "user_key": user_key,
                "update_user": update_user,
                "user_id": safe_user_id,
                "user_email": safe_user_email,
                "user_name": safe_user_name,
                "tag": clean_tag,
                "prev_id": prev_id,
            }
            try:
                proc = self._run_relate(_WRITE_CYPHER, payload, read_only=False)
            except Exception as exc:  # noqa: BLE001 - Logging must never break request handling.
                logger.warning("Question Log write failed safely: %s", type(exc).__name__)
                return None
            if proc is None:
                return None
            if new_turn_token and scope_ok:
                while len(self._turn_to_question_id) >= MAX_TURN_MAP_SIZE:
                    self._turn_to_question_id.popitem(last=False)
                self._turn_to_question_id[(scope_key[0], scope_key[1], new_turn_token)] = qid
            return qid

    def list_questions(
        self,
        *,
        exercise_id: str | None = None,
        view: str | None = None,
        user: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """Read logged questions in strict read-only mode with optional filters."""
        capped_limit = max(1, min(int(limit), 500))
        with self._lock:
            if not self.db_dir.is_dir():
                return []
            try:
                if not any(self.db_dir.iterdir()):
                    return []
            except OSError as exc:
                logger.warning("Question Log directory unreadable: %s", type(exc).__name__)
                return []
            payload = {
                "exercise_id": exercise_id.strip() if exercise_id and exercise_id.strip() else None,
                "view": view.strip() if view and view.strip() else None,
                "user": user.strip() if user and user.strip() else None,
            }
            proc = self._run_relate(
                _READ_CYPHER,
                payload,
                read_only=True,
                extra_params={"limit": str(capped_limit)},
            )
            if proc is None:
                return []
            try:
                return _parse_jsonl(proc.stdout)
            except ValueError as exc:
                logger.warning("Question Log JSONL parse failed: %s", exc)
                return []
