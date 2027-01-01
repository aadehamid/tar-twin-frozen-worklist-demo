"""Unit 5A Digital Twin FastAPI service (plant graph, sync, matching, clusters, cut line)."""

from __future__ import annotations

from contextlib import asynccontextmanager
import hmac
import json
import os
from pathlib import Path
import time
from typing import Any, Literal

import httpx
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from twin.observable import EvidenceUnavailable, MONTH_PATTERN
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from twin.asset_context import (
    build_asset_context,
    build_equipment_adjacency,
    compute_equipment_knock_on_impact,
    list_temporary_repairs,
)
from twin.analyst import Threads, investigate
from twin.analyst_sources import Evidence
from twin.auth import live_ai_access, resolve_authenticated_member
from twin.planning_answers import DEFAULTS, answer
from twin.planning_evidence import Brief, PlanningQuestion, manager_brief, pack_brief, scope_brief, shift_brief, shift_section
from twin.scope_comparison import ComparisonRequest, InvalidSelection, compare_scope
from twin.clients import CmmsClient, ImpactWebClient
from twin.discovery_risk import DiscoveryCasePayload, DiscoveryRiskEngine
from twin.execution_handback import (
    ControlOfWorkClient,
    HandbackAcceptPayload,
    HandbackEvidencePayload,
    HandbackRevokePayload,
    detect_shadow_scope,
)
from twin.explorer import (
    STARTER_PROMPTS,
    explain_graph_view,
    generate_adhoc_cypher,
    run_explore_query,
)
from twin.graph_store import MemoryPlantStore
from twin.isolation_engineering import (
    EngineeringAssessRequest,
    WorkTypeKey,
    evaluate_engineering_assessment,
    verify_positive_isolation,
)
from twin.job_packs_erp import (
    ContractorReviewPayload,
    CreateRevisionPayload,
    ErpClient,
    JobPackRegistry,
    RevisionConflictError,
    ScopeEditPayload,
)
from twin.matcher import AiClientConfig, chat_ready
from twin.lifecycle_ledgers import build_lifecycle_ledgers
from twin.plant_loader import build_plant_graph
from twin.question_log import QuestionLog, classify_planning_mode, normalize_mode
from twin.schedule_simops import CutLineOptimizeRequest, P6ScheduleClient, optimize_schedule_cutline
from twin.side_questions import SideQuestionsEngine
from twin.synthetic_input import UnsafeModelInput
from twin.sync import SyncEngine
from twin.telemetry_iow import OtHistorianClient, VALID_MONTH_LABELS
from twin.world_bundle import from_environment
from twin.upstream_paths import (
    load_supporting_documents_index,
    resolve_dexpi_svg_dir,
    resolve_dexpi_xml_dir,
    resolve_supporting_document_path,
)


class ExploreQueryPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    exercise_id: str = "EX-DEMO"
    query: str = Field(min_length=2, max_length=500)
    allow_external_ai: bool = False


class LocalLoginPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=200)
    password: str = Field(min_length=1, max_length=200)


class ReviewDecisionPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["accept", "reject", "pick_another"]
    tag: str | None = None
    reason: str = Field(default="", max_length=1000)


class ClusterValidationPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["confirm", "reject", "reset"]
    note: str = Field(default="", max_length=500)


class CutLineEvaluatePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    exercise_id: str = "EX-DEMO"
    budget_usd: int = Field(ge=0)
    as_of_month: str = Field(default="T-0", pattern=MONTH_PATTERN)
    budget_mode: Literal["usd", "hours"] = "usd"
    hours_target: int | None = Field(default=None, ge=0)
    force_include_ids: list[str] = Field(default_factory=list)
    force_exclude_ids: list[str] = Field(default_factory=list)
    save_name: str | None = None
    saved_by: str = ""


class RaiseFromTwinPayload(BaseModel):
    """Browser payload for delegated write-through (docs/design.md section 5.8).

    Extra fields such as on_behalf_of, raised_by, or raised_via are forbidden (422);
    caller identity comes strictly from the verified session.
    """

    model_config = ConfigDict(extra="forbid")

    exercise_id: str = "EX-DEMO"
    request_id: str | None = None
    change_type: Literal["add", "delete", "change"] = "add"
    mandatory: bool = False
    schedule_impact_days: float = Field(strict=True, allow_inf_nan=False)
    risk_if_not_done: str = Field(default="", max_length=2000)
    hours_delta: int = Field(strict=True, ge=-2_147_483_648, le=2_147_483_647)
    cost_delta_usd: int = Field(strict=True, ge=-2_147_483_648, le=2_147_483_647)
    title: str = Field(min_length=3, max_length=240)
    equipment_text: str | None = None
    category: str | None = None
    driver: Literal["inspection", "reliability", "regulatory", "capital", "operations"] | None = "operations"
    source_group: Literal["fixed_equipment", "rotating", "inspection", "operations", "projects", "instrumentation"] | None = "operations"
    area: str | None = None
    evidence: str = Field(default="", max_length=2000)
    reason: str = Field(min_length=3, max_length=4000)

    @model_validator(mode="after")
    def check_added_work(self):
        # A change or deletion can return time and money. New work needs a positive labor estimate.
        if self.change_type == "add" and (
            self.hours_delta <= 0 or self.cost_delta_usd < 0 or self.schedule_impact_days < 0
        ):
            raise ValueError("New work needs positive hours and nonnegative cost and schedule impact")
        return self


class AdhocCypherPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    exercise_id: str = Field(default="EX-DEMO", min_length=1, max_length=80)
    question: str = Field(min_length=3, max_length=400)
    allow_external_ai: bool = False
    allow_local_fallback: bool = False

    @field_validator("exercise_id", mode="before")
    @classmethod
    def _strip_exercise_id(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.strip()
        return value


class GraphExplainPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    exercise_id: str = "EX-DEMO"
    mode: Literal[
        "equipment_neighborhood",
        "work_request_chain",
        "envelope_subgraph",
        "pid_sheet_context",
        "adhoc_cypher",
    ] = "equipment_neighborhood"
    target_id: str = Field(min_length=1, max_length=120)
    origin_view: str = Field(default="graph", max_length=40)
    node_count: int = Field(default=0, ge=0)
    edge_count: int = Field(default=0, ge=0)
    use_ai: bool = False


class SideQuestionsEvalPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    exercise_id: str = "EX-DEMO"
    task_id: Literal["match_gate", "duplicate_pair", "fit_to_frame_online"] = "match_gate"
    state: str = Field(min_length=5, max_length=2400)
    example_id: str | None = None
    use_live_ai: bool = False


def _planning_config(*, has_world: bool) -> AiClientConfig | None:
    # Questions, follow-ups and extracts can all contain private observations.
    return None if has_world else AiClientConfig.from_env()


def create_app(
    *,
    scenario_dir: Path | None = None,
    shapes_path: Path | None = None,
    neo4j_uri: str | None = None,
    neo4j_user: str | None = None,
    neo4j_password: str | None = None,
    impactweb_url: str | None = None,
    twin_sync_token: str | None = None,
    twin_raise_token: str | None = None,
    auth_mode: str | None = None,
    jwt_secret: str | None = None,
    edge_auth_secret: str | None = None,
    impactweb_client: ImpactWebClient | None = None,
    cmms_client: CmmsClient | None = None,
    frontend_dist_dir: Path | None = None,
    wave_b_db_path: Path | None = None,
    question_log_dir: Path | None = None,
) -> FastAPI:
    repo_root = Path(__file__).resolve().parents[4]
    scen_dir = scenario_dir or Path(os.environ.get("SCENARIO_DIR", str(repo_root / "data" / "scenario")))
    sh_path = shapes_path or Path(os.environ.get("SHAPES_PATH", str(repo_root / "specs" / "shapes.ttl")))
    n_uri = neo4j_uri or os.environ.get("NEO4J_URI", "")
    n_user = neo4j_user or os.environ.get("NEO4J_USER", "neo4j")
    n_pass = neo4j_password or os.environ.get("NEO4J_PASSWORD", "")
    iw_url = impactweb_url or os.environ.get("IMPACTWEB_URL", "")
    raise_tok = twin_raise_token or os.environ.get("TWIN_RAISE_TOKEN", "")
    mode = auth_mode or os.environ.get("AUTH_MODE", "local")
    j_secret = jwt_secret if jwt_secret is not None else os.environ.get("JWT_SECRET", "")
    e_secret = edge_auth_secret or os.environ.get("EDGE_AUTH_SECRET", "")
    open_access_raw = os.environ.get("DEMO_OPEN_ACCESS", "false").strip().lower() in {"1", "true", "yes"}
    live_url = os.environ.get("PPC_OBSERVABLE_API_URL") or None
    dist_dir = frontend_dist_dir or (Path(__file__).resolve().parent / "frontend")

    # A world bundle that fails a check stops the start, so nobody sees a second Unit 5A.
    world_mode, world = from_environment(os.environ)
    requires_membership = bool(live_url or world_mode == "live")
    # Neither the workshop default nor the Compose and laptop examples identify a live service.
    demo_sync = "demo-twin-sync-token"
    sync_tok = (twin_sync_token or os.environ.get("TWIN_SYNC_TOKEN", demo_sync)).strip()
    if requires_membership and sync_tok in {"", demo_sync, "local-dev-twin-sync-token", "change-me-local-sync-token"}:
        if iw_url and (impactweb_client is None or cmms_client is None):
            raise ValueError("Set a dedicated TWIN_SYNC_TOKEN on the Twin and IMPACT Web for live PPC reads")
        sync_tok = ""
    effective_open_access = bool(mode == "local" and open_access_raw and not requires_membership)

    # A schedule belongs to this application, issue and role. Only the plant and
    # exercise state can be shared with a database across restarts.
    schedule_store = MemoryPlantStore(shapes_path=sh_path)
    plant_graph = None
    if resolve_dexpi_xml_dir(scen_dir).is_dir():
        plant_graph = build_plant_graph(scen_dir)
        schedule_store.load_plant_graph(plant_graph)
    # Report the checked static topology, independent of any role-specific or persisted plan.
    plant_counts = schedule_store.summary()
    store = schedule_store
    if n_uri:
        from twin.neo4j_store import Neo4jPlantStore

        store = Neo4jPlantStore(uri=n_uri, user=n_user, password=n_pass, shapes_path=sh_path)
        store.ensure_constraints()
        if not store.guard_ready():
            store.install_shacl_guard()
        if plant_graph is not None and store.needs_plant_reload(plant_graph):
            store.load_plant_graph(plant_graph)

    iw_cli = impactweb_client
    cmms_cli = cmms_client
    if iw_cli is None and iw_url:
        iw_cli = ImpactWebClient(base_url=iw_url, sync_token=sync_tok, raise_token=raise_tok)
    if cmms_cli is None and iw_url:
        cmms_cli = CmmsClient(base_url=iw_url, sync_token=sync_tok)

    equipment_adjacency = build_equipment_adjacency(scen_dir)

    external_config = _planning_config(has_world=world is not None)
    planning_ai = external_config or AiClientConfig()
    # A local rehearsal can reserve the two configured endpoints for signed-in
    # planning answers without also enabling live calls in the public labs.
    planning_only = world is not None or os.environ.get("TWIN_PLANNING_AI_ONLY", "").lower() == "true"
    sync_engine = SyncEngine(
        plant_store=store,
        scenario_dir=scen_dir,
        asset_keys=plant_graph["tag_to_key"] if plant_graph is not None else None,
        impactweb_client=iw_cli,
        cmms_client=cmms_cli,
        ai_config=AiClientConfig() if planning_only else planning_ai,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if live_url:
            with httpx.Client() as pool:
                for client in (ot_client, erp_client, schedule_client):
                    client._http_client = pool
                yield
        else:
            yield

    app = FastAPI(title="Unit 5A Turnaround Digital Twin API", version="0.3.0", lifespan=lifespan)

    @app.exception_handler(UnsafeModelInput)
    async def blocked_model_input(_request: Request, _exc: UnsafeModelInput):
        return JSONResponse(
            status_code=422, headers={"Cache-Control": "no-store"},
            content={"detail": "The Twin could not verify this text. Use only synthetic Pearland Unit 5A data."},
        )

    @app.exception_handler(EvidenceUnavailable)
    async def unavailable(_request: Request, exc: EvidenceUnavailable):
        return JSONResponse(status_code=503, content={"detail": str(exc)}, headers={"Cache-Control": "no-store"})

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.state.store = store
    # The process-wide analytical cache must never join two app configurations.
    app.state.evidence_namespace = object()
    app.state.sync_engine = sync_engine
    app.state.scenario_dir = scen_dir
    question_log = QuestionLog(db_dir=question_log_dir)
    app.state.question_log = question_log
    sq_engine = SideQuestionsEngine(scen_dir, native=sync_engine.ai_config.native)
    app.state.side_questions_engine = sq_engine

    candidate_data_dir = scen_dir.parent
    if not (candidate_data_dir / "upstream" / "unit5a-v2").is_dir():
        candidate_data_dir = Path(__file__).resolve().parents[4] / "data"
    observable = dict(
        data_dir=candidate_data_dir,
        live_ppc_url=live_url, world=world, world_mode=world_mode,
        ppc_session_token=os.environ.get("PPC_SESSION_TOKEN") or None,
        ppc_role=os.environ.get("PPC_ROLE", "Planner"),
    )
    ot_client = OtHistorianClient(**observable)
    app.state.ot_client = sync_engine.ot = ot_client
    erp_client = ErpClient(**observable)
    app.state.erp_client = erp_client
    sync_engine.ppc = erp_client
    raw_wave_b_db = str(wave_b_db_path) if wave_b_db_path is not None else os.environ.get("TWIN_WAVE_B_DB", "").strip()
    resolved_wave_b_db = Path(raw_wave_b_db) if raw_wave_b_db else None
    job_pack_registry = JobPackRegistry(
        data_dir=candidate_data_dir,
        plant_store=store,
        erp_client=erp_client,
        state_db_path=resolved_wave_b_db,
        baseline_pipeline_factory=sync_engine._ensure_pipeline,
    )
    app.state.job_pack_registry = job_pack_registry
    discovery_engine = DiscoveryRiskEngine(
        data_dir=candidate_data_dir,
        plant_store=store,
        ot_client=ot_client,
        erp_client=erp_client,
        state_db_path=resolved_wave_b_db,
    )
    app.state.discovery_engine = discovery_engine
    schedule_client = P6ScheduleClient(**observable)
    app.state.schedule_client = schedule_client
    app.state.schedule_4_2_error = None
    if not schedule_client.live:
        try:
            schedule = schedule_client.graph_schedule()
            if schedule is not None:
                schedule_store.project_schedule_4_2(schedule)
        except Exception as exc:
            app.state.schedule_4_2_error = type(exc).__name__
    cow_client = ControlOfWorkClient(
        data_dir=candidate_data_dir, source=erp_client,
        plant_store=store,
        state_db_path=resolved_wave_b_db,
    )
    app.state.cow_client = cow_client
    sync_engine.attach_handback_client(cow_client)

    def private_response(response: Response) -> None:
        # The same URL can return a different history after a role or bundle change.
        response.headers["Cache-Control"] = "private, no-store"

    api = APIRouter(dependencies=[Depends(private_response)] if world or requires_membership else [])

    def require_live_member(request: Request, exercise_id: str = "EX-DEMO"):
        if requires_membership:
            _resolve_wave_b_member(request, exercise_id)

    # Local workshop pages can still open without a login. A live PPC token
    # belongs to the configured service and can never authenticate visitors.
    # The exercise in a URL is checked here. Requests carrying their exercise
    # in a body use the same membership check on that field inside the handler.
    exercise_reads = APIRouter(dependencies=[Depends(require_live_member)] if requires_membership else [])

    @api.get("/api/v1/utils/health-check/")
    def health_check() -> bool:
        return True

    @api.get("/api/v1/world-bundle")
    def world_bundle_info() -> dict:
        """Say which PPC bundle this instance has checked. It names versions only."""
        return {
            "mode": world_mode,
            "bundle_version": world.bundle_version if world else None,
            "world_version": world.world_version if world else None,
        }

    @api.get("/api/v1/auth/mode")
    def auth_mode_info() -> dict:
        ai_cfg = sync_engine.ai_config
        return {
            "auth_mode": mode,
            "impactweb_connected": iw_cli is not None,
            "ai_configured": ai_cfg.decision_ready or chat_ready(ai_cfg),
            "demo_open_access": effective_open_access,
            "requires_membership": requires_membership,
        }

    @api.get("/api/v1/auth/me")
    def auth_me(request: Request, exercise_id: str = Query(default="EX-DEMO")) -> dict:
        member = resolve_authenticated_member(
            request,
            exercise_id=exercise_id,
            auth_mode=mode,
            jwt_secret=j_secret,
            edge_auth_secret=e_secret,
            impactweb_client=iw_cli,
            demo_open_access=effective_open_access,
        )
        return {
            "user_id": member.user_id,
            "email": member.email,
            "full_name": member.full_name,
            "role": member.role,
            "effective_role": member.effective_role,
            "is_admin": member.is_admin,
            "act_as_role": member.act_as_role,
            "exercise_id": member.exercise_id,
        }

    @api.post("/api/v1/auth/login")
    def auth_login(body: LocalLoginPayload) -> dict:
        if mode != "local":
            raise HTTPException(status_code=403, detail="Password login is disabled in exe auth mode")
        if iw_cli is None:
            raise HTTPException(status_code=503, detail="IMPACT Web identity authority is not connected")
        result = iw_cli.login_user(body.email, body.password)
        if result is None:
            raise HTTPException(status_code=401, detail="Invalid email or password")
        return result

    @api.get("/api/v1/scenario/config")
    def get_scenario_config() -> dict:
        cfg_path = scen_dir / "scenario-config.json"
        if not cfg_path.is_file():
            raise HTTPException(status_code=404, detail="scenario-config.json not found")
        return json.loads(cfg_path.read_text(encoding="utf-8"))

    @exercise_reads.get("/api/v1/process-basis")
    def get_process_basis(as_of_month: str = Query("T-0", pattern=MONTH_PATTERN)) -> dict:
        return ot_client.process_basis(as_of_month)

    def _load_documents_index() -> list[dict]:
        return load_supporting_documents_index(scen_dir)

    @api.get("/api/v1/documents")
    def list_documents(
        tag: str | None = Query(default=None),
        request_id: str | None = Query(default=None),
        doc_type: str | None = Query(default=None),
    ) -> list[dict]:
        docs = _load_documents_index()
        if tag:
            t_up = tag.strip().upper()
            docs = [d for d in docs if t_up in {x.upper() for x in d.get("equipment_tags", [])}]
        if request_id:
            r_up = request_id.strip().upper()
            docs = [d for d in docs if r_up in {x.upper() for x in d.get("work_request_ids", [])}]
        if doc_type:
            dt = doc_type.strip().lower()
            docs = [d for d in docs if str(d.get("doc_type", "")).lower() == dt]
        return docs

    @api.get("/api/v1/documents/{filename}")
    def get_document_file(filename: str, archive: bool = Query(False)):
        if "/" in filename or "\\" in filename or ".." in filename:
            raise HTTPException(status_code=400, detail="Invalid document filename")
        docs = _load_documents_index()
        entry = next((d for d in docs if d.get("filename") == filename), None)
        if entry is None:
            raise HTTPException(status_code=404, detail=f"Document {filename} not found")
        archived = entry.get("archive_only") is True
        if archived and not archive:
            raise HTTPException(status_code=410, detail="Historical document. Use the archive download in Documents.")
        target = resolve_supporting_document_path(scen_dir, filename)
        if target is None or not target.is_file():
            raise HTTPException(status_code=404, detail=f"Document {filename} missing on disk")
        ext = target.suffix.lower()
        media_map = {
            ".pdf": ("application/pdf", "inline"),
            ".eml": ("text/plain; charset=utf-8", "inline"),
            ".txt": ("text/plain; charset=utf-8", "inline"),
            ".md": ("text/markdown; charset=utf-8", "inline"),
            ".csv": ("text/csv; charset=utf-8", "inline"),
            ".vtt": ("text/vtt; charset=utf-8", "inline"),
            ".json": ("application/json; charset=utf-8", "inline"),
            ".html": ("text/html; charset=utf-8", "inline"),
            ".htm": ("text/html; charset=utf-8", "inline"),
            ".docx": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", "attachment"),
            ".pptx": ("application/vnd.openxmlformats-officedocument.presentationml.presentation", "attachment"),
            ".xlsx": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "attachment"),
        }
        media, disposition = media_map.get(ext, ("application/octet-stream", "attachment"))
        safe_disp_name = target.name.replace('"', "").replace("\r", "").replace("\n", "")
        if archived:
            disposition = "attachment"
            safe_disp_name = "archive-unit5a-v1-" + safe_disp_name
        headers = {
            "Content-Disposition": f'{disposition}; filename="{safe_disp_name}"',
            "X-Content-Type-Options": "nosniff",
        }
        if ext in {".html", ".htm"}:
            headers["Content-Security-Policy"] = "sandbox"
        return FileResponse(target, media_type=media, headers=headers)

    # --- Plant Graph Endpoints (Phase 3) ---

    @api.get("/api/v1/plant/active-tags")
    def list_active_tags() -> list[dict]:
        pipeline = sync_engine._ensure_pipeline()
        out = []
        for tag in sorted(pipeline.active_u5a_tags):
            row = pipeline.cmms_by_tag.get(tag, {})
            out.append(
                {
                    "tag": tag,
                    "description": row.get("description", ""),
                    "equipment_class": row.get("equipment_class", ""),
                    "area": row.get("area", ""),
                    "sheet": row.get("sheet", ""),
                }
            )
        return out

    @api.get("/api/v1/plant/summary")
    def plant_summary() -> dict:
        return plant_counts

    @api.get("/api/v1/plant/equipment")
    def list_equipment() -> list[dict]:
        return store.list_equipment()

    @api.get("/api/v1/plant/equipment/{tag}")
    def get_equipment(tag: str) -> dict:
        eq = store.get_equipment(tag)
        if eq is None:
            raise HTTPException(status_code=404, detail=f"Equipment {tag} not found")
        return eq

    @exercise_reads.get("/api/v1/plant/equipment/{tag}/impact")
    def get_equipment_impact(tag: str, exercise_id: str = Query(default="EX-DEMO")) -> dict:
        eq = store.get_equipment(tag)
        if eq is None:
            raise HTTPException(status_code=404, detail=f"Equipment {tag} not found")
        scope_items = sync_engine.list_scope_items(exercise_id)
        clusters = sync_engine.clusters_and_duplicates(exercise_id)
        return compute_equipment_knock_on_impact(
            tag=tag,
            equipment_detail=eq,
            envelopes=store.list_envelopes(),
            scope_items=scope_items,
            clusters_payload=clusters,
            adjacency=equipment_adjacency,
        )

    @exercise_reads.get("/api/v1/plant/equipment/{tag}/context")
    def get_equipment_context(tag: str, exercise_id: str = Query(default="EX-DEMO"),
                              as_of_month: str = Query("T-0", pattern=MONTH_PATTERN)) -> dict:
        eq = store.get_equipment(tag)
        if eq is None:
            raise HTTPException(status_code=404, detail=f"Equipment {tag} not found")
        scope_items = sync_engine.list_scope_items(exercise_id) if as_of_month == "T-0" else None
        return build_asset_context(
            operating=ot_client.get_iow_drift(as_of_month=as_of_month, equipment_tag=tag),
            erp=erp_client.sections("erp", as_of_month),
            tag=tag,
            equipment_detail=eq,
            scope_items=scope_items,
        )

    @api.get("/api/v1/plant/observations")
    def planning_dates() -> list[dict]:
        """Publish the exercise clock even before login. It includes no evidence or role data."""
        return [{"label": month, "at": ot_client.observation_date(month)[0]} for month in VALID_MONTH_LABELS]

    @exercise_reads.get("/api/v1/plant/temporary-repairs")
    def get_temporary_repairs(exercise_id: str = Query(default="EX-DEMO"), q: str = Query(default=""),
                              as_of_month: str = Query("T-0", pattern=MONTH_PATTERN)) -> list[dict]:
        scope_items = sync_engine.list_scope_items(exercise_id) if as_of_month == "T-0" else None
        return list_temporary_repairs(scope_items, q=q, records=erp_client.sections("erp", as_of_month)["review_records"],
                                      equipment=store.list_equipment())

    @api.get("/api/v1/plant/plot-plan")
    def get_plot_plan() -> dict:
        return store.plot_plan()

    @api.get("/api/v1/plant/sheets")
    def list_sheets() -> list[dict]:
        return store.list_sheets()

    @api.get("/api/v1/plant/sheets/{sheet_no}.svg")
    def get_sheet_svg(sheet_no: str):
        safe = Path(sheet_no).name
        svg_path = resolve_dexpi_svg_dir(scen_dir) / f"{safe}.svg"
        if not svg_path.is_file():
            raise HTTPException(status_code=404, detail=f"P&ID sheet {safe} SVG not found")
        return FileResponse(svg_path, media_type="image/svg+xml")

    @api.get("/api/v1/plant/envelopes")
    def list_envelopes() -> list[dict]:
        return store.list_envelopes()

    @api.get("/api/v1/plant/envelopes/{env_id}")
    def get_envelope(env_id: str) -> dict:
        env = store.get_envelope(env_id)
        if env is None:
            raise HTTPException(status_code=404, detail=f"Isolation envelope {env_id} not found")
        return env

    @exercise_reads.get("/api/v1/plant/snapshot")
    def get_snapshot() -> dict:
        return store.export_snapshot()

    @exercise_reads.get("/api/v1/graph/export.cypher", response_class=PlainTextResponse)
    def export_cypher(
        exercise_id: str = Query(default="EX-DEMO"),
        event_id: str | None = Query(default=None),
    ) -> str:
        if event_id is not None and event_id != "TAR-5A-2028":
            raise HTTPException(status_code=404, detail=f"Unknown event_id {event_id}")
        if not store.has_exercise(exercise_id):
            raise HTTPException(status_code=404, detail=f"Unknown exercise_id {exercise_id}")
        if schedule_store is not store:
            nodes, rels = sync_engine.scope_graph(exercise_id)
            return schedule_store.export_cypher(exercise_id, nodes, rels)
        return store.export_cypher(exercise_id=exercise_id)

    # --- Sync, Matching, Clusters, and Cut Line Endpoints (Phase 4 & Phase 8) ---

    @api.get("/api/v1/exercises")
    def list_exercises() -> list[dict]:
        if iw_cli is not None:
            try:
                exercises = iw_cli.list_exercises()
                if world is not None:
                    return [{**ex, "allow_external_ai": False} for ex in exercises]
                return exercises
            except Exception as exc:
                raise HTTPException(status_code=502, detail=f"Failed to list exercises from IMPACT Web: {exc}") from exc
        return [
            {
                "id": "EX-DEMO",
                "name": "TAR-5A-2028 Scripted Demo",
                "mode": "demo",
                "starting_fixture": "seeded",
                "clock_step": "candidate_list",
                "twin_write_through": False,
                "allow_external_ai": world is None,
                "epoch": 1,
                "frozen": False,
                "freeze_id": None,
            }
        ]

    _SIGN_IN_FOR_AI_NOTE = (
        "Sign in as an administrator to use live AI in open-demo mode. "
        "In private exercises, signed-in Issued Accounts can use live AI without admin privileges. "
        "Showing local deterministic behavior instead."
    )
    _GRAPH_QUERY_SIGN_IN_NOTE = (
        "Sign in as an administrator to use live AI for Graph Query in open-demo mode. "
        "In private exercises, signed-in Issued Accounts can run live Graph Query without admin privileges."
    )

    @api.post("/api/v1/sync")
    def trigger_sync(
        request: Request,
        exercise_id: str = Query(default="EX-DEMO"),
        use_ai: bool = Query(default=False),
        live_ai: bool = Query(default=False),
        expected_epoch: int | None = Query(default=None),
    ) -> dict:
        hdr = request.headers.get("Authorization", "")
        is_sync_token = (
            hdr.startswith("Bearer ")
            and bool(sync_tok)
            and hmac.compare_digest(hdr[len("Bearer ") :].strip(), sync_tok)
        )
        member = None
        if not is_sync_token and requires_membership:
            member = _resolve_wave_b_member(request, exercise_id)
        if iw_cli is not None:
            try:
                live_ex = iw_cli.get_exercise(exercise_id)
            except Exception as exc:
                raise HTTPException(status_code=502, detail=f"Failed to verify exercise metadata before sync: {exc}") from exc
            if live_ex.get("mode") == "planning" and not is_sync_token:
                member = member or resolve_authenticated_member(
                    request,
                    exercise_id=exercise_id,
                    auth_mode=mode,
                    jwt_secret=j_secret,
                    edge_auth_secret=e_secret,
                    impactweb_client=iw_cli,
                    demo_open_access=effective_open_access,
                )
                if member.effective_role not in {"admin_all", "facilitator", "ta_manager", "planner"}:
                    raise HTTPException(
                        status_code=403,
                        detail="Only facilitator, TAR manager, or planner roles may run sync now in planning mode",
                    )
        sync_live_ai = live_ai and external_config is not None
        sync_access: str | None = None
        if live_ai and not is_sync_token:
            if member is None:
                member = resolve_authenticated_member(
                    request,
                    exercise_id=exercise_id,
                    auth_mode=mode,
                    jwt_secret=j_secret,
                    edge_auth_secret=e_secret,
                    impactweb_client=iw_cli,
                    demo_open_access=effective_open_access,
                )
            sync_cfg = sync_engine.ai_config
            sync_access = live_ai_access(
                configured=sync_cfg.decision_ready,
                exercise_allows_ai=_resolve_external_ai_allowed(exercise_id, True),
                open_access=effective_open_access,
                is_admin=member.is_admin,
            )
            sync_live_ai = sync_access == "available"
        try:
            result = sync_engine.sync_exercise(
                exercise_id=exercise_id,
                use_ai=use_ai,
                live_ai=sync_live_ai,
                expected_epoch=expected_epoch,
            )
        except RuntimeError as exc:
            if "stale sync epoch" in str(exc).lower():
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            raise HTTPException(status_code=502, detail=f"Sync failed: {exc}") from exc
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Sync failed: {exc}") from exc
        if sync_access is not None:
            result["live_access"] = sync_access
            if sync_access == "sign_in":
                result["access_note"] = _SIGN_IN_FOR_AI_NOTE
        return result

    @exercise_reads.get("/api/v1/scope-items")
    def list_scope_items(exercise_id: str = Query(default="EX-DEMO")) -> list[dict]:
        return sync_engine.list_scope_items(exercise_id)

    @exercise_reads.get("/api/v1/scope-items/{request_id}")
    def get_scope_item(request_id: str, exercise_id: str = Query(default="EX-DEMO")) -> dict:
        it = sync_engine.get_scope_item(exercise_id, request_id)
        if it is None:
            raise HTTPException(status_code=404, detail=f"Scope item {request_id} not found")
        return it

    @exercise_reads.get("/api/v1/matching/summary")
    def matching_summary(exercise_id: str = Query(default="EX-DEMO")) -> dict:
        return sync_engine.matching_summary(exercise_id)

    @exercise_reads.get("/api/v1/matching/review-queue")
    def matching_review_queue(exercise_id: str = Query(default="EX-DEMO")) -> list[dict]:
        return sync_engine.review_queue(exercise_id)

    @api.post("/api/v1/matching/review/{request_id}")
    def matching_review_decide(
        request_id: str,
        body: ReviewDecisionPayload,
        request: Request,
        exercise_id: str = Query(default="EX-DEMO"),
    ) -> dict:
        member = resolve_authenticated_member(
            request,
            exercise_id=exercise_id,
            auth_mode=mode,
            jwt_secret=j_secret,
            edge_auth_secret=e_secret,
            impactweb_client=iw_cli,
            demo_open_access=effective_open_access,
        )
        if member.effective_role not in {"admin_all", "planner", "ta_manager"}:
            raise HTTPException(
                status_code=403,
                detail="Only planner or TAR manager roles may accept or reject equipment matches",
            )
        epoch_hdr = request.headers.get("X-Exercise-Epoch")
        expected_epoch: int | None = None
        if epoch_hdr is not None and epoch_hdr.strip():
            try:
                expected_epoch = int(epoch_hdr.strip())
            except ValueError as exc:
                raise HTTPException(status_code=422, detail="X-Exercise-Epoch must be an integer") from exc
        try:
            return sync_engine.decide_review(
                exercise_id=exercise_id,
                request_id=request_id,
                action=body.action,
                reviewer=member.full_name,
                reason=body.reason,
                tag=body.tag,
                expected_epoch=expected_epoch,
            )
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @exercise_reads.get("/api/v1/matching/featured-walkthrough")
    def matching_featured_walkthrough(
        request: Request,
        exercise_id: str = Query(default="EX-DEMO"),
    ) -> dict:
        if mode == "exe":
            resolve_authenticated_member(
                request,
                exercise_id=exercise_id,
                auth_mode=mode,
                jwt_secret=j_secret,
                edge_auth_secret=e_secret,
                impactweb_client=iw_cli,
            )
        return sync_engine.featured_walkthrough(exercise_id)

    @exercise_reads.get("/api/v1/matching/lab/step/{request_id}")
    def matching_lab_step(request_id: str, exercise_id: str = Query(default="EX-DEMO")) -> dict:
        try:
            return sync_engine.matching_lab_step(exercise_id, request_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @exercise_reads.get("/api/v1/matching/lab/compare")
    def matching_lab_compare(
        request: Request,
        exercise_id: str = Query(default="EX-DEMO"),
        live_ai: bool = Query(default=False),
    ) -> dict:
        if live_ai or mode == "exe":
            member = resolve_authenticated_member(
                request,
                exercise_id=exercise_id,
                auth_mode=mode,
                jwt_secret=j_secret,
                edge_auth_secret=e_secret,
                impactweb_client=iw_cli,
                demo_open_access=effective_open_access,
            )
        if live_ai:
            ex_allowed = _resolve_external_ai_allowed(exercise_id, True)
            if not ex_allowed:
                raise HTTPException(status_code=403, detail="This exercise has not authorized live comparison.")
            access = live_ai_access(
                configured=sync_engine.ai_config.decision_ready,
                exercise_allows_ai=ex_allowed,
                open_access=effective_open_access,
                is_admin=member.is_admin,
            )
            if access == "sign_in":
                raise HTTPException(
                    status_code=403,
                    detail="Sign in as an administrator to run live comparison in open-demo mode.",
                )
            if access == "off":
                raise HTTPException(status_code=503, detail="Live comparison requires a configured decision service.")
        return sync_engine.matching_lab_compare(exercise_id, live_ai=live_ai)

    def _resolve_external_ai_allowed(exercise_id: str, requested: bool) -> bool:
        """Fail closed: allow external AI only when exercise policy is successfully read and explicitly permits it."""
        if external_config is None or not requested or iw_cli is None:
            return False
        try:
            ex_meta = iw_cli.get_exercise(exercise_id)
            return bool(isinstance(ex_meta, dict) and ex_meta.get("allow_external_ai") is True)
        except Exception:
            return False

    @exercise_reads.get("/api/v1/matching/side-questions")
    def matching_side_questions(
        exercise_id: str = Query(default="EX-DEMO"),
    ) -> dict:
        ai_cfg = sync_engine.ai_config
        data = sq_engine.get_summary()
        data["live_ai_configured"] = sq_engine.can_score_live(ai_cfg)
        data["exercise_allow_external_ai"] = _resolve_external_ai_allowed(exercise_id, True)
        return data

    def _check_live_ai(
        request: Request,
        *,
        exercise_id: str,
        requested: bool,
        configured: bool,
        require_auth: bool = False,
    ) -> str | None:
        # Local fallback answers can contain exercise records even with AI off.
        if not requires_membership and not require_auth and not requested:
            return None
        ex_allowed = _resolve_external_ai_allowed(exercise_id, True) if requested else False
        if requires_membership:
            is_admin = _resolve_wave_b_member(request, exercise_id).is_admin
        elif require_auth or not effective_open_access or (configured and ex_allowed):
            member = resolve_authenticated_member(
                request,
                exercise_id=exercise_id,
                auth_mode=mode,
                jwt_secret=j_secret,
                edge_auth_secret=e_secret,
                impactweb_client=iw_cli,
                demo_open_access=effective_open_access,
            )
            is_admin = member.is_admin
        else:
            is_admin = False
        if not requested:
            return None
        return live_ai_access(
            configured=configured,
            exercise_allows_ai=ex_allowed,
            open_access=effective_open_access,
            is_admin=is_admin,
        )

    @api.post("/api/v1/matching/side-questions/evaluate")
    def matching_side_questions_evaluate(
        body: SideQuestionsEvalPayload,
        request: Request,
    ) -> dict:
        ai_cfg = sync_engine.ai_config
        access = _check_live_ai(
            request,
            exercise_id=body.exercise_id,
            requested=body.use_live_ai,
            configured=sq_engine.can_score_live(ai_cfg),
            require_auth=(mode == "exe"),
        )
        try:
            result = sq_engine.evaluate(
                task_id=body.task_id,
                state=body.state,
                example_id=body.example_id,
                allow_external_ai=(body.use_live_ai and access == "available"),
                ai_config=ai_cfg,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if access is not None:
            result["live_access"] = access
            if access == "sign_in":
                result["access_note"] = _SIGN_IN_FOR_AI_NOTE
        return result

    @exercise_reads.get("/api/v1/clusters")
    def get_clusters(exercise_id: str = Query(default="EX-DEMO")) -> dict:
        return sync_engine.clusters_and_duplicates(exercise_id)

    @api.post("/api/v1/clusters/{cluster_id}/validate")
    def validate_cluster(
        cluster_id: str,
        body: ClusterValidationPayload,
        request: Request,
        exercise_id: str = Query(default="EX-DEMO"),
    ) -> dict:
        member = resolve_authenticated_member(
            request,
            exercise_id=exercise_id,
            auth_mode=mode,
            jwt_secret=j_secret,
            edge_auth_secret=e_secret,
            impactweb_client=iw_cli,
            demo_open_access=effective_open_access,
        )
        if member.effective_role not in {"admin_all", "planner", "ta_manager"}:
            raise HTTPException(
                status_code=403,
                detail="Only planner or TAR manager roles may confirm or reject candidate shared-setup bundles",
            )
        epoch_hdr = request.headers.get("X-Exercise-Epoch")
        expected_epoch: int | None = None
        if epoch_hdr is not None and epoch_hdr.strip():
            try:
                expected_epoch = int(epoch_hdr.strip())
            except ValueError as exc:
                raise HTTPException(status_code=422, detail="X-Exercise-Epoch must be an integer") from exc
        try:
            return sync_engine.validate_cluster(
                exercise_id=exercise_id,
                cluster_id=cluster_id,
                decision=body.decision,
                validated_by=member.full_name,
                note=body.note,
                expected_epoch=expected_epoch,
            )
        except ConnectionError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @exercise_reads.get("/api/v1/cut-line/runs")
    def list_cut_line_runs(exercise_id: str = Query(default="EX-DEMO")) -> list[dict]:
        return sync_engine.list_cut_line_runs(exercise_id)

    @api.post("/api/v1/cut-line/compare")
    def compare_cut_line(body: ComparisonRequest, request: Request) -> dict:
        _resolve_wave_b_member(request, body.exercise_id)
        records = erp_client.sections("erp", body.as_of_month)["review_records"]
        try:
            return sync_engine.compare_scope(body, records)
        except InvalidSelection as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    planning_threads = Threads()
    app.state.planning_threads = planning_threads

    def _safe_log_question(**kwargs) -> None:
        try:
            question_log.record(**kwargs)
        except Exception:  # noqa: BLE001 - Question logging must never fail API requests.
            pass

    @api.post("/api/v1/planning/answer")
    def planning_answer(body: PlanningQuestion, request: Request, response: Response) -> dict:
        started_at = time.monotonic()
        member = _resolve_wave_b_member(request, body.exercise_id)
        response.headers["Cache-Control"] = "no-store"
        plant = store.list_equipment()
        equipment = {eq["tag"]: eq for eq in plant}
        if body.tag is not None and body.tag not in equipment:
            raise HTTPException(status_code=422, detail="Select an equipment tag on the map.")
        if body.sheet is not None and body.sheet not in {s["number"] for s in store.list_sheets()}:
            raise HTTPException(status_code=422, detail="Select a P&ID sheet in Unit 5A.")
        if body.envelope is not None and body.envelope not in {env["id"] for env in store.list_envelopes()}:
            raise HTTPException(status_code=422, detail="Select an isolation envelope in Unit 5A.")
        at, _ = erp_client.cutoff(body.as_of_month)
        configured = planning_ai.decision_ready or chat_ready(planning_ai)

        def access() -> str:
            return live_ai_access(
                configured=configured,
                exercise_allows_ai=_resolve_external_ai_allowed(body.exercise_id, True),
                open_access=effective_open_access,
                is_admin=member.is_admin,
            )

        evidence = Evidence(app.state, body, plant, equipment_adjacency)

        def read(topic: str) -> Brief:
            month = body.as_of_month
            if topic in {"shift", "handover"}:
                return shift_brief(evidence.q, schedule_client.get_schedule_and_simops(as_of_month=month), topic)

            snapshot = evidence.snapshot
            rows = evidence.erp
            if topic in {"scope", "capacity", "setups", "value", "brief"}:
                try:
                    data = evidence.comparison
                except InvalidSelection as exc:
                    if topic != "brief" or body.expected_snapshot:
                        raise
                    scope = Brief(str(exc))
                else:
                    if body.expected_snapshot and body.expected_snapshot != data.get("snapshot"):
                        raise HTTPException(status_code=409, detail="The work list changed. Refresh the preview before asking again.")
                    scope = scope_brief(body, data, "scope" if topic == "brief" else topic, snapshot["items"])
                if topic != "brief":
                    return scope

            if snapshot["epoch"] != sync_engine.get_exercise_epoch(body.exercise_id):
                raise HTTPException(status_code=409, detail="The exercise changed. Sync the work list first.")
            if body.tag is None:
                pack = None
            else:
                pack = job_pack_registry.preview_package(
                    body.tag, exercise_id=body.exercise_id, epoch=snapshot["epoch"], as_of_month=month,
                    scope_items=snapshot["items"], erp_rows=rows,
                )
            schedule = {"schedule_available": False}
            if topic == "brief" or (pack and pack.get("planning_basis")):
                try:
                    schedule = schedule_client.get_schedule_and_simops(as_of_month=month)
                except EvidenceUnavailable:
                    # The pack can still report its own dated facts, never a method comparison.
                    pass
            work = pack_brief(body, pack, schedule, "pack" if topic == "brief" else topic,
                              rows["historical_actuals_2025"])
            if topic == "brief":
                return manager_brief(scope, shift_section(evidence.q, schedule), work)
            return work

        logged_question = body.question or DEFAULTS.get(body.panel, "")
        logged_view = getattr(body, "view", None) or "plot"
        cached_comparison = evidence.__dict__.get("comparison") if hasattr(evidence, "__dict__") else None
        logged_budget = (
            getattr(body, "budget_usd", None)
            if getattr(body, "budget_usd", None) is not None
            else (cached_comparison.get("budget_usd") if isinstance(cached_comparison, dict) else None)
        )

        ran_conversation = body.turn is not None and bool(body.question)
        try:
            if ran_conversation:
                result = investigate(evidence, threads=planning_threads, member=member, access=access,
                                     cfg=planning_ai, at=at, read=read)
            else:
                result = answer(body, at=at, cfg=planning_ai, access=access, read=read, equipment=equipment)
        except UnsafeModelInput:
            _safe_log_question(
                exercise_id=body.exercise_id,
                view=logged_view,
                panel=body.panel,
                as_of_month=body.as_of_month,
                shift=body.shift,
                budget_usd=logged_budget,
                route="topic",
                mode="refused",
                row_count=0,
                latency_ms=int((time.monotonic() - started_at) * 1000),
                rejected_reason="non-synthetic input",
                question_text=logged_question,
                user_id=member.user_id,
                user_email=member.email,
                user_name=member.full_name,
                tag=body.tag,
                prev_turn_token=None,
            )
            raise
        except InvalidSelection as exc:
            _safe_log_question(
                exercise_id=body.exercise_id,
                view=logged_view,
                panel=body.panel,
                as_of_month=body.as_of_month,
                shift=body.shift,
                budget_usd=logged_budget,
                route="topic",
                mode="refused",
                row_count=0,
                latency_ms=int((time.monotonic() - started_at) * 1000),
                rejected_reason=str(exc),
                question_text=logged_question,
                user_id=member.user_id,
                user_email=member.email,
                user_name=member.full_name,
                tag=body.tag,
                prev_turn_token=None,
            )
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        cached_comparison = evidence.__dict__.get("comparison") if hasattr(evidence, "__dict__") else None
        if logged_budget is None and isinstance(cached_comparison, dict):
            logged_budget = cached_comparison.get("budget_usd")
        validated_plan = result.get("validated_plan")
        plan_route = validated_plan.get("route") if isinstance(validated_plan, dict) else None
        tables = result.get("tables") or []
        facts = result.get("facts") or []
        clarifications = result.get("clarifications") or []
        if plan_route in {"table", "cypher", "tool"}:
            route = plan_route
        elif ran_conversation and tables:
            route = "table"
        else:
            route = "topic"

        q_mode = normalize_mode(
            classify_planning_mode(
                explanation=result.get("explanation"),
                decision=result.get("decision"),
                has_facts=bool(facts),
                has_tables=bool(tables),
                has_clarifications=bool(clarifications),
            )
        )

        row_count = (
            sum(len(t.get("rows", [])) for t in tables if isinstance(t, dict))
            if tables
            else len(facts)
        )
        _safe_log_question(
            exercise_id=body.exercise_id,
            view=logged_view,
            panel=body.panel,
            as_of_month=body.as_of_month,
            shift=body.shift,
            budget_usd=logged_budget,
            route=route,
            mode=q_mode,
            row_count=row_count,
            latency_ms=int((time.monotonic() - started_at) * 1000),
            rejected_reason=(result.get("limit") or "no matching evidence") if q_mode == "refused" else None,
            question_text=logged_question,
            user_id=member.user_id,
            user_email=member.email,
            user_name=member.full_name,
            tag=body.tag,
            prev_turn_token=(body.turn or None) if ran_conversation else None,
            new_turn_token=result.get("turn"),
        )
        return result

    @api.post("/api/v1/cut-line/evaluate")
    def post_cut_line(body: CutLineEvaluatePayload, request: Request) -> dict:
        require_live_member(request, body.exercise_id)
        saved_by = body.saved_by
        if body.save_name and iw_cli is not None:
            try:
                ex_meta = iw_cli.get_exercise(body.exercise_id)
            except Exception as exc:
                raise HTTPException(
                    status_code=502,
                    detail=f"Failed to verify exercise phase from IMPACT Web before saving cut-line option: {exc}",
                ) from exc
            if ex_meta.get("mode") == "planning":
                member = resolve_authenticated_member(
                    request,
                    exercise_id=body.exercise_id,
                    auth_mode=mode,
                    jwt_secret=j_secret,
                    edge_auth_secret=e_secret,
                    impactweb_client=iw_cli,
                    demo_open_access=effective_open_access,
                )
                if member.effective_role not in {"admin_all", "planner", "ta_manager"}:
                    raise HTTPException(
                        status_code=403,
                        detail="Only planner or TAR manager may save cut-line options",
                    )
                if ex_meta.get("clock_step") not in {"candidate_list", "fit_to_frame", "challenge", "drb"}:
                    raise HTTPException(
                        status_code=409,
                        detail=f"Saving cut-line options is closed in phase '{ex_meta.get('clock_step')}'",
                    )
                saved_by = member.full_name
        return sync_engine.evaluate_cut_line(
            exercise_id=body.exercise_id,
            budget_usd=body.budget_usd,
            as_of_month=body.as_of_month,
            save_name=body.save_name,
            saved_by=saved_by,
            budget_mode=body.budget_mode,
            hours_target=body.hours_target,
            force_include_ids=body.force_include_ids,
            force_exclude_ids=body.force_exclude_ids,
            equipment_adjacency=equipment_adjacency,
        )

    @exercise_reads.get("/api/v1/debrief")
    def get_debrief(exercise_id: str = Query(default="EX-DEMO"),
                       as_of_month: str = Query("T-0", pattern=MONTH_PATTERN)) -> dict:
        return sync_engine.debrief_report(exercise_id, as_of_month)

    @api.get("/api/v1/explore/suggestions")
    def explore_suggestions() -> list[dict]:
        return STARTER_PROMPTS

    @api.post("/api/v1/explore/query")
    def post_explore_query(body: ExploreQueryPayload, request: Request) -> dict:
        access = _check_live_ai(
            request,
            exercise_id=body.exercise_id,
            requested=body.allow_external_ai,
            configured=sync_engine.ai_config.decision_ready,
            require_auth=(mode == "exe"),
        )
        meta: dict[str, object] = {}
        try:
            result = run_explore_query(
                query=body.query,
                exercise_id=body.exercise_id,
                plant_store=store,
                sync_engine=sync_engine,
                allow_external_ai=(body.allow_external_ai and access == "available"),
                meta=meta,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if access is not None:
            result["live_access"] = access
            if access == "sign_in" and not meta.get("confident", True):
                result["access_note"] = _SIGN_IN_FOR_AI_NOTE
        return result

    @api.post("/api/v1/explore/adhoc-cypher")
    def post_adhoc_cypher(body: AdhocCypherPayload, request: Request) -> dict:
        started_at = time.monotonic()
        member = None
        if mode == "exe":
            member = resolve_authenticated_member(
                request,
                exercise_id=body.exercise_id,
                auth_mode=mode,
                jwt_secret=j_secret,
                edge_auth_secret=e_secret,
                impactweb_client=iw_cli,
            )
        else:
            try:
                member = resolve_authenticated_member(
                    request,
                    exercise_id=body.exercise_id,
                    auth_mode=mode,
                    jwt_secret=j_secret,
                    edge_auth_secret=e_secret,
                    impactweb_client=iw_cli,
                    demo_open_access=effective_open_access,
                )
            except HTTPException:
                member = None
        user_id = member.user_id if member else "guest"
        user_email = member.email if member else "guest@local"
        user_name = member.full_name if member else "Guest"
        ai_cfg = sync_engine.ai_config if planning_only else AiClientConfig.from_env()
        access = _check_live_ai(
            request,
            exercise_id=body.exercise_id,
            requested=body.allow_external_ai,
            configured=chat_ready(ai_cfg),
            require_auth=(mode == "exe"),
        )
        effective_ai = bool(body.allow_external_ai and access == "available")
        try:
            result = generate_adhoc_cypher(
                question=body.question,
                allow_external_ai=effective_ai,
                allow_local_fallback=body.allow_local_fallback,
                ai_cfg=sync_engine.ai_config if planning_only else None,
            )
        except UnsafeModelInput:
            _safe_log_question(
                exercise_id=body.exercise_id,
                view="graph",
                panel=None,
                as_of_month=None,
                shift=None,
                budget_usd=None,
                route="graph_query",
                mode="refused",
                row_count=0,
                latency_ms=int((time.monotonic() - started_at) * 1000),
                rejected_reason="non-synthetic input",
                question_text=body.question,
                user_id=user_id,
                user_email=user_email,
                user_name=user_name,
            )
            raise
        except ValueError as exc:
            _safe_log_question(
                exercise_id=body.exercise_id,
                view="graph",
                panel=None,
                as_of_month=None,
                shift=None,
                budget_usd=None,
                route="graph_query",
                mode="refused",
                row_count=0,
                latency_ms=int((time.monotonic() - started_at) * 1000),
                rejected_reason=str(exc),
                question_text=body.question,
                user_id=user_id,
                user_email=user_email,
                user_name=user_name,
            )
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if access is not None:
            result["live_access"] = access
            if access == "sign_in":
                if result.get("cypher"):
                    result["fallback_note"] = (
                        "Sign in as an administrator to use live AI for Graph Query; "
                        "used the local deterministic translator."
                    )
                elif result.get("ai_required"):
                    result["rejected_reason"] = _GRAPH_QUERY_SIGN_IN_NOTE

        if not result.get("validated"):
            q_mode = "refused"
        elif result.get("cached"):
            q_mode = "cached"
        elif result.get("source") == "external_ai":
            q_mode = "live"
        elif result.get("fallback_note"):
            q_mode = "fallback"
        else:
            q_mode = "local"
        _safe_log_question(
            exercise_id=body.exercise_id,
            view="graph",
            panel=None,
            as_of_month=None,
            shift=None,
            budget_usd=None,
            route="graph_query",
            mode=normalize_mode(q_mode),
            row_count=1 if result.get("validated") and result.get("cypher") else 0,
            latency_ms=int((time.monotonic() - started_at) * 1000),
            rejected_reason=result.get("rejected_reason"),
            question_text=body.question,
            user_id=user_id,
            user_email=user_email,
            user_name=user_name,
        )
        return result

    @api.get("/api/v1/admin/question-log")
    def get_admin_question_log(
        request: Request,
        exercise_id: str | None = Query(default=None),
        view: str | None = Query(default=None),
        user: str | None = Query(default=None),
        limit: int = Query(default=100, ge=1, le=500),
    ) -> dict:
        member = resolve_authenticated_member(
            request,
            exercise_id="EX-DEMO",
            auth_mode=mode,
            jwt_secret=j_secret,
            edge_auth_secret=e_secret,
            impactweb_client=iw_cli,
            demo_open_access=effective_open_access,
        )
        if not member.is_admin:
            raise HTTPException(status_code=403, detail="Admin access is required to read the Question Log.")
        questions = question_log.list_questions(
            exercise_id=exercise_id,
            view=view,
            user=user,
            limit=limit,
        )
        return {"questions": questions, "count": len(questions)}

    @api.post("/api/v1/graph/explain")
    def post_graph_explain(body: GraphExplainPayload, request: Request) -> dict:
        ai_cfg = sync_engine.ai_config if planning_only else AiClientConfig.from_env()
        access = _check_live_ai(
            request,
            exercise_id=body.exercise_id,
            requested=body.use_ai,
            configured=chat_ready(ai_cfg),
            require_auth=(mode == "exe"),
        )
        effective_use_ai = bool(body.use_ai and access == "available")
        result = explain_graph_view(
            mode=body.mode,
            target_id=body.target_id,
            origin_view=body.origin_view,
            node_count=body.node_count,
            edge_count=body.edge_count,
            plant_store=store,
            sync_engine=sync_engine,
            exercise_id=body.exercise_id,
            use_ai=effective_use_ai,
            ai_cfg=sync_engine.ai_config if planning_only else None,
        )
        if access is not None:
            result["live_access"] = access
            if access == "sign_in":
                result["access_note"] = _SIGN_IN_FOR_AI_NOTE
        return result

    # --- Baseline, KPIs, Value Panel, and Delegated Write-Through (Phase 6) ---

    @exercise_reads.get("/api/v1/baseline")
    def get_baseline(exercise_id: str = Query(default="EX-DEMO")) -> dict:
        return sync_engine.baseline_summary(exercise_id)

    @exercise_reads.get("/api/v1/kpis")
    def get_kpis(exercise_id: str = Query(default="EX-DEMO"),
                       as_of_month: str = Query("T-0", pattern=MONTH_PATTERN)) -> dict:
        return sync_engine.kpis_summary(exercise_id, as_of_month)

    @exercise_reads.get("/api/v1/value")
    def get_value_panel(exercise_id: str = Query(default="EX-DEMO"),
                       as_of_month: str = Query("T-0", pattern=MONTH_PATTERN)) -> dict:
        return sync_engine.value_panel(exercise_id, as_of_month)

    @exercise_reads.get("/api/v1/change-requests/prefill")
    def get_change_request_prefill(
        tag: str = Query(min_length=2),
        exercise_id: str = Query(default="EX-DEMO"),
        as_of_month: str = Query(default="T-0", pattern=MONTH_PATTERN),
    ) -> dict:
        try:
            return sync_engine.change_request_prefill(exercise_id, tag, as_of_month)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @api.post("/api/v1/change-requests/raise-from-twin", status_code=201)
    def post_raise_from_twin(body: RaiseFromTwinPayload, request: Request) -> dict:
        """Delegated write-through proxy (docs/design.md section 5.8, D9).

        Resolves caller strictly from verified session and forwards to IMPACT Web
        POST /api/v1/twin/change-requests under TWIN_RAISE_TOKEN.
        """
        member = resolve_authenticated_member(
            request,
            exercise_id=body.exercise_id,
            auth_mode=mode,
            jwt_secret=j_secret,
            edge_auth_secret=e_secret,
            impactweb_client=iw_cli,
            demo_open_access=effective_open_access,
        )
        if member.effective_role not in {"admin_all", "planner"}:
            raise HTTPException(
                status_code=403,
                detail="Delegated twin change requests require the planner role in the named exercise",
            )
        if iw_cli is None:
            raise HTTPException(status_code=503, detail="IMPACT Web client is not configured")

        delegate_payload = {
            **body.model_dump(),
            "on_behalf_of": member.user_id,
        }
        if member.is_admin and member.act_as_role in {"admin_all", "planner"}:
            delegate_payload["act_as_role"] = member.act_as_role
        cur_epoch = sync_engine._get_state(body.exercise_id).epoch
        try:
            return iw_cli.raise_twin_change_request(delegate_payload, epoch=cur_epoch)
        except httpx.HTTPStatusError as exc:
            detail = f"IMPACT Web refused delegated change request ({exc.response.status_code})"
            try:
                err_json = exc.response.json()
                if isinstance(err_json, dict) and err_json.get("detail"):
                    detail = str(err_json["detail"])
            except Exception:
                pass
            raise HTTPException(status_code=exc.response.status_code, detail=detail) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    # --- Paired Backup Export / Import (docs/hosting.md section 5) ---

    def _require_backup_auth(request: Request) -> None:
        hdr = request.headers.get("Authorization", "")
        if hdr.startswith("Bearer "):
            tok = hdr[len("Bearer ") :].strip()
            if sync_tok and hmac.compare_digest(tok, sync_tok):
                return
        member = resolve_authenticated_member(
            request,
            exercise_id="EX-DEMO",
            auth_mode=mode,
            jwt_secret=j_secret,
            edge_auth_secret=e_secret,
            impactweb_client=iw_cli,
            demo_open_access=effective_open_access,
        )
        if member.role != "facilitator":
            raise HTTPException(status_code=403, detail="Backup endpoints require sync token or facilitator role")

    @api.post("/api/v1/backup/reset-scope")
    def backup_reset_scope(request: Request, exercise_id: str = Query(default="EX-DEMO")) -> dict:
        _require_backup_auth(request)
        return sync_engine.reset_exercise_scope(exercise_id)

    @api.get("/api/v1/backup/export")
    def backup_export(request: Request) -> dict:
        _require_backup_auth(request)
        return sync_engine.export_twin_only_backup()

    @api.post("/api/v1/backup/import")
    def backup_import(bundle: dict, request: Request) -> dict:
        _require_backup_auth(request)
        try:
            return sync_engine.import_twin_only_backup(bundle)
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @exercise_reads.get("/api/v1/telemetry/iow")
    def get_telemetry_iow(
        as_of_month: str = Query(default="T-0"),
        equipment_tag: str | None = Query(default=None),
    ) -> dict:
        if as_of_month not in VALID_MONTH_LABELS:
            raise HTTPException(
                status_code=422,
                detail=f"Invalid as_of_month {as_of_month!r}; expected one of {list(VALID_MONTH_LABELS)}",
            )
        return ot_client.get_iow_drift(as_of_month=as_of_month, equipment_tag=equipment_tag)

    @exercise_reads.get("/api/v1/isolation/verify/{equipment_tag}")
    def get_isolation_verify(
        equipment_tag: str,
        work_type: WorkTypeKey | None = Query(default=None),
    ) -> dict:
        try:
            return verify_positive_isolation(
                equipment_tag=equipment_tag,
                plant_store=store,
                data_dir=candidate_data_dir,
                work_type=work_type,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @api.post("/api/v1/engineering/assess")
    def post_engineering_assess(
        payload: EngineeringAssessRequest, request: Request, exercise_id: str = Query(default="EX-DEMO"),
    ) -> dict:
        require_live_member(request, exercise_id)
        if payload.as_of_month not in VALID_MONTH_LABELS:
            raise HTTPException(
                status_code=422,
                detail=f"Invalid as_of_month {payload.as_of_month!r}; expected one of {list(VALID_MONTH_LABELS)}",
            )
        try:
            return evaluate_engineering_assessment(
                payload=payload,
                plant_store=store,
                ot_client=ot_client,
                scope_items=sync_engine.list_scope_items(exercise_id),
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    _WAVE_B_WRITE_ROLES = {"planner", "ta_manager", "facilitator", "admin_all"}
    _WAVE_C_AUTHORITY_ROLES = {"ta_manager", "facilitator", "admin_all"}

    def _resolve_wave_b_member(request: Request, exercise_id: str, *, require_write: bool = False):
        if iw_cli is None and exercise_id != "EX-DEMO":
            raise HTTPException(
                status_code=403,
                detail=f"Standalone Twin restricts Wave B routes to EX-DEMO (rejected unverified exercise {exercise_id!r})",
            )
        member = resolve_authenticated_member(
            request,
            exercise_id=exercise_id,
            auth_mode=mode,
            jwt_secret=j_secret,
            edge_auth_secret=e_secret,
            impactweb_client=iw_cli,
            demo_open_access=effective_open_access,
        )
        if require_write and member.effective_role not in _WAVE_B_WRITE_ROLES:
            raise HTTPException(
                status_code=403,
                detail=f"Role {member.effective_role!r} is read-only for Wave B/C mutations",
            )
        return member

    def _resolve_wave_c_authority(request: Request, exercise_id: str):
        member = _resolve_wave_b_member(request, exercise_id, require_write=True)
        if member.effective_role not in _WAVE_C_AUTHORITY_ROLES:
            raise HTTPException(
                status_code=403,
                detail=(
                    f"Role {member.effective_role!r} cannot sign or revoke Operations handback acceptance; "
                    "requires ta_manager, facilitator, or admin_all authority."
                ),
            )
        return member

    @api.get("/api/v1/erp/materials")
    def get_erp_materials(
        request: Request,
        as_of_month: str = Query(default="T-0"),
        exercise_id: str = Query(default="EX-DEMO"),
    ) -> dict:
        _resolve_wave_b_member(request, exercise_id, require_write=False)
        if as_of_month not in VALID_MONTH_LABELS:
            raise HTTPException(
                status_code=422,
                detail=f"Invalid as_of_month {as_of_month!r}; expected one of {list(VALID_MONTH_LABELS)}",
            )
        return erp_client.get_materials_readiness(as_of_month=as_of_month)

    @api.get("/api/v1/job-packs")
    def get_job_packs(
        request: Request,
        as_of_month: str = Query(default="T-0"),
        exercise_id: str = Query(default="EX-DEMO"),
    ) -> dict:
        _resolve_wave_b_member(request, exercise_id, require_write=False)
        if as_of_month not in VALID_MONTH_LABELS:
            raise HTTPException(
                status_code=422,
                detail=f"Invalid as_of_month {as_of_month!r}; expected one of {list(VALID_MONTH_LABELS)}",
            )
        return job_pack_registry.list_packages(
            exercise_id=exercise_id,
            exercise_epoch=sync_engine.get_exercise_epoch(exercise_id),
            as_of_month=as_of_month,
            scope_items=sync_engine.list_scope_items(exercise_id),
        )

    @api.post("/api/v1/job-packs/{package_id}/scope-edit")
    def post_job_pack_scope_edit(
        package_id: str,
        payload: ScopeEditPayload,
        request: Request,
        as_of_month: str = Query(default="T-0"),
        exercise_id: str = Query(default="EX-DEMO"),
    ) -> dict:
        member = _resolve_wave_b_member(request, exercise_id, require_write=True)
        if as_of_month not in VALID_MONTH_LABELS:
            raise HTTPException(status_code=422, detail=f"Invalid as_of_month {as_of_month!r}")
        try:
            return job_pack_registry.record_scope_edit(
                package_id=package_id,
                payload=payload,
                actor_name=member.full_name,
                actor_user_id=member.user_id,
                actor_role=member.role,
                exercise_id=exercise_id,
                exercise_epoch=sync_engine.get_exercise_epoch(exercise_id),
                as_of_month=as_of_month,
                scope_items=sync_engine.list_scope_items(exercise_id),
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except RevisionConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @api.post("/api/v1/job-packs/{package_id}/revisions")
    def post_job_pack_revision(
        package_id: str,
        payload: CreateRevisionPayload,
        request: Request,
        as_of_month: str = Query(default="T-0"),
        exercise_id: str = Query(default="EX-DEMO"),
    ) -> dict:
        member = _resolve_wave_b_member(request, exercise_id, require_write=True)
        if as_of_month not in VALID_MONTH_LABELS:
            raise HTTPException(status_code=422, detail=f"Invalid as_of_month {as_of_month!r}")
        try:
            return job_pack_registry.create_revision(
                package_id=package_id,
                payload=payload,
                actor_name=member.full_name,
                actor_user_id=member.user_id,
                actor_role=member.role,
                exercise_id=exercise_id,
                exercise_epoch=sync_engine.get_exercise_epoch(exercise_id),
                as_of_month=as_of_month,
                scope_items=sync_engine.list_scope_items(exercise_id),
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except RevisionConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @api.post("/api/v1/job-packs/{package_id}/contractor-review")
    def post_job_pack_contractor_review(
        package_id: str,
        payload: ContractorReviewPayload,
        request: Request,
        as_of_month: str = Query(default="T-0"),
        exercise_id: str = Query(default="EX-DEMO"),
    ) -> dict:
        member = _resolve_wave_b_member(request, exercise_id, require_write=True)
        if as_of_month not in VALID_MONTH_LABELS:
            raise HTTPException(status_code=422, detail=f"Invalid as_of_month {as_of_month!r}")
        try:
            return job_pack_registry.add_contractor_review(
                package_id=package_id,
                payload=payload,
                actor_name=member.full_name,
                actor_user_id=member.user_id,
                actor_role=member.role,
                exercise_id=exercise_id,
                exercise_epoch=sync_engine.get_exercise_epoch(exercise_id),
                as_of_month=as_of_month,
                scope_items=sync_engine.list_scope_items(exercise_id),
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except RevisionConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @api.get("/api/v1/discovery/risk")
    def get_discovery_risk(
        request: Request,
        as_of_month: str = Query(default="T-0"),
        exercise_id: str = Query(default="EX-DEMO"),
    ) -> dict:
        _resolve_wave_b_member(request, exercise_id, require_write=False)
        if as_of_month not in VALID_MONTH_LABELS:
            raise HTTPException(status_code=422, detail=f"Invalid as_of_month {as_of_month!r}")
        return discovery_engine.get_discovery_risk(
            exercise_id=exercise_id,
            exercise_epoch=sync_engine.get_exercise_epoch(exercise_id),
            as_of_month=as_of_month,
        )

    @api.get("/api/v1/discovery/cases")
    def get_discovery_cases(
        request: Request,
        exercise_id: str = Query(default="EX-DEMO"),
    ) -> dict:
        _resolve_wave_b_member(request, exercise_id, require_write=False)
        return discovery_engine.list_cases(
            exercise_id=exercise_id,
            exercise_epoch=sync_engine.get_exercise_epoch(exercise_id),
        )

    @api.post("/api/v1/discovery/cases")
    def post_discovery_case(
        payload: DiscoveryCasePayload,
        request: Request,
        exercise_id: str = Query(default="EX-DEMO"),
    ) -> dict:
        member = _resolve_wave_b_member(request, exercise_id, require_write=True)
        try:
            return discovery_engine.log_case(
                payload,
                actor_name=member.full_name,
                actor_user_id=member.user_id,
                actor_role=member.role,
                exercise_id=exercise_id,
                exercise_epoch=sync_engine.get_exercise_epoch(exercise_id),
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except RevisionConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @api.get("/api/v1/schedule/simops")
    def get_schedule_simops(
        request: Request,
        as_of_month: str = Query(default="T-0"),
        exercise_id: str = Query(default="EX-DEMO"),
    ) -> dict:
        _resolve_wave_b_member(request, exercise_id, require_write=False)
        if as_of_month not in VALID_MONTH_LABELS:
            raise HTTPException(status_code=422, detail=f"Invalid as_of_month {as_of_month!r}")
        return schedule_client.get_schedule_and_simops(as_of_month=as_of_month)

    @api.get("/api/v1/schedule/bay/{view}")
    def get_bay_asset(
        view: Literal["study", "model"],
        request: Request,
        as_of_month: str = Query("T-0", pattern=MONTH_PATTERN),
        exercise_id: str = Query(default="EX-DEMO"),
    ) -> Response:
        _resolve_wave_b_member(request, exercise_id)
        headers = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}
        asset = schedule_client.bay_asset("bay.glb" if view == "model" else "bay.svg", as_of_month)
        if asset is None:
            raise HTTPException(404, "No issued bay illustration for this observation", headers=headers)
        study, raw = asset
        if view == "model":
            return Response(raw, media_type="model/gltf-binary", headers=headers)
        return JSONResponse({**study, "elevation": raw.decode("utf-8")}, headers=headers)

    @api.post("/api/v1/schedule/cutline-optimize")
    def post_schedule_cutline_optimize(
        payload: CutLineOptimizeRequest,
        request: Request,
        exercise_id: str = Query(default="EX-DEMO"),
    ) -> dict:
        _resolve_wave_b_member(request, exercise_id, require_write=False)
        if payload.as_of_month not in VALID_MONTH_LABELS:
            raise HTTPException(status_code=422, detail=f"Invalid as_of_month {payload.as_of_month!r}")
        return optimize_schedule_cutline(
            schedule_client=schedule_client,
            max_direct_budget_usd=payload.max_direct_budget_usd,
            max_duration_days=payload.max_duration_days,
            as_of_month=payload.as_of_month,
        )

    @api.get("/api/v1/execution/shadow-scope")
    def get_execution_shadow_scope(
        request: Request,
        as_of_month: str = Query(default="T-0"),
        exercise_id: str = Query(default="EX-DEMO"),
    ) -> dict:
        _resolve_wave_b_member(request, exercise_id, require_write=False)
        if as_of_month not in VALID_MONTH_LABELS:
            raise HTTPException(status_code=422, detail=f"Invalid as_of_month {as_of_month!r}")
        reconcile_live = as_of_month == "T-0"
        return detect_shadow_scope(
            data_dir=candidate_data_dir, source=erp_client,
            as_of_month=as_of_month,
            frozen_scope_items=sync_engine.list_scope_items(exercise_id) if reconcile_live else None,
            authoritative_approved_ids=(
                sync_engine.get_authoritative_approved_scope_ids(exercise_id) if reconcile_live else None
            ),
            reconcile_live_worklist=reconcile_live,
        )

    @api.get("/api/v1/execution/handback")
    def get_execution_handback(
        request: Request,
        exercise_id: str = Query(default="EX-DEMO"),
    ) -> dict:
        _resolve_wave_b_member(request, exercise_id, require_write=False)
        return cow_client.list_handback_records(
            exercise_id=exercise_id,
            exercise_epoch=sync_engine.get_exercise_epoch(exercise_id),
        )

    @api.get("/api/v1/graph/equipment/{equipment_tag}/schedule-links")
    def get_equipment_schedule_links(
        equipment_tag: str,
        request: Request,
        exercise_id: str = Query(default="EX-DEMO"),
        as_of_month: str = Query("T-0", pattern=MONTH_PATTERN),
    ) -> dict:
        _resolve_wave_b_member(request, exercise_id, require_write=False)
        if schedule_client.live:
            raise EvidenceUnavailable("Schedule graph links require the matching issued plan")
        if as_of_month != "T-0" or schedule_client.graph_schedule() is None:
            return {"equipment_tag": equipment_tag, "activities": [], "permits": [], "logistics_objects": [],
                    "schedule_available": False}
        if app.state.schedule_4_2_error is not None:
            raise HTTPException(
                status_code=503,
                detail=f"4.2 schedule graph projection unavailable: {app.state.schedule_4_2_error}",
            )
        if hasattr(schedule_store, "get_equipment_schedule_links"):
            res = schedule_store.get_equipment_schedule_links(equipment_tag)
            if res.get("graph_available") is False:
                raise HTTPException(status_code=503, detail=res.get("error", "4.2 schedule traversal unavailable"))
            return res
        raise HTTPException(status_code=503, detail="Active plant store does not support 4.2 schedule traversal")

    @api.post("/api/v1/execution/handback/{envelope_id}/evidence")
    def post_execution_handback_evidence(
        envelope_id: str,
        payload: HandbackEvidencePayload,
        request: Request,
        exercise_id: str = Query(default="EX-DEMO"),
    ) -> dict:
        member = _resolve_wave_b_member(request, exercise_id, require_write=True)
        try:
            return cow_client.update_evidence(
                envelope_id=envelope_id,
                payload=payload,
                actor_name=member.full_name,
                actor_user_id=member.user_id,
                actor_role=member.effective_role,
                exercise_id=exercise_id,
                exercise_epoch=sync_engine.get_exercise_epoch(exercise_id),
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except RevisionConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @api.post("/api/v1/execution/handback/{envelope_id}/accept")
    def post_execution_handback_accept(
        envelope_id: str,
        payload: HandbackAcceptPayload,
        request: Request,
        exercise_id: str = Query(default="EX-DEMO"),
    ) -> dict:
        member = _resolve_wave_c_authority(request, exercise_id)
        try:
            return cow_client.accept_handback(
                envelope_id=envelope_id,
                payload=payload,
                actor_name=member.full_name,
                actor_user_id=member.user_id,
                actor_role=member.effective_role,
                exercise_id=exercise_id,
                exercise_epoch=sync_engine.get_exercise_epoch(exercise_id),
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except RevisionConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @api.post("/api/v1/execution/handback/{envelope_id}/revoke")
    def post_execution_handback_revoke(
        envelope_id: str,
        payload: HandbackRevokePayload,
        request: Request,
        exercise_id: str = Query(default="EX-DEMO"),
    ) -> dict:
        member = _resolve_wave_c_authority(request, exercise_id)
        try:
            return cow_client.revoke_handback(
                envelope_id=envelope_id,
                payload=payload,
                actor_name=member.full_name,
                actor_user_id=member.user_id,
                actor_role=member.effective_role,
                exercise_id=exercise_id,
                exercise_epoch=sync_engine.get_exercise_epoch(exercise_id),
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except RevisionConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @api.get("/api/v1/ledgers/lifecycle")
    def get_ledgers_lifecycle(
        request: Request,
        as_of_month: str = Query(default="T-0"),
        exercise_id: str = Query(default="EX-DEMO"),
    ) -> dict:
        _resolve_wave_b_member(request, exercise_id, require_write=False)
        if as_of_month not in VALID_MONTH_LABELS:
            raise HTTPException(status_code=422, detail=f"Invalid as_of_month {as_of_month!r}")
        return build_lifecycle_ledgers(
            data_dir=candidate_data_dir,
            ot_client=ot_client,
            discovery_engine=discovery_engine,
            as_of_month=as_of_month,
            exercise_id=exercise_id,
            exercise_epoch=sync_engine.get_exercise_epoch(exercise_id),
            active_scope_items=sync_engine.list_scope_items(exercise_id) if as_of_month == "T-0" else None,
        )

    api.include_router(exercise_reads)
    app.include_router(api)
    app.include_router(api, prefix="/twin")

    docs_dir = (Path(__file__).resolve().parents[4] / "docs")

    def _serve_companion_html(filename: str):
        target = docs_dir / filename
        if not target.is_file():
            raise HTTPException(status_code=404, detail=f"Companion guide {filename} not found")
        return FileResponse(
            target,
            media_type="text/html; charset=utf-8",
            headers={"Cache-Control": "no-cache, must-revalidate"},
        )

    @app.get("/walkthrough.html")
    def serve_walkthrough_html():
        return _serve_companion_html("walkthrough.html")

    @app.get("/workbook.html")
    def serve_workbook_html():
        return _serve_companion_html("workbook.html")

    if (dist_dir / "index.html").exists():
        assets_dir = dist_dir / "assets"
        if assets_dir.exists():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="twin-assets")
            app.mount("/twin/assets", StaticFiles(directory=str(assets_dir)), name="twin-prefixed-assets")

        @app.get("/")
        @app.get("/twin")
        @app.get("/twin/")
        def serve_index():
            return FileResponse(
                dist_dir / "index.html",
                headers={"Cache-Control": "no-cache, must-revalidate"},
            )

    return app
