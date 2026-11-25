-- LLMWatch core schema (Supabase / PostgreSQL 15+)
-- Money uses NUMERIC(18,10); prices per 1M tokens use NUMERIC(18,6). NULL cost = unknown price (never 0).

create extension if not exists pgcrypto;

create table if not exists public.profiles (
  id            uuid primary key references auth.users(id) on delete cascade,
  email         varchar(320),
  display_name  varchar(200),
  created_at    timestamptz not null default now()
);

create table if not exists public.workspaces (
  id              uuid primary key default gen_random_uuid(),
  name            varchar(200) not null,
  slug            varchar(100) not null unique,
  retention_days  integer not null default 90 check (retention_days between 1 and 3650),
  store_prompts   boolean not null default false,
  is_demo         boolean not null default false,
  created_at      timestamptz not null default now()
);

create table if not exists public.workspace_members (
  id            uuid primary key default gen_random_uuid(),
  workspace_id  uuid not null references public.workspaces(id) on delete cascade,
  user_id       uuid not null references public.profiles(id) on delete cascade,
  role          varchar(20) not null default 'member' check (role in ('owner','admin','member','viewer')),
  created_at    timestamptz not null default now(),
  unique (workspace_id, user_id)
);
create index if not exists ix_workspace_members_user on public.workspace_members(user_id);

create table if not exists public.projects (
  id            uuid primary key default gen_random_uuid(),
  workspace_id  uuid not null references public.workspaces(id) on delete cascade,
  name          varchar(200) not null,
  slug          varchar(100) not null,
  description   text,
  environment   varchar(30) not null default 'production',
  created_at    timestamptz not null default now(),
  unique (workspace_id, slug)
);
create index if not exists ix_projects_workspace on public.projects(workspace_id);

create table if not exists public.api_keys (
  id            uuid primary key default gen_random_uuid(),
  workspace_id  uuid not null references public.workspaces(id) on delete cascade,
  project_id    uuid not null references public.projects(id) on delete cascade,
  name          varchar(200) not null,
  key_prefix    varchar(16) not null,
  key_hash      varchar(128) not null unique,           -- HMAC-SHA256(pepper, key); raw keys are never stored
  created_by    uuid references public.profiles(id) on delete set null,
  created_at    timestamptz not null default now(),
  last_used_at  timestamptz,
  revoked_at    timestamptz
);
create index if not exists ix_api_keys_project on public.api_keys(project_id);

create table if not exists public.providers (
  id           uuid primary key default gen_random_uuid(),
  slug         varchar(50) not null unique,
  name         varchar(100) not null,
  pricing_url  varchar(500)
);

create table if not exists public.models (
  id            uuid primary key default gen_random_uuid(),
  provider_id   uuid not null references public.providers(id) on delete cascade,
  slug          varchar(150) not null,
  display_name  varchar(150),
  created_at    timestamptz not null default now(),
  unique (provider_id, slug)
);

create table if not exists public.model_pricing (
  id                     uuid primary key default gen_random_uuid(),
  model_id               uuid not null references public.models(id) on delete cascade,
  version                varchar(100) not null,
  currency               char(3) not null default 'USD',
  input_per_mtok         numeric(18,6) not null check (input_per_mtok >= 0),
  output_per_mtok        numeric(18,6) not null check (output_per_mtok >= 0),
  cached_input_per_mtok  numeric(18,6) check (cached_input_per_mtok >= 0),
  effective_from         timestamptz not null,
  effective_to           timestamptz,
  source_url             varchar(500),
  is_example             boolean not null default false,
  rules                  jsonb not null default '{}'::jsonb,
  notes                  text,
  created_at             timestamptz not null default now(),
  check (effective_to is null or effective_to > effective_from)
);
create index if not exists ix_model_pricing_model_effective on public.model_pricing(model_id, effective_from);
-- No overlapping effective ranges per model
create extension if not exists btree_gist;
alter table public.model_pricing drop constraint if exists ex_model_pricing_no_overlap;
alter table public.model_pricing add constraint ex_model_pricing_no_overlap
  exclude using gist (model_id with =, tstzrange(effective_from, coalesce(effective_to, 'infinity'::timestamptz)) with &&);

