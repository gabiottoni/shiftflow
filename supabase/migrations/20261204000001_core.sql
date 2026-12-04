-- ShiftFlow — núcleo da escala de folgas (MVP)
-- Multi-tenant com chaves compostas (tenant_id, id), RLS e auditoria.
-- Escritas em gerações/atribuições são feitas pelo worker do motor (service_role);
-- usuários só leem e acionam fluxos por funções RPC transacionais.

create extension if not exists btree_gist with schema extensions;

create schema if not exists app;
grant usage on schema app to authenticated, service_role;

-- ============================================================ tipos

create type public.member_role as enum ('owner', 'hr_admin', 'hr_analyst', 'manager', 'employee');
create type public.assignment_type as enum ('WORK', 'REST', 'ABSENCE', 'OFF_CONTRACT');
create type public.absence_type as enum ('VACATION', 'SICK_LEAVE', 'UNPAID_LEAVE', 'OTHER_ABSENCE');
create type public.request_status as enum ('PENDING', 'APPROVED', 'REJECTED', 'CANCELLED');
create type public.rule_type as enum (
  'MIN_REST_DAYS_PER_WEEK', 'MAX_CONSECUTIVE_WORK_DAYS', 'SUNDAY_REST_FREQUENCY',
  'MAX_WEEKLY_HOURS', 'MAX_DAILY_HOURS'
);
create type public.rule_status as enum ('DRAFT', 'APPROVED', 'RETIRED');
create type public.period_status as enum ('DRAFT', 'PUBLISHED', 'ARCHIVED');
create type public.generation_status as enum ('QUEUED', 'RUNNING', 'DONE', 'FAILED');
create type public.issue_severity as enum ('ERROR', 'WARNING', 'INFO');

-- ============================================================ SaaS e acesso

create table public.tenants (
  id uuid primary key default gen_random_uuid(),
  name text not null check (length(trim(name)) > 0),
  created_at timestamptz not null default now()
);

create table public.tenant_memberships (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null references public.tenants(id) on delete cascade,
  user_id uuid not null references auth.users(id) on delete cascade,
  role public.member_role not null,
  created_at timestamptz not null default now(),
  unique (tenant_id, user_id, role),
  unique (tenant_id, id)
);

-- ============================================================ organização

create table public.legal_entities (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null references public.tenants(id) on delete cascade,
  name text not null,
  cnpj text check (cnpj is null or cnpj ~ '^[0-9]{14}$'),
  created_at timestamptz not null default now(),
  unique (tenant_id, id),
  unique (tenant_id, cnpj)
);

create table public.establishments (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null,
  legal_entity_id uuid not null,
  name text not null,
  timezone text not null default 'America/Sao_Paulo',
  week_start smallint not null default 0 check (week_start between 0 and 6), -- 0 = segunda
  created_at timestamptz not null default now(),
  unique (tenant_id, id),
  foreign key (tenant_id, legal_entity_id) references public.legal_entities(tenant_id, id)
);

-- gestores veem só as unidades listadas aqui
create table public.membership_establishments (
  tenant_id uuid not null,
  membership_id uuid not null,
  establishment_id uuid not null,
  primary key (membership_id, establishment_id),
  foreign key (tenant_id, membership_id) references public.tenant_memberships(tenant_id, id) on delete cascade,
  foreign key (tenant_id, establishment_id) references public.establishments(tenant_id, id) on delete cascade
);

create table public.job_positions (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null references public.tenants(id) on delete cascade,
  code text not null,
  name text not null,
  created_at timestamptz not null default now(),
  unique (tenant_id, id),
  unique (tenant_id, code)
);

-- ============================================================ pessoas

create table public.employees (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null references public.tenants(id) on delete cascade,
  employee_code text not null,               -- matrícula interna; nunca CPF
  full_name text not null,
  user_id uuid references auth.users(id) on delete set null, -- acesso futuro ao portal
  active boolean not null default true,
  created_at timestamptz not null default now(),
  unique (tenant_id, id),
  unique (tenant_id, employee_code)
);

