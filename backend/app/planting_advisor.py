from datetime import date, timedelta
import json
from pathlib import Path


_DATA_FILE = Path(__file__).with_name("data") / "rotation_rules.json"


def _load_rules() -> dict:
    with _DATA_FILE.open("r", encoding="utf-8") as handle:
        return json.load(handle)


_RULES = _load_rules()
MIXTURE_ROTATION_FAMILIES = {
    name: set(families)
    for name, families in _RULES["mixture_rotation_families"].items()
}
WARM_SEASON_CROPS = set(_RULES["warm_season_crops"])
WINTER_FRIENDLY_CROPS = set(_RULES["winter_friendly_crops"])
ROTATION_RULES = _RULES["rotation"]
DEFAULT_ROTATION_YEARS = 4
# A leaf mix with an unlisted composition may contain any common leaf family.
UNKNOWN_MIXTURE_FAMILIES = {"Asteraceae", "Amaranthaceae", "Brassicaceae"}
NOT_BED_CROP_FAMILIES = {"Pleurotaceae"}  # Mushrooms are not grown in beds.


def rotation_families(
    crop_name: str,
    crop_family: str,
    variety_name: str | None = None,
) -> set[str]:
    if crop_name == "Baby leaf mešanica" and variety_name:
        if variety_name in MIXTURE_ROTATION_FAMILIES:
            return MIXTURE_ROTATION_FAMILIES[variety_name]
    if crop_family == "Mešanica":
        return set(UNKNOWN_MIXTURE_FAMILIES)
    return {crop_family}


def rotation_years() -> int:
    return max(1, int(ROTATION_RULES.get("history_years", DEFAULT_ROTATION_YEARS)))


def _years_before(value: date, years: int) -> date:
    try:
        return value.replace(year=value.year - years)
    except ValueError:  # 29 February
        return value.replace(year=value.year - years, day=28)


def last_growing_day(planting) -> date:
    """Last known day on the bed; a completed cycle may end long after sowing."""
    return max(planting.sowing_date, getattr(planting, "completed_on", None) or planting.sowing_date)


def families_by_year(cycles, start: date, last_crop_family: str | None = None) -> list[set[str]]:
    """Group (last day, families) by full years before start; index 0 is the last year.

    Cycles that ended in the start's own calendar year belong to the same season
    and are left out: see same_season_families.
    Returns an empty list only when nothing is known about the bed.
    """
    cycles = list(cycles)
    if not cycles:
        return [{last_crop_family}] if last_crop_family else []
    limits = [_years_before(start, years) for years in range(1, rotation_years() + 1)]
    grouped = [set() for _ in limits]
    for day, families in cycles:
        if day.year == start.year:
            continue
        for index, limit in enumerate(limits):
            if day >= limit:
                grouped[index] |= families
                break
    return grouped


def same_season_families(cycles, start: date) -> set[str]:
    """Families already grown on the bed in the start's calendar year.

    Repeated sowings of one family within a season are one rotation year.
    """
    return set().union(*(families for day, families in cycles if day.year == start.year))


def planting_season_families(plantings, start: date) -> set[str]:
    return same_season_families(
        ((last_growing_day(p), rotation_families(p.crop.name, p.crop.family, p.variety.name)) for p in plantings), start)


def planting_families_by_year(plantings, start: date, last_crop_family: str | None = None) -> list[set[str]]:
    return families_by_year(
        ((last_growing_day(p), rotation_families(p.crop.name, p.crop.family, p.variety.name)) for p in plantings),
        start, last_crop_family)


LEAF_CUT_METHODS = {"baby_leaf", "cut_and_regrow", "leaf"}


def _harvest_methods(variety) -> set[str]:
    return {item.strip() for item in (variety.harvest_methods or "").split(",") if item.strip()}


# Fruit crops are picked for weeks even when a catalog variety only lists the first
# harvest. Cautious starting picking periods in days; a variety's own value wins.
PICKED_FRUIT_CROPS = {
    "Bamija": 60, "Karela": 60, "Lauki": 60, "Rebrasta bučka": 60, "Gobasta bučka": 60, "Chichinda": 60,
    "Tinda": 45, "Guar": 45, "Kumara": 45, "Bučka": 45, "Indijski jajčevec": 70, "Jajčevec": 70,
    "Paprika": 60, "Feferon": 60, "Indijski čili": 49, "Nepalski zeleni čili": 49, "Paradižnik": 60,
    "Fižol": 30, "Grah": 21, "Bob": 21,
}


def _default_picking(variety) -> int:
    return PICKED_FRUIT_CROPS.get(getattr(getattr(variety, "crop", None), "name", None), 0)


def repeated_harvest(variety) -> bool:
    """True when the bed stays occupied after the first harvest.

    Leaf crops are cut once and the bed is sown again, also when the variety
    could regrow. A planned regrowth is recorded as an explicit release date.
    """
    methods = _harvest_methods(variety)
    return (bool(methods & {"green_fruit", "pods", "flushes"}) or methods == {"outer_leaves"}
            or (variety.harvest_duration_days or 0) > 1 or _default_picking(variety) > 0)


