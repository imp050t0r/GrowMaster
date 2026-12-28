"""Read-only farm weather from Home Assistant: outdoor sensors and a daily forecast.

The forecast is advisory. It never starts irrigation, changes an entity or blocks a sowing.
"""
from datetime import date, datetime, timezone
import math
import os
import re
from threading import Lock
import time
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException
import httpx

from app import irrigation_routes

router = APIRouter(prefix="/api/weather", tags=["weather"])

FARM_TIMEZONE = ZoneInfo("Europe/Ljubljana")
FROST_C = 0.0
HEAVY_RAIN_MM = 10.0
STRONG_WIND_KMH = 40.0
FORECAST_DAYS = 8
SENSOR_MAX_AGE_SECONDS = 6 * 3600
CACHE_SECONDS = 600
FAILURE_CACHE_SECONDS = 60
WIND_TO_KMH = {"km/h": 1.0, "m/s": 3.6, "mph": 1.609344, "kn": 1.852, "ft/s": 1.09728}

_cache: dict = {"key": None, "expires": 0.0, "value": None}
_lock = Lock()


def number(value) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def celsius(value, unit) -> float | None:
    result = number(value)
    if result is None:
        return None
    return round((result - 32) / 1.8 if unit == "°F" else result, 1)


def millimetres(value, unit) -> float | None:
    result = number(value)
    if result is None:
        return None
    return round(result * {"in": 25.4, "cm": 10.0}.get(unit, 1.0), 1)


def kilometres_per_hour(value, unit) -> float | None:
    result = number(value)
    factor = WIND_TO_KMH.get(unit or "km/h")
    return None if result is None or factor is None else round(result * factor, 1)


def local_day(value) -> date | None:
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    # Home Assistant returns daily forecasts in UTC; local midnight can be the previous UTC day.
    return (moment.astimezone(FARM_TIMEZONE) if moment.tzinfo else moment).date()


def forecast_days(rows, attributes: dict) -> list[dict]:
    temperature_unit = attributes.get("temperature_unit")
    result: dict[date, dict] = {}
    for row in rows if isinstance(rows, list) else []:
        day = local_day(row.get("datetime")) if isinstance(row, dict) else None
        if day is None or day in result:
            continue
        low = celsius(row.get("templow"), temperature_unit)
        rain = millimetres(row.get("precipitation"), attributes.get("precipitation_unit"))
        wind = kilometres_per_hour(row.get("wind_speed"), attributes.get("wind_speed_unit"))
        alerts = []
        if low is not None and low <= FROST_C:
            alerts.append({"type": "frost", "text": f"zmrzal, najnižja {low:g} °C".replace(".", ",")})
        if rain is not None and rain >= HEAVY_RAIN_MM:
            alerts.append({"type": "rain", "text": f"močan dež, {rain:g} mm".replace(".", ",")})
        if wind is not None and wind >= STRONG_WIND_KMH:
            alerts.append({"type": "wind", "text": f"močan veter, {wind:g} km/h".replace(".", ",")})
        result[day] = {
            "date": day.isoformat(), "condition": row.get("condition"),
            "high_c": celsius(row.get("temperature"), temperature_unit), "low_c": low,
            "rain_mm": rain, "wind_kmh": wind, "alerts": alerts,
        }
    return [result[day] for day in sorted(result)][:FORECAST_DAYS]


def outdoor_sensors(states: list[dict]) -> list[dict]:
    wanted = [item.strip() for item in os.environ.get("HOME_ASSISTANT_WEATHER_ENTITIES", "").split(",")]
    by_id = {state.get("entity_id"): state for state in states}
    result = []
    for entity_id in wanted:
        state = by_id.get(entity_id)
        value = number(state.get("state")) if state else None
        if value is None:
            continue
        try:
            updated = datetime.fromisoformat(state.get("last_updated") or "")
            age = (datetime.now(timezone.utc) - updated.astimezone(timezone.utc)).total_seconds()
        except ValueError:
            continue
        if age > SENSOR_MAX_AGE_SECONDS:
            continue
        attributes = state.get("attributes") or {}
        result.append({"entity_id": entity_id, "name": attributes.get("friendly_name") or entity_id,
                       "value": value, "unit": attributes.get("unit_of_measurement") or ""})
    return result


def forecast_entity(states: list[dict]) -> dict | None:
    """Use the configured entity, otherwise prefer Home Assistant's default forecast."""
    available = {state["entity_id"]: state for state in states
                 if str(state.get("entity_id", "")).startswith("weather.")
                 and state.get("state") not in {None, "unavailable", "unknown"}}
    configured = os.environ.get("HOME_ASSISTANT_FORECAST_ENTITY", "").strip()
    if configured:
        return available.get(configured) if re.fullmatch(r"weather\.[a-z0-9_]+", configured) else None
    return available.get("weather.forecast_home") or next(
        (available[key] for key in sorted(available)), None)


def unavailable(message: str, configured: bool = True) -> dict:
    return {"configured": configured, "available": False, "message": message,
            "sensors": [], "forecast_entity": None, "days": []}


def load_weather(base_url: str, token: str) -> dict:
    headers = irrigation_routes.ha_headers(token)
    try:
        with httpx.Client(timeout=6.0, follow_redirects=False) as client:
            response = client.get(f"{base_url}/api/states", headers=headers)
            if response.status_code == 401:
                return unavailable("Home Assistant je zavrnil žeton.")
            if response.status_code != 200:
                return unavailable("Home Assistant ni vrnil vremenskih podatkov.")
            states = [item for item in response.json() if isinstance(item, dict)]
            sensors = outdoor_sensors(states)
            entity = forecast_entity(states)
            days = []
            if entity:
                # get_forecasts only returns data; it does not change any Home Assistant state.
                answer = client.post(
                    f"{base_url}/api/services/weather/get_forecasts?return_response",
                    headers=headers, json={"entity_id": entity["entity_id"], "type": "daily"})
                if answer.status_code == 200:
                    rows = answer.json()["service_response"][entity["entity_id"]]["forecast"]
                    days = forecast_days(rows, entity.get("attributes") or {})
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        # Never expose upstream bodies, URLs or credentials.
        return unavailable("Vremena iz Home Assistanta trenutno ni mogoče prebrati.")
    return {
        "configured": True, "available": bool(days or sensors),
        "message": None if days else "Home Assistant nima dosegljive dnevne vremenske napovedi.",
        "sensors": sensors, "forecast_entity": entity["entity_id"] if entity else None, "days": days,
    }


@router.get("")
def farm_weather() -> dict:
    try:
        base_url, token = irrigation_routes.home_assistant_config()
    except HTTPException as exc:
        return unavailable(str(exc.detail))
    if not base_url:
        return unavailable("Vreme ni povezano.", configured=False)
    key = (base_url, token, os.environ.get("HOME_ASSISTANT_FORECAST_ENTITY"),
           os.environ.get("HOME_ASSISTANT_WEATHER_ENTITIES"))
    with _lock:
        if _cache["key"] == key and time.monotonic() < _cache["expires"]:
            return _cache["value"]
        value = load_weather(base_url, token)
        lifetime = CACHE_SECONDS if value["available"] else FAILURE_CACHE_SECONDS
        _cache.update(key=key, value=value, expires=time.monotonic() + lifetime)
        return value
