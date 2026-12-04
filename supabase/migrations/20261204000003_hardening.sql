-- Endurecimento de segurança (auditoria de 04/12/2026).
-- 1. Visitante anônimo sem nenhum privilégio de tabela (defesa em profundidade além do RLS).
-- 2. Usuários logados só com os privilégios que as políticas realmente usam.
-- 3. Validação de dados: parâmetros de regra tipados e textos com tamanho máximo.
-- 4. Usuário próprio para o motor (shiftflow_worker), com privilégio mínimo.
-- 5. Auditoria sem duplicar o snapshot completo de dados pessoais.

-- ------------------------------------------------------------ 1 e 2. privilégios
revoke all on all tables in schema public from anon;
revoke all on all sequences in schema public from anon;
alter default privileges in schema public revoke all on tables from anon;
alter default privileges in schema public revoke all on sequences from anon;
alter default privileges in schema public revoke execute on functions from anon;

revoke truncate, references, trigger on all tables in schema public from authenticated;
-- tabelas escritas só por RPC ou pelo motor: usuário logado apenas lê
revoke insert, update, delete on public.schedule_generations, public.schedule_assignments,
  public.validation_issues, public.schedule_publications, public.audit_logs from authenticated;
revoke insert, delete on public.tenants from authenticated;
revoke delete on public.rule_versions from authenticated;

revoke execute on all functions in schema app from public, anon;
grant execute on function app.has_role(uuid, public.member_role[]), app.is_staff(uuid), app.is_hr(uuid),
  app.can_see_establishment(uuid, uuid), app.can_see_period(uuid, uuid), app.can_see_generation(uuid, uuid),
  app.is_own_published_assignment(uuid, uuid, uuid) to authenticated;
revoke execute on function app.audit(), app.seed_default_rules(uuid, uuid) from authenticated;
revoke usage on schema app from anon;

-- ------------------------------------------------------------ 3. validação de dados
create or replace function app.valid_rule_params(p_type public.rule_type, p jsonb)
returns boolean language sql immutable set search_path = '' as $$
  select case p_type
    when 'MIN_REST_DAYS_PER_WEEK' then jsonb_typeof(p->'days') = 'number' and (p->>'days')::numeric between 0 and 7
         and (p->>'days')::numeric = floor((p->>'days')::numeric) and (select count(*) from jsonb_object_keys(p)) = 1
    when 'MAX_CONSECUTIVE_WORK_DAYS' then jsonb_typeof(p->'days') = 'number' and (p->>'days')::numeric between 1 and 13
         and (p->>'days')::numeric = floor((p->>'days')::numeric) and (select count(*) from jsonb_object_keys(p)) = 1
    when 'SUNDAY_REST_FREQUENCY' then jsonb_typeof(p->'every_n_sundays') = 'number' and (p->>'every_n_sundays')::numeric between 1 and 10
         and (p->>'every_n_sundays')::numeric = floor((p->>'every_n_sundays')::numeric) and (select count(*) from jsonb_object_keys(p)) = 1
    when 'MAX_WEEKLY_HOURS' then jsonb_typeof(p->'hours') = 'number' and (p->>'hours')::numeric between 1 and 80
         and (select count(*) from jsonb_object_keys(p)) = 1
    when 'MAX_DAILY_HOURS' then jsonb_typeof(p->'hours') = 'number' and (p->>'hours')::numeric between 1 and 24
         and (select count(*) from jsonb_object_keys(p)) = 1
    else false end;
$$;
grant execute on function app.valid_rule_params(public.rule_type, jsonb) to authenticated;

alter table public.rule_versions
  add constraint rule_params_valid check (app.valid_rule_params(rule_type, params)),
  add constraint rule_source_len check (length(source_ref) <= 500 and (source_url is null or (length(source_url) <= 500 and source_url ~ '^https://')));

alter table public.tenants add constraint tenants_name_len check (length(name) <= 120);
alter table public.legal_entities add constraint le_name_len check (length(trim(name)) between 1 and 160);
alter table public.establishments add constraint est_name_len check (length(trim(name)) between 1 and 120),
  add constraint est_tz_len check (length(timezone) <= 64);
alter table public.job_positions add constraint pos_len check (length(trim(name)) between 1 and 80 and length(code) between 1 and 80);
alter table public.employees add constraint emp_len check (length(trim(full_name)) between 1 and 160 and length(trim(employee_code)) between 1 and 40);
alter table public.employee_absences add constraint abs_notes_len check (notes is null or length(notes) <= 1000),
  add constraint abs_span check (end_date - start_date <= 366);
alter table public.schedule_publications add constraint pub_notes_len check (notes is null or length(notes) <= 1000);
alter table public.coverage_requirements add constraint cov_max_staff check (min_staff <= 500 and (max_staff is null or max_staff <= 500));

-- ------------------------------------------------------------ 4. usuário do motor
-- Criado SEM senha (não consegue entrar). A senha é definida pela dona do projeto:
--   alter role shiftflow_worker with password '...';
do $$ begin
  create role shiftflow_worker login noinherit;
exception when duplicate_object then null; end $$;

grant usage on schema public to shiftflow_worker;
grant select on public.schedule_periods, public.establishments, public.job_positions, public.rule_versions,
  public.employment_contracts, public.employees, public.employee_absences, public.employee_preferences,
  public.coverage_requirements, public.schedule_publications, public.schedule_assignments,
  public.schedule_generations to shiftflow_worker;
grant insert on public.schedule_assignments, public.validation_issues to shiftflow_worker;
grant update (status, solver_status, publishable, algorithm_version, input_snapshot, input_hash, stats,
  error_message, started_at, finished_at) on public.schedule_generations to shiftflow_worker;
grant execute on function public.claim_next_generation() to shiftflow_worker;

do $$
declare t text;
begin
  foreach t in array array['schedule_periods','establishments','job_positions','rule_versions','employment_contracts',
    'employees','employee_absences','employee_preferences','coverage_requirements','schedule_publications',
    'schedule_assignments','schedule_generations']
  loop
    execute format('create policy %1$s_worker_select on public.%1$s for select to shiftflow_worker using (true)', t);
  end loop;
end $$;
create policy assignments_worker_insert on public.schedule_assignments for insert to shiftflow_worker with check (true);
create policy issues_worker_insert on public.validation_issues for insert to shiftflow_worker with check (true);
create policy generations_worker_update on public.schedule_generations for update to shiftflow_worker
  using (status in ('QUEUED', 'RUNNING')) with check (true);

-- ------------------------------------------------------------ 5. auditoria enxuta
create or replace function app.audit() returns trigger
language plpgsql security definer set search_path = '' as $$
declare
  rec jsonb := to_jsonb(coalesce(new, old));
  o jsonb := case when tg_op <> 'INSERT' then to_jsonb(old) - 'input_snapshot' end;
  n jsonb := case when tg_op <> 'DELETE' then to_jsonb(new) - 'input_snapshot' end;
begin
  if tg_op = 'UPDATE' and o = n then
    return new;  -- nada relevante mudou (ex.: só o snapshot foi gravado)
  end if;
  insert into public.audit_logs (tenant_id, actor_id, table_name, record_id, action, old_data, new_data)
  values ((rec ->> 'tenant_id')::uuid, auth.uid(), tg_table_name,
          coalesce(rec ->> 'id', rec ->> 'employee_id'), tg_op, o, n);
  return coalesce(new, old);
end $$;
revoke execute on function app.audit() from public, anon, authenticated;