create table if not exists public.llm_requests (
  id                      uuid primary key default gen_random_uuid(),
  event_id                varchar(128) not null,
  request_id              varchar(200),
  trace_id                varchar(200),
  workspace_id            uuid not null references public.workspaces(id) on delete cascade,
  project_id              uuid not null references public.projects(id) on delete cascade,
  provider                varchar(50) not null,
  model                   varchar(150) not null,
  application             varchar(150),
  endpoint                varchar(200),
  "timestamp"             timestamptz not null,
  input_tokens            bigint not null default 0 check (input_tokens >= 0),
  output_tokens           bigint not null default 0 check (output_tokens >= 0),
  cached_tokens           bigint not null default 0 check (cached_tokens >= 0 and cached_tokens <= input_tokens),
  latency_ms              double precision not null check (latency_ms >= 0),
  time_to_first_token_ms  double precision check (time_to_first_token_ms >= 0),
  is_streaming            boolean not null default false,
  estimated_cost          numeric(18,10),
  confirmed_cost          numeric(18,10),
  pricing_version_id      uuid references public.model_pricing(id) on delete set null,
  status                  varchar(20) not null check (status in ('success','error')),
  http_status             integer,
  error_type              varchar(100),
  metadata                jsonb not null default '{}'::jsonb,
  created_at              timestamptz not null default now(),
  constraint uq_llm_requests_ws_event unique (workspace_id, event_id)   -- idempotent ingestion
);
create index if not exists ix_llm_requests_ws_ts on public.llm_requests(workspace_id, "timestamp" desc);
create index if not exists ix_llm_requests_project_ts on public.llm_requests(project_id, "timestamp" desc);
create index if not exists ix_llm_requests_provider_model_ts on public.llm_requests(workspace_id, provider, model, "timestamp" desc);
create index if not exists ix_llm_requests_application on public.llm_requests(workspace_id, application);
create index if not exists ix_llm_requests_trace on public.llm_requests(trace_id) where trace_id is not null;
create index if not exists ix_llm_requests_errors on public.llm_requests(workspace_id, "timestamp" desc) where status = 'error';

create table if not exists public.daily_metrics (
  id                  uuid primary key default gen_random_uuid(),
  workspace_id        uuid not null references public.workspaces(id) on delete cascade,
  project_id          uuid not null references public.projects(id) on delete cascade,
  provider            varchar(50) not null,
  model               varchar(150) not null,
  day                 date not null,
  request_count       bigint not null default 0,
  error_count         bigint not null default 0,
  input_tokens        bigint not null default 0,
  output_tokens       bigint not null default 0,
  cached_tokens       bigint not null default 0,
  estimated_cost      numeric(18,10) not null default 0,
  unknown_cost_count  bigint not null default 0,
  latency_sum_ms      double precision not null default 0,
  latency_histogram   jsonb not null default '{}'::jsonb,   -- mergeable log-bucket histogram
  updated_at          timestamptz not null default now(),
  constraint uq_daily_metrics_dim unique (workspace_id, project_id, provider, model, day)
);
create index if not exists ix_daily_metrics_ws_day on public.daily_metrics(workspace_id, day);

create table if not exists public.budgets (
  id               uuid primary key default gen_random_uuid(),
  workspace_id     uuid not null references public.workspaces(id) on delete cascade,
  project_id       uuid references public.projects(id) on delete cascade,
  name             varchar(200) not null,
  period           varchar(10) not null check (period in ('daily','monthly')),
  amount           numeric(18,4) not null check (amount > 0),
  currency         char(3) not null default 'USD',
  warn_thresholds  jsonb not null default '[50,80,100]'::jsonb,
  active           boolean not null default true,
  created_at       timestamptz not null default now()
);
create index if not exists ix_budgets_workspace on public.budgets(workspace_id);

