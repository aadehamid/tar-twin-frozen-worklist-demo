"""HTTP settings for bounded decisions. Chat credentials stay on their own path."""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import os
from pathlib import Path
import re
import shlex
from typing import Any

INPUT_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/decisions"


def _decision_settings(path: str) -> tuple[str, str]:
    """Read two literal settings as a pair. Never execute or merge a private file."""
    values = {}
    if path:
        try:
            for line in Path(path).expanduser().read_text(encoding="utf-8").splitlines():
                name, sep, raw = line.strip().removeprefix("export ").partition("=")
                name = name.strip()
                if name not in ("GEMINI_API_KEY", "DECISION_MODEL"):
                    continue
                if name in values or not sep:
                    return "", ""
                value, = shlex.split(raw, comments=True)
                values[name] = value
        except (OSError, ValueError, RuntimeError):
            return "", ""
    else:
        values = os.environ
    key = values.get("GEMINI_API_KEY", "").strip()
    model = values.get("DECISION_MODEL", "").strip()
    if not re.fullmatch(r"[\w.-]+", model, re.ASCII) or not re.fullmatch(r"[\w.-]+", key, re.ASCII):
        return "", ""
    return key, model


@dataclass
class AiClientConfig:
    api_key: str = field(default="", repr=False)
    decider_url: str = ""
    decider_model: str = ""
    reason_model: str = ""
    chat_url: str = ""
    decision_key: str = field(default="", repr=False)
    native: bool = False

    @classmethod
    def from_env(cls) -> "AiClientConfig":
        path = os.environ.get("DECISION_ENV_FILE", "").strip()
        native = bool(path or os.environ.get("DECISION_MODEL") or os.environ.get("GEMINI_API_KEY"))
        key, model = _decision_settings(path) if native else ("", os.environ.get("DECIDER_MODEL", "").strip())
        return cls(
            api_key=os.environ.get("DECIDER_API_KEY", "").strip(),
            decider_url=INPUT_ENDPOINT if native else os.environ.get("DECIDER_URL", "").strip(),
            decider_model=model,
            reason_model=os.environ.get("REASON_MODEL", "").strip(),
            chat_url=os.environ.get("DECIDER_CHAT_URL", "").strip(),
            decision_key=key,
            native=native,
        )

    @property
    def model_fingerprint(self) -> str:
        return hashlib.sha256(self.decider_model.encode("utf-8")).hexdigest()

    @property
    def decision_ready(self) -> bool:
        if self.native:
            return bool(self.decider_url == INPUT_ENDPOINT and self.decision_key and self.decider_model)
        return bool(self.api_key and self.decider_url and self.decider_model and self.decider_url != INPUT_ENDPOINT)

    def request(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Translate internal questions at the HTTP boundary. Do not mutate cache inputs."""
        if not self.decision_ready or payload.get("model") != self.decider_model:
            raise ValueError("Decision configuration does not match the requested model")
        headers = {"Content-Type": "application/json"}
        if not self.native:
            headers["Authorization"] = f"Bearer {self.api_key}"
            return {"url": self.decider_url, "headers": headers, "json": payload}
        questions = {}
        for name, question in payload["questions"].items():
            criteria = question["criteria"]
            if not 2 <= len(criteria) <= 255:
                raise ValueError("A bounded choice requires 2 to 255 options")
            questions[name] = {**question, "criteria": {k: v or k for k, v in criteria.items()}}
        headers["x-goog-api-key"] = self.decision_key
        body = {"model": self.decider_model, "input": payload["state"], "questions": questions}
        return {"url": INPUT_ENDPOINT, "headers": headers, "json": body}
