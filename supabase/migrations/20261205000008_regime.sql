-- Regime de trabalho por função: 5x2, 6x1, 12x36 ou personalizado (dias definidos por pessoa).
-- 12x36 exige o fundamento (acordo individual escrito, convenção ou acordo coletivo: CLT art. 59-A).
alter table public.job_positions
  add column work_regime text not null default '5x2' check (work_regime in ('5x2', '6x1', '12x36', 'custom')),
  add column regime_basis text check (regime_basis is null or length(regime_basis) <= 500),
  add constraint regime_12x36_basis check (work_regime <> '12x36' or length(trim(coalesce(regime_basis, ''))) >= 10);
