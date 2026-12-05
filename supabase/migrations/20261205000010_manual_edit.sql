-- Edição manual da escala: cada edição vira uma NOVA geração (versão), baseada em outra,
-- com as alterações guardadas. O worker aplica as alterações sobre a base e roda só o
-- validador independente. Nada é alterado em gerações já concluídas.

alter table public.schedule_generations
  add column source text not null default 'solver' check (source in ('solver', 'manual')),
  add column base_generation_id uuid,
  add column manual_changes jsonb,
  add foreign key (tenant_id, base_generation_id) references public.schedule_generations(tenant_id, id),
  add constraint manual_has_base check (source = 'solver' or (base_generation_id is not null and manual_changes is not null));

grant select on public.schedule_generations to shiftflow_worker;

-- O RH envia as alterações: [{"employee_id": uuid, "date": "AAAA-MM-DD", "type": "WORK"|"REST",
--                             "shift_template_id": uuid|null}, ...]
create or replace function public.request_manual_generation(p_base_generation_id uuid, p_changes jsonb)
returns uuid language plpgsql security definer set search_path = '' as $$
declare
  b public.schedule_generations;
  per public.schedule_periods;
  ch jsonb;
  v_id uuid;
begin
  select * into b from public.schedule_generations where id = p_base_generation_id;
  if not found or not app.is_hr(b.tenant_id) then
    raise exception 'sem permissão para editar esta escala' using errcode = '42501';
  end if;
  select * into per from public.schedule_periods where id = b.period_id for update;
  if not app.can_see_establishment(per.tenant_id, per.establishment_id) then
    raise exception 'sem permissão para editar esta escala' using errcode = '42501';
  end if;
  if per.status = 'ARCHIVED' then
    raise exception 'período arquivado';
  end if;
  if b.status <> 'DONE' then
    raise exception 'só é possível editar uma versão já concluída';
  end if;
  if jsonb_typeof(p_changes) <> 'array' or jsonb_array_length(p_changes) = 0 then
    raise exception 'nenhuma alteração informada';
  end if;
  if jsonb_array_length(p_changes) > 3000 then
    raise exception 'alterações demais de uma vez';
  end if;
  for ch in select * from jsonb_array_elements(p_changes) loop
    if jsonb_typeof(ch) <> 'object'
       or (ch->>'type') not in ('WORK', 'REST')
       or (ch->>'date') !~ '^\d{4}-\d{2}-\d{2}$'
       or (ch->>'date')::date not between per.start_date and per.end_date
       or (ch->>'employee_id') !~ '^[0-9a-f-]{36}$'
       or not exists (select 1 from public.employees e where e.tenant_id = b.tenant_id and e.id = (ch->>'employee_id')::uuid)
       or (ch ? 'shift_template_id' and jsonb_typeof(ch->'shift_template_id') <> 'null'
           and not exists (select 1 from public.shift_templates s where s.tenant_id = b.tenant_id
                           and s.establishment_id = per.establishment_id and s.id::text = ch->>'shift_template_id'))
       or ((ch->>'type') = 'REST' and ch ? 'shift_template_id' and jsonb_typeof(ch->'shift_template_id') <> 'null') then
      raise exception 'alteração inválida: %', left(ch::text, 200);
    end if;
  end loop;

  insert into public.schedule_generations
    (tenant_id, period_id, number, requested_by, source, base_generation_id, manual_changes)
  values (b.tenant_id, b.period_id,
          (select max(number) from public.schedule_generations where period_id = b.period_id) + 1,
          auth.uid(), 'manual', b.id, p_changes)
  returning id into v_id;
  return v_id;
end $$;

revoke execute on function public.request_manual_generation(uuid, jsonb) from public, anon;
grant execute on function public.request_manual_generation(uuid, jsonb) to authenticated;
