"""In-memory SHACL-guarded plant store and Relate WASM Cypher exporter."""

from __future__ import annotations

import copy
import json
import threading
from collections import defaultdict
from pathlib import Path
from typing import Any

from twin.plant_loader import plant_graph_digest, verify_plant_graph

ALLOWED_NODE_LABELS: frozenset[str] = frozenset(
    {
        "TwinNode",
        "Asset",
        "Equipment",
        "Exchanger",
        "Reactor",
        "FiredHeater",
        "Column",
        "Vessel",
        "Filter",
        "AirCooler",
        "RotatingEquipment",
        "PumpingOrCompression",
        "Valve",
        "BlockValve",
        "ReliefValve",
        "Instrument",
        "PipingSegment",
        "Nozzle",
        "OffPageConnector",
        "PipeTee",
        "PidSheet",
        "Document",
        "Area",
        "PlotPosition",
        "PlotPlanMeta",
        "IsolationEnvelope",
        "ScopeItem",
        "Baseline",
        "ChangeEvent",
        "Cluster",
        "SyncState",
        "AirCoolerClean",
        "BundlePull",
        "CapitalTieIn",
        "CatalystChangeout",
        "GeneralCleanup",
        "HeaterDecoke",
        "InstrumentWork",
        "LateScopeAdd",
        "PipingInspection",
        "PsvRecertification",
        "Retube",
        "RotatingOverhaul",
        "TrayInspection",
        "ValveOverhaul",
        "VesselInspection",
        "WorkPackage",
        "WorkPackageRevision",
        "Standard",
        "Material",
        "Redline",
        "Activity",
        "LogisticsObject",
        "Permit",
        "HandbackRecord",
        "ValueClaim",
    }
)

ALLOWED_REL_TYPES: frozenset[str] = frozenset(
    {
        "ON_SHEET",
        "CONTINUES_ON_SHEET",
        "CONNECTS_TO_SHEET",
        "SPANS_SHEET",
        "DOCUMENTS_ASSET",
        "DOCUMENTS_SHEET",
        "LOCATED_IN",
        "POSITIONED_AT",
        "HAS_NOZZLE",
        "CONNECTED_TO",
        "SUCTION_VALVE",
        "DISCHARGE_VALVE",
        "PROTECTS",
        "MEASURES",
        "CONTAINS",
        "BOUNDED_BY",
        "RESOLVES_TO",
        "INCLUDES",
        "PART_OF",
        "REQUIRES_MATERIAL",
        "GOVERNED_BY_STANDARD",
        "HAS_REVISION",
        "HAS_REDLINE",
        "PACKAGED_FOR",
        "SCHEDULED_FOR",
        "OCCUPIES_ZONE",
        "PERMITTED_FOR",
        "HANDS_BACK",
        "CLAIMS_VALUE_FOR",
    }
)


def validate_cypher_labels(labels: tuple[str, ...] | list[str]) -> tuple[str, ...]:
    out: list[str] = []
    for lbl in labels:
        if lbl not in ALLOWED_NODE_LABELS:
            raise ValueError(f"Disallowed Cypher node label: {lbl!r}")
        out.append(lbl)
    return tuple(out)


def validate_cypher_rel_type(rtype: str) -> str:
    if rtype not in ALLOWED_REL_TYPES:
        raise ValueError(f"Disallowed Cypher relationship type: {rtype!r}")
    return rtype


