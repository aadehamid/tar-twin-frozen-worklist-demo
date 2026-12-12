"""HTTP settings for bounded decisions. Chat credentials stay on their own path."""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import os
from pathlib import Path
import re
import shlex
from typing import Any

# Pin the exact decision endpoint, including the API version and path.
# A typo or a redirect to a chat provider must never receive this key.
INPUT_ENDPOINT_SHA256 = "dc4c282bb5bce4d1199e37e512c52cff0c06201a8d9b6737d6938b86644c822d"


INPUT_HEADER_SHA256 = "92d0f52683f3d9fee9944d9a1712ad1f78909bb88ae10ec702a7149c8d75edd9"


def _pinned(url: str) -> bool:
    return hashlib.sha256(url.encode("utf-8")).hexdigest() == INPUT_ENDPOINT_SHA256


def _decision_settings(path: str) -> tuple[str, str]:
    """Read two literal settings as a pair. Never execute or merge a private file."""
    values = {}
    key_field = "DECISION_API_KEY"
    if path:
        key_field = os.environ.get("DECISION_KEY_FIELD", "").strip() or key_field
        if key_field == "DECIDER_API_KEY" or not re.fullmatch(r"[A-Z][A-Z0-9_]*_API_KEY", key_field):
            return "", ""
        try:
            for line in Path(path).expanduser().read_text(encoding="utf-8").splitlines():
                name, sep, raw = line.strip().removeprefix("export ").partition("=")
                name = name.strip()
                if name not in (key_field, "DECISION_MODEL"):
                    continue
                if name in values or not sep:
                    return "", ""
                value, = shlex.split(raw, comments=True)
                values[name] = value
        except (OSError, ValueError, RuntimeError):
            return "", ""
    else:
        values = os.environ
    key = values.get(key_field, "").strip()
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
    decision_header: str = ""

    @classmethod
    def from_env(cls) -> "AiClientConfig":
        path = os.environ.get("DECISION_ENV_FILE", "").strip()
        endpoint = os.environ.get("DECISION_ENDPOINT", "").strip()
        native = bool(path or endpoint or os.environ.get("DECISION_MODEL") or os.environ.get("DECISION_API_KEY"))
        key, model = _decision_settings(path) if native else ("", os.environ.get("DECIDER_MODEL", "").strip())
        return cls(
            api_key=os.environ.get("DECIDER_API_KEY", "").strip(),
            decider_url=endpoint if native else os.environ.get("DECIDER_URL", "").strip(),
            decider_model=model,
            reason_model=os.environ.get("REASON_MODEL", "").strip(),
            chat_url=os.environ.get("DECIDER_CHAT_URL", "").strip(),
            decision_key=key,
            native=native,
            decision_header=os.environ.get("DECISION_KEY_HEADER", "").strip().lower(),
        )

    @property
    def model_fingerprint(self) -> str:
        return hashlib.sha256(self.decider_model.encode("utf-8")).hexdigest()

    @property
    def decision_ready(self) -> bool:
        if self.native:
            valid_header = hashlib.sha256(self.decision_header.encode()).hexdigest() == INPUT_HEADER_SHA256
            return bool(valid_header and _pinned(self.decider_url) and self.decision_key and self.decider_model)
        return bool(self.api_key and self.decider_url and self.decider_model and not _pinned(self.decider_url))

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
        headers[self.decision_header] = self.decision_key
        body = {"model": self.decider_model, "input": payload["state"], "questions": questions}
        return {"url": self.decider_url, "headers": headers, "json": body}
