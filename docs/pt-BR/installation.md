# Instalação, atualização e migração

[English](../en/installation.md) · [Início](../../README.md)

> Versão inicial para testes comunitários. A instalação limpa do HA foi testada em VM com MQTT simulado. A instalação e a atualização pelo Marketplace ainda precisam de validação.

## Antes de começar

- Utilize o ambiente de referência do [README](../../README.md), uma fechadura MFR 3000 V em modo compatível com Zigbee e uma rede Z2M operacional. Para outros modelos, consulte [testes comunitários](testing.md) e comece em modo de monitoramento; a definição experimental não confirma suporte aos comandos proprietários. A integração não emparelha a fechadura por conta própria. Siga as instruções do fabricante para o modo e emparelhamento do seu modelo.
- HA com a integração MQTT configurada, conectado ao mesmo broker utilizado pelo Z2M. Identifique o tópico base (normalmente `zigbee2mqtt`).
- Faça backups completos do HA e do diretório de dados do Z2M. Confirme um meio independente de entrada antes de alterar a rede ou testar comandos.
- Não faça reset de fábrica, exclusão de credenciais ou troca de coordenador como etapa rotineira. Mudanças de rede e migração do hub original não foram homologadas para preservar credenciais existentes.

## 1. Instalar os componentes do Zigbee2MQTT

Use o [converter](../../zigbee2mqtt/external_converters/intelbras_mfr.mjs) e a [extensão](../../zigbee2mqtt/external_extensions/intelbras_mfr-aps.mjs) da mesma revisão ou pacote Z2M. A imagem é opcional. ZStack está homologado; Ember é experimental. Consulte [testes comunitários](testing.md). Copie o conteúdo da pasta `zigbee2mqtt/` do repositório, não a pasta em si. Os caminhos são relativos ao diretório que contém o `configuration.yaml` **do Zigbee2MQTT**, não ao diretório do HA:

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

O `.mjs` externo é apenas o carregador da extensão. Copie toda a pasta `external_extensions/intelbras_mfr/`, mantendo os arquivos juntos. Não mova os módulos para o nível superior nem instale somente o carregador. Após substituir módulos, reinicie todo o processo do Z2M. No Home Assistant, reinicie o add-on Zigbee2MQTT em Configurações > Complementos, não pelo botão de reinício do frontend do Z2M. Em instalações independentes, reinicie o serviço ou contêiner. O reinício interno do Z2M 2.14.3 pode manter módulos JavaScript importados no cache do Node.js, misturando módulos antigos da extensão com um converter novo.

1. Pare o Zigbee2MQTT antes de substituir arquivos. Crie as pastas se necessário e copie os arquivos mantendo os nomes. A imagem é opcional; converter e extensão são necessários para as operações proprietárias.
2. Autorize explicitamente JavaScript externo pela configuração nativa do Z2M (`advanced.enable_external_js`, desativada por padrão em novas instalações desde 2.11). Utilize a interface de configuração do Z2M quando disponível; não substitua o YAML completo. Isso permite execução de código externo dentro do processo do Z2M, portanto revise também outros arquivos externos existentes.
3. Inicie o Z2M. Confira os logs de carregamento e se a fechadura aparece com a definição esperada. Mantenha os controles nativos desativados no monitoramento inicial. Siga o procedimento opcional abaixo somente após verificar o equipamento físico e proteger o acesso.

