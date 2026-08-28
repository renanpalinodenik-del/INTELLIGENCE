# Vitral Intelligence — deploy final no Vercel

## Arquitetura

- **Vercel native Python/FastAPI** para o aplicativo.
- **Supabase/PostgreSQL via Vercel Marketplace** para persistência.
- **Sem Docker** nesta arquitetura.
- `vercel.json` registra `main.py` como serviço web com `routePrefix: "/"`.
- O RD Station permanece desligado na homologação inicial.

## Publicação

1. Publique a raiz do projeto no Vercel.
2. Não configure Build Command customizado.
3. O primeiro deploy pode ser concluído sem banco/segredo. Nesse caso a aplicação exibe a tela de configuração, em vez de gravar dados de forma insegura.
4. Instale o Supabase pelo Marketplace/Storage do mesmo projeto. A integração sincroniza as variáveis PostgreSQL; o app reconhece `POSTGRES_URL`.
5. Não é necessário adicionar variáveis manuais para a homologação: o app detecta Vercel, ativa cookie HTTPS e deriva o segredo de sessão a partir da credencial PostgreSQL já injetada pelo Supabase. `APP_SECRET` é opcional.
6. Faça Redeploy.
7. Acesse `/setup` e crie o Administrador Master.

## Persistência

O SQLite só é permitido em desenvolvimento local. Quando `VERCEL` está presente, o aplicativo exige PostgreSQL e não usa filesystem efêmero para dados de negócio.

## Primeiro teste

- conferir o histórico importado;
- criar uma visita;
- criar uma venda manual;
- validar acesso simultâneo em dois navegadores;
- redeployar e confirmar persistência.

## Produção posterior

Depois da homologação:

- `APP_ENV=production` é opcional se quiser trocar explicitamente o rótulo de homologação para produção;
- domínio `intelligence.vitral.com.br`;
- política de backup/PITR;
- migrações formais de schema;
- integração RD Station após conciliação dos parceiros.
