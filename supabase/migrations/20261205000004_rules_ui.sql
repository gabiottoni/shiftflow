-- Regras editáveis pelo RH, dias de folga (fixa / proibida) e feriados.

alter type public.assignment_type add value if not exists 'HOLIDAY';

-- ------------------------------------------------------------ dias de folga
create table public.rest_day_rules (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null,
  establishment_id uuid not null,
  kind text not null check (kind in ('NO_REST', 'FIXED_REST')),
  weekdays smallint[] not null check (cardinality(weekdays) between 1 and 7 and weekdays <@ array[0,1,2,3,4,5,6]::smallint[]),
  job_position_id uuid,
  employee_id uuid,
  created_by uuid references auth.users(id),
  created_at timestamptz not null default now(),
  unique (tenant_id, id),
  check ((job_position_id is null) <> (employee_id is null)),
  foreign key (tenant_id, establishment_id) references public.establishments(tenant_id, id) on delete cascade,
  foreign key (tenant_id, job_position_id) references public.job_positions(tenant_id, id) on delete cascade,
  foreign key (tenant_id, employee_id) references public.employees(tenant_id, id) on delete cascade
);
create index on public.rest_day_rules (tenant_id, establishment_id);

-- ------------------------------------------------------------ feriados
create table public.holidays (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null,
  establishment_id uuid not null,
  date date not null,
  name text not null check (length(trim(name)) between 1 and 80),
  closed boolean not null default true,
  created_at timestamptz not null default now(),
  unique (tenant_id, id),
  unique (establishment_id, date),
  foreign key (tenant_id, establishment_id) references public.establishments(tenant_id, id) on delete cascade
);

alter table public.rest_day_rules enable row level security;
alter table public.holidays enable row level security;
revoke all on public.rest_day_rules, public.holidays from anon;
revoke truncate, references, trigger on public.rest_day_rules, public.holidays from authenticated;

do $$
declare t text;
begin
  foreach t in array array['rest_day_rules','holidays']
  loop
    execute format('create policy %1$s_select on public.%1$s for select to authenticated using (app.can_see_establishment(tenant_id, establishment_id))', t);
    execute format('create policy %1$s_insert on public.%1$s for insert to authenticated with check (app.is_hr(tenant_id))', t);
    execute format('create policy %1$s_update on public.%1$s for update to authenticated using (app.is_hr(tenant_id)) with check (app.is_hr(tenant_id))', t);
    execute format('create policy %1$s_delete on public.%1$s for delete to authenticated using (app.is_hr(tenant_id))', t);
    execute format('create policy %1$s_worker_select on public.%1$s for select to shiftflow_worker using (true)', t);
    execute format('grant select on public.%1$s to shiftflow_worker', t);
    execute format('create trigger %1$s_audit after insert or update or delete on public.%1$s for each row execute function app.audit()', t);
  end loop;
end $$;

-- ------------------------------------------------------------ regras: piso de referência e aprovação
-- Valor padrão do ShiftFlow em cada data. Uma regra MENOS protetiva que o padrão
-- só pode ser aprovada com o fundamento (ex.: cláusula da convenção coletiva).
create or replace function app.default_rule_value(p_type public.rule_type, p_date date)
returns numeric language sql immutable set search_path = '' as $$
  select case p_type
    when 'MIN_REST_DAYS_PER_WEEK' then case when p_date >= date '2026-12-16' then 2 else 1 end
    when 'MAX_WEEKLY_HOURS' then case when p_date >= date '2027-12-16' then 40 when p_date >= date '2026-12-16' then 42 else 44 end
    when 'MAX_DAILY_HOURS' then 8
    when 'MAX_CONSECUTIVE_WORK_DAYS' then 6
    when 'SUNDAY_REST_FREQUENCY' then 3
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
  end;
$$;
grant execute on function app.default_rule_value(public.rule_type, date), app.rule_is_weaker(public.rule_type, jsonb, date) to authenticated;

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
  if app.rule_is_weaker(v.rule_type, v.params, v.effective_from)
     and length(trim(coalesce(v.source_ref, ''))) < 10 then
    raise exception 'esta regra é menos protetiva que o padrão legal: informe o fundamento (ex.: cláusula da convenção coletiva)';
  end if;
  update public.rule_versions set status = 'APPROVED', approved_by = auth.uid(), approved_at = now()
  where id = v.id;
end $$;

-- descartar rascunho, ou encerrar uma regra específica de uma função
create or replace function public.retire_rule_version(p_rule_id uuid)
returns void language plpgsql security definer set search_path = '' as $$
declare v public.rule_versions;
begin
  select * into v from public.rule_versions where id = p_rule_id for update;
  if not found or v.tenant_id is null
     or not app.has_role(v.tenant_id, array['owner','hr_admin']::public.member_role[]) then
    raise exception 'sem permissão' using errcode = '42501';
  end if;
  if v.status = 'APPROVED' and v.scope_job_position_id is null and v.scope_employee_id is null then
    raise exception 'regras gerais aprovadas não são apagadas: crie uma nova versão com a nova data de início';
  end if;
  update public.rule_versions set status = 'RETIRED' where id = v.id;
end $$;

revoke execute on function public.approve_rule_version(uuid), public.retire_rule_version(uuid) from public, anon;
grant execute on function public.approve_rule_version(uuid), public.retire_rule_version(uuid) to authenticated;