create table public.employment_contracts (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null,
  employee_id uuid not null,
  establishment_id uuid not null,
  job_position_id uuid not null,
  start_date date not null,
  end_date date,
  daily_minutes integer not null default 480 check (daily_minutes between 60 and 720),
  work_days_per_week smallint not null default 5 check (work_days_per_week between 1 and 7),
  created_at timestamptz not null default now(),
  unique (tenant_id, id),
  check (end_date is null or end_date >= start_date),
  foreign key (tenant_id, employee_id) references public.employees(tenant_id, id) on delete cascade,
  foreign key (tenant_id, establishment_id) references public.establishments(tenant_id, id),
  foreign key (tenant_id, job_position_id) references public.job_positions(tenant_id, id),
  -- um funcionário não pode ter dois contratos ativos no mesmo dia
  constraint contracts_no_overlap exclude using gist (
    tenant_id with =, employee_id with =,
    daterange(start_date, end_date, '[]') with &&
  )
);

create table public.employee_absences (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null,
  employee_id uuid not null,
  type public.absence_type not null,
  start_date date not null,
  end_date date not null,
  status public.request_status not null default 'APPROVED',
  notes text,
  created_at timestamptz not null default now(),
  unique (tenant_id, id),
  check (end_date >= start_date),
  foreign key (tenant_id, employee_id) references public.employees(tenant_id, id) on delete cascade
);

create table public.employee_preferences (
  tenant_id uuid not null,
  employee_id uuid not null,
  rest_weekdays smallint[] not null default '{}'
    check (rest_weekdays <@ array[0,1,2,3,4,5,6]::smallint[]),
  weight smallint not null default 10 check (weight between 0 and 100),
  updated_at timestamptz not null default now(),
  primary key (tenant_id, employee_id),
  foreign key (tenant_id, employee_id) references public.employees(tenant_id, id) on delete cascade
);

-- ============================================================ regras (com vigência)
-- tenant_id nulo = regra da plataforma (legislação), mantida só pelo service_role.
-- Futuramente o Legal Intelligence passa a propor novas versões aqui.

create table public.rule_versions (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid references public.tenants(id) on delete cascade,
  rule_type public.rule_type not null,
  params jsonb not null,
  effective_from date not null,
  effective_to date,
  scope_establishment_id uuid,
  scope_job_position_id uuid,
  scope_employee_id uuid,
  source_ref text,          -- ex.: 'EC 141/2026, art. 1º'
  source_url text,
  status public.rule_status not null default 'DRAFT',
  approved_by uuid references auth.users(id),
  approved_at timestamptz,
  created_at timestamptz not null default now(),
  check (effective_to is null or effective_to >= effective_from),
  check (jsonb_typeof(params) = 'object'),
  check (status <> 'APPROVED' or approved_at is not null),
  check (tenant_id is not null or (scope_establishment_id is null and scope_job_position_id is null
                                   and scope_employee_id is null)),
  foreign key (tenant_id, scope_establishment_id) references public.establishments(tenant_id, id),
  foreign key (tenant_id, scope_job_position_id) references public.job_positions(tenant_id, id),
  foreign key (tenant_id, scope_employee_id) references public.employees(tenant_id, id)
);

-- ============================================================ cobertura

create table public.coverage_requirements (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null,
  establishment_id uuid not null,
  job_position_id uuid not null,
  min_staff smallint not null default 0 check (min_staff >= 0),
  max_staff smallint check (max_staff is null or max_staff >= min_staff),
  weekdays smallint[] not null default '{}' check (weekdays <@ array[0,1,2,3,4,5,6]::smallint[]),
  specific_date date,
  effective_from date not null default '2000-01-01',
  effective_to date,
  created_at timestamptz not null default now(),
  unique (tenant_id, id),
  check (effective_to is null or effective_to >= effective_from),
  foreign key (tenant_id, establishment_id) references public.establishments(tenant_id, id) on delete cascade,
  foreign key (tenant_id, job_position_id) references public.job_positions(tenant_id, id)
);

