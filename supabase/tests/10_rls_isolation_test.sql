-- Testes de isolamento e fluxo de publicação.
-- Critérios: SEC-001 (isolamento tenant), SEC-002 (funcionário), PUB-001, PUB-002.
-- Cada bloco lança exceção se a expectativa falhar.
\set ON_ERROR_STOP on

-- ---------------------------------------------------------------- dados (como superusuário)
insert into auth.users (id) values
  ('00000000-0000-0000-0000-00000000000a'),  -- RH admin tenant A
  ('00000000-0000-0000-0000-00000000000b'),  -- RH admin tenant B
  ('00000000-0000-0000-0000-00000000000c'),  -- gestor da loja A1
  ('00000000-0000-0000-0000-00000000000d');  -- funcionário em A

insert into public.tenants (id, name) values
  ('a0000000-0000-0000-0000-000000000000', 'Tenant A'),
  ('b0000000-0000-0000-0000-000000000000', 'Tenant B');

insert into public.tenant_memberships (id, tenant_id, user_id, role) values
  ('aa000000-0000-0000-0000-000000000001', 'a0000000-0000-0000-0000-000000000000', '00000000-0000-0000-0000-00000000000a', 'hr_admin'),
  ('bb000000-0000-0000-0000-000000000001', 'b0000000-0000-0000-0000-000000000000', '00000000-0000-0000-0000-00000000000b', 'hr_admin'),
  ('aa000000-0000-0000-0000-000000000002', 'a0000000-0000-0000-0000-000000000000', '00000000-0000-0000-0000-00000000000c', 'manager'),
  ('aa000000-0000-0000-0000-000000000003', 'a0000000-0000-0000-0000-000000000000', '00000000-0000-0000-0000-00000000000d', 'employee');

insert into public.legal_entities (id, tenant_id, name) values
  ('a1000000-0000-0000-0000-000000000000', 'a0000000-0000-0000-0000-000000000000', 'A Ltda'),
  ('b1000000-0000-0000-0000-000000000000', 'b0000000-0000-0000-0000-000000000000', 'B Ltda');

insert into public.establishments (id, tenant_id, legal_entity_id, name) values
  ('a2000000-0000-0000-0000-000000000001', 'a0000000-0000-0000-0000-000000000000', 'a1000000-0000-0000-0000-000000000000', 'Loja A1'),
  ('a2000000-0000-0000-0000-000000000002', 'a0000000-0000-0000-0000-000000000000', 'a1000000-0000-0000-0000-000000000000', 'Loja A2'),
  ('b2000000-0000-0000-0000-000000000001', 'b0000000-0000-0000-0000-000000000000', 'b1000000-0000-0000-0000-000000000000', 'Loja B1');

insert into public.membership_establishments values
  ('a0000000-0000-0000-0000-000000000000', 'aa000000-0000-0000-0000-000000000002', 'a2000000-0000-0000-0000-000000000001');

insert into public.job_positions (id, tenant_id, code, name) values
  ('a3000000-0000-0000-0000-000000000000', 'a0000000-0000-0000-0000-000000000000', 'CX', 'Caixa'),
  ('b3000000-0000-0000-0000-000000000000', 'b0000000-0000-0000-0000-000000000000', 'CX', 'Caixa');

insert into public.employees (id, tenant_id, employee_code, full_name, user_id) values
  ('a4000000-0000-0000-0000-000000000001', 'a0000000-0000-0000-0000-000000000000', '001', 'Dora (A)', '00000000-0000-0000-0000-00000000000d'),
  ('a4000000-0000-0000-0000-000000000002', 'a0000000-0000-0000-0000-000000000000', '002', 'Eva (A)', null),
  ('b4000000-0000-0000-0000-000000000001', 'b0000000-0000-0000-0000-000000000000', '001', 'Bia (B)', null);

insert into public.schedule_periods (id, tenant_id, establishment_id, start_date, end_date) values
  ('a5000000-0000-0000-0000-000000000001', 'a0000000-0000-0000-0000-000000000000', 'a2000000-0000-0000-0000-000000000001', '2027-02-01', '2027-02-14'),
  ('a5000000-0000-0000-0000-000000000002', 'a0000000-0000-0000-0000-000000000000', 'a2000000-0000-0000-0000-000000000002', '2027-02-01', '2027-02-14');

