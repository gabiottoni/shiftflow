-- Cadastro self-service da empresa piloto e ajustes de segurança.

-- Regras padrão copiadas para cada nova empresa. Ficam APROVADAS pelo dono da
-- conta para o piloto funcionar, com fonte marcando que precisam de revisão.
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
     'Comércio: Lei 10.101/2000, art. 6º — revisar conforme setor e CCT', 'APPROVED', p_user, now());
$$;

create or replace function public.create_company(
  p_company_name text,
  p_establishment_name text,
  p_timezone text default 'America/Sao_Paulo'
) returns uuid language plpgsql security definer set search_path = '' as $$
declare
  v_user uuid := auth.uid();
  v_tenant uuid;
  v_le uuid;
begin
  if v_user is null then
    raise exception 'faça login para cadastrar a empresa' using errcode = '42501';
  end if;
  if length(trim(coalesce(p_company_name, ''))) < 2 or length(trim(coalesce(p_establishment_name, ''))) < 2 then
    raise exception 'informe o nome da empresa e da unidade';
  end if;
  if exists (select 1 from public.tenant_memberships where user_id = v_user and role = 'owner') then
    raise exception 'este usuário já tem uma empresa cadastrada';
  end if;
  if not exists (select 1 from pg_catalog.pg_timezone_names where name = p_timezone) then
    raise exception 'fuso horário inválido';
  end if;

  insert into public.tenants (name) values (trim(p_company_name)) returning id into v_tenant;
  insert into public.tenant_memberships (tenant_id, user_id, role) values (v_tenant, v_user, 'owner');
  insert into public.legal_entities (tenant_id, name) values (v_tenant, trim(p_company_name)) returning id into v_le;
  insert into public.establishments (tenant_id, legal_entity_id, name, timezone)
  values (v_tenant, v_le, trim(p_establishment_name), p_timezone);
  perform app.seed_default_rules(v_tenant, v_user);
  return v_tenant;
end $$;

revoke execute on function public.create_company(text, text, text) from public, anon;
grant execute on function public.create_company(text, text, text) to authenticated;
revoke execute on function app.seed_default_rules(uuid, uuid) from public, anon, authenticated;

-- search_path fixo em todas as funções (recomendação de segurança do Supabase)
alter function app.is_staff(uuid) set search_path = '';
alter function app.is_hr(uuid) set search_path = '';
alter function app.guard_generation() set search_path = '';
alter function app.guard_assignments() set search_path = '';
alter function app.block_changes() set search_path = '';

-- anon nunca chama as RPCs
revoke execute on function public.request_generation(uuid), public.approve_generation(uuid),
  public.publish_generation(uuid, text), public.approve_rule_version(uuid) from anon;
revoke execute on function public.claim_next_generation() from anon;

-- arquivar período em rascunho (libera as datas para um novo)
create or replace function public.archive_period(p_period_id uuid)
returns void language plpgsql security definer set search_path = '' as $$
declare v public.schedule_periods;
begin
  select * into v from public.schedule_periods where id = p_period_id for update;
  if not found or not app.is_hr(v.tenant_id) then
    raise exception 'sem permissão' using errcode = '42501';
  end if;
  update public.schedule_periods set status = 'ARCHIVED' where id = v.id;
end $$;
revoke execute on function public.archive_period(uuid) from public, anon;
grant execute on function public.archive_period(uuid) to authenticated;
