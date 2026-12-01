# Testes comunitários

[English](../en/testing.md) · [Início](../../README.md)

Informe modelo comercial e `model_id` Zigbee, fabricante Zigbee, tipo de adaptador (`zstack`, `ember`, outro), modelo e firmware do coordenador, versão do Zigbee2MQTT e, se disponível, do zigbee-herdsman. Informe também se a fechadura já está emparelhada e possui credenciais existentes, sem informar seus valores.

## ZStack

A referência homologada é CC2652P2, ZStack, MFR 3000 V (`4UYLTLTE`), Zigbee2MQTT 2.14.3 e herdsman 11.2.0. Outros modelos e versões são experimentais. O [converter](../../zigbee2mqtt/external_converters/intelbras_mfr.mjs) e a [extensão](../../zigbee2mqtt/external_extensions/intelbras_mfr-aps.mjs) trabalham juntos. O converter isolado não oferece o transporte proprietário. Utilize arquivos da mesma revisão, incluindo toda a pasta de módulos da extensão. Consulte [Instalação](installation.md) e [Segurança](security.md). Comece pela identificação e telemetria, sem enviar comandos administrativos. Não instale a extensão operacional em Ember.


## Limites dos testes

Os quatro modelos compartilham o mesmo código do converter. Os limites de credenciais, formato de PIN temporário, volume e comandos proprietários foram definidos com base na MFR 3000 V. Não presuma que esses valores ou operações sejam válidos em outros modelos. Informe eventuais diferenças sem tentar preencher a capacidade da fechadura para descobri-la.

Não envie PINs, chaves, payloads, backups, logs de depuração integrais, endereços IEEE ou dados pessoais. Mantenha acesso alternativo e supervisão física. Não teste cadastro, exclusão ou revogação antes de reconciliar credenciais preexistentes. Não use a integração como único meio de acesso. Abra uma issue com informações do ambiente e passos reproduzíveis, sem dados sensíveis.
