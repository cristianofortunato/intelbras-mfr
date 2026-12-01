# Installation, updates and migration

[Português](../pt-BR/installation.md) · [Home](../../README.md)

> Initial version for community testing. A clean HA installation was tested in a VM with simulated MQTT. Marketplace installation and updates remain to be validated.

## Before starting

- Use the [reference environment](../../README.md), an MFR 3000 V in a Zigbee-compatible mode and a working Z2M network. For other models, see [community testing](testing.md) and start in monitoring-only mode; an experimental definition does not establish proprietary command support. The integration does not pair the lock itself. Follow the manufacturer's instructions for your model's mode and pairing procedure.
- Configure HA's MQTT integration with the same broker used by Z2M. Identify the base topic (usually `zigbee2mqtt`).
- Make complete backups of HA and the Z2M data directory. Verify independent access before changing the network or testing commands.
- Do not factory-reset, delete credentials or replace the coordinator as routine steps. Network changes and original hub migration have not been validated for preservation of existing credentials.

## 1. Install Zigbee2MQTT components

Use the [converter](../../zigbee2mqtt/external_converters/intelbras_mfr.mjs) and [extension](../../zigbee2mqtt/external_extensions/intelbras_mfr-aps.mjs) from the same revision or Z2M release package. The image is optional. ZStack is validated; Ember is experimental. See [community testing](testing.md). Copy the contents of the repository’s `zigbee2mqtt/` folder, not the folder itself. Paths are relative to the directory containing **Zigbee2MQTT's** `configuration.yaml`, not the HA configuration directory:

```text
external_converters/intelbras_mfr.mjs
external_extensions/intelbras_mfr-aps.mjs
external_extensions/intelbras_mfr/main.mjs
external_extensions/intelbras_mfr/common.mjs
external_extensions/intelbras_mfr/codec.mjs
external_extensions/intelbras_mfr/persistence.mjs
external_extensions/intelbras_mfr/transport.mjs
external_extensions/intelbras_mfr/zstack.mjs
external_extensions/intelbras_mfr/ember.mjs
device_icons/mfr3000v.png
```

The top-level `.mjs` is only the extension loader. Copy the entire `external_extensions/intelbras_mfr/` directory, keeping its files together. Do not move the modules to the top level or install only the loader. After replacing modules, restart the entire Z2M process. In Home Assistant, restart the Zigbee2MQTT add-on from Settings > Add-ons, not the restart button inside the Z2M frontend. For standalone installations, restart the service or container. The internal restart in Z2M 2.14.3 can retain imported JavaScript modules in the Node.js cache, mixing old extension modules with a new converter.

1. Stop Zigbee2MQTT before replacing files. Create directories if needed and copy files with their original names. The image is optional; the converter and extension are required for proprietary operations.
2. Explicitly authorize external JavaScript using Z2M's native `advanced.enable_external_js` setting, disabled by default on new installations since 2.11. Use the Z2M settings interface where available; do not replace its entire YAML file. This permits external code to execute within the Z2M process, so review any other external files too.
3. Start Z2M. Check loading logs and verify that the lock has the expected definition. Leave native controls disabled for initial monitoring. Follow the optional procedure below only after verifying the physical device and securing access.

References: [converters](https://www.zigbee2mqtt.io/advanced/more/external_converters.html), [extensions](https://www.zigbee2mqtt.io/information/external_extensions.html), [settings](https://www.zigbee2mqtt.io/guide/configuration/all-settings.html).

## Optional native Zigbee2MQTT controls

Home Assistant is not required for basic control and telemetry. The converter and complete extension must be installed together. Native controls are disabled by default, independently of HA transmission settings.

- Verify the physical lock, secure the frontend and broker, and keep an independent means of entry. On experimental models or Ember, start with passive monitoring as described in [community testing](testing.md).
- In the Z2M device page, open **Settings (specific)** and enable **Basic Zigbee2MQTT controls** (`mfr_basic_controls`). Verify the startup message `Native Z2M controls available (MQTT packet guard active; opt-in required)`.
- Exposes provides lock/unlock and volume (0–5). No separate authorization button is required. Wait for actual reports from the lock; command submission is not confirmation. State may remain unknown until a report arrives.
- Disable the option for monitoring-only use. See [security](security.md) for access restrictions and MQTT delivery protection limits. Advanced management through the dedicated UI requires the HA integration.

## 2. Install the Home Assistant integration

On HA 2026.11 or later, open Settings > Marketplace, select Add from link, and enter [the project repository](https://github.com/redddcyclone/intelbras-mfr) as an integration. Connect GitHub when prompted by HA. Install the version matching the Z2M files. Before the first release, Marketplace installs the latest default-branch revision. Do not install HACS separately. See the [official documentation](https://www.home-assistant.io/integrations/marketplace/).

Manual alternative: copy `custom_components/intelbras_mfr/` from the repository or HA package into the HA configuration's `custom_components/` directory. Do not copy Z2M directories there. Restart HA. No manual helpers, scripts, YAML dashboards or HA `configuration.yaml` edits are required.

## 3. Initial monitoring-only setup

1. In Settings > Devices & services, accept Intelbras MFR discovery if it appears, or add the integration by name.
2. Enter the Z2M base topic. Confirm the displayed IEEE address against the intended physical lock. The flow reads the inventory again before completion.
3. The Intelbras MFR dashboard should appear automatically in the sidebar. Check battery, signal and availability when reported. HA control commands are not enabled by initial setup. Keep independent native Z2M controls disabled for monitoring-only use.
4. Check HA's general time zone. In integration options, turn on **Enable lock control** only after confirming physical identity and reviewing the inventory limits in the [user guide](usage.md#credential-capacity). For experimental models, leave transmission disabled until protocol compatibility and the intended operations have been evaluated.
5. With the door in a safe condition, perform a supervised unlock and lock test. Wait for position confirmation; do not confuse last known position with a fresh report.

## Existing credentials and migration

The local people and credential registry is not a complete readout of the lock's internal database. A new installation does not automatically import existing registrations. Do not assume an ID absent from the dashboard is free on the lock. Do not enroll or remove credentials on a lock with existing credentials without a reconciliation plan and independent access. No validated public full migration workflow is available.

Configuration protects the IEEE binding and does not allow transferring records to another lock. Disabling redundant entities is optional; check automation and dashboard dependencies first. Disabled entities can be enabled again in HA's entity list.

## Update or restore

- Read release notes, back up both environments, and complete or review pending operations before updating.
- If the release changes Z2M components, stop Z2M, update converter and extension from the same package and restart the entire Z2M process (not just the frontend restart). For HA-only changes, do not restart Z2M unnecessarily. Update through Marketplace when available or replace the matching HA package files and restart HA.
- Preserve `.storage`, history and Z2M recovery files. Do not delete runtime data to troubleshoot an update.
- Refresh the browser. Verify availability, identity, history and supervised commands. On failure, disable transmission and stop testing.
- Rolling back code does not undo physical operations. Restore only consistent backups after assessing physical changes since the backup. Never blindly restore the registry or retry inconclusive operations.


See [Troubleshooting](troubleshooting.md) and [Security](security.md).
