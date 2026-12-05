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
