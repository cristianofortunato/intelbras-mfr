# Distribution / Distribuição

## Repository layout

- `custom_components/intelbras_mfr/`: Home Assistant integration, dashboard, translations and artwork.
- `zigbee2mqtt/external_converters/intelbras_mfr.mjs`: Zigbee2MQTT external converter.
- `zigbee2mqtt/external_extensions/intelbras_mfr-aps.mjs`: Zigbee2MQTT external extension loader (required for proprietary operations).
- `zigbee2mqtt/external_extensions/intelbras_mfr/`: required extension modules (main, common, codec, persistence, transport selection, ZStack backend and experimental Ember backend). Keep this directory intact.
- `zigbee2mqtt/device_icons/mfr3000v.png`: optional device image.
- `hacs.json`: Marketplace metadata.

## Building packages

From the repository root, with Python and Node.js installed:

```sh
python3 tools/package.py --check
python3 tools/package.py --build
```

The build creates separate HA and Z2M ZIP files in `dist/`. The HA package retains `custom_components/`; the Z2M package strips the repository-only `zigbee2mqtt/` prefix so its component paths are relative to the Z2M data directory. The explicit inventory excludes runtime data and experimental files. License notices are stored once at the repository root and included at the root of each standalone distribution archive. Copy only the component directories into the application configuration; no license subdirectory is required. The build verifies module imports through a temporary loader in the extracted Z2M package. These commands perform local checks, not hardware tests or official Marketplace validation, and do not publish anything.

## Installation boundaries

Marketplace manages only the HA integration. Install the converter and extension in the Z2M data directory, following the [English](en/installation.md) or [Portuguese](pt-BR/installation.md) installation guide. Use matching revisions of the Z2M files. See the [security guide](en/security.md) before enabling external JavaScript or control commands.

## Maintainers

Keep the Git tag and manifest version consistent (`v` prefix on the tag). Review CI results, test changes and review the distribution contents before creating a release. Storage schemas and browser cache keys are independent of the public version.
