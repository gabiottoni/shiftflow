-- Sigla livre por turno, turno remoto (home office), dias remotos por pessoa.

alter table public.shift_templates add column abbr text, add column remote boolean not null default false;
update public.shift_templates set abbr = upper(left(regexp_replace(name, '\s', '', 'g'), 4)) where abbr is null;
alter table public.shift_templates alter column abbr set not null,
  add constraint shift_abbr_format check (abbr ~ '^[[:alnum:]+\-]{1,4}$'),
  add constraint shift_abbr_unique unique (establishment_id, abbr);

alter table public.employment_contracts
  add column remote_days_min smallint check (remote_days_min between 0 and 7),
  add column remote_days_max smallint check (remote_days_max between 0 and 7),
  add constraint remote_days_range check (remote_days_min is null or remote_days_max is null or remote_days_min <= remote_days_max);

-- sem sigla informada, usa as 4 primeiras letras do nome
create or replace function app.default_shift_abbr() returns trigger
language plpgsql set search_path = '' as $$
begin
  if new.abbr is null or trim(new.abbr) = '' then
    new.abbr := upper(left(regexp_replace(new.name, '[^[:alnum:]]', '', 'g'), 4));
  end if;
  new.abbr := upper(trim(new.abbr));
  return new;
end $$;
create trigger shift_templates_abbr before insert or update on public.shift_templates
  for each row execute function app.default_shift_abbr();
