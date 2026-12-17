"""Regression coverage for API freshness versus physical response freshness."""
from unittest.mock import AsyncMock

from custom_components.smart_envi.api import EnviApiError
from custom_components.smart_envi.coordinator import EnviDataUpdateCoordinator
from custom_components.smart_envi.sensor import EnviLastUpdateSensor


async def test_cached_data_diagnostics(hass):
    """A failed fetch must not advance the API-success timestamp."""
    client = AsyncMock()
    client.fetch_all_device_ids.return_value = ["123"]
    client.get_device_state.return_value = {
        "id": 123, "device_status": 0,
        "device_status_res_at": "2026-12-15T12:36:16Z",
        "device_status_req_at": "2026-12-17T12:00:00Z",
    }
    coordinator = EnviDataUpdateCoordinator(hass, client, "test")
    await coordinator._async_update_data()
    success = coordinator.last_api_success["123"]
    sensor = EnviLastUpdateSensor(coordinator, "123", "Test")
    sensor._update_from_coordinator()
    assert sensor.extra_state_attributes["timestamp_source"] == "physical_response"
    assert sensor.extra_state_attributes["physical_response_at"] == "2026-12-15T12:36:16Z"
    assert not sensor.extra_state_attributes["using_cached_data"]
    client.get_device_state.side_effect = EnviApiError("test")
    await coordinator._async_update_data()
    sensor._update_from_coordinator()
    assert sensor.extra_state_attributes["using_cached_data"]
    assert coordinator.last_api_success["123"] == success
    client.get_device_state.side_effect = None
    await coordinator._async_update_data()
    sensor._update_from_coordinator()
    assert not sensor.extra_state_attributes["using_cached_data"]
