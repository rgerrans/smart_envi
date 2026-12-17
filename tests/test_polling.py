"""Regression tests for cached discovery and serialized reads."""
import asyncio
from unittest.mock import AsyncMock

from custom_components.smart_envi.api import EnviApiError
from custom_components.smart_envi.coordinator import EnviDataUpdateCoordinator


async def test_cached_discovery_and_expiry(hass):
    client = AsyncMock()
    client.fetch_all_device_ids.return_value = ["1", "2"]
    client.get_device_state.side_effect = lambda device_id: {"id": device_id}
    coordinator = EnviDataUpdateCoordinator(hass, client, "test")
    assert set(await coordinator._async_update_data()) == {"1", "2"}
    assert set(await coordinator._async_update_data()) == {"1", "2"}
    assert client.fetch_all_device_ids.await_count == 1
    assert client.get_device_state.await_count == 4
    coordinator._discovery_deadline = 0
    client.fetch_all_device_ids.return_value = ["2"]
    assert set(await coordinator._async_update_data()) == {"2"}
    assert client.fetch_all_device_ids.await_count == 2


async def test_reads_do_not_overlap_and_one_failure_preserves_cache(hass):
    client = AsyncMock()
    client.fetch_all_device_ids.return_value = ["1", "2"]
    coordinator = EnviDataUpdateCoordinator(hass, client, "test")
    active = 0
    fail = False

    async def read(device_id):
        nonlocal active
        active += 1
        try:
            assert active == 1
            await asyncio.sleep(0)
            if fail and device_id == "1":
                raise EnviApiError("offline")
            return {"id": device_id, "device_status": 1}
        finally:
            active -= 1

    client.get_device_state.side_effect = read
    assert set(await coordinator._async_update_data()) == {"1", "2"}
    fail = True
    results, manual = await asyncio.gather(
        coordinator._async_update_data(), coordinator.async_refresh_device("2")
    )
    assert set(results) == {"1", "2"}
    assert manual["id"] == "2"
    assert coordinator.cached_devices == {"1"}
    assert client.fetch_all_device_ids.await_count == 1