-- ============================================================ escalas

create table public.schedule_periods (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null,
  establishment_id uuid not null,
  start_date date not null,
  end_date date not null,
  status public.period_status not null default 'DRAFT',
  created_by uuid references auth.users(id),
  created_at timestamptz not null default now(),
  unique (tenant_id, id),
  check (end_date >= start_date and end_date - start_date <= 92),
  foreign key (tenant_id, establishment_id) references public.establishments(tenant_id, id) on delete cascade,
  constraint periods_no_overlap exclude using gist (
    tenant_id with =, establishment_id with =,
    daterange(start_date, end_date, '[]') with &&
  ) where (status <> 'ARCHIVED')
);

create table public.schedule_generations (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null,
  period_id uuid not null,
  number integer not null,
  status public.generation_status not null default 'QUEUED',
  solver_status text,                 -- OPTIMAL / FEASIBLE / INFEASIBLE / UNKNOWN
  publishable boolean,
  algorithm_version text,
  input_snapshot jsonb,               -- entrada completa congelada (pessoas, regras, cobertura)
  input_hash text,
  stats jsonb,
  error_message text,
  approved_by uuid references auth.users(id),
  approved_at timestamptz,
  requested_by uuid references auth.users(id),
  created_at timestamptz not null default now(),
  started_at timestamptz,
  finished_at timestamptz,
  unique (tenant_id, id),
  unique (period_id, number),
  foreign key (tenant_id, period_id) references public.schedule_periods(tenant_id, id) on delete cascade
);

create table public.schedule_assignments (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null,
  generation_id uuid not null,
  employee_id uuid not null,
  work_date date not null,            -- data operacional local do estabelecimento
  type public.assignment_type not null,
  absence_type public.absence_type,
  unique (generation_id, employee_id, work_date),
  check ((type = 'ABSENCE') = (absence_type is not null)),
  foreign key (tenant_id, generation_id) references public.schedule_generations(tenant_id, id) on delete cascade,
  foreign key (tenant_id, employee_id) references public.employees(tenant_id, id)
);

create table public.validation_issues (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null,
  generation_id uuid not null,
  code text not null,
  severity public.issue_severity not null,
  message text not null,
  employee_id uuid,
  job_position_id uuid,
  dates date[] not null default '{}',
  rule_version_id uuid references public.rule_versions(id),
  created_at timestamptz not null default now(),
  foreign key (tenant_id, generation_id) references public.schedule_generations(tenant_id, id) on delete cascade,
  foreign key (tenant_id, employee_id) references public.employees(tenant_id, id),
  foreign key (tenant_id, job_position_id) references public.job_positions(tenant_id, id)
);

create table public.schedule_publications (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null,
  period_id uuid not null,
  generation_id uuid not null,
  version integer not null,
  notes text,
  published_by uuid not null references auth.users(id),
  published_at timestamptz not null default now(),
  unique (period_id, version),
  foreign key (tenant_id, period_id) references public.schedule_periods(tenant_id, id),
  foreign key (tenant_id, generation_id) references public.schedule_generations(tenant_id, id)
);

create table public.audit_logs (
  id bigint generated always as identity primary key,
  tenant_id uuid,
  actor_id uuid,
  table_name text not null,
  record_id text,
  action text not null,
  old_data jsonb,
  new_data jsonb,
  at timestamptz not null default now()
);

-- ============================================================ índices

