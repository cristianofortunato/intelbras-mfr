# Intelbras MFR

[Português](#português) · [English](#english)

<img src="custom_components/intelbras_mfr/brand/icon.png" width="96" alt="Intelbras MFR">

## Português

Integração comunitária para fechaduras Intelbras MFR no Home Assistant, desenvolvida e testada com a MFR 3000 V, utilizando Zigbee2MQTT e MQTT. Controle local, sem depender do aplicativo ou da nuvem para as funções implementadas. Não é um produto oficial da Intelbras.

**Importante:**
- Como a MFR 3000 V utiliza comandos proprietários no endpoint 0, é necessário o uso de uma extensão externa no Zigbee2MQTT que faz uso de APIs privadas do zigbee-herdsman. A versão estável suporta coordenadores **ZStack**; esta branch inclui um backend Ember experimental, ainda sem homologação física.
- No momento, somente uma fechadura por instalação é suportada.

> **Versão 0.1.0:** versão inicial para testes comunitários. Mantenha um meio independente de acesso à porta. A instalação limpa e a atualização pelo Marketplace ainda precisam de validação em ambiente real.

### Funcionalidades

O converter e a extensão funcionam independentemente do Home Assistant. Nesta branch, os controles básicos opcionais do Z2M permitem travar, destravar e ajustar o volume, além de exibir telemetria. Destravamento e volume foram testados na MFR 3000 V com ZStack; a homologação restante está em andamento. O gerenciamento avançado pela interface dedicada exige a integração HA. Consulte [instalação](docs/pt-BR/installation.md) e [segurança](docs/pt-BR/security.md).

Foram implementadas as principais funcionalidades disponíveis no app Mibo Smart para a MFR 3000 V.

- Travar e destravar, posição reportada e última posição conhecida, bateria, sinal e volume.
- Painel automático em português e inglês; histórico local de acessos com identificação quando disponível.
- Pessoas, digitais, PINs pessoais, permissões por período e rotina semanal.
- Senhas de uso único e programadas, edição de senhas programadas e revogação.
- Preferências de notificações, recuperação limitada de eventos após interrupções do HA e revisão de operações inconclusivas.
- Delegação explícita de controle e gerenciamento de senhas temporárias a usuários do HA.

### Compatibilidade

| Componente | Ambiente de referência |
| --- | --- |
| Fechadura | MFR 3000 V (model ID `4UYLTLTE`) |
| Home Assistant | 2026.11.3 |
| Zigbee2MQTT | 2.14.3 |
| zigbee-herdsman | 11.2.0 |
| Coordenador | CC2652P2 / ZStack |

| Modelo | Model ID Zigbee | Compatibilidade |
| --- | --- | --- |
| MFR 3000 V | `4UYLTLTE` | Testada |
| MFR 1001 | `gfj5esbz` | Experimental |
| MFR 4000 | `w1ulysrx` | Experimental |
| MFR 7000 | `LC0001` | Experimental |

As definições experimentais reutilizam a implementação da MFR 3000 V. O reconhecimento do modelo não comprova compatibilidade de comandos, funcionalidades ou capacidades. Os limites da integração são baseados na MFR 3000 V e ainda não são ajustados por modelo. Outros adaptadores e versões também não foram validados. O Marketplace instala somente a integração HA; o converter e a extensão (incluindo toda a pasta de módulos `external_extensions/intelbras_mfr/`) precisam ser instalados no Z2M manualmente.

### Testes comunitários

Informe primeiro o modelo, coordenador, firmware e versão do Zigbee2MQTT. A extensão operacional suporta somente ZStack no ambiente de referência. O Ember está disponível nesta branch exclusivamente para testes supervisionados. Outros adaptadores não são suportados. Consulte [testes comunitários](docs/pt-BR/testing.md).

### Documentação

- [Instalação, atualização e migração](docs/pt-BR/installation.md)
- [Guia de utilização](docs/pt-BR/usage.md)
- [Segurança, privacidade e limitações](docs/pt-BR/security.md)
- [Solução de problemas](docs/pt-BR/troubleshooting.md)

### Licença

[Apache 2.0](LICENSE). Consulte os [avisos](NOTICE) e as [licenças das dependências](THIRD_PARTY.md).

## English

Community integration for Intelbras MFR locks in Home Assistant, developed and tested with the MFR 3000 V using Zigbee2MQTT and MQTT. Local control without relying on the app or cloud for implemented features. Not an official Intelbras product.

**Important:**
- The MFR 3000 V uses proprietary commands on endpoint 0, requiring a Zigbee2MQTT external extension that uses private zigbee-herdsman APIs. The stable extension supports **ZStack** adapters; this branch includes an experimental Ember backend without hardware validation.
- Currently, only one lock per installation is supported.

> **Version 0.1.0:** initial version for community testing. Keep an independent way to access the door. Clean installation and Marketplace updates still need real-world validation.

### Features

The converter and extension work independently of Home Assistant. On this branch, optional native Z2M controls provide locking, unlocking and volume adjustment in addition to telemetry. Unlocking and volume adjustment have been tested on the MFR 3000 V with ZStack; remaining validation is ongoing. Advanced management through the dedicated UI requires the HA integration. See [installation](docs/en/installation.md) and [security](docs/en/security.md).

The main features available in the Mibo Smart app for the MFR 3000 V have been implemented.

- Lock and unlock, reported and last known position, battery, signal and volume.
- Automatic Portuguese/English dashboard; local access history with identification when available.
- People, fingerprints, personal PINs, time-limited permissions and weekly schedules.
- One-time and scheduled passwords, scheduled password editing and revocation.
- Notification preferences, bounded event recovery after HA interruptions and review of inconclusive operations.
- Explicit delegation of lock control and temporary password management to HA users.

### Compatibility

| Component | Reference environment |
| --- | --- |
| Lock | MFR 3000 V (model ID `4UYLTLTE`) |
| Home Assistant | 2026.11.3 |
| Zigbee2MQTT | 2.14.3 |
| zigbee-herdsman | 11.2.0 |
| Coordinator | CC2652P2 / ZStack |

| Model | Zigbee model ID | Compatibility |
| --- | --- | --- |
| MFR 3000 V | `4UYLTLTE` | Tested |
| MFR 1001 | `gfj5esbz` | Experimental |
| MFR 4000 | `w1ulysrx` | Experimental |
| MFR 7000 | `LC0001` | Experimental |

Experimental definitions reuse the MFR 3000 V implementation. Model recognition does not establish command, feature or capacity compatibility. Integration limits are based on the MFR 3000 V and are not yet adjusted per model. Other adapters and versions have not been validated either. Marketplace installs only the HA integration; the converter and extension (including the entire `external_extensions/intelbras_mfr/` module directory) must be installed in Z2M.

### Community testing

First report your lock model, adapter, firmware and Zigbee2MQTT version. The operational extension supports ZStack only in the reference environment. Ember is available on this branch exclusively for supervised testing. Other adapters are unsupported. See [community testing](docs/en/testing.md).

### Documentation

- [Installation, updates and migration](docs/en/installation.md)
- [User guide](docs/en/usage.md)
- [Security, privacy and limitations](docs/en/security.md)
- [Troubleshooting](docs/en/troubleshooting.md)

### License

[Apache 2.0](LICENSE). See [notices](NOTICE) and [third-party licenses](THIRD_PARTY.md).
