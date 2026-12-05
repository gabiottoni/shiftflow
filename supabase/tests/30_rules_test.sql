-- Regras editáveis, dias de folga e feriados: permissões e piso legal.
-- Imprime RESULTADO:... ; qualquer "SIM!" é falha.
\set ON_ERROR_STOP off
do $$
declare
  ua uuid := gen_random_uuid(); ub uuid := gen_random_uuid(); uan uuid := gen_random_uuid();
  ta uuid; ea uuid; pa uuid; r1 uuid; r2 uuid; r3 uuid; r text := ''; n int;
begin
  insert into auth.users (id) values (ua), (ub), (uan);
  perform set_config('request.jwt.claim.sub', ua::text, true);
  set local role authenticated;
  ta := public.create_company('Empresa A','Loja A');
  select id into ea from public.establishments where tenant_id = ta;
  insert into public.job_positions(tenant_id,code,name) values (ta,'cx','Caixa') returning id into pa;
  insert into public.tenant_memberships(tenant_id,user_id,role) values (ta,uan,'hr_analyst');
  insert into public.rest_day_rules(tenant_id,establishment_id,kind,weekdays,job_position_id) values (ta,ea,'NO_REST','{5}',pa);
  insert into public.holidays(tenant_id,establishment_id,date,name) values (ta,ea,'2026-12-25','Natal');

  -- regra mais protetiva: aprova sem fundamento
  insert into public.rule_versions(tenant_id,rule_type,params,effective_from) values (ta,'MAX_WEEKLY_HOURS','{"hours":40}','2027-01-01') returning id into r1;
  begin perform public.approve_rule_version(r1); r:=r||' aprova_mais_protetiva=ok'; exception when others then r:=r||' aprova_mais_protetiva=SIM!'; end;
  -- regra menos protetiva sem fundamento: bloqueia
  insert into public.rule_versions(tenant_id,rule_type,params,effective_from) values (ta,'MIN_REST_DAYS_PER_WEEK','{"days":1}','2027-01-01') returning id into r2;
  begin perform public.approve_rule_version(r2); r:=r||' aprova_menos_protetiva_sem_fundamento=SIM!'; exception when others then r:=r||' aprova_menos_protetiva_sem_fundamento=bloqueado'; end;
  -- com fundamento: permite
  insert into public.rule_versions(tenant_id,rule_type,params,effective_from,source_ref) values (ta,'MAX_DAILY_HOURS','{"hours":9}','2027-01-01','CCT Comércio 2026, cláusula 14ª') returning id into r3;
  begin perform public.approve_rule_version(r3); r:=r||' aprova_com_fundamento=ok'; exception when others then r:=r||' aprova_com_fundamento=SIM!'; end;
  -- regra geral aprovada não pode ser apagada
  begin perform public.retire_rule_version(r1); r:=r||' apaga_regra_geral=SIM!'; exception when others then r:=r||' apaga_regra_geral=bloqueado'; end;
  begin perform public.retire_rule_version(r2); r:=r||' descarta_rascunho=ok'; exception when others then r:=r||' descarta_rascunho=SIM!'; end;
  reset role;

  -- analista: cria rascunho mas não aprova
  perform set_config('request.jwt.claim.sub', uan::text, true);
  set local role authenticated;
  insert into public.rule_versions(tenant_id,rule_type,params,effective_from) values (ta,'MAX_WEEKLY_HOURS','{"hours":38}','2027-02-01') returning id into r1;
  begin perform public.approve_rule_version(r1); r:=r||' analista_aprova=SIM!'; exception when others then r:=r||' analista_aprova=bloqueado'; end;
  begin update public.rule_versions set status='APPROVED', approved_at=now() where id=r1; get diagnostics n=row_count;
    r:=r||case when n>0 then ' analista_aprova_direto=SIM!' else ' analista_aprova_direto=bloqueado' end;
  exception when others then r:=r||' analista_aprova_direto=bloqueado'; end;
  reset role;

  -- outra empresa
  perform set_config('request.jwt.claim.sub', ub::text, true);
  set local role authenticated;
  perform public.create_company('Empresa B','Loja B');
  select count(*) into n from public.rest_day_rules; r:=r||' B_le_dias_folga_A='||n;
  select count(*) into n from public.holidays; r:=r||' B_le_feriados_A='||n;
  begin insert into public.holidays(tenant_id,establishment_id,date,name) values (ta,ea,'2027-01-01','x'); r:=r||' B_cria_feriado_A=SIM!';
  exception when others then r:=r||' B_cria_feriado_A=bloqueado'; end;
  reset role;
  raise exception 'RESULTADO:%', r;
end $$;
