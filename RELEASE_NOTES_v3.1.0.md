# Smart Envi 3.1.0

## Changes
- Cache device discovery for one hour; read heaters sequentially and allow explicit refreshes between reads.
- Use one attempt for transient failures during background device polling, retaining authentication, rate-limit handling and explicit command retry behavior.
- Fix options schema metadata compatibility and reject malformed device discovery/state responses.
- Expose API freshness, cached data, physical response and cloud request timestamps on the existing last-update sensor.
- Retain the Smart Envi domain, serial-based unique IDs, heater control interfaces and existing automation compatibility.
- Retain the removal of automatic cloud schedule polling from 3.0.1.

## Compatibility and validation
Minimum Home Assistant: 2026.11.0. CI covers HA 2026.11.3 and 2026.12.2, plus Hassfest and HACS validation. See the release commit's checks for final results.

## Known limitations
Cloud connectivity recovery has not been validated on physical heaters. Rate-limit backoff and authentication may still delay reads. A changed cloud device ID may require an integration reload; the regression suite verifies stable entity identity on reload. No automatic deployment is included.