create index on public.tenant_memberships (user_id);
create index on public.employment_contracts (tenant_id, establishment_id, start_date);
create index on public.employee_absences (tenant_id, employee_id, start_date);
create index on public.rule_versions (rule_type, effective_from) where status = 'APPROVED';
create index on public.coverage_requirements (tenant_id, establishment_id);
create index on public.schedule_generations (status, created_at) where status = 'QUEUED';
create index on public.schedule_assignments (tenant_id, employee_id, work_date);
create index on public.validation_issues (generation_id, severity);
create index on public.audit_logs (tenant_id, at desc);

-- ============================================================ funções de autorização

create or replace function app.has_role(p_tenant uuid, p_roles public.member_role[])
returns boolean language sql stable security definer set search_path = '' as $$
  select exists (
    select 1 from public.tenant_memberships m
    where m.tenant_id = p_tenant and m.user_id = auth.uid() and m.role = any (p_roles)
  );
$$;

create or replace function app.is_staff(p_tenant uuid) returns boolean
language sql stable as $$
  select app.has_role(p_tenant, array['owner','hr_admin','hr_analyst','manager']::public.member_role[]);
$$;

create or replace function app.is_hr(p_tenant uuid) returns boolean
language sql stable as $$
  select app.has_role(p_tenant, array['owner','hr_admin','hr_analyst']::public.member_role[]);
$$;

-- RH vê todas as unidades do tenant; gestor só as atribuídas a ele
create or replace function app.can_see_establishment(p_tenant uuid, p_establishment uuid)
returns boolean language sql stable security definer set search_path = '' as $$
  select app.is_hr(p_tenant) or exists (
    select 1
    from public.tenant_memberships m
    join public.membership_establishments me on me.membership_id = m.id
    where m.tenant_id = p_tenant and m.user_id = auth.uid() and m.role = 'manager'
      and me.establishment_id = p_establishment
  );
$$;

create or replace function app.can_see_period(p_tenant uuid, p_period uuid)
returns boolean language sql stable security definer set search_path = '' as $$
  select exists (
    select 1 from public.schedule_periods p
    where p.tenant_id = p_tenant and p.id = p_period
      and app.can_see_establishment(p.tenant_id, p.establishment_id)
  );
$$;

create or replace function app.can_see_generation(p_tenant uuid, p_generation uuid)
returns boolean language sql stable security definer set search_path = '' as $$
  select exists (
    select 1 from public.schedule_generations g
    where g.tenant_id = p_tenant and g.id = p_generation
      and app.can_see_period(g.tenant_id, g.period_id)
  );
$$;

-- funcionário vê as próprias atribuições apenas em gerações publicadas
create or replace function app.is_own_published_assignment(p_tenant uuid, p_generation uuid, p_employee uuid)
returns boolean language sql stable security definer set search_path = '' as $$
  select exists (
    select 1 from public.employees e
    where e.tenant_id = p_tenant and e.id = p_employee and e.user_id = auth.uid()
  ) and exists (
    select 1 from public.schedule_publications sp
    where sp.tenant_id = p_tenant and sp.generation_id = p_generation
  );
$$;

grant execute on all functions in schema app to authenticated, service_role;

-- ============================================================ RLS

alter table public.tenants enable row level security;
alter table public.tenant_memberships enable row level security;
alter table public.legal_entities enable row level security;
alter table public.establishments enable row level security;
alter table public.membership_establishments enable row level security;
alter table public.job_positions enable row level security;
alter table public.employees enable row level security;
alter table public.employment_contracts enable row level security;
alter table public.employee_absences enable row level security;
alter table public.employee_preferences enable row level security;
alter table public.rule_versions enable row level security;
alter table public.coverage_requirements enable row level security;
alter table public.schedule_periods enable row level security;
alter table public.schedule_generations enable row level security;
alter table public.schedule_assignments enable row level security;
alter table public.validation_issues enable row level security;
alter table public.schedule_publications enable row level security;
alter table public.audit_logs enable row level security;

-- tenants e vínculos
create policy tenants_select on public.tenants for select to authenticated
  using (exists (select 1 from public.tenant_memberships m where m.tenant_id = tenants.id and m.user_id = auth.uid()));
