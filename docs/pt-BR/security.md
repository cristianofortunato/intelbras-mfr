# Segurança, privacidade e limitações

[English](../en/security.md) · [Início](../../README.md)

## Modelo de confiança

HA, broker MQTT, Z2M e coordenador formam a fronteira de confiança. Esta integração não cria um canal autenticado independente entre esses processos. O IEEE identifica o destino físico, mas não autentica o publicador MQTT. Mensagens ou comandos de clientes autorizados indevidamente podem comprometer controle e histórico.

- Restrinja acesso ao broker, ao frontend do Z2M, ao HA e à administração do host. Use autenticação e permissões MQTT adequadas à instalação; limite publicação aos clientes necessários. Use TLS quando aplicável, especialmente fora do host/rede confiável. Não exponha serviços diretamente à internet.
- JavaScript externo executa no processo Z2M. Instale somente arquivos confiáveis; mantenha converter e extensão compatíveis. A extensão depende de interfaces internas dos adaptadores do zigbee-herdsman e pode parar de funcionar após atualizações.
- Controle remoto é desativado na configuração inicial. Mantenha-o desativado se quiser apenas monitorar. A integração verifica identidade física, disponibilidade, autorização e estado de operações. A revisão mais recente da autorização de cadastro foi testada em simulação; sua regressão física permanece pendente.
- Administradores e automações confiáveis são privilegiados. A delegação a usuários comuns inclui gerenciamento de todas as senhas temporárias. Não use a visibilidade de um cartão como fronteira de segurança.

## Dados pessoais

O registro local armazena metadados de pessoas, credenciais, permissões e operações; o histórico pode conter horários, nomes, método de acesso e identificação de conta HA. Templates biométricos não são importados para o registro local. PINs temporários não são persistidos pelo registro como valores recuperáveis; podem transitar pelo MQTT e aparecer em ferramentas externas, logs, rastreamentos ou automações. Não confunda ausência do PIN no registro com ausência de exposição em todo o sistema.

Proteja a configuração do HA, `.storage`, histórico SQLite, backups, dados do Z2M e capturas de rede. Evite logs debug com pessoas ou senhas reais. Antes de compartilhar diagnósticos, remova nomes, endereços IEEE, identificadores de contas, tópicos privados, chaves e payloads sensíveis. Nunca publique arquivos de armazenamento ou capturas brutas. A integração local não elimina possíveis fluxos de dados de serviços externos configurados no HA.

## Confirmação e recuperação

A transmissão ou aceitação pelo coordenador não garante execução física. Operações inconclusivas exigem revisão, sem reenvio cego ou reaproveitamento prematuro de identificadores. A revisão local não apaga credenciais físicas. A integração pode bloquear operações ao detectar inconsistências de identidade ou armazenamento; não contorne esses bloqueios editando arquivos internos.

A recuperação de acessos utiliza uma fila persistente limitada no Z2M (até 1.024 eventos, idade máxima de 24 horas), com deduplicação e confirmação após armazenamento durável no HA. Não garante histórico completo: eventos não recebidos pelo Z2M, fila cheia, falha de disco ou idade excedida podem causar perdas. Eventos recuperados não repetem notificações e automações de acesso em tempo real. A recuperação de confirmações administrativas também tem limites; não substitui verificação presencial.

## Limitações e escopo da beta

- Uma fechadura por instância; suporte validado somente no ambiente de referência do MFR 3000 V. Outros modelos são experimentais e reutilizam comandos e limites locais baseados na MFR 3000 V. Não há validação de capacidade ou compatibilidade física para esses modelos.
- Sem importação integral de cadastros físicos; sem comprovação de migração preservando credenciais do hub original. Acesso alternativo é obrigatório para testes seguros.
- Última posição conhecida não é prova atual de porta fechada ou trancada. Alertas de possível arrombamento não confirmam invasão.
- Sincronização periódica do relógio e aviso físico de bateria baixa ainda não homologados. Instalação limpa real e regressão física da autorização de cadastro pendentes.
- Não houve auditoria independente nem teste de penetração completo. A integração é experimental e não substitui mecanismos de segurança físicos ou sistemas certificados.

Para relatar uma possível vulnerabilidade, não publique detalhes exploráveis nem dados privados em uma issue pública. Use o recurso de relatos privados de vulnerabilidades do repositório, se habilitado; caso contrário, contate o mantenedor em particular antes de compartilhar detalhes. Consulte [segurança do Z2M](https://www.zigbee2mqtt.io/guide/installation/14_securing.html).
