# Solução de problemas

[English](../en/troubleshooting.md) · [Início](../../README.md)

Antes de qualquer teste físico, mantenha um meio independente de entrada. Desabilite transmissão se houver inconsistência. Não faça reset, exclusão de registros ou reenvio de operações como tentativa genérica de correção.

| Sintoma | Verificação segura |
| --- | --- |
| Integração não aparece | Confira a instalação de `custom_components/intelbras_mfr/` e o reinício do HA. Revise erros de carregamento no log. |
| Fechadura não descoberta | Confira conexão MQTT, tópico base, inventário do Z2M e modelo. A descoberta exige uma única fechadura compatível. |
| Extensão não carrega | Confira o carregador e todos os módulos em `external_extensions/intelbras_mfr/`, reinicie o Z2M e confira a autorização de JavaScript, versão do Z2M/herdsman e compatibilidade do coordenador (ZStack homologado, Ember experimental). Não tente contornar a verificação de compatibilidade. |
| `sendBasic is not a function` após atualização | Confira se converter e extensão completa são da mesma revisão e reinicie todo o processo do Z2M (add-on HA, serviço ou contêiner). O reinício interno do frontend pode preservar módulos em cache. |
| Controles nativos ausentes ou recusados | Confira a opção específica Basic Zigbee2MQTT controls, a mensagem de inicialização da proteção MQTT, identidade e operações pendentes. Não contorne falhas da proteção. |
| Estado nativo da trava desconhecido | Aguarde um relato real de posição. Não trate estado em cache ou desconhecido como nova confirmação física. |
| Identidade não confere | Não troque o IEEE para forçar vínculo. Confira o equipamento físico e os backups; interrompa operações. |
| Painel ausente | Confira se a integração terminou a inicialização e se já existe outro painel usando a rota reservada. Não apague um painel personalizado. Examine os logs. |
| Controle desativado | Confira disponibilidade, opção de transmissão, autorização e operações pendentes. A posição anterior não significa que a comunicação voltou. |
| Comando sem confirmação | Verifique a porta presencialmente; aguarde a conclusão da operação e consulte o histórico. Não repita às cegas. |
| Cadastro interrompido | Abra a revisão do cadastro e siga as instruções. Um perfil pode já existir. Não crie outro ou apague dados locais para liberar o fluxo. |
| Senha temporária inconclusiva | Consulte pendências e histórico; considere a senha potencialmente válida. Não confirme remoção com base somente no vencimento. |
| Horários incorretos | Confira fuso do HA e relógio observado da fechadura; teste a rotina com segurança. Uma solicitação de sincronização não confirma ajuste. |
| Histórico incompleto | Verifique se Z2M estava ativo e se os eventos ainda estão dentro dos limites da fila de recuperação. Não há garantia de recuperação integral. |
| Preferências/armazenamento indisponíveis | Faça backup antes de investigar. Preserve arquivos originais e backups; procure assistência em vez de editar `.storage`. |
| Textos em outro idioma | Confira idioma do perfil e idioma geral do HA; recarregue o navegador. Textos administrativos avançados podem permanecer em português. |

## Relatar um problema

Informe versão da integração, HA, Z2M e herdsman, modelo da fechadura, tipo de coordenador, passos para reproduzir, resultado esperado e observado, horário aproximado e se a operação estava pendente. Indique se era instalação nova ou atualização e se houve queda de comunicação. Inclua somente trechos de logs revisados e anonimizados.

Nunca envie PINs reais, chaves Zigbee, tokens, backups, banco de dados, capturas brutas ou dados de terceiros. Não faça novos testes físicos só para coletar logs se houver risco de perda de acesso. Para questões de segurança, contate o mantenedor em particular. Veja [Segurança](security.md).