Referências: [converters](https://www.zigbee2mqtt.io/advanced/more/external_converters.html), [extensions](https://www.zigbee2mqtt.io/information/external_extensions.html), [configuração](https://www.zigbee2mqtt.io/guide/configuration/all-settings.html).

## Controles nativos opcionais do Zigbee2MQTT

O Home Assistant não é necessário para controle básico e telemetria. O converter e a extensão completa devem ser instalados juntos. Os controles nativos ficam desativados por padrão, independentemente da configuração de transmissão do HA.

- Verifique a identidade física da fechadura, proteja o frontend e o broker e mantenha um meio independente de entrada. Em modelos experimentais ou Ember, comece pelo monitoramento passivo conforme os [testes comunitários](testing.md).
- Na página do dispositivo no Z2M, abra **Settings (specific)** e habilite **Basic Zigbee2MQTT controls** (`mfr_basic_controls`). Confira a mensagem de inicialização `Native Z2M controls available (MQTT packet guard active; opt-in required)`.
- A aba Exposes oferece travamento, destravamento e volume (0–5). Não é necessário botão de autorização separado. Aguarde os relatos reais da fechadura; envio de comando não é confirmação. O estado pode permanecer desconhecido até receber um relato.
- Desabilite a opção para monitoramento exclusivo. Consulte [segurança](security.md) para restrições de acesso e limites da proteção MQTT. O gerenciamento avançado pela interface dedicada exige a integração HA.

## 2. Instalar a integração Home Assistant

No HA 2026.11 ou posterior, abra Configurações > Marketplace, escolha Adicionar por link e informe o [repositório do projeto](https://github.com/redddcyclone/intelbras-mfr) como integração. Conecte o GitHub quando solicitado pelo HA. Instale a versão correspondente aos arquivos do Z2M. Antes da primeira release, o Marketplace instala a revisão mais recente da branch principal. Não instale o HACS separadamente. Consulte a [documentação oficial](https://www.home-assistant.io/integrations/marketplace/).

Alternativa manual: copie `custom_components/intelbras_mfr/` do repositório ou pacote HA para o diretório `custom_components/` da configuração HA. Não copie as pastas do Z2M para esse local. Reinicie o HA. Não é necessário criar helpers, scripts, dashboards YAML ou editar `configuration.yaml` do HA.

## 3. Configuração inicial em modo de monitoramento

1. Em Configurações > Dispositivos e serviços, aceite a descoberta Intelbras MFR, se aparecer, ou adicione a integração pelo nome.
2. Informe o tópico base do Z2M. Confirme o endereço IEEE apresentado e verifique que corresponde à fechadura desejada. O fluxo relê o inventário antes de concluir.
3. O painel Intelbras MFR deve aparecer na barra lateral automaticamente. Confira bateria, sinal e disponibilidade quando reportados. Nenhum comando de controle do HA é habilitado nessa configuração inicial. Mantenha os controles nativos independentes do Z2M desativados para monitoramento exclusivo.
4. Confira o fuso horário geral do HA. Nas opções da integração, ative a opção **Habilitar controle da fechadura** somente após confirmar a identidade física e revisar os limites de inventário descritos no [guia de utilização](usage.md#capacidade-de-credenciais). Em modelos experimentais, mantenha a transmissão desativada até avaliar a compatibilidade do protocolo e das operações pretendidas.
5. Com a porta em condição segura, faça um teste supervisionado de destravamento e travamento. Espere a confirmação da posição; não confunda a última posição conhecida com uma nova leitura.

## Credenciais já existentes e migração

O registro local de pessoas e credenciais não é uma leitura integral do banco interno da fechadura. Uma instalação nova não importa automaticamente cadastros anteriores. Não presuma que um ID ausente no painel está livre no equipamento. Não faça cadastros/exclusões em uma instalação com credenciais preexistentes sem um plano de reconciliação e acesso alternativo. Não existe fluxo público de migração integral homologado.

A configuração protege o vínculo com o IEEE e não admite transferir os registros de uma fechadura para outra. A opção de desativar entidades redundantes é opcional; confira dependências de automações e painéis antes de usá-la. Entidades desativadas podem ser reativadas na lista do HA.

## Atualizar ou restaurar

- Leia as notas da versão, faça backup dos dois ambientes e termine ou revise operações pendentes antes de atualizar.
- Se a versão modificar os componentes Z2M, pare o Z2M, atualize converter e extensão do mesmo pacote e reinicie todo o processo do Z2M (não apenas pelo frontend). Para mudanças somente no HA, não reinicie o Z2M sem necessidade. Atualize a integração pelo Marketplace quando disponível ou substitua os arquivos correspondentes do pacote HA e reinicie o HA.
- Preserve `.storage`, o histórico e os arquivos de recuperação do Z2M. Não apague dados de execução para solucionar um problema de atualização.
- Recarregue a página do navegador. Valide a disponibilidade, a identidade, o histórico e os comandos supervisionados. Se houver falha, desabilite transmissão e interrompa os testes.
- Retornar código à versão anterior não desfaz operações físicas. Restaure somente backups consistentes após avaliar mudanças físicas ocorridas desde a cópia. Não restaure cegamente o registro nem repita operações inconclusivas.


Veja [Solução de problemas](troubleshooting.md) e [Segurança](security.md).
