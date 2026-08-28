# Vitral Intelligence — Vercel Native

> Esta edição usa o runtime Python/FastAPI nativo do Vercel, **sem Docker**. O entrypoint é `index.py`.
> Em produção no Vercel, basta conectar o Supabase/Postgres. O app configura automaticamente sessão segura e HTTPS; `APP_SECRET` continua opcional para quem quiser defini-lo explicitamente.

# Vitral Intelligence V1 — Vercel Edition

Aplicativo de inteligência de relacionamento comercial, desenhado a partir da planilha `TABELAV2 120826 RENAN.xlsm`.

## O que já entra na V1

- **493 vendas históricas** importadas da aba `BD`, preservando cliente, cidade, data, valor, parceiro, classificação e segmento.
- **139 parceiros únicos** encontrados no conjunto das abas analisadas.
- **99 vínculos atuais de carteira** importados sem inventar data histórica de início: Renan 45, Nicole 27, Jenifer 12, Reginaldo 10 e Sol 5.
- **40 parceiros sem carteira atual explícita** ficam sinalizados no Painel de Controle, em vez de serem atribuídos por suposição.
- Cadastro mestre de parceiros com aliases para conciliar nomes diferentes entre Excel e RD Station.
- Histórico de transferência de carteira por vigência; a troca de vendedor não apaga o responsável anterior.
- Registro de visitas **agendadas, realizadas e canceladas**, com auditoria.
- **Lançamento manual de vendas realizadas** pela tela Vendas, com parceiro, data, cliente, cidade e valor; classificação/segmento são congelados automaticamente no lançamento e a origem fica auditada.
- Dashboard por responsável/mês: visitas, parceiros únicos, cobertura, não visitados, vendas, projetos pós-visita e efetividade.
- Regra de atribuição: projeto só recebe crédito se chegar **depois da visita**, no **mesmo mês ou no mês seguinte**; havendo mais de uma visita, vale a última visita anterior ao projeto.
- Metas mensais por responsável para visitas, cobertura, projetos pós-visita e vendas.
- Integração RD Station CRM preparada por OAuth2, sincronização paginada e webhooks idempotentes.
- Conciliação RD → cadastro mestre com sugestões de similaridade, mas **sem auto-vincular nomes parecidos**.
- Perfis de acesso: `admin`, `manager`, `seller`, `viewer`.
- Log de auditoria para alterações críticas.
- Identidade visual Vitral 35 anos aplicada ao login, menu lateral e interface, usando a paleta azul/ciano da marca.
- Vendas por vendedor respeitam a **vigência histórica da carteira**: transferir um parceiro hoje não reescreve vendas anteriores.

## Teste rápido no Windows

1. Extraia o ZIP em uma pasta normal do computador.
2. Dê duplo clique em `INICIAR_WINDOWS.bat`.
3. No primeiro uso, aguarde a instalação automática das dependências.
4. Quando aparecer `Uvicorn running on http://127.0.0.1:8000`, abra no navegador:

```text
http://127.0.0.1:8000
```

5. Crie o administrador master. Nenhuma senha vem pré-gravada.
6. Para testar sem RD Station, use **Vendas → Lançar nova venda manual** e **Visitas → Nova visita**.

Requisito do teste local: Python 3.11 ou superior instalado no Windows.

## Rodar localmente

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python run_local.py
```

Abra `http://127.0.0.1:8000`. No primeiro acesso o sistema pede a criação do administrador master; nenhuma senha é pré-gravada no pacote.

Por padrão local, usa SQLite em `app/data/vitral.db`. O arquivo é criado automaticamente no primeiro start e recebe o histórico do `vitral_seed.json`.

## Padrão online oficial: Vercel + Supabase

A edição online foi preparada para concentrar a infraestrutura dos apps da Vitral em um único ecossistema:

- **Vercel** para publicação, domínio, logs e deploys;
- **Supabase instalado pelo Vercel Marketplace** para PostgreSQL persistente;
- **GitHub privado** para código e versões.

O pacote contém ``main.py` + `vercel.json``. No Vercel, o aplicativo **não aceita SQLite**: é obrigatório conectar PostgreSQL por `POSTGRES_URL` ou `DATABASE_URL`, evitando perda de dados em compute stateless.

Passo a passo curto: `PUBLICAR_VERCEL.txt`  
Documentação técnica: `docs/DEPLOY_VERCEL.md`

Para desenvolvimento local com PostgreSQL/Docker, o `docker-compose.yml` continua disponível.

## Conectar o RD Station CRM — fase 2

1. Crie um aplicativo do **RD Station CRM** e cadastre a callback do sistema (`/rd/callback`).
2. Configure `RD_CLIENT_ID`, `RD_CLIENT_SECRET` e `RD_REDIRECT_URI` no servidor.
3. Entre como administrador → **RD Station** → **Conectar RD Station**.
4. Faça uma sincronização inicial. Depois, configure webhooks `crm_deal_created` e `crm_deal_updated` para `/api/rd/webhook`.
5. Configure no RD um header customizado igual a `RD_WEBHOOK_HEADER` com o valor de `RD_WEBHOOK_SECRET`.
6. Na tela de conciliação, aprove o vínculo entre os nomes do RD e o cadastro mestre.

Documentação oficial consultada durante a construção:
- https://developers.rdstation.com/reference/crm-v2-introduction
- https://developers.rdstation.com/reference/crm-v2-authentication
- https://developers.rdstation.com/reference/crm-v2-webhooks
- https://developers.rdstation.com/reference/crm-v2-list-deals

## Regra de dados

O sistema deliberadamente **não é outro CRM**. O RD Station continua sendo a fonte oficial de projeto, orçamento, negociação e funil. O Vitral Intelligence é a fonte de gestão de carteira, visita, histórico de relacionamento, vendas realizadas e análise do efeito da visita.

## Segurança

- Senhas armazenadas com PBKDF2-SHA256 e salt individual.
- Sessão HTTP-only e `SameSite=Lax`.
- Segredos do RD somente no backend.
- Webhook com autenticação por header customizado e `transaction_uuid` único para impedir processamento duplicado.
- Permissões por função e auditoria das ações administrativas.
- No Vercel, HTTPS e cookie seguro são automáticos. O segredo de sessão é derivado de forma unidirecional da credencial PostgreSQL gerenciada quando `APP_SECRET` não é fornecido. Use PostgreSQL gerenciado com backup.

## API técnica

O FastAPI publica documentação técnica automática em `/docs` para facilitar integrações futuras.
