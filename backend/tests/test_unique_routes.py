import json
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi import HTTPException

from app import backup_routes
from app.backup_service import prepare_restore_sql

# app.server adds middleware to the shared app, so it is inspected in its own process.
INSPECT_SERVER = """
import json
from collections import defaultdict
from fastapi import APIRouter
from app import server

routes = list(server.app.routes)
for value in vars(server).values():
    if isinstance(value, APIRouter):
        routes.extend(value.routes)
handlers = defaultdict(set)
for route in routes:
    for method in getattr(route, "methods", None) or ():
        handlers[f"{method} {route.path}"].add(route.endpoint)
print(json.dumps({
    "all": sorted(handlers),
    "repeated": sorted(key for key, found in handlers.items() if len(found) > 1),
    "admin": [server.requires_admin_license(path) for path in (
        "/api/system/backups/restore",
        "/api/system/backups/a.gmbak/restore",
        "/api/system/backups",
    )],
}))
"""


@pytest.fixture(scope="module")
def server_info():
    result = subprocess.run(
        [sys.executable, "-c", INSPECT_SERVER],
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True, text=True, check=True,
    )
    return json.loads(result.stdout.splitlines()[-1])


def test_every_address_is_registered_once(server_info):
    # FastAPI silently ignores the second handler of a repeated address.
    assert "POST /api/system/backups/restore" in server_info["all"]
    assert "POST /api/system/backups/{name}/restore" in server_info["all"]
    assert server_info["repeated"] == []


def test_both_restores_need_admin_license(server_info):
    assert server_info["admin"] == [True, True, False]


def test_gmbak_restore_uses_name_and_needs_confirmation(monkeypatch):
    calls = []
    monkeypatch.setattr(
        backup_routes, "restore_backup", lambda name: calls.append(name) or {"restored": name}
    )
    with pytest.raises(HTTPException) as error:
        backup_routes.restore("a.gmbak", backup_routes.RestoreRequest(confirm="NE"))
    assert error.value.status_code == 422
    assert calls == []
    result = backup_routes.restore("a.gmbak", backup_routes.RestoreRequest(confirm="OBNOVI"))
    assert calls == ["a.gmbak"]
    assert result["restored"] == "a.gmbak"


def test_restore_script_supports_newer_client_and_limits_lock_wait():
    sql = prepare_restore_sql(
        b"SET lock_timeout = 0;\nSET transaction_timeout = 0;\nCREATE TABLE a();\n"
    )
    assert b"transaction_timeout" not in sql
    assert b"SET lock_timeout = '30s';" in sql
    assert b"DROP SCHEMA IF EXISTS public CASCADE;" in sql
    assert sql.endswith(b"CREATE TABLE a();\n")
