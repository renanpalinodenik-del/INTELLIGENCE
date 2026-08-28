# Arquitetura funcional — Vitral Intelligence

## 1. Princípio do produto

O produto mede a cadeia:

**CARTEIRA → VISITA → PROJETO NO RD → VENDA REALIZADA → RECORRÊNCIA**

Ele não substitui o RD Station CRM. Orçamentos, oportunidades, etapas e follow-up continuam no RD.

## 2. Entidades

### Staff
Pessoa comercial responsável por carteira. Existe independentemente de ter login, permitindo importar nomes antigos antes de criar usuários.

### User
Credencial de acesso. Pode ou não estar vinculada a um Staff. Papéis:
- admin: controle integral;
- manager: leitura executiva e gestão operacional;
- seller: registra e acompanha a própria atividade;
- viewer: somente leitura.

### Partner
Cadastro mestre do arquiteto/engenheiro/construtora/empreendedor. Guarda nome canônico, cidade, segmento, classificação e cadência de visita.

### PartnerAlias
Nomes alternativos por origem: Excel, RD Station, grafias antigas etc. O alias resolve diferença de nome sem reescrever o histórico.

### PortfolioAssignment
Relação temporal parceiro → responsável. A transferência encerra a vigência anterior e cria uma nova; nunca sobrescreve o passado.

### Visit
Evento transacional com data/hora, responsável, parceiro, tipo, status e observação.

### RdDeal
Espelho mínimo da negociação necessária à inteligência: ID externo, parceiro externo, data de criação, status, valor e payload bruto.

### Attribution
Vínculo determinístico entre RD Deal e visita. Uma negociação recebe no máximo uma visita atribuída.

### Sale
Venda realizada. O histórico inicial vem do Excel. Futuramente pode receber vendas ganhas do RD ou outra fonte oficial, sem duplicar pelo `source_external_id`.

### AuditLog
Registro de alterações críticas com ator, entidade, antes e depois.

## 3. Atribuição visita → projeto

Algoritmo:

1. O projeto precisa estar conciliado com um Partner.
2. Selecionar apenas visitas `completed` desse parceiro com data/hora anterior ou igual à entrada do projeto.
3. Ordenar da mais recente para a mais antiga.
4. Aceitar a primeira visita cuja entrada do projeto seja:
   - no mesmo mês da visita; ou
   - no mês calendário imediatamente seguinte.
5. Projeto anterior à visita nunca é atribuído.
6. Projeto fora da janela não é atribuído.
7. A regra é recalculada quando visita, vínculo de parceiro ou negociação muda.

Isso evita atribuição causal falsa baseada apenas em mês.

## 4. Cobertura de carteira

Para um mês e responsável:

- Visitas = número total de eventos concluídos.
- Parceiros únicos visitados = `distinct(partner_id)`.
- Carteira = parceiros com vínculo vigente.
- Cobertura = parceiros únicos visitados / carteira.
- Não visitados = carteira - parceiros únicos visitados.
- Revisitas = visitas - parceiros únicos visitados.

## 5. Prioridade de visita

A V1 usa score transparente, sem “caixa-preta”:
- peso da classificação;
- atraso em relação à cadência;
- ausência ou distância da última venda.

O objetivo é ordenar a carteira para ação. O score não substitui os indicadores reais e pode ser recalibrado depois com dados históricos de resposta.

## 6. Integração RD Station

### Autorização
OAuth2 server-side. Access token e refresh token nunca chegam ao browser.

### Sincronização inicial
A API v2 é paginada. O botão de sincronização percorre empresas, contatos e negociações para trazer a base existente e ajudar a resolver nomes.

### Sincronização contínua
Webhooks `crm_deal_created` e `crm_deal_updated` alimentam o sistema. `transaction_uuid` é único e torna o processamento idempotente.

### Segurança do webhook
O RD Station CRM suporta autenticação por header customizado. A V1 valida o header configurado antes de aceitar o payload.

### Conciliação
Similaridade textual apenas sugere candidatos. O vínculo só é salvo após aprovação de admin/manager. Depois disso, o alias RD fica permanente.

## 7. Migração do Excel

A planilha é preservada como evidência histórica. O seed importado não altera o `.xlsm` original.

Regras deliberadas:
- Carteiras das agendas são importadas como **snapshot atual**; início histórico fica nulo porque a planilha não informa a vigência.
- Nenhuma visita antiga é inventada; a planilha não possui log transacional de visitas preenchido.
- Parceiros que não aparecem em agenda ficam “sem carteira” até decisão administrativa.
- Nomes divergentes são preservados e conciliados depois.

## 8. Evoluções previstas sem refazer arquitetura

- notificações de visitas vencidas;
- calendário/roteirização por cidade;
- metas por região;
- ingestão automática de venda ganha quando o campo de venda oficial no RD for validado;
- comparação antes/depois de transferência de carteira;
- curva de tempo médio visita → projeto por parceiro;
- recomendação de melhor cadência baseada no histórico;
- BI por região/classificação/segmento;
- importação em lote com validação e fila de erros;
- SSO Microsoft/Google, se desejado.

Todas cabem no modelo atual sem recriar as entidades centrais.
