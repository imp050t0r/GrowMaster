"""Task titles and labor dates reflect the work actually recorded."""
from datetime import date, datetime

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import select

import app.main as main
from app.models import LaborEntry, Task, Worker
from app.schemas import TaskComplete, TaskCreate
from test_succession import setup


@pytest.fixture
def tasks(setup):
    db = setup[0]
    app = FastAPI()

    @app.post("/tasks", status_code=201)
    def create(payload: TaskCreate):
        return main.create_task(payload, db)

    return db, TestClient(app)


@pytest.mark.parametrize("title", ["", " ", "\t\r\n", "\u2003\u00a0"])
def test_blank_title_is_rejected_without_creating_task(tasks, title):
    db, client = tasks
    response = client.post("/tasks", json={"title": title, "due_date": "2026-01-01"})
    assert response.status_code == 422
    assert db.scalars(select(Task)).all() == []


def test_title_is_trimmed_before_validation_and_persistence(tasks):
    db, client = tasks
    title = "x" * 160
    response = client.post("/tasks", json={"title": f" \t{title}\n", "due_date": "2026-01-01"})
    assert response.status_code == 201
    assert response.json()["title"] == title
    assert db.get(Task, response.json()["id"]).title == title
    assert client.post("/tasks", json={"title": "x" * 161, "due_date": "2026-01-01"}).status_code == 422


@pytest.mark.parametrize("due_date", [date(2026, 1, 1), date(2027, 1, 1)])
def test_task_labor_uses_completion_date_not_due_date(tasks, monkeypatch, due_date):
    db, _ = tasks
    completed_at = datetime(2026, 12, 25, 23, 59, 59)

    class CompletionClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return completed_at

    monkeypatch.setattr(main, "datetime", CompletionClock)
    worker = Worker(farm_id=1, name="Task worker", hourly_rate_eur=12, active=True)
    db.add(worker)
    db.commit()
    created = main.create_task(TaskCreate(title="  Weed bed  ", due_date=due_date), db)
    payload = TaskComplete(worker_id=worker.id, duration_minutes=25)
    result = main.complete_task(created["id"], payload, db)
    task = db.get(Task, created["id"])
    entry = db.scalar(select(LaborEntry).where(LaborEntry.task_id == task.id))
    assert task.completed_at == completed_at
    assert task.due_date == due_date
    assert entry.work_date == completed_at.date()
    assert entry.duration_minutes == 25
    assert entry.hourly_rate_eur == 12
    assert entry.description == "Weed bed"
    assert result["status"] == "completed"
    with pytest.raises(HTTPException) as error:
        main.complete_task(task.id, payload, db)
    assert error.value.status_code == 409
    assert len(db.scalars(select(LaborEntry)).all()) == 1