create policy tenants_update on public.tenants for update to authenticated
  using (app.has_role(id, array['owner']::public.member_role[]));

create policy memberships_select on public.tenant_memberships for select to authenticated
  using (user_id = auth.uid() or app.has_role(tenant_id, array['owner','hr_admin']::public.member_role[]));
create policy memberships_write on public.tenant_memberships for all to authenticated
  using (app.has_role(tenant_id, array['owner']::public.member_role[]))
  with check (app.has_role(tenant_id, array['owner']::public.member_role[]));

create policy membership_est_select on public.membership_establishments for select to authenticated
  using (app.has_role(tenant_id, array['owner','hr_admin']::public.member_role[])
         or exists (select 1 from public.tenant_memberships m where m.id = membership_id and m.user_id = auth.uid()));
create policy membership_est_write on public.membership_establishments for all to authenticated
  using (app.has_role(tenant_id, array['owner']::public.member_role[]))
  with check (app.has_role(tenant_id, array['owner']::public.member_role[]));

-- tabelas de nível tenant: equipe lê, RH escreve
do $$
declare t text;
begin
  foreach t in array array['legal_entities','job_positions','employees','employee_absences','employee_preferences']
  loop
    execute format('create policy %1$s_select on public.%1$s for select to authenticated using (app.is_staff(tenant_id))', t);
    execute format('create policy %1$s_insert on public.%1$s for insert to authenticated with check (app.is_hr(tenant_id))', t);
    execute format('create policy %1$s_update on public.%1$s for update to authenticated using (app.is_hr(tenant_id)) with check (app.is_hr(tenant_id))', t);
    execute format('create policy %1$s_delete on public.%1$s for delete to authenticated using (app.has_role(tenant_id, array[''owner'',''hr_admin'']::public.member_role[]))', t);
  end loop;
end $$;

-- funcionário lê o próprio cadastro
create policy employees_self_select on public.employees for select to authenticated
  using (user_id = auth.uid());

-- tabelas com unidade: visibilidade por estabelecimento
create policy establishments_select on public.establishments for select to authenticated
  using (app.can_see_establishment(tenant_id, id));
create policy establishments_write on public.establishments for all to authenticated
  using (app.has_role(tenant_id, array['owner','hr_admin']::public.member_role[]))
  with check (app.has_role(tenant_id, array['owner','hr_admin']::public.member_role[]));

do $$
declare t text;
begin
  foreach t in array array['employment_contracts','coverage_requirements','schedule_periods']
  loop
    execute format('create policy %1$s_select on public.%1$s for select to authenticated using (app.can_see_establishment(tenant_id, establishment_id))', t);
    execute format('create policy %1$s_insert on public.%1$s for insert to authenticated with check (app.is_hr(tenant_id))', t);
    execute format('create policy %1$s_update on public.%1$s for update to authenticated using (app.is_hr(tenant_id)) with check (app.is_hr(tenant_id))', t);
    execute format('create policy %1$s_delete on public.%1$s for delete to authenticated using (app.has_role(tenant_id, array[''owner'',''hr_admin'']::public.member_role[]))', t);
  end loop;
end $$;

-- regras: globais visíveis a todos; do tenant, à equipe. RH cria rascunho;
-- aprovação só via RPC approve_rule_version.
create policy rules_select on public.rule_versions for select to authenticated
  using (tenant_id is null or app.is_staff(tenant_id));
create policy rules_insert on public.rule_versions for insert to authenticated
  with check (tenant_id is not null and app.is_hr(tenant_id) and status = 'DRAFT');
create policy rules_update on public.rule_versions for update to authenticated
  using (tenant_id is not null and app.is_hr(tenant_id) and status = 'DRAFT')
  with check (tenant_id is not null and app.is_hr(tenant_id) and status = 'DRAFT');

