-- Turnos com horário, turno fixo ou rodízio por pessoa, cobertura por turno,
-- horário real nas atribuições e regra de descanso entre jornadas (11h).

create table public.shift_templates (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null,
  establishment_id uuid not null,
  code text not null check (code ~ '^[a-z0-9-]{1,40}$'),
  name text not null check (length(trim(name)) between 1 and 40),
  start_time time not null,
  end_time time not null,
  break_minutes smallint not null default 60 check (break_minutes between 0 and 240),
  active boolean not null default true,
  created_at timestamptz not null default now(),
  unique (tenant_id, id),
  unique (establishment_id, code),
  check (start_time <> end_time),
  foreign key (tenant_id, establishment_id) references public.establishments(tenant_id, id) on delete cascade
);

create table public.employee_allowed_shifts (
  tenant_id uuid not null,
  employee_id uuid not null,
  shift_template_id uuid not null,
  primary key (employee_id, shift_template_id),
  foreign key (tenant_id, employee_id) references public.employees(tenant_id, id) on delete cascade,
  foreign key (tenant_id, shift_template_id) references public.shift_templates(tenant_id, id) on delete cascade
);

alter table public.coverage_requirements add column shift_template_id uuid,
  add foreign key (tenant_id, shift_template_id) references public.shift_templates(tenant_id, id) on delete cascade;

alter table public.schedule_assignments add column shift_template_id uuid,
  add column starts_at timestamptz,
  add column ends_at timestamptz,
  add foreign key (tenant_id, shift_template_id) references public.shift_templates(tenant_id, id),
  add constraint assignment_shift_only_on_work check (type = 'WORK' or (shift_template_id is null and starts_at is null)),
  add constraint assignment_times check (starts_at is null or ends_at > starts_at);

alter table public.shift_templates enable row level security;
alter table public.employee_allowed_shifts enable row level security;
revoke all on public.shift_templates, public.employee_allowed_shifts from anon;
revoke truncate, references, trigger on public.shift_templates, public.employee_allowed_shifts from authenticated;

create policy shift_templates_select on public.shift_templates for select to authenticated
  using (app.can_see_establishment(tenant_id, establishment_id));
create policy shift_templates_insert on public.shift_templates for insert to authenticated with check (app.is_hr(tenant_id));
create policy shift_templates_update on public.shift_templates for update to authenticated
  using (app.is_hr(tenant_id)) with check (app.is_hr(tenant_id));
create policy shift_templates_delete on public.shift_templates for delete to authenticated using (app.is_hr(tenant_id));

create policy allowed_shifts_select on public.employee_allowed_shifts for select to authenticated using (app.is_staff(tenant_id));
create policy allowed_shifts_insert on public.employee_allowed_shifts for insert to authenticated with check (app.is_hr(tenant_id));
create policy allowed_shifts_delete on public.employee_allowed_shifts for delete to authenticated using (app.is_hr(tenant_id));

do $$
declare t text;
begin
  foreach t in array array['shift_templates','employee_allowed_shifts']
  loop
    execute format('create policy %1$s_worker_select on public.%1$s for select to shiftflow_worker using (true)', t);
    execute format('grant select on public.%1$s to shiftflow_worker', t);
  end loop;
end $$;
create trigger shift_templates_audit after insert or update or delete on public.shift_templates
  for each row execute function app.audit();

-- ------------------------------------------------------------ regra de descanso entre jornadas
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
    when 'MIN_REST_BETWEEN_SHIFTS' then jsonb_typeof(p->'hours') = 'number' and (p->>'hours')::numeric between 1 and 24
         and (select count(*) from jsonb_object_keys(p)) = 1
    else false end;
$$;

create or replace function app.default_rule_value(p_type public.rule_type, p_date date)
returns numeric language sql immutable set search_path = '' as $$
  select case p_type
    when 'MIN_REST_DAYS_PER_WEEK' then case when p_date >= date '2026-12-16' then 2 else 1 end
    when 'MAX_WEEKLY_HOURS' then case when p_date >= date '2027-12-16' then 40 when p_date >= date '2026-12-16' then 42 else 44 end
    when 'MAX_DAILY_HOURS' then 8
    when 'MAX_CONSECUTIVE_WORK_DAYS' then 6
    when 'SUNDAY_REST_FREQUENCY' then 3
    when 'MIN_REST_BETWEEN_SHIFTS' then 11
  end;
