# Security, privacy and limitations

[Português](../pt-BR/security.md) · [Home](../../README.md)

## Trust model

HA, MQTT broker, Z2M and coordinator form the trust boundary. This integration does not establish a separate authenticated channel between those processes. IEEE identifies the physical destination but does not authenticate the MQTT publisher. Messages or commands from improperly authorized clients can compromise control and history.

- Restrict access to the broker, Z2M frontend, HA and host administration. Use authentication and MQTT permissions appropriate to your deployment; limit publishing to necessary clients. Use TLS where applicable, particularly outside the trusted host/network. Do not expose services directly to the internet.
- External JavaScript executes within the Z2M process. Install only trusted files; keep converter and extension compatible. The extension relies on internal zigbee-herdsman adapter interfaces and may stop working after updates.
- Remote transmission is disabled during initial setup. Leave it disabled for monitoring-only use. The integration checks physical identity, availability, authorization and operation state. Enrollment and credential-management regression tests were performed on the reference lock.
- Administrators and trusted automations are privileged. Delegation to non-admin users includes management of all temporary passwords. Do not treat card visibility as a security boundary.

## Optional native Z2M controls

Native lock and volume controls are disabled by default and enabled per device. They are independent of HA transmission authorization and HA user permissions. Enable them only when access to the Z2M frontend and MQTT publishing is restricted to trusted operators. With HA Ingress, verify that non-admin users cannot access Z2M directly; hiding a sidebar entry is not sufficient. A separately exposed frontend or broker requires its own access restrictions.

The extension checks the unique target, current network address, opt-in and operation conflicts, and revalidates before sending. Lock movement commands are not retried automatically; state comes from observed lock messages, not optimistic command results. Native controls require the MQTT packet guard, which refuses deliveries marked retained, duplicate or with unexpected packet metadata. This is not comprehensive replay prevention: an already-connected subscriber may receive a retained publication without the retained-delivery flag. Never publish retained control commands; enforce broker authentication, ACLs and safe publisher behavior. Do not bypass guard failures.

Native locking, unlocking and volume adjustment were physically tested on ZStack, as were disabled-control rejection and the administrative protection window. A retained publication during restart did not cause movement or a volume change but arrived before guard initialization; direct hardware validation of guard rejection and genuinely concurrent requests remains pending. Ember has not been validated on hardware.

## Personal data

The local registry stores metadata about people, credentials, permissions and operations; history may contain timestamps, names, access methods and HA account identification. Biometric templates are not imported into the local registry. Temporary PINs are not persisted as retrievable values by the registry; they may transit MQTT and appear in external tools, logs, traces or automations. Absence of PINs from the registry does not mean they cannot be exposed elsewhere.

Protect HA configuration, `.storage`, SQLite history, backups, Z2M data and network captures. Avoid debug logs containing real people or passwords. Before sharing diagnostics, remove names, IEEE addresses, account IDs, private topics, keys and sensitive payloads. Never publish storage files or raw captures. Local integration does not eliminate potential data flows of external services configured in HA.

## Confirmation and recovery

Transmission or coordinator acceptance does not guarantee physical execution. Inconclusive operations require review, without blind retries or premature reuse of identifiers. Local review does not erase physical credentials. The integration may block operations when identity or storage inconsistencies are detected; do not bypass these blocks by editing internal files.

Access recovery uses a bounded persistent queue in Z2M (up to 1,024 events, maximum age 24 hours), with deduplication and acknowledgment after durable storage in HA. This cannot guarantee complete history: events not received by Z2M, full queues, disk failures or excessive age can cause losses. Recovered events do not replay real-time access notifications or automations. Administrative confirmation recovery is also bounded and does not replace physical verification.

## Beta scope and limitations

- One lock per instance; validated support only in the MFR 3000 V reference environment. Other models are experimental and reuse commands and local limits based on the MFR 3000 V. Physical capacity and compatibility have not been validated for those models.
- No complete physical credential import or proven credential-preserving migration from the original hub. Independent access is required for safe testing.
- Last known position is not current proof of a closed or locked door. Possible tampering alerts do not establish an intrusion.
- Periodic clock synchronization and physical low-battery alert not yet validated. Clean HA setup and the Marketplace install/update cycle were validated in a VM with simulated MQTT.
- No independent audit or complete penetration test has been conducted. This integration is experimental and does not replace physical security mechanisms or certified systems.

To report a possible vulnerability, do not post exploitable details or private data in a public issue. Use the repository’s private vulnerability reporting feature if enabled; otherwise contact the maintainer privately before sharing details. See [Z2M security](https://www.zigbee2mqtt.io/guide/installation/14_securing.html).