-- escalas: somente leitura direta; escrita pelo worker (service_role) e RPCs
create policy generations_select on public.schedule_generations for select to authenticated
  using (app.can_see_period(tenant_id, period_id));
create policy assignments_select on public.schedule_assignments for select to authenticated
  using (app.can_see_generation(tenant_id, generation_id)
         or app.is_own_published_assignment(tenant_id, generation_id, employee_id));
create policy issues_select on public.validation_issues for select to authenticated
  using (app.can_see_generation(tenant_id, generation_id));
create policy publications_select on public.schedule_publications for select to authenticated
  using (app.can_see_period(tenant_id, period_id));
create policy audit_select on public.audit_logs for select to authenticated
  using (tenant_id is not null and app.has_role(tenant_id, array['owner','hr_admin']::public.member_role[]));

-- ============================================================ imutabilidade e auditoria

create or replace function app.guard_generation() returns trigger
language plpgsql as $$
begin
  if old.input_snapshot is not null and new.input_snapshot is distinct from old.input_snapshot then
    raise exception 'snapshot de entrada é imutável (geração %)', old.id;
  end if;
  if old.status in ('DONE', 'FAILED') and new.status is distinct from old.status then
    raise exception 'geração % já finalizada', old.id;
  end if;
  return new;
end $$;

create trigger generations_guard before update on public.schedule_generations
  for each row execute function app.guard_generation();

create or replace function app.guard_assignments() returns trigger
language plpgsql as $$
declare st public.generation_status;
begin
  select status into st from public.schedule_generations
  where id = coalesce(new.generation_id, old.generation_id);
  if st in ('DONE', 'FAILED') then
    raise exception 'atribuições de geração finalizada não podem ser alteradas; crie nova geração';
  end if;
  return coalesce(new, old);
end $$;

create trigger assignments_guard before insert or update or delete on public.schedule_assignments
  for each row execute function app.guard_assignments();

create or replace function app.block_changes() returns trigger
language plpgsql as $$
begin
  raise exception '% é somente inserção', tg_table_name;
end $$;

create trigger publications_append_only before update or delete on public.schedule_publications
  for each row execute function app.block_changes();
create trigger audit_append_only before update or delete on public.audit_logs
  for each row execute function app.block_changes();

create or replace function app.audit() returns trigger
language plpgsql security definer set search_path = '' as $$
declare
  rec jsonb := to_jsonb(coalesce(new, old));
begin
  insert into public.audit_logs (tenant_id, actor_id, table_name, record_id, action, old_data, new_data)
  values (
    (rec ->> 'tenant_id')::uuid, auth.uid(), tg_table_name,
    coalesce(rec ->> 'id', rec ->> 'employee_id'), tg_op,
    case when tg_op <> 'INSERT' then to_jsonb(old) end,
    case when tg_op <> 'DELETE' then to_jsonb(new) end
  );
  return coalesce(new, old);
end $$;

