"""Unit, determinism, factual-consistency, governance, and API tests for SideQuestions."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import math
import re
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[1]
IMPACTWEB_BACKEND = REPO_ROOT / "apps" / "impactweb" / "backend"
TWIN_BACKEND = REPO_ROOT / "apps" / "twin" / "backend"
for backend in (IMPACTWEB_BACKEND, TWIN_BACKEND):
    if str(backend) not in sys.path:
        sys.path.insert(0, str(backend))

from twin.app import create_app as create_twin_app  # noqa: E402
from twin.matcher import AiClientConfig  # noqa: E402
from twin.side_questions import (  # noqa: E402
    build_side_questions_payload,
    compute_binary_metrics,
    extract_yes_probabilities,
    fit_logistic_combiner,
    predict_probability,
)

SCENARIO_DIR = REPO_ROOT / "data" / "scenario"


def test_side_questions_payload_and_fail_closed_extraction() -> None:
    payload = build_side_questions_payload(
        model="ai-decision-model-v1",
        state="Request: Pull E-5101B middle bundle",
        base_question={"instructions": "Match?", "yes_criteria": "Yes", "no_criteria": "No"},
        side_questions=[
            {"id": "sq_1", "instructions": "Exact tag?", "yes_criteria": "Yes", "no_criteria": "No"},
            {"id": "sq_2", "instructions": "Wrong unit?", "yes_criteria": "Yes", "no_criteria": "No"},
        ],
    )
    assert set(payload["questions"].keys()) == {"base", "sq_1", "sq_2"}

    valid_resp = {
        "answers": {
            "base": {"type": "choice", "choice": "yes", "probabilities": {"yes": 0.9, "no": 0.1}},
            "sq_1": {"type": "choice", "choice": "yes", "probabilities": {"yes": 0.85, "no": 0.15}},
            "sq_2": {"type": "choice", "choice": "no", "probabilities": {"yes": 0.05, "no": 0.95}},
        }
    }
    probs, err = extract_yes_probabilities(valid_resp, ["base", "sq_1", "sq_2"])
    assert err is None and probs is not None
    assert probs["base"] == 0.9 and probs["sq_2"] == 0.05

    bad_resp = {
        "answers": {
            "base": {"type": "choice", "choice": "yes", "probabilities": {"yes": 0.9, "no": 0.9}},
        }
    }
    bad_probs, bad_err = extract_yes_probabilities(bad_resp, ["base"])
    assert bad_probs is None and bad_err is not None


def test_logistic_combiner_learns_separable_signal() -> None:
    rows = [[2.0, -2.0], [1.8, -1.5], [-2.0, 2.0], [-1.5, 1.8]]
    labels = [1, 1, 0, 0]
    weights, bias = fit_logistic_combiner(rows, labels, l2=0.5)
    assert weights[0] > 0 and weights[1] < 0

    p_pos, _ = predict_probability({"base": 0.9, "sq_trap": 0.1}, feature_ids=["base", "sq_trap"], weights=weights, bias=bias)
    p_neg, _ = predict_probability({"base": 0.1, "sq_trap": 0.9}, feature_ids=["base", "sq_trap"], weights=weights, bias=bias)
    assert p_pos > 0.8 and p_neg < 0.2

    m = compute_binary_metrics([p_pos, p_neg], [1, 0], threshold=0.5)
    assert m["accuracy"] == 1.0 and m["f1"] == 1.0


def test_binary_metrics_hand_computed_confusion_matrix() -> None:
    # Hand-computed ground truth: probs=[0.9, 0.7, 0.6, 0.2, 0.1], labels=[1, 1, 0, 1, 0] @ threshold=0.5
    # Predictions: [1, 1, 1, 0, 0] -> tp=2, fp=1, tn=1, fn=1
    # accuracy=3/5=0.6, precision=2/3=0.6667, recall=2/3=0.6667, f1=0.6667
    # fpr=1/2=0.5, fnr=1/3=0.3333, brier=(0.01+0.09+0.36+0.64+0.01)/5=0.222
    m = compute_binary_metrics([0.9, 0.7, 0.6, 0.2, 0.1], [1, 1, 0, 1, 0], threshold=0.5)
    assert m == {
        "count": 5,
        "accuracy": 0.6,
        "precision": 0.6667,
        "recall": 0.6667,
        "f1": 0.6667,
        "false_positive_rate": 0.5,
        "false_negative_rate": 0.3333,
        "brier_score": 0.222,
        "tp": 2,
        "fp": 1,
        "tn": 1,
        "fn": 1,
    }


def test_benchmark_byte_determinism_and_canonical_tag_consistency(tmp_path: Path, monkeypatch) -> None:
    spec = importlib.util.spec_from_file_location("gen_sq_bench", REPO_ROOT / "jobs" / "generate_side_questions_benchmark.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    out_tmp = tmp_path / "bench.json"
    monkeypatch.setattr(mod, "OUT_PATH", out_tmp)
    assert mod.main() == 0

    committed_bytes = (SCENARIO_DIR / "side-questions-benchmark.json").read_bytes()
    assert out_tmp.read_bytes() == committed_bytes, "side-questions-benchmark.json drifted from generator output"

    # Verify every 510-series primary & secondary tag exists in vendored upstream equipment-master.json
    # and every TR-510-XX lookback ID matches its canonical equipment tag in work-requests.json + answer-key.json.
    eq_path = REPO_ROOT / "data" / "upstream" / "unit5a-v1" / "plant" / "equipment-master.json"
    eq = json.loads(eq_path.read_text(encoding="utf-8"))
    valid_all_tags: set[str] = set()
    for sec in ("major_equipment", "psvs", "valves", "instruments", "inactive_or_external_tags"):
        for item in eq.get(sec, []):
            valid_all_tags.add(item["tag"])

    wrs = json.loads((SCENARIO_DIR / "work-requests.json").read_text(encoding="utf-8"))["work_requests"]
    truth_by_id = {
        row["request_id"]: row["true_tag"]
        for row in json.loads((SCENARIO_DIR / "answer-key.json").read_text(encoding="utf-8"))["rows"]
    }
    lookback_eq: dict[str, str] = {}
    for wr in wrs:
        tr_id = wr.get("lookback_temp_repair_id")
        if tr_id:
            true_tag = truth_by_id.get(wr["request_id"])
            if true_tag:
                lookback_eq[tr_id] = true_tag
            elif "E-5101C" in wr.get("title", ""):
                lookback_eq[tr_id] = "E-5101C"

    valid_family_stems = {
        tag[:-1] for tag in valid_all_tags if tag.endswith("A") and f"{tag[:-1]}B" in valid_all_tags
    }
    tr_re = re.compile(r"\bTR-510-\d{2}\b")
    bench = json.loads(committed_bytes.decode("utf-8"))
    tag_510_re = re.compile(
        r"\b(?:(?:PSV|AIC|HV|XV|LV|PV|PT|TT|FT|FI|LT|AT|AI)-5\d{3}|(?:KT|FL|[EPRCKDAH])-51\d{2}[A-Z]?)\b"
    )
    for task_id, task_data in bench["tasks"].items():
        for sp in ("train", "val", "test"):
            for ex in task_data["splits"][sp]:
                for tok in tag_510_re.findall(ex["state"]):
                    assert tok in valid_all_tags or tok in valid_family_stems, (
                        f"{task_id}/{ex['id']} references unknown Unit 5A tag {tok}"
                    )
                for tr_id in tr_re.findall(ex["state"]):
                    assert tr_id in lookback_eq, f"{task_id}/{ex['id']} references unknown lookback {tr_id}"
                    expected_eq = lookback_eq[tr_id]
                    assert expected_eq in ex["state"], (
                        f"{task_id}/{ex['id']} pairs {tr_id} without canonical equipment {expected_eq}"
                    )


@pytest.mark.parametrize("artifact", ["side-questions-artifact.json", "side-questions-native.json"])
def test_artifact_provenance_and_exact_metric_reconciliation(artifact: str) -> None:
    bench_bytes = (SCENARIO_DIR / "side-questions-benchmark.json").read_bytes()
    bench = json.loads(bench_bytes.decode("utf-8"))
    art = json.loads((SCENARIO_DIR / artifact).read_text(encoding="utf-8"))

    prov = art["provenance"]
    assert prov["benchmark_sha256"] == hashlib.sha256(bench_bytes).hexdigest()
    assert prov["endpoint_calls_executed"] == 360
    assert prov["test_traces_persisted"] == 120
    assert prov["test_traces_persisted"] == sum(len(t["test_examples"]) for t in art["tasks"].values())
    if artifact == "side-questions-native.json":
        assert prov["protocol"] == "input"
        assert prov["served_model_sha256"] is None
        assert prov["requested_model_sha256"] == "477abdda3321cbd461ea651a4be62a7657eabe6430b17824a4d4be56635b5396"
        assert prov["scores_sha256"] == "3a8ff9cf1f4ab6d88499c17c79781698fd0d86db0f1d367825cdf4494bdd021c"
    else:
        assert len(prov["served_model_sha256"]) == 64
        assert prov["served_model_sha256"] != hashlib.sha256(b"").hexdigest()

    def _independent_metrics(probs: list[float], labels: list[int], thresh: float) -> dict[str, float | int]:
        tp = sum(1 for p, y in zip(probs, labels) if p >= thresh and y == 1)
        fp = sum(1 for p, y in zip(probs, labels) if p >= thresh and y == 0)
        tn = sum(1 for p, y in zip(probs, labels) if p < thresh and y == 0)
        fn = sum(1 for p, y in zip(probs, labels) if p < thresh and y == 1)
        n = len(labels)
        prec = tp / (tp + fp) if (tp + fp) else 0.0
        rec = tp / (tp + fn) if (tp + fn) else 0.0
        f1 = (2 * prec * rec / (prec + rec)) if (prec + rec) else 0.0
        fpr = fp / (fp + tn) if (fp + tn) else 0.0
        fnr = fn / (fn + tp) if (fn + tp) else 0.0
        brier = sum((p - y) ** 2 for p, y in zip(probs, labels)) / n
        return {
            "count": n,
            "accuracy": round((tp + tn) / n, 4),
            "precision": round(prec, 4),
            "recall": round(rec, 4),
            "f1": round(f1, 4),
            "false_positive_rate": round(fpr, 4),
            "false_negative_rate": round(fnr, 4),
            "brier_score": round(brier, 4),
            "tp": tp,
            "fp": fp,
            "tn": tn,
            "fn": fn,
        }

    for task_id in ("match_gate", "duplicate_pair", "fit_to_frame_online"):
        splits = bench["tasks"][task_id]["splits"]
        assert len(splits["train"]) == 40 and len(splits["val"]) == 40 and len(splits["test"]) == 40
        ids = {ex["id"] for sp in ("train", "val", "test") for ex in splits[sp]}
        assert len(ids) == 120

        task_art = art["tasks"][task_id]
        traces = task_art["test_examples"]
        assert len(traces) == 40
        assert {t["id"]: (t["state"], t["label"]) for t in traces} == {
            x["id"]: (x["state"], x["label"]) for x in splits["test"]
        }
        comb = task_art["combiner"]
        bias = float(comb["bias"])
        thresh = float(comb["threshold"])

        # Recompute every trace probability and aggregate metrics independently of twin.side_questions helpers
        for tr in traces:
            z = bias + sum(float(b["contribution"]) for b in tr["breakdown"])
            recomputed = round(1.0 / (1.0 + math.exp(-z)), 4)
            assert abs(recomputed - float(tr["side_questions_prob"])) <= 0.001

        labels = [int(t["label"]) for t in traces]
        assert _independent_metrics([float(t["direct_prob"]) for t in traces], labels, 0.5) == task_art["test_metrics"]["direct"]
        assert _independent_metrics([float(t["side_questions_prob"]) for t in traces], labels, thresh) == task_art["test_metrics"]["side_questions"]


class _StubImpactWebClient:
    def __init__(self, allow_ai: bool | None = None, raise_err: bool = False):
        self.allow_ai = allow_ai
        self.raise_err = raise_err

    def get_exercise(self, exercise_id: str) -> dict:
        if self.raise_err:
            raise RuntimeError("IMPACT Web unreachable")
        out = {"id": exercise_id}
        if self.allow_ai is not None:
            out["allow_external_ai"] = self.allow_ai
        return out

    def list_memberships(self, exercise_id: str) -> list[dict]:
        return [
            {
                "user_id": "usr-planner",
                "email": "j.planner@demo.local",
                "full_name": "J. Planner",
                "role": "planner",
                "exercise_id": exercise_id,
            }
        ]


def test_side_questions_api_fail_closed_governance_and_live_mock(monkeypatch) -> None:
    import twin.side_questions as sq_mod

    for key in ("TWIN_PLANNING_AI_ONLY", "IMPACTWEB_URL", "NEO4J_URI", "PPC_OBSERVABLE_API_URL",
                "WORLD_BUNDLE_DIR", "WORLD_BUNDLE_URL"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("JWT_SECRET", "jwt-sq-test")
    monkeypatch.setenv("DEMO_OPEN_ACCESS", "false")
    from impactweb.auth import issue_jwt

    auth_hdr = {"Authorization": f"Bearer {issue_jwt('usr-planner', 'j.planner@demo.local', 'jwt-sq-test')}"}
    live_calls: list[dict] = []

    def _spy_live(cfg, payload):
        live_calls.append(payload)
        qids = list(payload["questions"].keys())
        answers = {
            qid: {"type": "choice", "choice": "yes", "probabilities": {"yes": 0.91, "no": 0.09}}
            for qid in qids
        }
        return {"answers": answers}, "mock-model", 180.5

    monkeypatch.setattr(sq_mod, "call_live_decider", _spy_live)
    monkeypatch.setattr(
        AiClientConfig,
        "from_env",
        classmethod(lambda cls: cls(api_key="test-key", decider_url="https://ai.example.invalid/decisions", decider_model="mock")),
    )

    sample_body = {
        "exercise_id": "EX-PLAN-01",
        "task_id": "duplicate_pair",
        "state": "Request A (Fixed Equipment, E-5101B): Pull bundle.\nRequest B (Inspection, E-5101B): Open shell and clean tubes.",
        "use_live_ai": True,
    }

    # 1. A standalone member belongs only to EX-DEMO, where no exercise grants live AI.
    tc_none = TestClient(create_twin_app(scenario_dir=SCENARIO_DIR, shapes_path=REPO_ROOT / "specs" / "shapes.ttl", auth_mode="local"))
    denied = tc_none.post("/api/v1/matching/side-questions/evaluate", json=sample_body, headers=auth_hdr)
    assert denied.status_code == 403
    assert denied.json()["detail"] == "Not a member of exercise EX-PLAN-01"
    assert not live_calls
    for exercise_id in ("EX-PLAN-01", "EX-DEMO"):
        summary = tc_none.get("/api/v1/matching/side-questions", params={"exercise_id": exercise_id})
        assert summary.json()["exercise_allow_external_ai"] is False
    r_none = tc_none.post(
        "/api/v1/matching/side-questions/evaluate", json={**sample_body, "exercise_id": "EX-DEMO"}, headers=auth_hdr,
    )
    assert r_none.status_code == 200 and r_none.json()["source"] == "offline_heuristic_preview"
    assert len(live_calls) == 0

    # 2. Fail closed when exercise explicitly disallows external AI
    tc_off = TestClient(
        create_twin_app(
            scenario_dir=SCENARIO_DIR,
            shapes_path=REPO_ROOT / "specs" / "shapes.ttl",
            impactweb_client=_StubImpactWebClient(allow_ai=False),  # type: ignore[arg-type]
            auth_mode="local",
        )
    )
    assert tc_off.get("/api/v1/matching/side-questions?exercise_id=EX-PLAN-01").json()["exercise_allow_external_ai"] is False
    r_off = tc_off.post("/api/v1/matching/side-questions/evaluate", json=sample_body, headers=auth_hdr)
    assert r_off.status_code == 200 and r_off.json()["source"] == "offline_heuristic_preview"
    assert len(live_calls) == 0

    # 3. Fail closed when exercise lookup raises an error
    tc_err = TestClient(
        create_twin_app(
            scenario_dir=SCENARIO_DIR,
            shapes_path=REPO_ROOT / "specs" / "shapes.ttl",
            impactweb_client=_StubImpactWebClient(raise_err=True),  # type: ignore[arg-type]
            auth_mode="local",
        )
    )
    assert tc_err.get("/api/v1/matching/side-questions?exercise_id=EX-MISSING").json()["exercise_allow_external_ai"] is False
    r_err = tc_err.post("/api/v1/matching/side-questions/evaluate", json=sample_body, headers=auth_hdr)
    assert r_err.status_code == 200 and r_err.json()["source"] == "offline_heuristic_preview"
    assert len(live_calls) == 0

    # 4. Allowed ONLY when exercise explicitly sets allow_external_ai=True
    tc_on = TestClient(
        create_twin_app(
            scenario_dir=SCENARIO_DIR,
            shapes_path=REPO_ROOT / "specs" / "shapes.ttl",
            impactweb_client=_StubImpactWebClient(allow_ai=True),  # type: ignore[arg-type]
            auth_mode="local",
        )
    )
    artifact = tc_on.app.state.side_questions_engine._artifact
    artifact["provenance"]["served_model_sha256"] = hashlib.sha256(b"mock").hexdigest()
    sum_on = tc_on.get("/api/v1/matching/side-questions?exercise_id=EX-DEMO").json()
    assert sum_on["exercise_allow_external_ai"] is True
    r_live = tc_on.post("/api/v1/matching/side-questions/evaluate", json=sample_body, headers=auth_hdr)
    assert r_live.status_code == 200 and r_live.json()["source"] == "live_ai_decision"
    assert r_live.json()["latency_ms"] == 180.5
    assert len(live_calls) == 1

    # 5. Offline recorded test-trace replay when use_live_ai=False
    first_ex = sum_on["tasks"]["match_gate"]["test_examples"][0]
    r_rep = tc_on.post(
        "/api/v1/matching/side-questions/evaluate",
        json={
            "exercise_id": "EX-DEMO",
            "task_id": "match_gate",
            "state": first_ex["state"],
            "example_id": first_ex["id"],
            "use_live_ai": False,
        },
    )
    assert r_rep.status_code == 200 and r_rep.json()["source"] == "recorded_test_trace"
    assert len(live_calls) == 1