def picking_days(variety) -> int:
    """Days of repeated picking after the first harvest, 0 when single or unknown."""
    duration = variety.harvest_duration_days or _default_picking(variety)
    return duration if repeated_harvest(variety) and duration > 1 else 0


def is_leaf_cut(variety) -> bool:
    return bool(_harvest_methods(variety) & LEAF_CUT_METHODS) and not repeated_harvest(variety)


def _months(value: str | None) -> set[int]:
    return {int(item) for item in (value or "").split(",") if item.strip().isdigit()}


def variety_seasonal_assessment(crop, variety, field_date: date, location: str | None = None) -> tuple[int, str, str | None]:
    """Use the cultivar's own planting calendar; fall back to crop-level rules.

    field_date is when the crop enters the bed (sowing or transplanting).
    location is the bed's: outdoor, protected, or None when not recorded.
    """
    outdoor, protected = _months(variety.outdoor_months), _months(variety.protected_months)
    if not outdoor and not protected:
        return seasonal_assessment(crop.name, crop.category, field_date)
    if location == "protected":
        if field_date.month in (protected or outdoor):
            return 15, "Termin ustreza koledarju sorte za tunel.", None
        if field_date.month in outdoor:
            return 5, "Termin ustreza koledarju sorte za prosto.", "Koledar sorte v tem mesecu predvideva gojenje na prostem; preveri vročino v tunelu."
        return -60, "Termin je zunaj koledarja sorte.", "Sorta v tem mesecu tudi v tunelu ni predvidena za setev ali saditev."
    if field_date.month in outdoor:
        return 15, "Termin ustreza koledarju sorte za prosto.", None
    if field_date.month in protected and location == "outdoor":
        return -60, "Termin ustreza samo zaščitenemu prostoru.", "Sorta je v tem mesecu primerna samo za tunel, gredica pa je na prostem."
    if field_date.month in protected:
        return 0, "Termin ustreza koledarju sorte samo v zaščitenem prostoru.", (
            "Sorta je v tem mesecu primerna samo za tunel ali rastlinjak."
        )
    return -60, "Termin je zunaj koledarja sorte.", "Sorta v tem mesecu ni predvidena za setev ali saditev."


_TOLERANCE = {"nizka": 0, "srednja": 1, "visoka": 2}


def climate_fit(variety, month: int) -> int:
    """0 to 2: the cultivar's heat tolerance in summer or cold tolerance in the cool months."""
    if month in (6, 7, 8):
        return _TOLERANCE.get(getattr(variety, "heat_tolerance", None), 1)
    if month in (10, 11, 12, 1, 2, 3):
        return _TOLERANCE.get(getattr(variety, "cold_tolerance", None), 1)
    return 0


def has_seed(crop, variety, stocked) -> bool:
    return (crop.name.casefold(), variety.name.casefold()) in stocked


def best_variety(crop, field_date: date, maturity, location: str | None = None, stocked=frozenset()):
    """In-season cultivar with seed on hand, then climate fit, then speed; None when none fits."""
    if crop.family in NOT_BED_CROP_FAMILIES:
        return None
    options = [(-variety_seasonal_assessment(crop, v, field_date, location)[0], not has_seed(crop, v, stocked),
                -climate_fit(v, field_date.month), maturity(v, field_date), v.name, v.id, v)
               for v in crop.varieties]
    options = [item for item in options if item[0] < 60]
    return min(options, key=lambda item: item[:6])[6] if options else None


SEASONS = (("spring", "Pomlad", (3, 4, 5)), ("summer", "Poletje", (6, 7, 8)), ("autumn", "Jesen", (9, 10, 11)))


def season_varieties(crop, months, maturity, location: str | None = "outdoor", stocked=frozenset(), limit: int = 3) -> list[dict]:
    """Cultivars that may enter the bed in these months, best first.

    Order: seed on hand, months covered, climate fit, speed. Months that only suit
    the crop with a warning do not count, so nothing is offered out of season.
    """
    if crop.family in NOT_BED_CROP_FAMILIES:
        return []
    rows = []
    for variety in crop.varieties:
        fitting = [month for month in months
                   if variety_seasonal_assessment(crop, variety, date(2027, month, 15), location)[0] > 0]
        if not fitting:
            continue
        fit = sum(climate_fit(variety, month) for month in fitting) / len(fitting)
        days = maturity(variety, date(2027, fitting[0], 15))
        seed = has_seed(crop, variety, stocked)
        reasons = []
        if seed:
            reasons.append("seme je v zalogi")
        if months == (6, 7, 8) and variety.heat_tolerance == "visoka":
            reasons.append("dobro prenaša vročino")
        elif months != (6, 7, 8) and variety.cold_tolerance == "visoka":
            reasons.append("dobro prenaša mraz")
        rows.append(((not seed, -len(fitting), -fit, days, variety.name), {
            "variety_id": variety.id, "variety": variety.name, "months": fitting,
            "maturity_days": days, "in_stock": seed, "reasons": reasons}))
    return [row for _, row in sorted(rows, key=lambda item: item[0])[:limit]]


