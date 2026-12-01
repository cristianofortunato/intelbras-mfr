# First release candidate: v0.1.0

Status: unpublished; community-testing release candidate.

## Release notes draft

- Local integration for MFR 3000 V with Zigbee2MQTT and Home Assistant.
- Automatic discovery and bilingual dashboard, reported position, battery, signal and volume.
- Local access history, people, fingerprints, PINs, access schedules and temporary passwords.
- Optional native Zigbee2MQTT lock and volume controls.
- Explicit Home Assistant user delegation and remote access account badges when correlation is unambiguous.
- Bounded event and administrative confirmation recovery, with review of inconclusive operations.

Reference hardware: MFR 3000 V, CC2652P2 / ZStack. Reference software: Home Assistant 2026.11.3, Zigbee2MQTT 2.14.3, zigbee-herdsman 11.2.0. Ember and other lock models are experimental. Keep independent physical access. See the installation and security guides.

## Verification record

- Targeted physical regression: reported passed on the reference hardware, including remote access account badge. Direct retained/duplicate guard exercise and truly simultaneous requests remain unverified.
- Fresh HA setup, simulated MQTT events, persistence and bridge availability: passed in an isolated VM, not a fresh physical radio pairing.
- Marketplace custom repository installation and default-branch update: passed in the isolated VM. Tagged-release installation/update has not yet been tested.
- CI: successful for 289951cae761abbfa514d4b14858c02a9dfdea7e. Recheck the exact final release commit.
- Candidate packaging: explicit inventory, byte/CRC checks and loader import checks. CI artifacts are not releases.

## Before publishing

Verify the final candidate archives and checksums, review privacy and distribution rights, confirm version/tag and supported scope with the maintainer, and obtain public release authorization. The release-check command remains a separate gate; this document is not a substitute for its required human review. Do not claim validation of experimental hardware, factory pairing, migration of existing physical credentials or a complete security audit.

Release notes and source archives must distinguish the HA integration (Marketplace) from the separately installed Z2M components.
