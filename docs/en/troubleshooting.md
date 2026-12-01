# Troubleshooting

[Português](../pt-BR/troubleshooting.md) · [Home](../../README.md)

Before any physical test, keep independent entry available. Disable transmission on inconsistencies. Do not reset, delete records or resend operations as generic troubleshooting steps.

| Symptom | Safe check |
| --- | --- |
| Integration missing | Check `custom_components/intelbras_mfr/` installation and HA restart. Review loading errors in the log. |
| Lock not discovered | Check MQTT connection, base topic, Z2M inventory and model. Discovery requires exactly one compatible lock. |
| Extension fails to load | Check the loader and all modules in `external_extensions/intelbras_mfr/`, restart Z2M, and check JavaScript authorization, Z2M/herdsman version and coordinator compatibility (ZStack validated, Ember experimental). Do not bypass compatibility checks. |
| `sendBasic is not a function` after an update | Verify the converter and complete extension are from the same revision, then restart the entire Z2M process (HA add-on, service or container). The internal frontend restart can preserve cached modules. |
| Native controls missing or refused | Check the device-specific Basic Zigbee2MQTT controls option, startup MQTT packet guard message, identity and pending operations. Do not bypass guard failures. |
| Native lock state unknown | Wait for an actual position report. Do not treat cached or unknown state as new physical confirmation. |
| Identity mismatch | Do not change IEEE to force a binding. Verify the physical device and backups; stop operations. |
| Dashboard missing | Check whether integration setup completed and whether another dashboard uses the reserved route. Do not delete a customized dashboard. Review logs. |
| Control disabled | Check availability, transmission option, authorization and pending operations. Previous position does not mean communication has returned. |
| Command not confirmed | Check the door in person; wait for operation completion and consult history. Do not retry blindly. |
| Enrollment interrupted | Open enrollment review and follow instructions. A profile may already exist. Do not create another or erase local data to unblock the flow. |
| Inconclusive temporary password | Review pending operations and history; assume the password may still be valid. Do not confirm deletion based solely on expiry. |
| Incorrect schedules | Check HA time zone and observed lock clock; test schedules safely. A synchronization request does not confirm a clock adjustment. |
| Incomplete history | Check whether Z2M was running and whether events are within recovery queue limits. Complete recovery is not guaranteed. |
| Preferences/storage unavailable | Back up before investigating. Preserve original files and backups; seek assistance rather than editing `.storage`. |
| Unexpected language | Check profile and HA general language; refresh the browser. Advanced administrative texts may remain in Portuguese. |

## Report a problem

Provide integration, HA, Z2M and herdsman versions, lock model, coordinator type, reproduction steps, expected and observed results, approximate time and whether an operation was pending. State whether this was a clean install or upgrade and whether communication was interrupted. Include only reviewed, anonymized log excerpts.

Never send real PINs, Zigbee keys, tokens, backups, databases, raw captures or other people's data. Do not perform more physical tests merely to collect logs if access is at risk. For security issues, contact the maintainer privately. See [Security](security.md).
