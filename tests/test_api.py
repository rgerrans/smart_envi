"""Tests for the Envi API client."""
from __future__ import annotations

import logging

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
import pytest
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.smart_envi.api import EnviApiClient, EnviApiError, EnviAuthenticationError, EnviDeviceError
from custom_components.smart_envi.const import BASE_URL, ENDPOINTS

from .conftest import PASSWORD, USERNAME


async def test_authenticate_reports_server_message(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A rejected login surfaces Envi's msg/msgCode and never logs the password."""
    aioclient_mock.post(
        f"{BASE_URL}/{ENDPOINTS['auth_login']}",
        status=400,
        json={"msgCode": 5010, "msg": "Incorrect login credentials"},
    )
    client = EnviApiClient(async_get_clientsession(hass), USERNAME, PASSWORD)

    caplog.set_level(logging.INFO)
    with pytest.raises(
        EnviAuthenticationError, match="Incorrect login credentials"
    ) as exc:
        await client.authenticate()

    assert "HTTP 400" in str(exc.value)
    assert "5010" in str(exc.value)
    assert "Incorrect login credentials" in caplog.text
    assert PASSWORD not in caplog.text
    assert client.token is None


@pytest.mark.parametrize("body", [{"status": "success"}, {"data": None}, {"data": {} }])
async def test_malformed_device_list(hass, aioclient_mock, body):
    """Malformed discovery must not masquerade as an empty account."""
    client = EnviApiClient(async_get_clientsession(hass), USERNAME, PASSWORD)
    client.token = "test-token"
    aioclient_mock.get(f"{BASE_URL}/{ENDPOINTS['device_list']}", json=body)
    with pytest.raises(EnviApiError, match="Invalid device list format"):
        await client.fetch_all_device_ids()


@pytest.mark.parametrize("body", [{"status": "success"}, {"data": []}, {"data": {"temperature": 65}}])
async def test_malformed_device_data(hass, aioclient_mock, body):
    """Reject invalid device payloads instead of marking them fresh."""
    client = EnviApiClient(async_get_clientsession(hass), USERNAME, PASSWORD)
    client.token = "test-token"
    aioclient_mock.get(f"{BASE_URL}/device/12345", json=body)
    with pytest.raises(EnviDeviceError):
        await client.get_device_state("12345")


async def test_background_read_does_not_retry_server_error(hass, aioclient_mock):
    client = EnviApiClient(async_get_clientsession(hass), USERNAME, PASSWORD)
    client.token = "test-token"
    aioclient_mock.get(f"{BASE_URL}/device/12345", status=502)
    with pytest.raises(EnviApiError):
        await client.get_device_state("12345", retry_transient=False)
    assert aioclient_mock.call_count == 1


async def test_background_read_still_honors_rate_limit(hass, aioclient_mock):
    client = EnviApiClient(async_get_clientsession(hass), USERNAME, PASSWORD)
    client.token = "test-token"
    aioclient_mock.get(f"{BASE_URL}/device/12345", status=429, headers={"Retry-After": "0"})
    with pytest.raises(EnviApiError, match="Rate limited"):
        await client.get_device_state("12345", retry_transient=False)
    assert aioclient_mock.call_count == 4
