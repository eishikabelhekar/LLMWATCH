-- Row-level security: workspace isolation as defense in depth.
--
-- The FastAPI backend connects with a privileged database role (bypasses RLS) and enforces
-- authorization itself on every request. These policies protect the data if anything ever queries
-- Supabase directly with a user's JWT (anon key + session), e.g. via PostgREST or supabase-js.
-- Telemetry, pricing, anomalies and alert events are written only by the backend; users get
-- read-only access to them here.

create or replace function public.workspace_role(ws uuid)
returns text language sql stable security definer set search_path = public as $$
  select role from public.workspace_members where workspace_id = ws and user_id = auth.uid()
$$;

create or replace function public.has_workspace_role(ws uuid, min_role text default 'viewer')
returns boolean language sql stable security definer set search_path = public as $$
  select coalesce(
    (array_position(array['viewer','member','admin','owner'], public.workspace_role(ws))
      >= array_position(array['viewer','member','admin','owner'], min_role)), false)
$$;

revoke all on function public.workspace_role(uuid) from public;
revoke all on function public.has_workspace_role(uuid, text) from public;
grant execute on function public.workspace_role(uuid) to authenticated;
grant execute on function public.has_workspace_role(uuid, text) to authenticated;

do $$
declare t text;
begin
  foreach t in array array['profiles','workspaces','workspace_members','projects','api_keys','providers','models',
                           'model_pricing','llm_requests','daily_metrics','budgets','alert_rules','alert_events',
                           'anomalies','recommendations','audit_logs']
  loop
    execute format('alter table public.%I enable row level security', t);
  end loop;
end $$;

-- profiles: a user sees and edits only their own profile
drop policy if exists profiles_self_select on public.profiles;
create policy profiles_self_select on public.profiles for select to authenticated using (id = auth.uid());
drop policy if exists profiles_self_update on public.profiles;
create policy profiles_self_update on public.profiles for update to authenticated using (id = auth.uid()) with check (id = auth.uid());

-- workspaces
drop policy if exists workspaces_member_select on public.workspaces;
create policy workspaces_member_select on public.workspaces for select to authenticated using (public.has_workspace_role(id));
drop policy if exists workspaces_admin_update on public.workspaces;
create policy workspaces_admin_update on public.workspaces for update to authenticated
  using (public.has_workspace_role(id, 'admin')) with check (public.has_workspace_role(id, 'admin'));

-- workspace_members: members can see co-members; only owners manage membership
drop policy if exists members_select on public.workspace_members;
create policy members_select on public.workspace_members for select to authenticated using (public.has_workspace_role(workspace_id));
drop policy if exists members_owner_write on public.workspace_members;
create policy members_owner_write on public.workspace_members for all to authenticated
  using (public.has_workspace_role(workspace_id, 'owner')) with check (public.has_workspace_role(workspace_id, 'owner'));

-- projects: read for members+viewers, write for member+
drop policy if exists projects_select on public.projects;
create policy projects_select on public.projects for select to authenticated using (public.has_workspace_role(workspace_id));
drop policy if exists projects_write on public.projects;
create policy projects_write on public.projects for all to authenticated
  using (public.has_workspace_role(workspace_id, 'member')) with check (public.has_workspace_role(workspace_id, 'member'));

-- api_keys: admins only; even then key_hash is not exposed to clients
drop policy if exists api_keys_admin_select on public.api_keys;
create policy api_keys_admin_select on public.api_keys for select to authenticated using (public.has_workspace_role(workspace_id, 'admin'));
revoke select (key_hash) on public.api_keys from authenticated, anon;

-- shared catalog: readable by any signed-in user; written only by the backend
drop policy if exists providers_read on public.providers;
create policy providers_read on public.providers for select to authenticated using (true);
drop policy if exists models_read on public.models;
create policy models_read on public.models for select to authenticated using (true);
drop policy if exists pricing_read on public.model_pricing;
create policy pricing_read on public.model_pricing for select to authenticated using (true);

-- workspace-scoped read-only data
do $$
declare t text;
begin
  foreach t in array array['llm_requests','daily_metrics','alert_events','anomalies','recommendations']
  loop
    execute format('drop policy if exists %I on public.%I', t || '_member_select', t);
    execute format('create policy %I on public.%I for select to authenticated using (public.has_workspace_role(workspace_id))', t || '_member_select', t);
  end loop;
end $$;

-- budgets & alert rules: read for all members, write for member+
do $$
declare t text;
begin
  foreach t in array array['budgets','alert_rules']
  loop
    execute format('drop policy if exists %I on public.%I', t || '_select', t);
    execute format('create policy %I on public.%I for select to authenticated using (public.has_workspace_role(workspace_id))', t || '_select', t);
    execute format('drop policy if exists %I on public.%I', t || '_write', t);
    execute format('create policy %I on public.%I for all to authenticated using (public.has_workspace_role(workspace_id, ''member'')) with check (public.has_workspace_role(workspace_id, ''member''))', t || '_write', t);
  end loop;
end $$;

-- audit logs: admins read; nobody updates or deletes through the API
drop policy if exists audit_admin_select on public.audit_logs;
create policy audit_admin_select on public.audit_logs for select to authenticated using (public.has_workspace_role(workspace_id, 'admin'));

-- anon role gets nothing
revoke all on all tables in schema public from anon;
