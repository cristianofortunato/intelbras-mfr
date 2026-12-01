# User guide

[Português](../pt-BR/usage.md) · [Home](../../README.md)

> This guide describes the implementation tested with the MFR 3000 V. Other models have experimental definitions; their features, limits and physical procedures may differ.

## Main page and history

The integration creates the Intelbras MFR dashboard. Use the lock entity for lock/unlock and normal HA automations. Position can come from a recent report or local storage. During communication loss, last known position does not prove the current position. A timeout does not prove that a command was not executed either: check in person before retrying.

Dedicated history records observed access, method, identification and time when available. Unknown identification does not necessarily mean unauthorized access. Events recovered after outages may arrive later with their original timestamp. HA's native Logbook is independent.

## People and credentials (administrator)

In People, add a person by name, choose the permission and the first credential type. The integration manages identifiers; users do not enter them. Optionally link an HA account for visual identification. This link neither creates an account nor delegates remote control permission.

Follow the lock's enrollment instructions to collect a fingerprint or enroll a PIN. Monitor until confirmation. Do not repeat an ongoing enrollment. Profile creation and credential enrollment are separate steps; a failure may leave a profile without a confirmed credential. Use pending-operation review rather than recreating the person by trial and error.

On the person page, add or remove credentials, edit permissions or delete the person. Verify your intention before removing physical access. Emergency marking is local, for classification and alerts, not a verified change to the lock's physical emergency mechanism.

Permissions may be permanent or limited to a period and weekly schedule. End times include the selected minute. Use HA's configured time zone and verify important boundaries in person.

### Credential capacity

The integration applies local limits based on the MFR 3000 V in smart mode: 100 fingerprints, 100 personal PINs and 10 temporary passwords. These limits are fixed in the current version, including for experimental models; they do not constitute a readout of physical capacity or occupancy. Other models may have different, including lower, limits. Uncertain records may also reserve slots. See [installation and migration](installation.md#existing-credentials-and-migration).

## Temporary passwords

- **One-time:** choose validity; the system generates the PIN. Copy it securely while it is displayed. Its value cannot be retrieved from the local registry once the screen is closed.
- **Scheduled:** enter a six-digit PIN (the format required by the current implementation, based on the MFR 3000 V), dates and optionally permitted hours and days. Use an optional name that does not contain the PIN. Edit the scheduled password or revoke it in the dashboard.
- **History:** used, expired and revoked passwords are shown separately. Expiry estimates validity; it does not prove physical deletion.

Wait for the lock's confirmation. If creation, editing or revocation is inconclusive, assume access may still exist. A slot may remain reserved. Administrative review updates the local registry; it does not physically erase the password. Do not confirm absence based only on expiry or a rejected access attempt. Do not create another password merely because the previous PIN is no longer displayed.

## Settings

Configure alerts for blocked bolt, possible tampering, repeated access failures, low battery and every access. The battery threshold ranges from 20% to 50%. Actual low-battery triggering still awaits physical validation. Alerts are not a certified alarm system.

In the implementation based on the MFR 3000 V, volume accepts values from 0 to 5; apply and wait for a response. On failure, the interface restores the last known value. RSSI, LQI and clock offset depend on received reports. The dashboard shows the offset; administrative actions can request manual synchronization, but sending a request does not confirm a clock write. Automatic periodic synchronization has not been validated.

## User access and language

In integration options, administrators may select active non-admin users to control the lock and manage all temporary passwords, provided the account also has control permission on the HA entity. Do not delegate to anyone who should not manage other visitors' passwords. People, permanent credentials and administrative settings are administrator-only in the dashboard. Trusted HA automations may perform permitted actions; do not grant automation editing indiscriminately.

Custom cards follow the profile language; some shared titles and notifications use HA's general language. Portuguese and English are supported; other languages may fall back to English. Registered names are not translated. Some diagnostics and advanced actions still appear in Portuguese.
