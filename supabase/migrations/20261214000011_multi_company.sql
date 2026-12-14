-- Um mesmo login pode cadastrar e gerenciar mais de uma empresa.
-- Limites: até 10 empresas como proprietário e sem nome repetido (evita duplicar por clique duplo).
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
  if length(p_company_name) > 120 or length(p_establishment_name) > 120 then
    raise exception 'nome muito longo (máximo 120 caracteres)';
  end if;
  -- serializa cadastros do mesmo usuário (impede corrida entre dois cliques)
  perform pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtext('create_company:' || v_user::text));
  if (select count(*) from public.tenant_memberships where user_id = v_user and role = 'owner') >= 10 then
    raise exception 'limite de 10 empresas por login atingido';
  end if;
  if exists (select 1 from public.tenant_memberships m join public.tenants t on t.id = m.tenant_id
             where m.user_id = v_user and m.role = 'owner' and lower(trim(t.name)) = lower(trim(p_company_name))) then
    raise exception 'você já tem uma empresa com esse nome';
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
