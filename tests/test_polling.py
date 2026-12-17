"""Regression tests for cached discovery and serialized reads."""
import asyncio
from unittest.mock import AsyncMock

from custom_components.smart_envi.api import EnviApiError
from custom_components.smart_envi.coordinator import EnviDataUpdateCoordinator


async def test_cached_discovery_and_expiry(hass):
    client = AsyncMock()
    client.fetch_all_device_ids.return_value = ["1", "2"]
    client.get_device_state.side_effect = lambda device_id, **kwargs: {"id": device_id}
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

    async def read(device_id, **kwargs):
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


async def test_manual_refresh_runs_between_scheduled_reads(hass):
    """A queued explicit refresh runs before the next scheduled heater."""
    client = AsyncMock()
    client.fetch_all_device_ids.return_value = ["1", "2"]
    coordinator = EnviDataUpdateCoordinator(hass, client, "test")
    first_started = asyncio.Event()
    release_first = asyncio.Event()
    calls = []

    async def read(device_id, *, retry_transient=True):
        calls.append((device_id, retry_transient))
        if device_id == "1":
            first_started.set()
            await release_first.wait()
            raise EnviApiError("network timeout")
        return {"id": device_id, "device_status": 1}

    client.get_device_state.side_effect = read
    scan = asyncio.create_task(coordinator._async_update_data())
    await first_started.wait()
    explicit = asyncio.create_task(coordinator.async_refresh_device("2"))
    await asyncio.sleep(0)
    release_first.set()
    result, manual = await asyncio.gather(scan, explicit)
    assert calls == [("1", False), ("2", True), ("2", False)]
    assert manual["id"] == "2"
    assert set(result) == {"2"}
