# Guia de utilização

[English](../en/usage.md) · [Início](../../README.md)

> Este guia descreve a implementação testada com a MFR 3000 V. Outros modelos possuem definições experimentais; seus recursos, limites e procedimentos físicos podem diferir.

## Página principal e histórico

O painel Intelbras MFR é criado pela integração. Use a entidade de fechadura para travar/destravar e para automações normais do HA. A posição pode vir de uma leitura recente ou de armazenamento local. Durante indisponibilidade da comunicação, a última posição conhecida não comprova a situação atual. Um timeout também não prova que o comando não foi executado: confira presencialmente antes de tentar novamente.

O histórico dedicado registra acessos observados, método, identificação e horário quando disponíveis. Uma identificação desconhecida não implica necessariamente acesso indevido. Eventos recuperados após interrupções podem chegar posteriormente com o horário original. O Logbook nativo do HA é independente.

## Pessoas e credenciais (administrador)

Em Pessoas, adicione uma pessoa pelo nome, selecione a permissão e o primeiro tipo de acesso. A integração administra os identificadores; não é necessário digitá-los. Se desejar, vincule uma conta do HA para identificação visual. Esse vínculo não cria uma conta nem delega autorização de controle remoto.

Siga as instruções do cadastro na própria fechadura para coletar a digital ou cadastrar o PIN. Acompanhe até a confirmação. Não repita um cadastro em andamento. A criação de perfil e o cadastro de credencial são etapas distintas; em falhas pode haver um perfil sem credencial confirmada. Use a revisão de pendências, não recrie a pessoa por tentativa e erro.

Na página da pessoa, adicione ou exclua credenciais, edite permissões ou exclua a pessoa. Confirme a intenção antes de remover acessos físicos. A marcação de emergência é local, destinada à classificação e aos avisos, não uma alteração comprovada do mecanismo físico de emergência.

Permissões podem ser permanentes ou limitadas a um período e rotina semanal. Horários finais são inclusivos no minuto selecionado. Use o fuso configurado no HA e valide presencialmente os limites importantes.

### Capacidade de credenciais

A integração aplica os limites locais baseados na MFR 3000 V em modo inteligente: 100 digitais, 100 PINs pessoais e 10 senhas temporárias. Esses limites são fixos na versão atual, inclusive para modelos experimentais; não representam uma leitura da capacidade ou ocupação física da fechadura. Outros modelos podem ter limites diferentes, inclusive inferiores. Registros incertos também podem reservar vagas. Consulte [instalação e migração](installation.md#credenciais-já-existentes-e-migração).

## Senhas temporárias

- **Uso único:** selecione a validade; o sistema gera o PIN. Copie-o de forma segura enquanto a tela o mostra. O valor não é recuperável pelo registro local depois que a tela é fechada.
- **Programada:** informe um PIN de seis dígitos (formato exigido pela implementação atual, baseado na MFR 3000 V), datas e, se desejar, horários e dias permitidos. Use um nome opcional que não contenha o PIN. Edite a senha programada ou revogue-a pelo painel.
- **Histórico:** senhas usadas, expiradas e revogadas são apresentadas separadamente. O vencimento é uma estimativa de validade, não prova de remoção física.

Aguarde a confirmação da fechadura. Se uma criação, edição ou revogação estiver inconclusiva, considere que o acesso ainda pode existir. Uma vaga poderá permanecer reservada. As opções de revisão administrativa alteram o registro local, não apagam fisicamente a senha. Não confirme ausência por mero vencimento ou uma tentativa de acesso recusada. Não gere outra senha só porque a anterior deixou de aparecer na tela.

## Ajustes

Configure os avisos de lingueta bloqueada, possível arrombamento, falhas consecutivas, bateria baixa e aviso a cada acesso. O limiar da bateria é ajustável entre 20% e 50%. O disparo real de bateria baixa permanece pendente de homologação física. Avisos não são um sistema de alarme certificado.

Na implementação baseada na MFR 3000 V, o volume aceita valores de 0 a 5; aplique e aguarde retorno. Em falha, a interface restaura o último valor conhecido. A intensidade RSSI, a qualidade LQI e o desvio do relógio dependem de leituras recebidas. O painel exibe o desvio; há ações administrativas de sincronização manual, mas um pedido enviado não confirma escrita do relógio. A sincronização periódica automática ainda não foi homologada.

## Acesso de usuários e idioma

Em opções da integração, administradores podem selecionar usuários ativos não administradores para controlar a fechadura e gerenciar todas as senhas temporárias, desde que a conta também possua controle da entidade no HA. Não delegue a quem não deva administrar senhas de outros visitantes. Pessoas, credenciais permanentes e ajustes administrativos ficam restritos ao administrador no painel. Automações confiáveis do HA podem executar ações permitidas; não conceda edição de automações indiscriminadamente.

Os cartões personalizados seguem o idioma do perfil; alguns títulos e notificações compartilhadas seguem o idioma geral do HA. Português e inglês são suportados; outros idiomas podem receber inglês. Nomes cadastrados não são traduzidos. Alguns diagnósticos e ações avançadas ainda apresentam português.