create table if not exists public.alert_rules (
  id                 uuid primary key default gen_random_uuid(),
  workspace_id       uuid not null references public.workspaces(id) on delete cascade,
  project_id         uuid references public.projects(id) on delete cascade,
  budget_id          uuid references public.budgets(id) on delete cascade,
  name               varchar(200) not null,
  rule_type          varchar(30) not null check (rule_type in ('budget','latency_p95','error_rate','spend_anomaly','token_anomaly')),
  threshold          double precision,
  window_minutes     integer not null default 60,
  min_requests       integer not null default 20,
  cooldown_minutes   integer not null default 60,
  filters            jsonb not null default '{}'::jsonb,
  channels           jsonb not null default '["in_app"]'::jsonb,
  webhook_url        varchar(500),
  email              varchar(320),
  enabled            boolean not null default true,
  last_evaluated_at  timestamptz,
  created_at         timestamptz not null default now()
);
create index if not exists ix_alert_rules_workspace on public.alert_rules(workspace_id);

create table if not exists public.alert_events (
  id               uuid primary key default gen_random_uuid(),
  workspace_id     uuid not null references public.workspaces(id) on delete cascade,
  rule_id          uuid not null references public.alert_rules(id) on delete cascade,
  dedup_key        varchar(300) not null,
  severity         varchar(20) not null,
  title            varchar(300) not null,
  message          text not null,
  value            double precision,
  threshold        double precision,
  status           varchar(20) not null default 'open',
  delivery         jsonb not null default '{}'::jsonb,
  triggered_at     timestamptz not null default now(),
  acknowledged_at  timestamptz
);
create index if not exists ix_alert_events_workspace on public.alert_events(workspace_id, triggered_at desc);
create index if not exists ix_alert_events_rule_dedup on public.alert_events(rule_id, dedup_key, triggered_at);

create table if not exists public.anomalies (
  id            uuid primary key default gen_random_uuid(),
  workspace_id  uuid not null references public.workspaces(id) on delete cascade,
  project_id    uuid references public.projects(id) on delete cascade,
  metric        varchar(40) not null,
  dimension     jsonb not null default '{}'::jsonb,
  dedup_key     varchar(300) not null,
  window_start  timestamptz not null,
  window_end    timestamptz not null,
  observed      double precision not null,
  expected      double precision,
  score         double precision not null,
  methods       jsonb not null default '[]'::jsonb,
  severity      varchar(20) not null check (severity in ('low','medium','high','critical')),
  evidence      jsonb not null default '{}'::jsonb,
  explanation   text not null,
  status        varchar(20) not null default 'open' check (status in ('open','resolved','ignored')),
  detected_at   timestamptz not null default now(),
  resolved_at   timestamptz,
  constraint uq_anomalies_dedup unique (workspace_id, dedup_key)
);
create index if not exists ix_anomalies_ws_detected on public.anomalies(workspace_id, window_start desc);

create table if not exists public.recommendations (
  id                         uuid primary key default gen_random_uuid(),
  workspace_id               uuid not null references public.workspaces(id) on delete cascade,
  project_id                 uuid references public.projects(id) on delete cascade,
  kind                       varchar(40) not null,
  dedup_key                  varchar(300) not null,
  title                      varchar(300) not null,
  detail                     text not null,
  evidence                   jsonb not null default '{}'::jsonb,
  estimated_monthly_savings  numeric(18,4),             -- NULL unless measurable from telemetry
  savings_basis              text,
  confidence                 varchar(10) not null,
  status                     varchar(20) not null default 'open',
  created_at                 timestamptz not null default now(),
  updated_at                 timestamptz not null default now(),
  constraint uq_recommendations_dedup unique (workspace_id, dedup_key)
);

create table if not exists public.audit_logs (
  id            uuid primary key default gen_random_uuid(),
  workspace_id  uuid references public.workspaces(id) on delete cascade,
  actor_id      uuid references public.profiles(id) on delete set null,
  action        varchar(100) not null,
  target_type   varchar(50),
  target_id     varchar(100),
  details       jsonb not null default '{}'::jsonb,
  ip_address    varchar(64),
  created_at    timestamptz not null default now()
);
create index if not exists ix_audit_logs_ws_created on public.audit_logs(workspace_id, created_at desc);