def seasonal_assessment(
    crop_name: str,
    crop_category: str,
    sowing_date: date,
) -> tuple[int, str, str | None]:
    month = sowing_date.month
    if crop_name in WARM_SEASON_CROPS:
        if month in (3, 4, 5, 6):
            return 15, "Termin je primeren za toploljubno kulturo.", None
        if month == 7:
            return 0, "Termin je pozen za toploljubno kulturo.", (
                "Preveri dolžino preostale rastne sezone ali uporabi zaščiten prostor."
            )
        return -60, "Termin ni običajen za toploljubno kulturo.", (
            "Pred setvijo preveri temperaturo in možnost zaščitene pridelave."
        )
    if crop_category == "Baby leaf":
        if month in (3, 4, 5, 8, 9, 10):
            return 15, "Termin je zelo primeren za baby-leaf pridelavo.", None
        return 6, "Baby leaf omogoča kratek in prilagodljiv rastni cikel.", None
    if month in (12, 1, 2):
        if crop_name in WINTER_FRIENDLY_CROPS:
            return 10, "Kultura je primerna za hladnejši del leta.", None
        return -25, "Zimski termin zahteva dodatno presojo.", (
            "Upoštevaj nizke temperature, svetlobo in morebitno zaščito posevka."
        )
    return 5, "Termin je sezonsko sprejemljiv.", None


def score_candidate(
    candidate_families: set[str],
    recent_family_sets: list[set[str]],
    maturity_days: int,
    seasonal_score: int,
    has_plan_conflict: bool,
    previous_yield_per_m2: float | None,
    season_families: set[str] | frozenset = frozenset(),
) -> dict:
    score = 70 + seasonal_score
    reasons: list[str] = []
    warnings: list[str] = []

    # recent_family_sets is grouped by year (families_by_year), newest first.
    years = rotation_years()
    penalties = ROTATION_RULES.get("same_family_penalties", {})
    different_family_bonus = int(ROTATION_RULES.get("different_family_bonus", 25))

    repeated_at: int | None = None
    for index, previous_families in enumerate(recent_family_sets[:years]):
        if candidate_families & previous_families:
            repeated_at = index
            break
    if repeated_at is None and candidate_families & season_families:
        # Staying with this season's family keeps the others free for later years.
        score += different_family_bonus + 10
        reasons.append("Ista družina kot prej v tej sezoni; v kolobarju šteje kot eno leto in ohrani druge družine za naslednja leta.")
    elif repeated_at is None:
        score += different_family_bonus
        if recent_family_sets:
            reasons.append(
                f"Te rastlinske družine na gredici ni bilo v zadnjih {years} letih."
            )
        else:
            reasons.append("Za gredico še ni zabeležene kolobarske omejitve.")
    elif repeated_at == 0:
        score += int(penalties.get("previous_cycle", -65))
        warnings.append("Ista rastlinska družina je bila na gredici v zadnjem letu.")
    elif repeated_at == 1:
        score += int(penalties.get("two_cycles_ago", -35))
        warnings.append("Ista rastlinska družina je bila na gredici pred manj kot 2 letoma.")
    else:
        score += int(penalties.get("within_history", -15))
        warnings.append(
            f"Ista rastlinska družina je bila na gredici v zadnjih {years} letih."
        )

    if has_plan_conflict:
        score -= 70
        warnings.append("Termin se prekriva z že načrtovano zasaditvijo gredice.")
    else:
        reasons.append("V terminu ni prekrivanja z načrtovanimi zasaditvami.")

    if maturity_days <= 45:
        score += 12
        reasons.append(f"Kratek predvideni cikel: približno {maturity_days} dni.")
    elif maturity_days <= 90:
        score += 7
        reasons.append(f"Predvideni cikel je približno {maturity_days} dni.")
    elif maturity_days > 180:
        score -= 8
        warnings.append(f"Predvideni cikel je dolg: približno {maturity_days} dni.")

    if previous_yield_per_m2 is not None and previous_yield_per_m2 > 0:
        score += min(12, round(previous_yield_per_m2))
        reasons.append(
            "Kultura ima na tej gredici zabeležen pridelek "
            f"{previous_yield_per_m2:.2f} kg/m²."
        )

    if score >= 100 and not warnings:
        rating = "recommended"
        rating_label = "Zelo primerno"
    elif score >= 70:
        rating = "acceptable"
        rating_label = "Primerno"
    else:
        rating = "caution"
        rating_label = "Previdno"
    return {
        "score": max(0, score),
        "rating": rating,
        "rating_label": rating_label,
        "reasons": reasons,
        "warnings": warnings,
    }
