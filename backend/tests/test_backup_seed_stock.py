"""Seed lots live in a file outside the database, so backups must carry them explicitly."""
import hashlib
import json
from pathlib import Path
import re

import pytest

from app import backups
from app.seed_inventory_service import create_lot, inventory_path, list_lots
from test_succession import setup


@pytest.fixture
def db(setup, tmp_path, monkeypatch):
    monkeypatch.setenv("GROWMASTER_SEED_INVENTORY_FILE", str(tmp_path / "seed.json"))
    create_lot({"crop": "Rukola", "unit": "g", "quantity": 100})
    return setup[0]


def crops():
    return [lot["crop"] for lot in list_lots()]


def test_seed_stock_survives_backup_and_restore(db):
    content, _ = backups.create_backup_bytes(db)
    inventory_path().unlink()
    backups.restore_parsed_backup(db, backups.parse_backup(content))
    assert crops() == ["Rukola"]


def test_backup_without_seed_stock_keeps_the_current_lots(db):
    document = json.loads(backups.create_backup_bytes(db)[0])
    del document["payload"]["seed_inventory"]
    document["checksum_sha256"] = hashlib.sha256(backups.canonical_json(document["payload"])).hexdigest()
    create_lot({"crop": "Solata", "unit": "g", "quantity": 5})
    backups.restore_parsed_backup(db, backups.parse_backup(json.dumps(document).encode()))
    assert crops() == ["Rukola", "Solata"]


def test_failed_restore_changes_no_seed_stock(db, monkeypatch):
    parsed = backups.parse_backup(backups.create_backup_bytes(db)[0])
    create_lot({"crop": "Solata", "unit": "g", "quantity": 5})

    def fail():
        raise RuntimeError("commit failed")

    monkeypatch.setattr(db, "commit", fail)
    with pytest.raises(backups.BackupRestoreError):
        backups.restore_parsed_backup(db, parsed)
    assert crops() == ["Rukola", "Solata"]


def test_damaged_seed_file_does_not_stop_backup_or_restore(db):
    good, _ = backups.create_backup_bytes(db)
    inventory_path().write_text("{", encoding="utf-8")
    assert backups.parse_backup(backups.create_backup_bytes(db)[0]).seed_inventory is None
    backups.restore_parsed_backup(db, backups.parse_backup(good))
    assert crops() == ["Rukola"]


def test_size_limit_is_the_same_everywhere():
    frontend = Path(__file__).resolve().parents[2] / "frontend"
    limit = backups.MAX_BACKUP_BYTES // (1024 * 1024)
    proxy = int(re.search(r"client_max_body_size (\d+)m;", (frontend / "nginx.conf").read_text(encoding="utf-8")).group(1))
    assert proxy > limit
    assert f"file.size > {limit} * 1024 * 1024" in (frontend / "src/backupCenter.js").read_text(encoding="utf-8")
