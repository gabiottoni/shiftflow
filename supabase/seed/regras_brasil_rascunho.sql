-- Regras da plataforma (tenant_id nulo) cadastradas como RASCUNHO.
-- Só devem virar APPROVED depois de revisão de advogado trabalhista.
-- Rodar com service_role. Os parâmetros refletem a leitura inicial da
-- EC 141/2026 e do Decreto 13.173/2026 e da cautelar nas ADIs 8.041/8.042;
-- conferir textos oficiais e o enquadramento de cada cliente.

insert into public.rule_versions (rule_type, params, effective_from, effective_to, source_ref, source_url, status) values
  ('MIN_REST_DAYS_PER_WEEK', '{"days": 1}', '1949-01-05', '2026-12-15',
   'Lei 605/1949 (regra anterior à EC 141)', 'https://www.planalto.gov.br/ccivil_03/leis/l0605.htm', 'DRAFT'),
  ('MIN_REST_DAYS_PER_WEEK', '{"days": 2}', '2026-12-16', null,
   'EC 141/2026; Decreto 13.173/2026', 'https://www.planalto.gov.br/ccivil_03/constituicao/emendas/emc/emc141.htm', 'DRAFT'),
  ('MAX_WEEKLY_HOURS', '{"hours": 44}', '1988-10-05', '2026-12-15',
   'CF art. 7º, XIII (redação anterior)', 'https://www.planalto.gov.br/ccivil_03/constituicao/constituicao.htm', 'DRAFT'),
  ('MAX_WEEKLY_HOURS', '{"hours": 42}', '2026-12-16', '2027-12-15',
   'EC 141/2026 — etapa intermediária', 'https://www.planalto.gov.br/ccivil_03/constituicao/emendas/emc/emc141.htm', 'DRAFT'),
  ('MAX_WEEKLY_HOURS', '{"hours": 40}', '2027-12-16', null,
   'EC 141/2026 — etapa final', 'https://www.planalto.gov.br/ccivil_03/constituicao/emendas/emc/emc141.htm', 'DRAFT'),
  ('MAX_DAILY_HOURS', '{"hours": 8}', '1988-10-05', null,
   'CF art. 7º, XIII — ampliação só por norma coletiva (ver cautelar ADIs 8.041/8.042)', null, 'DRAFT'),
  ('MAX_CONSECUTIVE_WORK_DAYS', '{"days": 6}', '2008-01-01', null,
   'OJ 410 SDI-1 TST — validar', null, 'DRAFT');

-- Domingo no comércio (Lei 10.101/2000, art. 6º, par. único) é setorial:
-- cadastrar por tenant/estabelecimento, não como regra global.
