-- Como dividir os domingos de folga em cada unidade:
--   equal  = mesma quantidade para todos da função no período (diferença máxima de 1)
--   rotate = compensa com os meses anteriores (quem folgou mais domingos folga menos agora)
--   free   = só o mínimo legal
alter table public.establishments
  add column sunday_policy text not null default 'equal' check (sunday_policy in ('equal', 'rotate', 'free'));
