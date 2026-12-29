"""The first page load requests the sales settings several times in parallel."""
import pytest
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import Session

from app.database import Base
from app.main import get_sales_settings
from app.models import Farm, SalesSettings


@pytest.fixture
def engine(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'first-load.db'}")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(Farm(id=1, name="Prva kmetija"))
        db.commit()
    yield engine
    engine.dispose()


def test_settings_created_by_a_parallel_request_are_reused(engine):
    with Session(engine, expire_on_commit=False) as db:
        def other_request_wins(session, *_):
            with Session(engine) as other:
                other.add(SalesSettings(farm_id=1, basic_agriculture_invoice_exemption=True, seller_name="Drugi"))
                other.commit()

        event.listen(db, "before_flush", other_request_wins, once=True)
        assert get_sales_settings(db).seller_name == "Drugi"
        assert db.scalar(select(func.count()).select_from(SalesSettings)) == 1


def test_settings_are_created_once(engine):
    with Session(engine) as db:
        assert get_sales_settings(db).seller_name == "Prva kmetija"
    with Session(engine) as db:
        assert get_sales_settings(db).seller_name == "Prva kmetija"
