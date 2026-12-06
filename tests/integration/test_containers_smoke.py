"""Opt-in Docker integration smoke tests using testcontainers-python (D22).

Run explicitly when Docker and `testcontainers` are available:
  uv run --no-project --with testcontainers --with "psycopg[binary]" --with pytest \\
    python -m pytest -m integration tests/integration -v

Excluded from default `scripts/check.sh` so offline and non-Docker runs stay fast.
"""
from __future__ import annotations

import shutil
import subprocess

import pytest


def _docker_daemon_available() -> bool:
    if shutil.which("docker") is None:
        return False
    proc = subprocess.run(["docker", "info"], capture_output=True, text=True, check=False)
    return proc.returncode == 0


@pytest.mark.integration
def test_postgres_scoped_readonly_role_blocks_workflow_state_schema():
    """Verify a scoped read-only Unit 5A DB role reads historian rows and is denied workflow_state.users."""
    pytest.importorskip("testcontainers.postgres")
    psycopg = pytest.importorskip("psycopg")
    if not _docker_daemon_available():
        pytest.skip("Docker daemon is not running; skipping opt-in testcontainers integration test")

    from testcontainers.postgres import PostgresContainer

    with PostgresContainer("postgres:16-alpine") as pg:
        admin_dsn = pg.get_connection_url().replace("postgresql+psycopg2://", "postgresql://")
        with psycopg.connect(admin_dsn, autocommit=True) as conn:
            conn.execute("CREATE SCHEMA historian;")
            conn.execute("CREATE SCHEMA workflow_state;")
            conn.execute("CREATE TABLE historian.unit5a_ot (unit_id TEXT, tag TEXT, val DOUBLE PRECISION);")
            conn.execute("INSERT INTO historian.unit5a_ot VALUES ('5A', 'TT-5202', 384.2);")
            conn.execute("CREATE TABLE workflow_state.users (user_id TEXT, password_hash TEXT);")
            conn.execute("INSERT INTO workflow_state.users VALUES ('u1', 'argon2id-hash');")
            conn.execute("CREATE ROLE tar_u5a_ro LOGIN PASSWORD 'ro_pass';")
            conn.execute("REVOKE ALL ON SCHEMA public, workflow_state FROM PUBLIC;")
            conn.execute("GRANT USAGE ON SCHEMA historian TO tar_u5a_ro;")
            conn.execute("GRANT SELECT ON historian.unit5a_ot TO tar_u5a_ro;")

        ro_dsn = (
            f"postgresql://tar_u5a_ro:ro_pass@{pg.get_container_host_ip()}:{pg.get_exposed_port(5432)}/{pg.dbname}"
        )
        with psycopg.connect(ro_dsn) as ro_conn:
            rows = ro_conn.execute("SELECT unit_id, tag, val FROM historian.unit5a_ot WHERE unit_id = '5A';").fetchall()
            assert rows == [("5A", "TT-5202", 384.2)]
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                ro_conn.execute("SELECT * FROM workflow_state.users;")


@pytest.mark.integration
def test_neo4j_5_26_schedule_4_2_projection_and_cross_area_traversal():
    """Verify Neo4jPlantStore.project_schedule_4_2 and get_equipment_schedule_links against real Neo4j 5.26."""
    pytest.importorskip("testcontainers.neo4j")
    pytest.importorskip("neo4j")
    if not _docker_daemon_available():
        pytest.skip("Docker daemon is not running; skipping opt-in testcontainers integration test")

    import sys
    from pathlib import Path
    from testcontainers.neo4j import Neo4jContainer

    repo_root = Path(__file__).resolve().parents[2]
    twin_backend = repo_root / "apps" / "twin" / "backend"
    if str(twin_backend) not in sys.path:
        sys.path.insert(0, str(twin_backend))

    from twin.neo4j_store import Neo4jPlantStore

    with Neo4jContainer("neo4j:5.26-community") as neo:
        store = Neo4jPlantStore(
            uri=neo.get_connection_url(),
            user=neo.username,
            password=neo.password,
            shapes_path=repo_root / "specs" / "shapes.ttl",
        )
        try:
            with store._driver.session(database=store.database) as s:
                s.run("MERGE (:TwinNode:Area {key: 'area:510-C', code: '510-C'})")
                s.run("MERGE (:TwinNode:Area {key: 'area:510-D', code: '510-D'})")
                s.run("MERGE (:TwinNode:Area {key: 'area:510-G', code: '510-G'})")
                s.run("MERGE (:TwinNode:Equipment {key: 'eq:H-5101', tag: 'H-5101', area: '510-D'})")
            store.project_schedule_4_2(
                {
                    "activities": [
                        {
                            "activity_id": "ACT-5A-180",
                            "name": "H-5101 Weld Repair",
                            "area": "510-D",
                            "primary_craft": "welder",
                            "is_critical": False,
                            "current_start_shift": 22,
                            "current_finish_shift": 35,
                            "equipment_tags": ["H-5101"],
                        }
                    ],
                    "permits": [
                        {
                            "permit_id": "PTW-5A-005",
                            "permit_type": "hot_work",
                            "area": "510-D",
                            "equipment_tag": "H-5101",
                            "start_shift": 22,
                            "end_shift": 35,
                            "status": "draft_planned",
                        }
                    ],
                    "logistics_objects": [
                        {
                            "object_id": "RT-ZONE-5A-01",
                            "name": "Gamma Radiography Exclusion Perimeter 510-C/D",
                            "area": "510-C",
                            "hazard_type": "radiography",
                            "radius_m": 35.0,
                            "active_start_shift": 24,
                            "active_end_shift": 28,
                        },
                        {
                            "object_id": "CR-5A-02",
                            "name": "Mobile Crane 510-G",
                            "area": "510-G",
                            "hazard_type": "heavy_lift",
                            "radius_m": 25.0,
                            "active_start_shift": 10,
                            "active_end_shift": 20,
                        },
                    ],
                }
            )
            links = store.get_equipment_schedule_links("H-5101")
            assert links["graph_available"] is True
            assert [a["activity_id"] for a in links["activities"]] == ["ACT-5A-180"]
            assert [p["permit_id"] for p in links["permits"]] == ["PTW-5A-005"]
            assert [lo["object_id"] for lo in links["logistics_objects"]] == ["RT-ZONE-5A-01"]
        finally:
            store.close()
