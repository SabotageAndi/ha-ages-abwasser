"""Tagesabruf, echte Sensorwerte und persistente Wiederherstellung ohne Netzwerk."""

import inspect
import sys
import tempfile
import unittest
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import aiohttp
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import device_registry as dr, entity_registry as er, event
from homeassistant.helpers.recorder import DATA_INSTANCE
from homeassistant.util import dt as dt_util

from custom_components import ages_abwasser as integration
from custom_components.ages_abwasser import cache, sensor
from custom_components.ages_abwasser.api import AGESDataError, StationData
from custom_components.ages_abwasser.const import DOMAIN, ENTRY_UNIQUE_ID

VIENNA = ZoneInfo("Europe/Vienna")
STATION = StationData(
    name="Wien", federal_state="Wien", sample_date=date(2026, 12, 1),
    viral_load=558.179281533804, measurement_status="quantified", source_value="558",
    trend="strong_increase", trend_percent=60.26, trend_week=date(2026, 11, 30),
    current_week_missing=False,
)


class ResilienceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.hass = HomeAssistant(self.directory.name)
        dr.async_setup(self.hass)
        await dr.async_load(self.hass)
        self.old_zone = dt_util.DEFAULT_TIME_ZONE
        dt_util.set_default_time_zone(VIENNA)
        self.now = datetime(2026, 12, 19, 9, tzinfo=UTC)
        self.unload = []
        self.entities = []
        self.timers = []
        self.entry = SimpleNamespace(
            entry_id="ages-test", title="AGES", domain=DOMAIN,
            async_on_unload=self.unload.append, pref_disable_polling=False,
            pref_disable_new_entities=False, disabled_by=None, subentries={},
        )
        self.client = SimpleNamespace(async_get_data=AsyncMock(return_value={"Wien": STATION}))

        async def forward(entry, platforms):
            await sensor.async_setup_entry(self.hass, entry, self.entities.extend)

        self.hass.config_entries = SimpleNamespace(
            async_forward_entry_setups=forward,
            async_unload_platforms=AsyncMock(return_value=True),
            async_get_entry=lambda entry_id: self.entry if entry_id == self.entry.entry_id else None,
            async_wait_initialized=AsyncMock(),
        )
        await er.async_load(self.hass)

        def track(hass, job, when):
            timer = SimpleNamespace(job=job, when=when, cancelled=False)
            self.timers.append(timer)
            def cancel():
                timer.cancelled = True
            return cancel

        for patcher in [
            patch.object(integration, "AGESClient", return_value=self.client),
            patch.object(integration, "async_get_clientsession", return_value=None),
            patch.object(dt_util, "utcnow", side_effect=lambda: self.now),
            patch.object(event, "time_tracker_utcnow", side_effect=lambda: self.now),
            patch.object(event, "async_track_point_in_utc_time", side_effect=track),
        ]:
            patcher.start()
            self.addCleanup(patcher.stop)

    async def asyncTearDown(self):
        await self.shutdown()
        await self.hass.async_block_till_done(wait_background_tasks=True)
        dt_util.set_default_time_zone(self.old_zone)
        self.directory.cleanup()

    async def shutdown(self):
        for callback in self.unload:
            result = callback()
            if inspect.isawaitable(result):
                await result
        self.unload.clear()

    async def setup_integration(self):
        self.assertTrue(await integration.async_setup_entry(self.hass, self.entry))
        return self.entry.runtime_data

    def by_key(self):
        return {entity.entity_description.key: entity for entity in self.entities}

    async def fire_daily(self):
        timer = self.timers[-1]
        self.now = timer.when.astimezone(UTC)
        timer.cancelled = True
        self.hass.async_run_hass_job(timer.job, self.now)
        await self.hass.async_block_till_done(wait_background_tasks=True)

    async def register_existing(self):
        registry = er.async_get(self.hass)
        for description in sensor.SENSOR_DESCRIPTIONS:
            registry.async_get_or_create(
                "sensor", DOMAIN, f"{ENTRY_UNIQUE_ID}/Wien/{description.key}",
                config_entry=self.entry,
                suggested_object_id=f"wien_{description.key}",
            )

    async def test_first_start_and_outage_wait_until_next_13_without_setup_retry(self):
        await self.register_existing()
        coordinator = await self.setup_integration()
        self.client.async_get_data.assert_not_awaited()
        self.assertFalse(self.by_key()["viral_load"].available)
        self.assertEqual(self.timers[-1].when.replace(microsecond=0), datetime(2026, 12, 19, 13, tzinfo=VIENNA))
        self.client.async_get_data.side_effect = aiohttp.ClientError("503")
        await self.fire_daily()
        self.assertEqual(self.client.async_get_data.await_count, 1)
        self.assertFalse(coordinator.last_update_success)
        self.assertEqual(self.timers[-1].when.replace(microsecond=0), datetime(2026, 12, 20, 13, tzinfo=VIENNA))
        self.now += timedelta(minutes=10)
        await self.hass.async_block_till_done(wait_background_tasks=True)
        self.assertEqual(self.client.async_get_data.await_count, 1)
        self.client.async_get_data.side_effect = None
        await self.fire_daily()
        self.assertEqual(self.client.async_get_data.await_count, 2)
        self.assertTrue(self.by_key()["viral_load"].available)
        self.assertEqual(self.by_key()["viral_load"].native_value, STATION.viral_load)

    async def test_failed_refresh_keeps_all_values_and_original_dates(self):
        coordinator = await self.setup_integration()
        await self.fire_daily()
        entities = self.by_key()
        original_values = {key: entity.native_value for key, entity in entities.items()}
        original_timestamp = entities["viral_load"].extra_state_attributes["last_successful_update"]
        for error in (aiohttp.ClientError("503"), TimeoutError(), AGESDataError("CSV und Trend widersprechen sich")):
            with self.subTest(error=type(error).__name__):
                self.client.async_get_data.side_effect = error
                await coordinator.async_refresh()
                self.assertEqual({key: entity.native_value for key, entity in entities.items()}, original_values)
                self.assertTrue(all(entity.available for entity in entities.values()))
                self.assertTrue(entities["viral_load"].extra_state_attributes["data_stale"])
                self.assertEqual(entities["viral_load"].extra_state_attributes["last_successful_update"], original_timestamp)
                self.assertEqual(entities["trend"].extra_state_attributes["trend_week"], "2026-11-30")
        self.client.async_get_data.side_effect = None
        self.client.async_get_data.return_value = {"Wien": replace(STATION, viral_load=621.25, sample_date=date(2026, 12, 8))}
        await coordinator.async_refresh()
        self.assertEqual(entities["viral_load"].native_value, 621.25)
        self.assertEqual(entities["sample_date"].native_value, date(2026, 12, 8))
        self.assertFalse(entities["viral_load"].extra_state_attributes["data_stale"])

    async def test_restart_restores_durable_data_without_calling_ages(self):
        await self.setup_integration()
        await self.fire_daily()
        await self.register_existing()
        original_timestamp = self.by_key()["viral_load"].extra_state_attributes["last_successful_update"]
        await self.shutdown()
        self.entities.clear()
        self.client.async_get_data.reset_mock()
        self.client.async_get_data.side_effect = aiohttp.ClientError("503")
        await self.setup_integration()
        self.client.async_get_data.assert_not_awaited()
        entities = self.by_key()
        self.assertEqual(entities["viral_load"].native_value, STATION.viral_load)
        self.assertEqual(entities["sample_date"].native_value, STATION.sample_date)
        self.assertTrue(all(entity.available for entity in entities.values()))
        self.assertTrue(entities["viral_load"].extra_state_attributes["data_stale"])
        self.assertEqual(entities["viral_load"].extra_state_attributes["last_successful_update"], original_timestamp)
        await self.fire_daily()
        self.assertEqual(entities["viral_load"].native_value, STATION.viral_load)
        await self.shutdown()
        self.entities.clear()
        await self.setup_integration()
        self.assertEqual(self.by_key()["viral_load"].native_value, STATION.viral_load)

    async def test_censored_sample_remains_unknown_and_is_not_replaced_by_old_numeric_value(self):
        await self.setup_integration()
        self.client.async_get_data.return_value = {"Wien": replace(STATION, viral_load=None, measurement_status="below_detection_limit", source_value="<NG")}
        await self.fire_daily()
        entities = self.by_key()
        self.assertTrue(entities["viral_load"].available)
        self.assertIsNone(entities["viral_load"].native_value)
        self.assertEqual(entities["measurement_status"].native_value, "below_detection_limit")
        self.client.async_get_data.side_effect = aiohttp.ClientError("503")
        await self.fire_daily()
        self.assertIsNone(entities["viral_load"].native_value)
        self.assertEqual(entities["measurement_status"].native_value, "below_detection_limit")
        self.assertEqual(cache.deserialize_stations(cache.serialize_stations({"Wien": replace(STATION, viral_load=None)}))["Wien"].viral_load, None)

    async def test_manual_refresh_does_not_shift_daily_schedule_and_unload_cancels_it(self):
        coordinator = await self.setup_integration()
        timer = self.timers[-1]
        await coordinator.async_request_refresh()
        self.assertEqual(self.client.async_get_data.await_count, 1)
        self.assertIs(self.timers[-1], timer)
        await self.shutdown()
        self.assertTrue(timer.cancelled)

    async def test_start_after_13_and_dst_transitions_keep_fixed_local_hour(self):
        for start, expected in [
            (datetime(2026, 12, 19, 14, tzinfo=UTC), datetime(2026, 12, 20, 12, tzinfo=UTC)),
            (datetime(2026, 3, 28, 14, tzinfo=UTC), datetime(2026, 3, 29, 11, tzinfo=UTC)),
            (datetime(2026, 10, 24, 14, tzinfo=UTC), datetime(2026, 10, 25, 12, tzinfo=UTC)),
        ]:
            with self.subTest(start=start):
                self.now = start
                await self.setup_integration()
                self.assertEqual(self.timers[-1].when.astimezone(UTC).replace(microsecond=0), expected)
                self.client.async_get_data.assert_not_awaited()
                await self.shutdown()

    async def test_disabled_polling_does_not_schedule_automatic_requests(self):
        self.entry.pref_disable_polling = True
        await self.setup_integration()
        self.assertEqual(self.timers, [])
        self.client.async_get_data.assert_not_awaited()

    async def test_legacy_history_recovers_values_before_unavailable_state(self):
        await self.register_existing()
        registered = cache.registered_stations(self.hass, self.entry.entry_id)["Wien"]
        attrs = {"federal_state": "Wien", "sample_date": "2026-12-01", "source_value": "558", "measurement_status": "quantified", "current_week_missing": False, "trend_week": "2026-11-30", "trend_percent": 60.26}
        values = {"viral_load": str(STATION.viral_load), "sample_date": "2026-12-01", "measurement_status": "quantified", "trend": "strong_increase"}
        history = {entity_id: [State(entity_id, values[key], attrs), State(entity_id, "unavailable")] for key, entity_id in registered.items()}
        async def executor(function):
            return function()
        self.hass.data[DATA_INSTANCE] = SimpleNamespace(async_add_executor_job=executor)
        with patch("homeassistant.components.recorder.history.get_significant_states", return_value=history):
            await self.setup_integration()
        self.client.async_get_data.assert_not_awaited()
        entities = self.by_key()
        self.assertEqual(entities["viral_load"].native_value, STATION.viral_load)
        self.assertEqual(entities["sample_date"].native_value, STATION.sample_date)
        self.assertEqual(entities["trend"].native_value, STATION.trend)
        self.assertTrue(entities["trend"].extra_state_attributes["data_stale"])
        self.assertIsNone(entities["trend"].extra_state_attributes["last_successful_update"])

    async def test_incomplete_legacy_history_does_not_invent_data(self):
        await self.register_existing()
        async def executor(function):
            return function()
        self.hass.data[DATA_INSTANCE] = SimpleNamespace(async_add_executor_job=executor)
        with patch("homeassistant.components.recorder.history.get_significant_states", return_value={}):
            await self.setup_integration()
        self.assertFalse(self.by_key()["viral_load"].available)
        self.assertIsNone(self.by_key()["viral_load"].native_value)
        self.client.async_get_data.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