def _cypher_val(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    if v is None:
        return "null"
    return json.dumps(str(v), ensure_ascii=False)


def export_browser_cypher(
    *,
    plant_nodes: list[dict[str, Any]],
    plant_rels: list[dict[str, Any]],
    scope_nodes: list[dict[str, Any]] | None = None,
    scope_rels: list[dict[str, Any]] | None = None,
) -> str:
    """Generate Relate-compatible Cypher statements (one statement per line) for the browser worker."""
    lines: list[str] = []
    all_nodes = list(plant_nodes) + list(scope_nodes or [])
    all_rels = list(plant_rels) + list(scope_rels or [])

    for nd in all_nodes:
        labels = ":".join(validate_cypher_labels(nd["labels"]))
        props = {"key": nd["key"]}
        for k, v in nd["props"].items():
            if v is not None and not isinstance(v, (dict, list)):
                props[k] = v
        prop_str = ", ".join(f"{k}: {_cypher_val(v)}" for k, v in sorted(props.items()))
        lines.append(f"CREATE (:{labels} {{{prop_str}}});")

    for rel in all_rels:
        rtype = validate_cypher_rel_type(rel["type"])
        rprops = rel.get("props") or {}
        if rprops:
            pstr = " {" + ", ".join(f"{k}: {_cypher_val(v)}" for k, v in sorted(rprops.items()) if v is not None) + "}"
        else:
            pstr = ""
        lines.append(
            f"MATCH (a {{key: {_cypher_val(rel['from'])}}}), (b {{key: {_cypher_val(rel['to'])}}}) "
            f"CREATE (a)-[:{rtype}{pstr}]->(b);"
        )
    return "\n".join(lines) + "\n"


def affected_areas_for_logistics(lo: dict[str, Any]) -> set[str]:
    """Derive all affected Unit 5A area codes from primary area + explicit perimeter labels (e.g. '510-C/D' -> {'510-C', '510-D'})."""
    import re

    areas: set[str] = {str(lo.get("area", ""))}
    name = str(lo.get("name", ""))
    for m in re.finditer(r"(510)-([A-Z])(?:/([A-Z]))+", name):
        prefix = m.group(1)
        tail = m.group(0).split("-", 1)[1]
        for letter in tail.split("/"):
            if letter:
                areas.add(f"{prefix}-{letter}")
    return {a for a in areas if a}


class MemoryPlantStore:
    """SHACL-guarded in-memory plant store with identical contract to Neo4jPlantStore."""

    def __init__(self, *, shapes_path: Path):
        self.shapes_path = shapes_path
        self._lock = threading.Lock()
        self._plant: dict[str, Any] = {
            "nodes": [],
            "rels": [],
            "computed_envelopes": [],
            "plot_plan": {"areas": [], "equipment": []},
            "sheets": [],
        }
        self._scope_by_exercise: dict[str, tuple[list[dict[str, Any]], list[dict[str, Any]]]] = {
            "EX-DEMO": ([], [])
        }
        self._sync_state_by_exercise: dict[str, dict[str, Any]] = {}
        self._plant_digest: str = ""

    def has_exercise(self, exercise_id: str) -> bool:
        return exercise_id in self._scope_by_exercise

    def set_scope_graph(
        self,
        exercise_id: str,
        scope_nodes: list[dict[str, Any]],
        scope_rels: list[dict[str, Any]],
        sync_snapshot: dict[str, Any] | None = None,
    ) -> None:
        with self._lock:
            self._scope_by_exercise[exercise_id] = (copy.deepcopy(scope_nodes), copy.deepcopy(scope_rels))
            if sync_snapshot is not None:
                self._sync_state_by_exercise[exercise_id] = copy.deepcopy(sync_snapshot)

    def load_exercise_state(self, exercise_id: str) -> dict[str, Any] | None:
        with self._lock:
            snap = self._sync_state_by_exercise.get(exercise_id)
            return copy.deepcopy(snap) if snap is not None else None

    def guard_ready(self) -> bool:
        return self.shapes_path.is_file()

    def needs_plant_reload(self, plant_graph: dict[str, Any]) -> bool:
        with self._lock:
            return self.summary()["equipment_count"] == 0 or self._plant_digest != plant_graph_digest(plant_graph)

    def load_plant_graph(self, plant_graph: dict[str, Any]) -> None:
        with self._lock:
            if not self.guard_ready():
                raise RuntimeError("SHACL guard not ready: shapes file missing")
            errors = verify_plant_graph(plant_graph, self.shapes_path)
            if errors:
                raise ValueError("Plant graph rejected by SHACL / engineering guard: " + "; ".join(errors[:5]))
            self._plant = copy.deepcopy(plant_graph)
            self._plant_digest = plant_graph_digest(plant_graph)

    def _index(self):
        nodes = self._plant["nodes"]
        rels = self._plant["rels"]
        by_key = {n["key"]: n for n in nodes}
        return nodes, rels, by_key

    def summary(self) -> dict[str, Any]:
        nodes, rels, _ = self._index()
        return {
            "equipment_count": sum(1 for n in nodes if "Equipment" in n["labels"]),
            "sheet_count": sum(1 for n in nodes if "PidSheet" in n["labels"]),
            "envelope_count": sum(1 for n in nodes if "IsolationEnvelope" in n["labels"]),
            "boundary_valve_count": sum(1 for r in rels if r["type"] == "BOUNDED_BY"),
            "valve_count": sum(1 for n in nodes if "Valve" in n["labels"]),
            "psv_count": sum(1 for n in nodes if "ReliefValve" in n["labels"]),
            "instrument_count": sum(1 for n in nodes if "Instrument" in n["labels"]),
            "piping_segment_count": sum(1 for n in nodes if "PipingSegment" in n["labels"]),
            "document_count": sum(1 for n in nodes if "Document" in n["labels"]),
            "node_count": len(nodes),
            "relationship_count": len(rels),
            "guard_ready": self.guard_ready(),
        }

    def list_equipment(self) -> list[dict[str, Any]]:
        nodes, rels, by_key = self._index()
        env_of: dict[str, list[str]] = defaultdict(list)
        nozzles_of: dict[str, list[dict[str, Any]]] = defaultdict(list)
        pos_of: dict[str, dict[str, Any]] = {}
        for r in rels:
            if r["type"] == "CONTAINS" and r["from"] in by_key:
                env_of[r["to"]].append(by_key[r["from"]]["props"]["id"])
            elif r["type"] == "HAS_NOZZLE" and r["to"] in by_key:
                nozzles_of[r["from"]].append(by_key[r["to"]]["props"])
            elif r["type"] == "POSITIONED_AT" and r["to"] in by_key:
                pos_of[r["from"]] = by_key[r["to"]]["props"]

        out = []
        for nd in nodes:
            if "Equipment" not in nd["labels"]:
                continue
            p = dict(nd["props"])
            p["labels"] = list(nd["labels"])
            p["envelopes"] = sorted(env_of.get(nd["key"], []))
            p["nozzles"] = nozzles_of.get(nd["key"], [])
            p["plot_position"] = pos_of.get(nd["key"])
            out.append(p)
        return sorted(out, key=lambda x: x["tag"])

    def get_equipment(self, tag: str) -> dict[str, Any] | None:
        for eq in self.list_equipment():
            if eq["tag"] == tag:
                return eq
        return None

    def list_sheets(self) -> list[dict[str, Any]]:
        return list(self._plant.get("sheets", []))

    def plot_plan(self) -> dict[str, Any]:
        return copy.deepcopy(self._plant.get("plot_plan", {"areas": [], "equipment": []}))

    def list_envelopes(self) -> list[dict[str, Any]]:
        return copy.deepcopy(self._plant.get("computed_envelopes", []))

    def get_envelope(self, env_id: str) -> dict[str, Any] | None:
        for env in self._plant.get("computed_envelopes", []):
            if env["id"] == env_id:
                return copy.deepcopy(env)
        return None

    def list_relief_protections(self, equipment_tags: set[str] | list[str] | None = None) -> dict[str, Any]:
        """Return `:ReliefValve -[:PROTECTS]-> :Equipment` links from the in-memory plant graph."""
        _, rels, by_key = self._index()
        tag_filter = set(equipment_tags) if equipment_tags is not None else None
        links: list[dict[str, str]] = []
        seen: set[tuple[str, str]] = set()
        for rel in rels:
            if rel.get("type") != "PROTECTS":
                continue
            src = by_key.get(rel.get("from"))
            dst = by_key.get(rel.get("to"))
            if src and dst and "ReliefValve" in src.get("labels", []) and "Equipment" in dst.get("labels", []):
                psv_tag = str(src.get("props", {}).get("tag") or "")
                eq_tag = str(dst.get("props", {}).get("tag") or "")
                if psv_tag and eq_tag and (tag_filter is None or eq_tag in tag_filter):
                    pair = (psv_tag, eq_tag)
                    if pair not in seen:
                        seen.add(pair)
                        links.append({"psv_tag": psv_tag, "protects_tag": eq_tag})
        links.sort(key=lambda r: (r["protects_tag"], r["psv_tag"]))
        return {"queried": True, "source": "memory_graph", "links": links}

    def project_schedule_4_2(self, schedule_doc: dict[str, Any]) -> dict[str, int]:
        """Materialize 4.2 Activity, LogisticsObject, and Permit nodes with canonical Equipment/Area links."""
        with self._lock:
            nodes = self._plant["nodes"]
            rels = self._plant["rels"]
            # Remove any prior 4.2 projection so repeated calls stay idempotent
            prior_42_keys = {
                n["key"]
                for n in nodes
                if any(lbl in {"Activity", "LogisticsObject", "Permit"} for lbl in n.get("labels", []))
            }
            if prior_42_keys:
                self._plant["nodes"] = [n for n in nodes if n["key"] not in prior_42_keys]
                self._plant["rels"] = [
                    r for r in rels if r.get("from") not in prior_42_keys and r.get("to") not in prior_42_keys
                ]
                nodes = self._plant["nodes"]
                rels = self._plant["rels"]

            eq_key_by_tag = {
                str(n["props"]["tag"]): n["key"]
                for n in nodes
                if "Equipment" in n.get("labels", []) and n.get("props", {}).get("tag")
            }
            area_key_by_code = {
                str(n["props"]["code"]): n["key"]
                for n in nodes
                if "Area" in n.get("labels", []) and n.get("props", {}).get("code")
            }

            added_nodes = 0
            added_rels = 0

            for act in schedule_doc.get("activities", []):
                akey = f"act:{act['activity_id']}"
                nodes.append(
                    {
                        "key": akey,
                        "labels": ["Activity"],
                        "props": {
                            "activity_id": str(act["activity_id"]),
                            "name": str(act["name"]),
                            "area": str(act["area"]),
                            "primary_craft": str(act["primary_craft"]),
                            "current_start_shift": int(act["current_start_shift"]),
                            "current_finish_shift": int(act["current_finish_shift"]),
                            "is_critical": bool(act.get("is_critical", False)),
                        },
                    }
                )
                added_nodes += 1
                for eq_tag in act.get("equipment_tags", []):
                    eq_key = eq_key_by_tag.get(str(eq_tag))
                    if eq_key:
                        rels.append({"from": akey, "to": eq_key, "type": "SCHEDULED_FOR", "props": {}})
                        added_rels += 1

            for lo in schedule_doc.get("logistics_objects", []):
                lkey = f"log:{lo['object_id']}"
                affected_areas = sorted(affected_areas_for_logistics(lo))
                nodes.append(
                    {
                        "key": lkey,
                        "labels": ["LogisticsObject"],
                        "props": {
                            "object_id": str(lo["object_id"]),
                            "name": str(lo["name"]),
                            "area": str(lo["area"]),
                            "affected_areas": affected_areas,
                            "hazard_type": str(lo["hazard_type"]),
                            "radius_m": float(lo.get("radius_m", 0.0)),
                            "active_start_shift": int(lo["active_start_shift"]),
                            "active_end_shift": int(lo["active_end_shift"]),
                        },
                    }
                )
                added_nodes += 1
                for acode in affected_areas:
                    area_key = area_key_by_code.get(acode)
                    if area_key:
                        rels.append({"from": lkey, "to": area_key, "type": "OCCUPIES_ZONE", "props": {}})
                        added_rels += 1

            for ptw in schedule_doc.get("permits", []):
                pkey = f"ptw:{ptw['permit_id']}"
                nodes.append(
                    {
                        "key": pkey,
                        "labels": ["Permit"],
                        "props": {
                            "permit_id": str(ptw["permit_id"]),
                            "permit_type": str(ptw["permit_type"]),
                            "area": str(ptw["area"]),
                            "status": str(ptw.get("status", "draft_planned")),
                            "start_shift": int(ptw["start_shift"]),
                            "end_shift": int(ptw["end_shift"]),
                        },
                    }
                )
                added_nodes += 1
                eq_key = eq_key_by_tag.get(str(ptw.get("equipment_tag", "")))
                if eq_key:
                    rels.append({"from": pkey, "to": eq_key, "type": "PERMITTED_FOR", "props": {}})
                    added_rels += 1

            return {"added_nodes": added_nodes, "added_rels": added_rels}

    def get_equipment_schedule_links(self, equipment_tag: str) -> dict[str, Any]:
        """Traverse 4.2 graph links from an Equipment tag to its Activity, Permit, and area LogisticsObject nodes."""
        nodes, rels, by_key = self._index()
        eq_node = next(
            (n for n in nodes if "Equipment" in n.get("labels", []) and n.get("props", {}).get("tag") == equipment_tag),
            None,
        )
        if eq_node is None:
            return {
                "equipment_tag": equipment_tag,
                "graph_available": True,
                "activities": [],
                "permits": [],
                "logistics_objects": [],
            }
        eq_key = eq_node["key"]
        area_code = str(eq_node.get("props", {}).get("area", ""))
        area_key = next(
            (n["key"] for n in nodes if "Area" in n.get("labels", []) and n.get("props", {}).get("code") == area_code),
            None,
        )

        activities: list[dict[str, Any]] = []
        permits: list[dict[str, Any]] = []
        logistics: list[dict[str, Any]] = []
        for r in rels:
            if r.get("type") == "SCHEDULED_FOR" and r.get("to") == eq_key and r.get("from") in by_key:
                activities.append(copy.deepcopy(by_key[r["from"]]["props"]))
            elif r.get("type") == "PERMITTED_FOR" and r.get("to") == eq_key and r.get("from") in by_key:
                permits.append(copy.deepcopy(by_key[r["from"]]["props"]))
            elif area_key and r.get("type") == "OCCUPIES_ZONE" and r.get("to") == area_key and r.get("from") in by_key:
                logistics.append(copy.deepcopy(by_key[r["from"]]["props"]))
        activities.sort(key=lambda a: a["activity_id"])
        permits.sort(key=lambda p: p["permit_id"])
        logistics.sort(key=lambda lo: lo["object_id"])
        return {
            "equipment_tag": equipment_tag,
            "graph_available": True,
            "area": area_code,
            "activities": activities,
            "permits": permits,
            "logistics_objects": logistics,
        }

    def export_snapshot(self) -> dict[str, Any]:
        nodes, rels, _ = self._index()
        return {
            "equipment_tags": sorted(n["props"]["tag"] for n in nodes if "Equipment" in n["labels"]),
            "envelope_ids": sorted(n["props"]["id"] for n in nodes if "IsolationEnvelope" in n["labels"]),
            "sheet_ids": sorted(n["props"]["number"] for n in nodes if "PidSheet" in n["labels"]),
            "boundary_valve_count": sum(1 for r in rels if r["type"] == "BOUNDED_BY"),
            "envelopes": self.list_envelopes(),
        }

    def export_cypher(
        self,
        exercise_id: str = "EX-DEMO",
        scope_nodes: list[dict[str, Any]] | None = None,
        scope_rels: list[dict[str, Any]] | None = None,
    ) -> str:
        stored_nodes, stored_rels = self._scope_by_exercise.get(exercise_id, ([], []))
        return export_browser_cypher(
            plant_nodes=self._plant["nodes"],
            plant_rels=self._plant["rels"],
            scope_nodes=scope_nodes if scope_nodes is not None else stored_nodes,
            scope_rels=scope_rels if scope_rels is not None else stored_rels,
        )