$$;

create or replace function app.rule_is_weaker(p_type public.rule_type, p jsonb, p_date date)
returns boolean language sql immutable set search_path = '' as $$
  select case p_type
    when 'MIN_REST_DAYS_PER_WEEK' then (p->>'days')::numeric < app.default_rule_value(p_type, p_date)
    when 'MAX_WEEKLY_HOURS' then (p->>'hours')::numeric > app.default_rule_value(p_type, p_date)
    when 'MAX_DAILY_HOURS' then (p->>'hours')::numeric > app.default_rule_value(p_type, p_date)
    when 'MAX_CONSECUTIVE_WORK_DAYS' then (p->>'days')::numeric > app.default_rule_value(p_type, p_date)
    when 'SUNDAY_REST_FREQUENCY' then (p->>'every_n_sundays')::numeric > app.default_rule_value(p_type, p_date)
    when 'MIN_REST_BETWEEN_SHIFTS' then (p->>'hours')::numeric < app.default_rule_value(p_type, p_date)
  end;
$$;

create or replace function app.seed_default_rules(p_tenant uuid, p_user uuid)
returns void language sql security definer set search_path = '' as $$
  insert into public.rule_versions
    (tenant_id, rule_type, params, effective_from, effective_to, source_ref, status, approved_by, approved_at)
  values
    (p_tenant, 'MIN_REST_DAYS_PER_WEEK', '{"days": 1}', '2000-01-01', '2026-12-15',
     'Lei 605/1949 (regra anterior) — revisar com assessoria jurídica', 'APPROVED', p_user, now()),
    (p_tenant, 'MIN_REST_DAYS_PER_WEEK', '{"days": 2}', '2026-12-16', null,
     'EC 141/2026 e Decreto 13.173/2026 — revisar com assessoria jurídica', 'APPROVED', p_user, now()),
    (p_tenant, 'MAX_WEEKLY_HOURS', '{"hours": 44}', '2000-01-01', '2026-12-15',
     'CF art. 7º, XIII (redação anterior)', 'APPROVED', p_user, now()),
    (p_tenant, 'MAX_WEEKLY_HOURS', '{"hours": 42}', '2026-12-16', '2027-12-15',
     'EC 141/2026, etapa intermediária — revisar', 'APPROVED', p_user, now()),
    (p_tenant, 'MAX_WEEKLY_HOURS', '{"hours": 40}', '2027-12-16', null,
     'EC 141/2026, etapa final — revisar', 'APPROVED', p_user, now()),
    (p_tenant, 'MAX_DAILY_HOURS', '{"hours": 8}', '2000-01-01', null,
     'CF art. 7º, XIII; acima de 8h só com norma coletiva — revisar', 'APPROVED', p_user, now()),
    (p_tenant, 'MAX_CONSECUTIVE_WORK_DAYS', '{"days": 6}', '2000-01-01', null,
     'OJ 410 SDI-1 TST — revisar', 'APPROVED', p_user, now()),
    (p_tenant, 'SUNDAY_REST_FREQUENCY', '{"every_n_sundays": 3}', '2000-01-01', null,
     'Comércio: Lei 10.101/2000, art. 6º — revisar conforme setor e CCT', 'APPROVED', p_user, now()),
    (p_tenant, 'MIN_REST_BETWEEN_SHIFTS', '{"hours": 11}', '2000-01-01', null,
     'CLT art. 66 (11h entre jornadas) e Súmula 110 TST (24h + 11h na folga) — revisar', 'APPROVED', p_user, now());
$$;
revoke execute on function app.seed_default_rules(uuid, uuid) from public, anon, authenticated;

-- empresas já cadastradas recebem a regra de 11h
insert into public.rule_versions (tenant_id, rule_type, params, effective_from, source_ref, status, approved_by, approved_at)
select t.id, 'MIN_REST_BETWEEN_SHIFTS', '{"hours": 11}', '2000-01-01',
       'CLT art. 66 (11h entre jornadas) e Súmula 110 TST (24h + 11h na folga) — revisar', 'APPROVED',
       (select user_id from public.tenant_memberships m where m.tenant_id = t.id and m.role = 'owner' limit 1), now()
from public.tenants t
where not exists (select 1 from public.rule_versions r where r.tenant_id = t.id and r.rule_type = 'MIN_REST_BETWEEN_SHIFTS');
