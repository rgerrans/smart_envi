"""DataUpdateCoordinator for Smart Envi integration."""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from time import monotonic

from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import EnviApiClient, EnviApiError, EnviAuthenticationError, EnviDeviceError
from .const import DOMAIN, SCAN_INTERVAL

_LOGGER = logging.getLogger(__name__)

class EnviDataUpdateCoordinator(DataUpdateCoordinator):
    """Class to manage fetching Envi device data."""

    def __init__(
        self, 
        hass: HomeAssistant, 
        client: EnviApiClient, 
        entry_id: str,
        scan_interval: timedelta | None = None
    ) -> None:
        """Initialize the coordinator.
        
        Args:
            hass: Home Assistant instance
            client: Envi API client
            entry_id: Config entry ID
            scan_interval: Update interval (defaults to SCAN_INTERVAL constant)
        """
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=scan_interval or SCAN_INTERVAL,
        )
        self.client = client
        self.entry_id = entry_id
        self.device_data: dict[str, dict] = {}
        self.device_ids: list[str] = []
        self.schedules: dict[int, dict] = {}
        self.last_api_success: dict[str, datetime] = {}
        self.cached_devices: set[str] = set()
        self._discovery_deadline = 0.0
        self._poll_lock = asyncio.Lock()
        self._read_lock = asyncio.Lock()

    async def _async_update_data(self) -> dict[str, dict]:
        """Prevent overlapping scheduled scans."""
        async with self._poll_lock:
            return await self._async_poll_devices()

    async def _async_poll_devices(self) -> dict[str, dict]:
        """Fetch data from Envi API.

        Discover devices at startup and hourly, and read devices sequentially.
        If some devices fail, it keeps cached data for those devices
        and only updates successful devices. This provides graceful degradation.

        Returns:
            Dictionary mapping device_id to device data
            
        Raises:
            UpdateFailed: If authentication fails, API errors occur, or no device
                data is available (even from cache)
        """
        try:
            # The account list is much less volatile than heater state.
            device_ids = self.device_ids
            if not device_ids or monotonic() >= self._discovery_deadline:
                async with self._read_lock:
                    device_ids_raw = await self.client.fetch_all_device_ids(
                        retry_transient=not bool(device_ids)
                    )
                device_ids = [str(did) for did in device_ids_raw]
                if not device_ids:
                    if self.device_data:
                        self.cached_devices.update(self.device_data)
                        _LOGGER.warning("No devices found in account, keeping cached data")
                        return self.device_data
                    raise UpdateFailed("No devices found in Envi account")
                self.device_ids = device_ids
                self._discovery_deadline = monotonic() + 3600
                _LOGGER.debug("Discovered %s devices", len(device_ids))

            # Yield the read lock between heaters so a requested refresh need not
            # wait behind an entire scan. Commit each result under that lock:
            # a later explicit read cannot be overwritten by an older snapshot.
            successful_updates = 0
            failed_devices = []
            for device_id in device_ids:
                async with self._read_lock:
                    try:
                        result = await self._fetch_device_data_safe(device_id)
                    except Exception as err:
                        failed_devices.append((device_id, type(err).__name__, str(err)))
                        _LOGGER.warning(
                            "Error fetching device %s: %s. Keeping cached data if available.",
                            device_id, err,
                        )
                        if device_id in self.device_data:
                            self.cached_devices.add(device_id)
                    else:
                        self.last_api_success[device_id] = datetime.now(timezone.utc)
                        self.cached_devices.discard(device_id)
                        self._log_cloud_status(device_id, result)
                        self.device_data[device_id] = result
                        successful_updates += 1

            # Log summary
            if failed_devices:
                _LOGGER.warning(
                    "Update completed with %s successful and %s failed devices",
                    successful_updates,
                    len(failed_devices),
                )
            else:
                _LOGGER.debug("Successfully updated all %s devices", successful_updates)

            # Prune devices removed from discovery, without replacing fresher reads.
            async with self._read_lock:
                device_data = {
                    did: self.device_data[did] for did in device_ids
                    if did in self.device_data
                }
                self.device_data = device_data
                self.cached_devices.intersection_update(device_data)
                self.last_api_success = {
                    did: timestamp for did, timestamp in self.last_api_success.items()
                    if did in device_data
                }

            # Only fail if we have no data at all (not even cached)
            if not device_data:
                raise UpdateFailed(
                    "No device data available. All devices failed and no cached data exists."
                )

            return device_data

        except EnviAuthenticationError as err:
            _LOGGER.exception("Authentication failed: %s", err)
            raise UpdateFailed(f"Authentication failed: {err}") from err
        except EnviApiError as err:
            _LOGGER.exception("API error during update: %s", err)
            raise UpdateFailed(f"API error: {err}") from err
        except Exception as err:
            _LOGGER.error("Unexpected error during update: %s", err, exc_info=True)
            raise UpdateFailed(f"Unexpected error: {err}") from err

    async def async_refresh_device(self, device_id: str) -> dict | None:
        """Serialize a requested read with scheduled reads."""
        async with self._read_lock:
            return await self._async_refresh_device_locked(device_id)

    async def _async_refresh_device_locked(self, device_id: str) -> dict | None:
        """Manually refresh a specific device.
        
        This method fetches fresh data for a single device and updates the
        coordinator's cache. All entities listening to this coordinator will
        be notified of the update.
        
        Args:
            device_id: Device ID to refresh
            
        Returns:
            Updated device data dictionary, or None if refresh failed
        """
        device_id_str = str(device_id)
        try:
            data = await self.client.get_device_state(device_id_str)
            
            # Validate data
            if not data or not isinstance(data, dict):
                self.cached_devices.add(device_id_str)
                _LOGGER.warning("Invalid data received for device %s", device_id_str)
                return None
            
            self.last_api_success[device_id_str] = datetime.now(timezone.utc)
            self.cached_devices.discard(device_id_str)
            self._log_cloud_status(device_id_str, data)
            self.device_data[device_id_str] = data
            # Notify listeners that this device's data changed
            self.async_update_listeners()
            _LOGGER.debug("Successfully refreshed device %s", device_id_str)
            return data
        except EnviAuthenticationError as err:
            self.cached_devices.add(device_id_str)
            _LOGGER.error("Authentication failed while refreshing device %s: %s", device_id_str, err)
            return None
        except EnviApiError as err:
            self.cached_devices.add(device_id_str)
            _LOGGER.error("API error refreshing device %s: %s", device_id_str, err)
            return None
        except Exception as err:
            self.cached_devices.add(device_id_str)
            _LOGGER.error("Unexpected error refreshing device %s: %s", device_id_str, err, exc_info=True)
            return None

    async def _fetch_device_data_safe(self, device_id: str) -> dict:
        """Safely fetch device data with error handling and validation.
        
        This method is used by the coordinator to fetch individual device data
        sequentially. Errors are caught and re-raised so the coordinator can
        handle them appropriately (keeping cached data for failed devices).
        
        Args:
            device_id: Device ID to fetch data for
            
        Returns:
            Device data dictionary
            
        Raises:
            EnviDeviceError: If device data is invalid or device-specific error occurs
            EnviApiError: If API error occurs (retries handled by API client)
            Exception: For unexpected errors
        """
        device_id_str = str(device_id)
        try:
            # A background read gets one attempt for transient network/server
            # errors. The next poll will retry; explicit reads retain retries.
            data = await self.client.get_device_state(device_id_str, retry_transient=False)
            
            # Validate we got meaningful data
            if not data or not isinstance(data, dict):
                _LOGGER.warning("Empty or invalid data for device %s", device_id_str)
                raise EnviDeviceError(f"Invalid data for device {device_id_str}")
            
            _LOGGER.debug("Fetched data for device %s: %s", device_id_str, data.get("name", "Unknown"))
            return data
        except EnviDeviceError as err:
            # Device-specific errors - don't retry, but log
            _LOGGER.warning("Device error for %s: %s", device_id_str, err)
            raise
        except EnviApiError as err:
            # API errors - may be transient, log but don't retry here (retry handled in API client)
            _LOGGER.warning("API error fetching device %s: %s", device_id_str, err)
            raise
        except Exception as err:
            # Unexpected errors - log with full context
            _LOGGER.warning("Unexpected error fetching device %s: %s", device_id_str, err, exc_info=True)
            raise

    def _log_cloud_status(self, device_id: str, data: dict) -> None:
        """Log first observed cloud status and transitions without poll-time noise."""
        status = data.get("device_status")
        if status not in (0, 1):
            return

        previous = self.device_data.get(str(device_id))
        previous_status = previous.get("device_status") if previous else None
        if previous_status == status:
            return

        name = data.get("name") or data.get("serial_no") or str(device_id)
        last_response = data.get("device_status_res_at") or "unknown"
        current_label = "online" if status == 1 else "offline"
        level = logging.INFO if status == 1 else logging.WARNING

        if previous_status in (0, 1):
            previous_label = "online" if previous_status == 1 else "offline"
            _LOGGER.log(
                level,
                "Envi heater %s cloud status changed: %s -> %s; last device response: %s",
                name,
                previous_label,
                current_label,
                last_response,
            )
        else:
            _LOGGER.log(
                level,
                "Envi heater %s initial cloud status: %s; last device response: %s",
                name,
                current_label,
                last_response,
            )

    def get_device_schedule(self, device_id: str) -> dict | None:
        """Return the full schedule assigned to a device, if any."""
        data = self.get_device_data(device_id) or {}
        schedule = data.get("schedule")
        if not isinstance(schedule, dict):
            return None
        return self.schedules.get(schedule.get("schedule_id"))

    def device_key(self, device_id: str) -> str:
        """Return the stable key for a heater: its serial number.

        Envi gives a heater a new device id whenever it is re-added in the Envi
        app, so entities and devices are keyed on the serial instead. Falls back
        to the device id when the serial isn't known yet.
        """
        data = self.get_device_data(device_id) or {}
        return str(data.get("serial_no") or device_id)

    def get_device_data(self, device_id: str) -> dict | None:
        """Get cached device data for a specific device.
        
        Args:
            device_id: Device ID to retrieve data for
            
        Returns:
            Cached device data dictionary, or None if device not found or not yet cached
        """
        return self.device_data.get(str(device_id))

