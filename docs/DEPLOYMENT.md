# Deployment

## 0. One-click: Render (demo or small production)

1. Push this repository to GitHub.
2. Open `https://render.com/deploy?repo=https://github.com/<you>/<repo>` (or Render → New → Blueprint) and approve the resources in `render.yaml`.
3. Wait for both services to go live, then open the `llmwatch-web` URL and choose **Explore the demo workspace**.

On start the API runs `app.bootstrap`: it applies `supabase/migrations` once each (tracked in `llmwatch_migrations`), adds stand-ins for Supabase's `auth` objects when the database isn't Supabase, and with `DEMO_MODE=true` + `SEED_DEMO=true` seeds synthetic data, refreshing it once it is older than 24 h. To use it for real: set `DEMO_MODE=false` and `SEED_DEMO=false`, point `DATABASE_URL` at Supabase (or keep Render Postgres), set the Supabase URL / JWT secret on the API and `NEXT_PUBLIC_SUPABASE_*` on the web service (then redeploy the web service, since those values are build-time).

## 1. Supabase

1. Create a project. Note the **Project URL**, **anon key**, **JWT secret** (Settings → API) and the **database connection string** (Settings → Database; use the pooler URL for serverless hosts).
2. Apply migrations: `supabase link --project-ref <ref> && supabase db push` (or run the three files in `supabase/migrations/` in order in the SQL editor). **Do not** run `supabase/local-init/` against Supabase; it only stubs Supabase objects for plain Postgres.
3. Auth → enable Email (and any OAuth providers). Add your dashboard URL to the redirect allow-list.
4. Optional: enable `pg_cron` and schedule retention: `select cron.schedule('llmwatch-retention','17 3 * * *','select public.purge_expired_requests()');`
5. Add real price versions (with source URLs) under Settings → Pricing registry, or via `POST /api/v1/pricing`. Do not seed demo data in production.

## 2. Backend (any container host)

```bash
docker build -t llmwatch-api ./backend
docker run -p 8000:8000 --env-file .env llmwatch-api                     # API
docker run --env-file .env llmwatch-api python -m app.worker             # worker (one replica)
```

Production environment (see `.env.example`):

| Variable | Value |
|---|---|
| `ENVIRONMENT` | `production` (skips `create_all`; schema comes from migrations) |
| `DATABASE_URL` | `postgresql+psycopg2://…` (a role that can bypass RLS, e.g. `postgres`; keep it server-side only) |
| `SUPABASE_URL`, `SUPABASE_JWT_SECRET` | from Supabase |
| `API_KEY_PEPPER` | long random secret; rotating it invalidates every ingestion key |
| `DEMO_MODE` | `false` |
| `CORS_ORIGINS` | your dashboard origin(s) |
| `PRICING_ADMIN_EMAILS` | who may edit the shared pricing registry |
| `REDIS_URL` | set when running more than one API replica (shared rate limits) |
| `INSIGHTS_LLM_PROVIDER` + key | optional; the rule-based analyst works without it |

Run behind TLS (a load balancer or reverse proxy). Uvicorn starts with `--proxy-headers`.

## 3. Dashboard

`NEXT_PUBLIC_*` values are inlined at **build** time:

```bash
docker build -t llmwatch-web ./frontend \
  --build-arg NEXT_PUBLIC_API_URL=https://api.example.com \
  --build-arg NEXT_PUBLIC_SUPABASE_URL=https://<ref>.supabase.co \
  --build-arg NEXT_PUBLIC_SUPABASE_ANON_KEY=<anon key>
docker run -p 3000:3000 llmwatch-web
```

Vercel works too: set the same three variables in the project settings, root directory `frontend`. **Never** put the service-role key or database URL in frontend variables.

## 4. Local stack with Docker Compose

```bash
cp .env.example .env
docker compose up --build              # db + api + worker + web; API migrates + seeds on first start
docker compose --profile redis up      # optionally add Redis
```

The API applies `supabase/local-init` stand-ins (plain Postgres only) and the real migrations on start.

## Production checklist

- [ ] `DEMO_MODE=false`, strong `API_KEY_PEPPER` and JWT secret, TLS everywhere
- [ ] Migrations applied; RLS enabled on all tables (`select tablename, rowsecurity from pg_tables where schemaname='public'`)
- [ ] Real pricing versions with source URLs added; example prices closed (`effective_to`) or left only in demo workspaces
- [ ] Exactly one worker replica running (or `RUN_INLINE_WORKER=true` on a single API instance)
- [ ] `REDIS_URL` set if more than one API replica
- [ ] Retention configured per workspace; pg_cron job scheduled if desired
- [ ] Load-test with `loadtest/locustfile.py` at your expected volume (see Known limitations in ARCHITECTURE.md)
