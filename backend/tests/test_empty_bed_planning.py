"""Empty beds share one seasonal planning suggestion."""
from datetime import date

import pytest

import app.main as main
from app.models import Bed, Task
from test_succession import setup


@pytest.mark.parametrize("review,expected", [
    (date(2026, 12, 28), date(2027, 1, 15)), (date(2026, 11, 1), date(2027, 1, 15)),
    (date(2027, 1, 14), date(2027, 1, 21)), (date(2026, 5, 4), date(2026, 5, 11))])
def test_empty_bed_planning_follows_the_season(review, expected):
    assert main.empty_bed_planning_date(review) == expected


def test_empty_beds_share_one_suggestion_until_it_is_done(setup):
    db = setup[0]
    db.add_all([Bed(farm_id=1, name=f"Z{i}", width_m=1, length_m=5, status="empty") for i in range(3)])
    db.commit()
    day = date(2026, 12, 28)
    planning = lambda when=day: [item for item in main.build_task_review(db, when, 7)["suggestions"]
                                 if item["task_type"] == "bed_planning"]
    assert len(planning()) == 1
    assert planning()[0]["bed_id"] is None and "Z0, Z1, Z2" in planning()[0]["title"]
    task = Task(farm_id=1, title="Načrt", task_type="bed_planning", due_date=date(2027, 1, 15))
    db.add(task)
    db.commit()
    assert planning() == []
    task.status = "completed"
    db.commit()
    assert planning() == []
    assert len(planning(date(2027, 2, 20))) == 1
