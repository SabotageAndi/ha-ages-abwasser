"""Letzte erfolgreiche Messdaten speichern und Altversionen übernehmen."""

from dataclasses import asdict
from datetime import UTC, date, datetime
from functools import partial

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.recorder import DATA_INSTANCE, get_instance
from homeassistant.helpers.storage import Store

from .api import StationData
from .const import DOMAIN, ENTRY_UNIQUE_ID

SENSOR_KEYS = {"viral_load", "sample_date", "trend", "measurement_status"}


def registered_stations(hass: HomeAssistant, entry_id: str) -> dict[str, dict[str, str]]:
    """Stationsnamen und Entitäten anhand ihrer unveränderten Unique-IDs finden."""
    stations: dict[str, dict[str, str]] = {}
    prefix = ENTRY_UNIQUE_ID + "/"
    for entity in er.async_entries_for_config_entry(er.async_get(hass), entry_id):
        if entity.platform != DOMAIN or not entity.unique_id.startswith(prefix):
            continue
        name, separator, key = entity.unique_id[len(prefix):].rpartition("/")
        if separator and key in SENSOR_KEYS:
            stations.setdefault(name, {})[key] = entity.entity_id
    return stations


def serialize_stations(data: dict[str, StationData]) -> dict[str, dict]:
    """Datumsfelder als ISO-Datum speichern; Messwerte bleiben unverändert."""
    result = {}
    for name, station in data.items():
        values = asdict(station)
        values["sample_date"] = station.sample_date.isoformat() if station.sample_date else None
        values["trend_week"] = station.trend_week.isoformat()
        result[name] = values
    return result


def deserialize_stations(data: dict[str, dict]) -> dict[str, StationData]:
    """Gespeicherte Stationsdaten mit ihren ursprünglichen Datentypen laden."""
    result = {}
    for name, values in data.items():
        values = dict(values)
        values["sample_date"] = date.fromisoformat(values["sample_date"]) if values["sample_date"] else None
        values["trend_week"] = date.fromisoformat(values["trend_week"])
        result[name] = StationData(**values)
    return result


async def async_import_history(hass: HomeAssistant, entry_id: str) -> dict[str, StationData]:
    """Einmalig echte letzte Werte aus dem Recorder der bisherigen Version übernehmen."""
    stations = registered_stations(hass, entry_id)
    if not stations or DATA_INSTANCE not in hass.data:
        return {}
    from homeassistant.components.recorder.history import get_significant_states

    history = await get_instance(hass).async_add_executor_job(
        partial(
            get_significant_states, hass, datetime(1970, 1, 1, tzinfo=UTC),
            entity_ids=[entity_id for entities in stations.values() for entity_id in entities.values()],
            significant_changes_only=False, include_start_time_state=False,
        )
    )
    result = {}
    for name, entities in stations.items():
        latest = {
            key: next((state for state in reversed(history.get(entity_id, []))
                       if state.state != "unavailable"), None)
            for key, entity_id in entities.items()
        }
        viral = latest.get("viral_load")
        trend = latest.get("trend")
        status = latest.get("measurement_status")
        if viral is None or trend is None or status is None:
            continue
        try:
            sample_date = viral.attributes.get("sample_date")
            measurement_status = status.attributes["measurement_status"]
            result[name] = StationData(
                name=name, federal_state=viral.attributes["federal_state"],
                sample_date=date.fromisoformat(sample_date) if sample_date else None,
                viral_load=float(viral.state) if measurement_status == "quantified" else None,
                measurement_status=measurement_status, source_value=viral.attributes["source_value"],
                trend=trend.state, trend_percent=trend.attributes["trend_percent"],
                trend_week=date.fromisoformat(trend.attributes["trend_week"]),
                current_week_missing=status.attributes["current_week_missing"],
            )
        except (KeyError, TypeError, ValueError):
            # Unvollständige Historie liefert keinen erfundenen Stationswert.
            continue
    return result


def station_store(hass: HomeAssistant, entry_id: str) -> Store:
    """Ein versionsgebundener HA-Speicher pro Integrationseintrag."""
    return Store(hass, 1, f"{DOMAIN}.{entry_id}.last_data")