-- ---------------------------------------------------------------- integridade
do $$ begin
  -- referência cruzada: contrato do tenant B apontando para loja do tenant A
  begin
    insert into public.employment_contracts (tenant_id, employee_id, establishment_id, job_position_id, start_date)
    values ('b0000000-0000-0000-0000-000000000000', 'b4000000-0000-0000-0000-000000000001',
            'a2000000-0000-0000-0000-000000000001', 'b3000000-0000-0000-0000-000000000000', '2027-01-01');
    raise exception 'FALHOU: FK composta permitiu referência entre tenants';
  exception when foreign_key_violation then null;
  end;

  -- contratos sobrepostos
  insert into public.employment_contracts (tenant_id, employee_id, establishment_id, job_position_id, start_date, end_date)
  values ('a0000000-0000-0000-0000-000000000000', 'a4000000-0000-0000-0000-000000000001',
          'a2000000-0000-0000-0000-000000000001', 'a3000000-0000-0000-0000-000000000000', '2026-01-01', null);
  begin
    insert into public.employment_contracts (tenant_id, employee_id, establishment_id, job_position_id, start_date)
    values ('a0000000-0000-0000-0000-000000000000', 'a4000000-0000-0000-0000-000000000001',
            'a2000000-0000-0000-0000-000000000002', 'a3000000-0000-0000-0000-000000000000', '2027-01-01');
    raise exception 'FALHOU: contratos sobrepostos aceitos';
  exception when exclusion_violation then null;
  end;

  -- períodos sobrepostos na mesma loja
  begin
    insert into public.schedule_periods (tenant_id, establishment_id, start_date, end_date)
    values ('a0000000-0000-0000-0000-000000000000', 'a2000000-0000-0000-0000-000000000001', '2027-02-10', '2027-02-20');
    raise exception 'FALHOU: períodos sobrepostos aceitos';
  exception when exclusion_violation then null;
  end;
  raise notice 'OK integridade';
end $$;

-- ---------------------------------------------------------------- SEC-001: RH do tenant B
set role authenticated;
select set_config('request.jwt.claim.sub', '00000000-0000-0000-0000-00000000000b', false);
do $$ begin
  if (select count(*) from public.employees) <> 1 then raise exception 'FALHOU SEC-001: B vê funcionários de A'; end if;
  if (select count(*) from public.schedule_periods) <> 0 then raise exception 'FALHOU SEC-001: B vê períodos de A'; end if;
  if (select count(*) from public.tenants) <> 1 then raise exception 'FALHOU SEC-001: B vê outros tenants'; end if;
  begin
    insert into public.employees (tenant_id, employee_code, full_name)
    values ('a0000000-0000-0000-0000-000000000000', '999', 'Intruso');
    raise exception 'FALHOU SEC-001: B inseriu em A';
  exception when insufficient_privilege then null;
  end;
  begin
    perform public.request_generation('a5000000-0000-0000-0000-000000000001');
    raise exception 'FALHOU SEC-001: B gerou escala de A';
  exception when insufficient_privilege then null;
  end;
  raise notice 'OK SEC-001 isolamento entre tenants';
end $$;

-- ---------------------------------------------------------------- gestor só vê a própria loja
select set_config('request.jwt.claim.sub', '00000000-0000-0000-0000-00000000000c', false);
do $$ begin
  if (select count(*) from public.schedule_periods) <> 1 then raise exception 'FALHOU: gestor vê loja não atribuída'; end if;
  if (select count(*) from public.establishments) <> 1 then raise exception 'FALHOU: gestor vê estabelecimentos demais'; end if;
  begin
    perform public.request_generation('a5000000-0000-0000-0000-000000000001');
    raise exception 'FALHOU: gestor pediu geração (só RH pode)';
  exception when insufficient_privilege then null;
  end;
  raise notice 'OK escopo por estabelecimento';
end $$;

