-- Profile bootstrap and retention helpers.

-- Create a profile row when a Supabase Auth user signs up. (The backend also creates it lazily.)
create or replace function public.handle_new_user()
returns trigger language plpgsql security definer set search_path = public as $$
begin
  insert into public.profiles (id, email, display_name)
  values (new.id, new.email, split_part(coalesce(new.email, 'user'), '@', 1))
  on conflict (id) do nothing;
  return new;
end $$;

drop trigger if exists on_auth_user_created on auth.users;
create trigger on_auth_user_created after insert on auth.users
  for each row execute function public.handle_new_user();

-- Delete raw telemetry older than each workspace's retention window. Schedule with pg_cron, e.g.:
--   select cron.schedule('llmwatch-retention', '17 3 * * *', 'select public.purge_expired_requests()');
create or replace function public.purge_expired_requests()
returns bigint language plpgsql security definer set search_path = public as $$
declare n bigint;
begin
  delete from public.llm_requests r
  using public.workspaces w
  where r.workspace_id = w.id
    and not w.is_demo
    and r."timestamp" < now() - make_interval(days => w.retention_days);
  get diagnostics n = row_count;
  return n;
end $$;
revoke all on function public.purge_expired_requests() from public, anon, authenticated;

-- Audit log rows are append-only even for privileged roles that go through this trigger.
create or replace function public.audit_logs_immutable()
returns trigger language plpgsql as $$
begin
  raise exception 'audit_logs is append-only';
end $$;
drop trigger if exists audit_logs_no_update on public.audit_logs;
create trigger audit_logs_no_update before update on public.audit_logs
  for each row execute function public.audit_logs_immutable();
