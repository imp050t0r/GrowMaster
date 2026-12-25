"""How many valves the pump can feed at once. Pure calculations, no hardware."""
import json
import math
from dataclasses import dataclass, field

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models import IrrigationHydraulics


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, str_strip_whitespace=True)


class Pipe(_Input):
    id: str = Field(pattern=r"^[a-z0-9_-]{1,40}$")
    name: str = Field(min_length=1, max_length=80)
    emitter_spacing_cm: float = Field(gt=0, le=1000)
    emitter_flow_l_h: float = Field(gt=0, le=1000)
    rated_pressure_bar: float = Field(gt=0, le=10)
    max_pressure_bar: float | None = Field(default=None, gt=0, le=16)
    pressure_compensating: bool = False
    # Pressure behind a regulator in front of the pipe; empty means none is fitted.
    regulator_bar: float | None = Field(default=None, gt=0, le=10)


class BedPipes(_Input):
    pipe_id: str
    lines: int = Field(ge=1, le=50)
    length_m: float = Field(gt=0, le=1000)


class Hydraulics(_Input):
    pump_flow_m3_h: float | None = Field(default=None, gt=0, le=500)
    pressure_bar: float | None = Field(default=None, gt=0, le=10)
    reserve_pct: float = Field(default=10, ge=0, le=60)
    max_open_valves: int = Field(default=4, ge=1, le=72)
    daily_test: bool = False
    pipes: list[Pipe] = Field(default_factory=list, max_length=30)
    beds: dict[int, BedPipes] = Field(default_factory=dict)

    @model_validator(mode="after")
    def references(self):
        ids = [pipe.id for pipe in self.pipes]
        if len(ids) != len(set(ids)):
            raise ValueError("Vsaka vrsta cevi mora biti vpisana samo enkrat.")
        if any(bed.pipe_id not in ids for bed in self.beds.values()):
            raise ValueError("Gredica uporablja vrsto cevi, ki je ni na seznamu.")
        return self

    @property
    def available_l_min(self):
        if self.pump_flow_m3_h is None:
            return None
        return self.pump_flow_m3_h * 1000 / 60 * (1 - self.reserve_pct / 100)


def load_hydraulics(db, farm_id):
    row = db.get(IrrigationHydraulics, farm_id)
    return Hydraulics.model_validate_json(row.parameters) if row else Hydraulics()


def save_hydraulics(db, farm_id, value):
    row = db.get(IrrigationHydraulics, farm_id)
    if row is None:
        row = IrrigationHydraulics(farm_id=farm_id)
        db.add(row)
    row.parameters = value.model_dump_json()
    db.commit()


def bed_flow(settings, bed_id):
    """(l/min, problem). (None, None) means that no pipe is chosen for the bed."""
    chosen = settings.beds.get(bed_id)
    if chosen is None:
        return None, None
    pipe = next(item for item in settings.pipes if item.id == chosen.pipe_id)
    if settings.pressure_bar is None:
        return None, "Vpiši delovni tlak za frekvenčnikom."
    pressure = min(settings.pressure_bar, pipe.regulator_bar or settings.pressure_bar)
    if pipe.max_pressure_bar is not None and pressure > pipe.max_pressure_bar + 1e-9:
        return None, (f"Cev »{pipe.name}« prenese največ {pipe.max_pressure_bar:g} bar, dobi pa {pressure:g} bar. "
                      "Potrebuje regulator tlaka.")
    # Ordinary emitters follow the square root of pressure; compensating ones hold their rated flow.
    factor = 1 if pipe.pressure_compensating else math.sqrt(pressure / pipe.rated_pressure_bar)
    emitters = chosen.lines * chosen.length_m / (pipe.emitter_spacing_cm / 100)
    return emitters * pipe.emitter_flow_l_h * factor / 60, None


@dataclass(frozen=True)
class Run:
    key: str
    seconds: int
    flow_l_min: float
    info: dict = field(default_factory=dict, compare=False)


def schedule(runs, available_l_min, max_open):
    """Open the longest runs first and add a valve whenever enough water is left.

    Every run must fit on its own. At no moment does the sum exceed the limit.
    """
    pending = sorted(runs, key=lambda run: (-run.seconds, -run.flow_l_min))
    if any(run.seconds < 1 or run.flow_l_min > available_l_min + 1e-9 for run in pending) or max_open < 1:
        raise ValueError("A run does not fit the available water.")
    now, active, placed, steps = 0, [], [], []
    while pending or active:
        for run in list(pending):
            used = sum(item.flow_l_min for item, _ in active)
            if len(active) < max_open and used + run.flow_l_min <= available_l_min + 1e-9:
                active.append((run, now + run.seconds))
                placed.append((run, now, now + run.seconds))
                pending.remove(run)
        following = min(end for _, end in active)
        steps.append({"start": now, "end": following, "keys": [run.key for run, _ in active],
                      "flow_l_min": round(sum(run.flow_l_min for run, _ in active), 1)})
        now = following
        active = [(run, end) for run, end in active if end > now]
    return placed, steps, now