-- ---------------------------------------------------------------- PUB-001: fluxo de publicação
select set_config('request.jwt.claim.sub', '00000000-0000-0000-0000-00000000000a', false);
select public.request_generation('a5000000-0000-0000-0000-000000000001') as gen_id \gset

do $$ begin
  begin
    perform public.approve_generation((select id from public.schedule_generations limit 1));
    raise exception 'FALHOU PUB-001: aprovou geração ainda na fila';
  exception when raise_exception then
    if sqlerrm like 'FALHOU%' then raise; end if;
  end;
  raise notice 'OK PUB-001 bloqueia aprovação antes de concluir';
end $$;

-- worker (service_role) processa
reset role;
set role service_role;
select (public.claim_next_generation()).id is not null as claimed;
insert into public.schedule_assignments (tenant_id, generation_id, employee_id, work_date, type) values
  ('a0000000-0000-0000-0000-000000000000', :'gen_id', 'a4000000-0000-0000-0000-000000000001', '2027-02-01', 'WORK'),
  ('a0000000-0000-0000-0000-000000000000', :'gen_id', 'a4000000-0000-0000-0000-000000000002', '2027-02-01', 'REST');
update public.schedule_generations
set status = 'DONE', solver_status = 'OPTIMAL', publishable = true, input_snapshot = '{"v":1}',
    algorithm_version = 'shiftflow-folgas/0.1.0', finished_at = now()
where id = :'gen_id';

do $$ begin
  begin
    update public.schedule_assignments set type = 'REST' where work_date = '2027-02-01';
    raise exception 'FALHOU PUB-002: alterou atribuição de geração concluída';
  exception when raise_exception then
    if sqlerrm like 'FALHOU%' then raise; end if;
  end;
  begin
    update public.schedule_generations set input_snapshot = '{"v":2}';
    raise exception 'FALHOU RN-009: alterou snapshot';
  exception when raise_exception then
    if sqlerrm like 'FALHOU%' then raise; end if;
  end;
  raise notice 'OK PUB-002/RN-009 imutabilidade';
end $$;

-- SEC-002 antes da publicação: funcionário não vê nada
reset role;
set role authenticated;
select set_config('request.jwt.claim.sub', '00000000-0000-0000-0000-00000000000d', false);
do $$ begin
  if (select count(*) from public.schedule_assignments) <> 0 then
    raise exception 'FALHOU SEC-002: funcionário vê escala não publicada';
  end if;
end $$;

-- RH aprova e publica
select set_config('request.jwt.claim.sub', '00000000-0000-0000-0000-00000000000a', false);
select public.approve_generation(:'gen_id');
select public.publish_generation(:'gen_id', 'primeira versão') as version \gset
do $$ begin
  if (select status from public.schedule_periods where id = 'a5000000-0000-0000-0000-000000000001') <> 'PUBLISHED' then
    raise exception 'FALHOU PUB-001: período não ficou publicado';
  end if;
  raise notice 'OK PUB-001 aprovação e publicação';
end $$;

-- SEC-002 depois da publicação: funcionário vê só a própria linha
select set_config('request.jwt.claim.sub', '00000000-0000-0000-0000-00000000000d', false);
do $$ begin
  if (select count(*) from public.schedule_assignments) <> 1 then
    raise exception 'FALHOU SEC-002: funcionário deveria ver exatamente 1 atribuição (a própria)';
  end if;
  if exists (select 1 from public.schedule_assignments where employee_id <> 'a4000000-0000-0000-0000-000000000001') then
    raise exception 'FALHOU SEC-002: funcionário vê escala de colega';
  end if;
  raise notice 'OK SEC-002 portal do funcionário';
end $$;

-- auditoria registrou a publicação
reset role;
do $$ begin
  if not exists (select 1 from public.audit_logs where table_name = 'schedule_publications' and action = 'INSERT'
                 and actor_id = '00000000-0000-0000-0000-00000000000a') then
    raise exception 'FALHOU RN-012: publicação sem auditoria';
  end if;
  raise notice 'OK RN-012 auditoria';
end $$;

select 'TODOS OS TESTES PASSARAM' as resultado;