do $$
declare t text;
begin
  foreach t in array array['tenant_memberships','establishments','employees','employment_contracts',
                           'employee_absences','rule_versions','coverage_requirements',
                           'schedule_periods','schedule_generations','schedule_publications']
  loop
    execute format('create trigger %1$s_audit after insert or update or delete on public.%1$s
                    for each row execute function app.audit()', t);
  end loop;
end $$;

-- ============================================================ RPCs transacionais

-- RH pede uma nova geração; o worker pega da fila
create or replace function public.request_generation(p_period_id uuid)
returns uuid language plpgsql security definer set search_path = '' as $$
declare
  v_period public.schedule_periods;
  v_id uuid;
begin
  select * into v_period from public.schedule_periods where id = p_period_id for update;
  if not found or not app.is_hr(v_period.tenant_id)
     or not app.can_see_establishment(v_period.tenant_id, v_period.establishment_id) then
    raise exception 'sem permissão para este período' using errcode = '42501';
  end if;
  if v_period.status = 'ARCHIVED' then
    raise exception 'período arquivado';
  end if;
  insert into public.schedule_generations (tenant_id, period_id, number, requested_by)
  values (v_period.tenant_id, v_period.id,
          coalesce((select max(number) from public.schedule_generations where period_id = v_period.id), 0) + 1,
          auth.uid())
  returning id into v_id;
  return v_id;
end $$;

-- worker (service_role): pega a próxima geração da fila sem disputa entre workers
create or replace function public.claim_next_generation()
returns public.schedule_generations language plpgsql security definer set search_path = '' as $$
declare v public.schedule_generations;
begin
  select * into v from public.schedule_generations
  where status = 'QUEUED' order by created_at
  for update skip locked limit 1;
  if not found then return null; end if;
  update public.schedule_generations set status = 'RUNNING', started_at = now()
  where id = v.id returning * into v;
  return v;
end $$;

revoke execute on function public.claim_next_generation() from public, authenticated;
grant execute on function public.claim_next_generation() to service_role;

create or replace function public.approve_generation(p_generation_id uuid)
returns void language plpgsql security definer set search_path = '' as $$
declare v public.schedule_generations;
begin
  select * into v from public.schedule_generations where id = p_generation_id for update;
  if not found or not app.has_role(v.tenant_id, array['owner','hr_admin']::public.member_role[]) then
    raise exception 'sem permissão para aprovar' using errcode = '42501';
  end if;
  if v.status <> 'DONE' or v.publishable is not true then
    raise exception 'só gerações concluídas e sem erros podem ser aprovadas';
  end if;
  if exists (select 1 from public.validation_issues
             where generation_id = v.id and severity = 'ERROR') then
    raise exception 'geração possui erros de validação';
  end if;
  update public.schedule_generations set approved_by = auth.uid(), approved_at = now()
  where id = v.id;
end $$;

create or replace function public.publish_generation(p_generation_id uuid, p_notes text default null)
returns integer language plpgsql security definer set search_path = '' as $$
declare
  v public.schedule_generations;
  v_version integer;
begin
  select * into v from public.schedule_generations where id = p_generation_id for update;
  if not found or not app.has_role(v.tenant_id, array['owner','hr_admin']::public.member_role[]) then
    raise exception 'sem permissão para publicar' using errcode = '42501';
  end if;
  if v.approved_at is null then
    raise exception 'a geração precisa ser aprovada antes de publicar';
  end if;
  perform 1 from public.schedule_periods where id = v.period_id for update;
  select coalesce(max(version), 0) + 1 into v_version
  from public.schedule_publications where period_id = v.period_id;
  insert into public.schedule_publications (tenant_id, period_id, generation_id, version, notes, published_by)
  values (v.tenant_id, v.period_id, v.id, v_version, p_notes, auth.uid());
  update public.schedule_periods set status = 'PUBLISHED' where id = v.period_id;
  return v_version;
end $$;

create or replace function public.approve_rule_version(p_rule_id uuid)
returns void language plpgsql security definer set search_path = '' as $$
declare v public.rule_versions;
begin
  select * into v from public.rule_versions where id = p_rule_id for update;
  if not found or v.tenant_id is null
     or not app.has_role(v.tenant_id, array['owner','hr_admin']::public.member_role[]) then
    raise exception 'sem permissão para aprovar esta regra' using errcode = '42501';
  end if;
  if v.status <> 'DRAFT' then
    raise exception 'apenas rascunhos podem ser aprovados';
  end if;
  update public.rule_versions set status = 'APPROVED', approved_by = auth.uid(), approved_at = now()
  where id = v.id;
end $$;

revoke execute on function public.request_generation(uuid), public.approve_generation(uuid),
  public.publish_generation(uuid, text), public.approve_rule_version(uuid) from public;
grant execute on function public.request_generation(uuid), public.approve_generation(uuid),
  public.publish_generation(uuid, text), public.approve_rule_version(uuid) to authenticated;
