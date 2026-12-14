-- Ataques simulados: outro tenant, analista, funcionário e anônimo.
-- Tudo dentro de um bloco que termina com exceção, então nada fica gravado.
-- Imprime RESULTADO:... ; qualquer "SIM!" é uma falha de segurança.
\set ON_ERROR_STOP off
do $$
declare
  ua uuid := gen_random_uuid(); ub uuid := gen_random_uuid(); uan uuid := gen_random_uuid(); uemp uuid := gen_random_uuid();
  ta uuid; tb uuid; ea uuid; pa uuid; eb uuid; pb uuid; empa uuid; per uuid; gen uuid;
  r text := ''; n int; i int;
begin
  insert into auth.users (id) values (ua), (ub), (uan), (uemp);

  perform set_config('request.jwt.claim.sub', ua::text, true);
  set local role authenticated;
  ta := public.create_company('Empresa A','Loja A');
  select id into ea from public.establishments where tenant_id=ta;
  insert into public.job_positions(tenant_id,code,name) values (ta,'cx','Caixa') returning id into pa;
  insert into public.employees(tenant_id,employee_code,full_name) values (ta,'1','Ana A') returning id into empa;
  insert into public.employees(tenant_id,employee_code,full_name) values (ta,'2','Bia A');
  insert into public.employment_contracts(tenant_id,employee_id,establishment_id,job_position_id,start_date) values (ta,empa,ea,pa,'2026-01-01');
  insert into public.schedule_periods(tenant_id,establishment_id,start_date,end_date) values (ta,ea,'2027-01-04','2027-01-10') returning id into per;
  gen := public.request_generation(per);
  insert into public.tenant_memberships(tenant_id,user_id,role) values (ta,uan,'hr_analyst'),(ta,uemp,'employee');
  update public.employees set user_id = uemp where id = empa;
  begin insert into public.rule_versions(tenant_id,rule_type,params,effective_from) values (ta,'MAX_WEEKLY_HOURS','{"hours":"<img src=x onerror=alert(1)>"}','2026-01-01'); r:=r||' A_regra_com_html=SIM!';
  exception when others then r:=r||' A_regra_com_html=bloqueado'; end;
  begin insert into public.employees(tenant_id,employee_code,full_name) values (ta,'3',repeat('x',5000)); r:=r||' A_nome_gigante=SIM!';
  exception when others then r:=r||' A_nome_gigante=bloqueado'; end;
  reset role;

  perform set_config('request.jwt.claim.sub', ub::text, true);
  set local role authenticated;
  tb := public.create_company('Empresa B','Loja B');
  select id into eb from public.establishments where tenant_id=tb;
  insert into public.job_positions(tenant_id,code,name) values (tb,'cx','Caixa') returning id into pb;
  select count(*) into n from public.employees where tenant_id=ta; r := r||' B_le_func_A='||n;
  select count(*) into n from public.schedule_generations where tenant_id=ta; r := r||' B_le_ger_A='||n;
  select count(*) into n from public.audit_logs where tenant_id=ta; r := r||' B_le_audit_A='||n;
  select count(*) into n from public.rule_versions where tenant_id=ta; r := r||' B_le_regras_A='||n;
  select count(*) into n from public.tenant_memberships where tenant_id=ta; r := r||' B_le_membros_A='||n;
  update public.employees set full_name='hack' where id=empa; get diagnostics n = row_count; r := r||' B_altera_A='||n;
  delete from public.employees where id=empa; get diagnostics n = row_count; r := r||' B_apaga_A='||n;
  begin insert into public.tenant_memberships(tenant_id,user_id,role) values (ta,ub,'owner'); r:=r||' B_vira_dono_A=SIM!';
  exception when others then r:=r||' B_vira_dono_A=bloqueado'; end;
  begin insert into public.employment_contracts(tenant_id,employee_id,establishment_id,job_position_id,start_date) values (tb,empa,eb,pb,'2026-01-01'); r:=r||' B_contrato_func_A=SIM!';
  exception when others then r:=r||' B_contrato_func_A=bloqueado'; end;
  begin insert into public.coverage_requirements(tenant_id,establishment_id,job_position_id,min_staff) values (tb,ea,pb,1); r:=r||' B_cobertura_loja_A=SIM!';
  exception when others then r:=r||' B_cobertura_loja_A=bloqueado'; end;
  begin perform public.request_generation(per); r:=r||' B_gera_A=SIM!'; exception when others then r:=r||' B_gera_A=bloqueado'; end;
  begin perform public.publish_generation(gen,null); r:=r||' B_publica_A=SIM!'; exception when others then r:=r||' B_publica_A=bloqueado'; end;
  begin insert into public.schedule_generations(tenant_id,period_id,number) values (tb,per,50); r:=r||' B_insere_ger=SIM!'; exception when others then r:=r||' B_insere_ger=bloqueado'; end;
  begin perform public.create_company(' empresa b ','Y2'); r:=r||' B_empresa_nome_repetido=SIM!'; exception when others then r:=r||' B_empresa_nome_repetido=bloqueado'; end;
  -- segunda empresa do mesmo login é permitida e continua isolada da empresa A
  perform public.create_company('Empresa B2','Loja B2');
  select count(*) into n from public.tenants; r:=r||' B_ve_empresas='||n;
  if n <> 2 then r:=r||' B_ve_empresas_errado=SIM!'; end if;
  for i in 3..10 loop perform public.create_company('Empresa B'||i,'Loja'); end loop;
  begin perform public.create_company('Empresa B11','Loja'); r:=r||' B_11a_empresa=SIM!'; exception when others then r:=r||' B_11a_empresa=bloqueado'; end;
  begin insert into public.rule_versions(tenant_id,rule_type,params,effective_from,status,approved_at) values (tb,'MAX_WEEKLY_HOURS','{"hours":99}','2026-01-01','APPROVED',now()); r:=r||' B_regra_aprovada_direto=SIM!'; exception when others then r:=r||' B_regra_aprovada_direto=bloqueado'; end;
  begin perform public.claim_next_generation(); r:=r||' B_usa_fila_worker=SIM!'; exception when others then r:=r||' B_usa_fila_worker=bloqueado'; end;
  begin truncate public.audit_logs; r:=r||' B_truncate=SIM!'; exception when others then r:=r||' B_truncate=bloqueado'; end;
  reset role;

  perform set_config('request.jwt.claim.sub', uan::text, true);
  set local role authenticated;
  select count(*) into n from public.employees; r:=r||' analista_le_func='||n;
  begin insert into public.tenant_memberships(tenant_id,user_id,role) values (ta,uan,'owner'); r:=r||' analista_vira_dono=SIM!'; exception when others then r:=r||' analista_vira_dono=bloqueado'; end;
  begin perform public.publish_generation(gen,null); r:=r||' analista_publica=SIM!'; exception when others then r:=r||' analista_publica=bloqueado'; end;
  select count(*) into n from public.audit_logs; r:=r||' analista_le_audit='||n;
  reset role;

  perform set_config('request.jwt.claim.sub', uemp::text, true);
  set local role authenticated;
  select count(*) into n from public.employees; r:=r||' func_le_cadastros='||n;
  select count(*) into n from public.employment_contracts; r:=r||' func_le_contratos='||n;
  select count(*) into n from public.schedule_periods; r:=r||' func_le_periodos='||n;
  update public.employees set full_name='x' where id=empa; get diagnostics n=row_count; r:=r||' func_altera_proprio='||n;
  reset role;

  perform set_config('request.jwt.claim.sub', '', true);
  set local role anon;
  begin select count(*) into n from public.employees; r:=r||' anon_le_func='||n; exception when others then r:=r||' anon_le_func=bloqueado'; end;
  begin select count(*) into n from public.tenants; r:=r||' anon_le_empresas='||n; exception when others then r:=r||' anon_le_empresas=bloqueado'; end;
  begin perform public.create_company('Z','Z'); r:=r||' anon_cria_empresa=SIM!'; exception when others then r:=r||' anon_cria_empresa=bloqueado'; end;
  reset role;

  raise exception 'RESULTADO:%', r;
end $$;
