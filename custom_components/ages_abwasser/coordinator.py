"""Gemeinsamer täglicher Datenabruf für alle Kläranlagen."""

import asyncio
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import AGESClient, AGESDataError, StationData
from .cache import async_import_history, deserialize_stations, serialize_stations, station_store
from .const import DOMAIN, REQUEST_TIMEOUT

_LOGGER = logging.getLogger(__name__)

type AGESConfigEntry = ConfigEntry[AGESDataUpdateCoordinator]


class AGESDataUpdateCoordinator(DataUpdateCoordinator[dict[str, StationData]]):
    """Daten aller Anlagen abrufen und Abruffehler an Home Assistant melden."""

    config_entry: AGESConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry: AGESConfigEntry,
        client: AGESClient,
    ) -> None:
        """Den gemeinsamen Abruf mit der HA-Sitzung vorbereiten."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=config_entry,
            name=DOMAIN,
            always_update=True,
        )
        self.client = client
        self.data = {}
        self.last_update_success = False
        self.last_successful_update: str | None = None
        self._store = station_store(hass, config_entry.entry_id)

    async def async_load_cached_data(self) -> None:
        """Ohne AGES-Zugriff starten; dadurch entstehen keine Setup-Wiederholungen."""
        stored = await self._store.async_load()
        if stored is not None:
            self.data = deserialize_stations(stored["stations"])
            self.last_successful_update = stored["last_successful_update"]
        else:
            self.data = await async_import_history(self.hass, self.config_entry.entry_id)
            await self._store.async_save({
                "stations": serialize_stations(self.data),
                "last_successful_update": None,
            })

    async def _async_update_data(self) -> dict[str, StationData]:
        """Aktuelle AGES-Daten ohne Ersatzwerte bei Fehlern liefern."""
        try:
            async with asyncio.timeout(REQUEST_TIMEOUT):
                data = await self.client.async_get_data()
            if not data:
                raise AGESDataError("AGES liefert keine Kläranlagendaten.")
        except AGESDataError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="invalid_data",
                translation_placeholders={"error": str(err)},
            ) from err
        timestamp = dt_util.utcnow().isoformat()
        await self._store.async_save({
            "stations": serialize_stations(data),
            "last_successful_update": timestamp,
        })
        self.last_successful_update = timestamp
        return data
