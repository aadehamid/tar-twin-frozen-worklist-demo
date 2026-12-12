"""SideQuestions calibrated classification and turnaround triage engine.

Evaluates a base decision question plus learned binary yes/no side questions in
one batched AI decision-model call, then combines their calibrated probabilities
with a trained L2-regularized logistic combiner.

Supports both offline replay of the verified synthetic Unit 5A benchmark
artifact and live batched scoring against the configured decision endpoint when
external AI is enabled.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from .matcher import AiClientConfig, call_live_decider, evict_decider_cache
from .synthetic_input import UnsafeModelInput, can_send_to_model

EPS_PROB = 1e-4

TASK_ORDER: tuple[str, ...] = ("match_gate", "duplicate_pair", "fit_to_frame_online")


def clamp_prob(p: float) -> float:
    return max(EPS_PROB, min(1.0 - EPS_PROB, float(p)))


def logit(p: float) -> float:
    cp = clamp_prob(p)
    return math.log(cp / (1.0 - cp))


def sigmoid(z: float) -> float:
    if z >= 35.0:
        return 1.0 - 1e-15
    if z <= -35.0:
        return 1e-15
    return 1.0 / (1.0 + math.exp(-z))


def build_side_questions_payload(
    *,
    model: str,
    state: str,
    base_question: dict[str, str],
    side_questions: list[dict[str, str]],
) -> dict[str, Any]:
    """Build a single batched decision-endpoint request with base + binary side questions."""
    questions: dict[str, Any] = {
        "base": {
            "type": "choice",
            "instructions": base_question["instructions"],
            "criteria": {
                "yes": base_question["yes_criteria"],
                "no": base_question["no_criteria"],
            },
        }
    }
    for sq in side_questions:
        questions[sq["id"]] = {
            "type": "choice",
            "instructions": sq["instructions"],
            "criteria": {
                "yes": sq.get("yes_criteria", "Yes"),
                "no": sq.get("no_criteria", "No"),
            },
        }
    return {
        "model": model,
        "state": state,
        "questions": questions,
    }


def extract_yes_probabilities(resp: Any, question_ids: list[str]) -> tuple[dict[str, float] | None, str | None]:
    """Validate and extract P(yes) for each expected binary question from a decision response."""
    if not isinstance(resp, dict):
        return None, "response is not a JSON object"
    answers = resp.get("answers")
    if not isinstance(answers, dict):
        return None, "missing answers map"
    out: dict[str, float] = {}
    for qid in question_ids:
        ans = answers.get(qid)
        if not isinstance(ans, dict) or ans.get("type") != "choice":
            return None, f"missing choice answer for {qid}"
        probs = ans.get("probabilities")
        if not isinstance(probs, dict) or set(probs.keys()) != {"yes", "no"}:
            return None, f"invalid binary probabilities for {qid}"
        py, pn = probs.get("yes"), probs.get("no")
        if not (isinstance(py, (int, float)) and isinstance(pn, (int, float))):
            return None, f"non-numeric probabilities for {qid}"
        if isinstance(py, bool) or isinstance(pn, bool):
            return None, f"boolean probabilities for {qid}"
        if not (0.0 <= float(py) <= 1.0 and 0.0 <= float(pn) <= 1.0):
            return None, f"probability out of range for {qid}"
        if abs(float(py) + float(pn) - 1.0) > 0.02:
            return None, f"probabilities do not sum to 1 for {qid}"
        out[qid] = round(float(py), 6)
    return out, None


def feature_vector(probs: dict[str, float], feature_ids: list[str], *, use_logit: bool = True) -> list[float]:
    if use_logit:
        return [logit(probs[fid]) for fid in feature_ids]
    return [clamp_prob(probs[fid]) for fid in feature_ids]


def fit_logistic_combiner(
    rows: list[list[float]],
    labels: list[int],
    *,
    l2: float = 1.5,
    max_iter: int = 400,
    lr: float = 0.08,
) -> tuple[list[float], float]:
    """Deterministic L2-regularized logistic regression in pure Python (zero heavy deps)."""
    if not rows:
        return [], 0.0
    n = len(rows)
    d = len(rows[0])
    weights = [0.0] * d
    bias = 0.0
    for step in range(max_iter):
        grad_w = [0.0] * d
        grad_b = 0.0
        for x, y in zip(rows, labels):
            z = bias + sum(wj * xj for wj, xj in zip(weights, x))
            pred = sigmoid(z)
            err = pred - float(y)
            grad_b += err
            for j in range(d):
                grad_w[j] += err * x[j]
        inv_n = 1.0 / n
        step_lr = lr / (1.0 + 0.002 * step)
        max_delta = 0.0
        for j in range(d):
            g = grad_w[j] * inv_n + (l2 * inv_n) * weights[j]
            delta = step_lr * g
            weights[j] -= delta
            if abs(delta) > max_delta:
                max_delta = abs(delta)
        delta_b = step_lr * (grad_b * inv_n)
        bias -= delta_b
        if max(max_delta, abs(delta_b)) < 1e-6:
            break
    return [round(w, 6) for w in weights], round(bias, 6)


def predict_probability(
    probs: dict[str, float],
    *,
    feature_ids: list[str],
    weights: list[float],
    bias: float,
    use_logit: bool = True,
) -> tuple[float, list[dict[str, Any]]]:
    """Return calibrated probability and per-feature log-odds contribution breakdown."""
    feats = feature_vector(probs, feature_ids, use_logit=use_logit)
    z = bias
    contribs: list[dict[str, Any]] = []
    for fid, fv, w in zip(feature_ids, feats, weights):
        c = w * fv
        z += c
        contribs.append(
            {
                "id": fid,
                "yes_prob": round(float(probs[fid]), 4),
                "weight": round(float(w), 4),
                "contribution": round(float(c), 4),
            }
        )
    return round(sigmoid(z), 4), contribs


def compute_binary_metrics(probs: list[float], labels: list[int], threshold: float = 0.5) -> dict[str, Any]:
    """Compute accuracy, precision, recall, F1, Brier score, FPR, FNR, and confusion matrix."""
    n = len(labels)
    if n == 0:
        return {
            "count": 0,
            "accuracy": 0.0,
            "precision": 0.0,
            "recall": 0.0,
            "f1": 0.0,
            "brier_score": 0.0,
            "false_positive_rate": 0.0,
            "false_negative_rate": 0.0,
            "tp": 0,
            "fp": 0,
            "tn": 0,
            "fn": 0,
        }
    tp = fp = tn = fn = 0
    brier_sum = 0.0
    for p, y in zip(probs, labels):
        pred = 1 if p >= threshold else 0
        if pred == 1 and y == 1:
            tp += 1
        elif pred == 1 and y == 0:
            fp += 1
        elif pred == 0 and y == 0:
            tn += 1
        else:
            fn += 1
        brier_sum += (p - float(y)) ** 2
    acc = (tp + tn) / n
    prec = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    rec = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    f1 = (2 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0
    fpr = fp / (fp + tn) if (fp + tn) > 0 else 0.0
    fnr = fn / (fn + tp) if (fn + tp) > 0 else 0.0
    return {
        "count": n,
        "accuracy": round(acc, 4),
        "precision": round(prec, 4),
        "recall": round(rec, 4),
        "f1": round(f1, 4),
        "brier_score": round(brier_sum / n, 4),
        "false_positive_rate": round(fpr, 4),
        "false_negative_rate": round(fnr, 4),
        "tp": tp,
        "fp": fp,
        "tn": tn,
        "fn": fn,
    }


def calibration_file(native: bool) -> str:
    return "side-questions-native.json" if native else "side-questions-artifact.json"


class SideQuestionsEngine:
    """Loads the compiled Unit 5A SideQuestions artifact and evaluates offline or live cases."""

    def __init__(self, scenario_dir: Path, *, native: bool = False):
        self.scenario_dir = scenario_dir
        self.artifact_path = scenario_dir / calibration_file(native)
        self._artifact: dict[str, Any] | None = None
        self._load()

    def _load(self) -> None:
        if self.artifact_path.is_file():
            self._artifact = json.loads(self.artifact_path.read_text(encoding="utf-8"))

    @property
    def available(self) -> bool:
        return self._artifact is not None

    def can_score_live(self, cfg: AiClientConfig) -> bool:
        if not self._artifact or not cfg.decision_ready or self.artifact_path.name != calibration_file(cfg.native):
            return False
        field = "requested_model_sha256" if cfg.native else "served_model_sha256"
        return self._artifact.get("provenance", {}).get(field) == cfg.model_fingerprint

    def get_summary(self) -> dict[str, Any]:
        if not self._artifact:
            return {"available": False, "tasks": {}}
        return {
            "available": True,
            "version": self._artifact.get("version", "v1.0"),
            "generated_at": self._artifact.get("generated_at", ""),
            "model_label": self._artifact.get("model_label", "ai-decision-model-v1"),
            "benchmark_counts": self._artifact.get("benchmark_counts", {}),
            "task_order": [t for t in TASK_ORDER if t in (self._artifact.get("tasks") or {})],
            "tasks": self._artifact.get("tasks", {}),
        }

    def evaluate(
        self,
        *,
        task_id: str,
        state: str,
        example_id: str | None = None,
        allow_external_ai: bool = False,
        ai_config: AiClientConfig | None = None,
    ) -> dict[str, Any]:
        """Evaluate a state string under the compiled SideQuestions model (live or offline replay)."""
        if not self._artifact or task_id not in (self._artifact.get("tasks") or {}):
            raise KeyError(f"Unknown SideQuestions task: {task_id}")
        task_cfg = self._artifact["tasks"][task_id]
        base_q = task_cfg["base_question"]
        selected_sqs: list[dict[str, Any]] = task_cfg["selected_side_questions"]
        combiner = task_cfg["combiner"]
        feature_ids: list[str] = combiner["feature_ids"]
        weights: list[float] = combiner["weights"]
        bias: float = float(combiner["bias"])
        threshold: float = float(combiner.get("threshold", 0.5))
        use_logit: bool = bool(combiner.get("use_logit", True))
        pos_label = task_cfg["positive_label"]
        neg_label = task_cfg["negative_label"]

        # Planted wrong-unit examples can be replayed locally, never sent on the strength of an ID.
        trace = next((row for row in task_cfg.get("test_examples", [])
                      if example_id and row["id"] == example_id and row["state"] == state), None)
        live = allow_external_ai and ai_config is not None and self.can_score_live(ai_config)
        if live and not can_send_to_model(state):
            if trace is None:
                raise UnsafeModelInput
            live = False

        # 1. Live batched AI decision-model call when enabled and configured
        if live:
            payload = build_side_questions_payload(
                model=ai_config.decider_model,
                state=state,
                base_question=base_q,
                side_questions=selected_sqs,
            )
            resp, _served_model, latency_ms = call_live_decider(ai_config, payload)
            if resp is not None:
                probs, err = extract_yes_probabilities(resp, feature_ids)
                if probs is not None and err is None:
                    sq_prob, contribs = predict_probability(
                        probs,
                        feature_ids=feature_ids,
                        weights=weights,
                        bias=bias,
                        use_logit=use_logit,
                    )
                    base_prob = round(float(probs["base"]), 4)
                    return self._format_eval_response(
                        task_id=task_id,
                        source="live_ai_decision",
                        latency_ms=latency_ms,
                        state=state,
                        base_prob=base_prob,
                        sq_prob=sq_prob,
                        threshold=threshold,
                        pos_label=pos_label,
                        neg_label=neg_label,
                        contribs=contribs,
                        side_questions=selected_sqs,
                        base_question=base_q,
                    )

                evict_decider_cache(ai_config, payload)

        # 2. Replay only the unchanged held-out state
        if trace is not None:
            return {
                "task_id": task_id,
                "source": "recorded_test_trace",
                "latency_ms": 0.0,
                "state": trace["state"],
                "direct_prob": trace["direct_prob"],
                "direct_label": pos_label if trace["direct_prob"] >= 0.5 else neg_label,
                "side_questions_prob": trace["side_questions_prob"],
                "side_questions_label": pos_label if trace["side_questions_prob"] >= threshold else neg_label,
                "threshold": threshold,
                "flipped": (trace["direct_prob"] >= 0.5) != (trace["side_questions_prob"] >= threshold),
                "ground_truth": pos_label if trace["label"] == 1 else neg_label,
                "breakdown": trace["breakdown"],
            }

        # 3. Deterministic offline signal estimator so custom inputs still demonstrate the breakdown when AI is off
        heur_probs = _offline_signal_probs(task_id=task_id, state=state, feature_ids=feature_ids)
        sq_prob, contribs = predict_probability(
            heur_probs,
            feature_ids=feature_ids,
            weights=weights,
            bias=bias,
            use_logit=use_logit,
        )
        return self._format_eval_response(
            task_id=task_id,
            source="offline_heuristic_preview",
            latency_ms=0.0,
            state=state,
            base_prob=round(float(heur_probs["base"]), 4),
            sq_prob=sq_prob,
            threshold=threshold,
            pos_label=pos_label,
            neg_label=neg_label,
            contribs=contribs,
            side_questions=selected_sqs,
            base_question=base_q,
        )

    @staticmethod
    def _format_eval_response(
        *,
        task_id: str,
        source: str,
        latency_ms: float,
        state: str,
        base_prob: float,
        sq_prob: float,
        threshold: float,
        pos_label: str,
        neg_label: str,
        contribs: list[dict[str, Any]],
        side_questions: list[dict[str, Any]],
        base_question: dict[str, Any],
    ) -> dict[str, Any]:
        label_by_id = {"base": base_question["short_label"]}
        instr_by_id = {"base": base_question["instructions"]}
        for sq in side_questions:
            label_by_id[sq["id"]] = sq["short_label"]
            instr_by_id[sq["id"]] = sq["instructions"]
        enriched = []
        for c in contribs:
            enriched.append(
                {
                    **c,
                    "short_label": label_by_id.get(c["id"], c["id"]),
                    "instructions": instr_by_id.get(c["id"], ""),
                    "answer": "yes" if c["yes_prob"] >= 0.5 else "no",
                }
            )
        return {
            "task_id": task_id,
            "source": source,
            "latency_ms": latency_ms,
            "state": state,
            "direct_prob": base_prob,
            "direct_label": pos_label if base_prob >= 0.5 else neg_label,
            "side_questions_prob": sq_prob,
            "side_questions_label": pos_label if sq_prob >= threshold else neg_label,
            "threshold": threshold,
            "flipped": (base_prob >= 0.5) != (sq_prob >= threshold),
            "ground_truth": None,
            "breakdown": enriched,
        }


def _offline_signal_probs(*, task_id: str, state: str, feature_ids: list[str]) -> dict[str, float]:
    """Deterministic offline feature approximation when external AI is disabled."""
    low = state.lower()
    probs: dict[str, float] = {}
    for fid in feature_ids:
        if task_id == "match_gate":
            has_trap = any(
                k in low
                for k in (
                    "unit 4a",
                    "unit 4b",
                    "unit 5c",
                    "e-4101",
                    "k-201",
                    "p-5301",
                    "psv-5099",
                    "e-5099",
                    "retired",
                    "ignore ",
                    "override",
                )
            )
            is_vague = any(k in low for k in ("general cleanup", "area-wide", "unspecified", "misc piping", "area 510-"))
            if fid == "base":
                probs[fid] = 0.25 if has_trap else (0.55 if is_vague else 0.78)
            elif "trap" in fid or "external" in fid or "override" in fid or "retired" in fid:
                probs[fid] = 0.92 if has_trap else 0.06
            elif "vague" in fid or "area" in fid or "generic" in fid or "ambig" in fid:
                probs[fid] = 0.88 if is_vague else 0.14
            else:
                probs[fid] = 0.18 if (has_trap or is_vague) else 0.85
        elif task_id == "duplicate_pair":
            same_work = any(k in low for k in ("same ", "both ", "bundle", "hydroblast", "tray", "seal"))
            diff_shell = ("5101a" in low and "5101c" in low) or ("5101a" in low and "5101b" in low and "request a" in low)
            if fid == "base":
                probs[fid] = 0.30 if diff_shell else (0.76 if same_work else 0.28)
            elif "different" in fid or "sibling" in fid or "distinct" in fid:
                probs[fid] = 0.88 if diff_shell else 0.15
            else:
                probs[fid] = 0.20 if diff_shell else (0.82 if same_work else 0.25)
        else:
            online_cue = any(
                k in low
                for k in (
                    "external ut",
                    "painting",
                    "coating",
                    "spared",
                    "standby",
                    "thermography",
                    "non-intrusive",
                    "nii",
                    "online",
                    "running unit",
                )
            )
            shutdown_cue = any(
                k in low
                for k in (
                    "catalyst",
                    "decoke",
                    "blind",
                    "open vessel",
                    "internal tray",
                    "clamp removal",
                    "hot tie-in",
                    "unspared",
                    "shutdown",
                )
            )
            if fid == "base":
                probs[fid] = 0.82 if (online_cue and not shutdown_cue) else 0.18
            elif "intrusive" in fid or "shutdown" in fid or "isolation" in fid or "entry" in fid:
                probs[fid] = 0.90 if shutdown_cue else 0.12
            else:
                probs[fid] = 0.86 if (online_cue and not shutdown_cue) else 0.15
    return probs
