"""Monta a entrada do motor (ScheduleInput) a partir das tabelas do banco.

O resultado é gravado em schedule_generations.input_snapshot e fica congelado:
mudanças posteriores em pessoas, contratos ou regras não reescrevem a geração.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from psycopg import Connection
from psycopg.rows import dict_row

from shiftflow_scheduler.models import ScheduleInput


def _overlaps(a_start: date, a_end: date | None, b_start: date, b_end: date) -> bool:
    return a_start <= b_end and (a_end is None or a_end >= b_start)


def build_snapshot(conn: Connection, period_id: str) -> dict[str, Any]:
    cur = conn.cursor(row_factory=dict_row)

    cur.execute(
        """select p.id, p.tenant_id, p.establishment_id, p.start_date, p.end_date, e.week_start, e.timezone,
                  e.sunday_policy
           from public.schedule_periods p
           join public.establishments e on e.tenant_id = p.tenant_id and e.id = p.establishment_id
           where p.id = %s""",
        (period_id,),
    )
    period = cur.fetchone()
    if not period:
        raise ValueError(f"período {period_id} não encontrado")
    tenant, est = period["tenant_id"], period["establishment_id"]
    start, end = period["start_date"], period["end_date"]
    period_tz = period["timezone"]

    cur.execute("select id, code, work_regime from public.job_positions where tenant_id = %s", (tenant,))
    pos_rows = cur.fetchall()
    pos_code = {r["id"]: r["code"] for r in pos_rows}
    pos_regime = {r["id"]: r["work_regime"] for r in pos_rows}

    # ---- turnos ativos da unidade (código estável como id no motor)
    cur.execute(
        """select id, code, abbr, remote, name, start_time, end_time, break_minutes from public.shift_templates
           where tenant_id = %s and establishment_id = %s and active order by start_time""",
        (tenant, est),
    )
    shift_rows = cur.fetchall()
    shift_code = {r["id"]: r["code"] for r in shift_rows}
    shifts = [{"id": r["code"], "abbr": r["abbr"], "remote": r["remote"], "name": r["name"],
               "start": r["start_time"].strftime("%H:%M"), "end": r["end_time"].strftime("%H:%M"),
               "break_minutes": r["break_minutes"]} for r in shift_rows]

    # ---- regras aprovadas (plataforma + tenant) que tocam o período ou o histórico
    cur.execute(
        """select id, rule_type, params, effective_from, effective_to,
                  scope_establishment_id, scope_job_position_id, scope_employee_id, source_ref
           from public.rule_versions
           where status = 'APPROVED' and (tenant_id is null or tenant_id = %s)
             and effective_from <= %s and (effective_to is null or effective_to >= %s)""",
        (tenant, end, start - timedelta(days=90)),
    )
    rules = []
    for r in cur.fetchall():
        if r["scope_establishment_id"] and r["scope_establishment_id"] != est:
            continue
        rules.append({
            "id": str(r["id"]),
            "rule_type": r["rule_type"],
            "params": r["params"],
            "effective_from": r["effective_from"].isoformat(),
            "effective_to": r["effective_to"].isoformat() if r["effective_to"] else None,
            "scope": {
                "establishment_id": str(r["scope_establishment_id"]) if r["scope_establishment_id"] else None,
                "position_id": pos_code.get(r["scope_job_position_id"]),
                "employee_id": str(r["scope_employee_id"]) if r["scope_employee_id"] else None,
            },
            "source": r["source_ref"],
        })

    # ---- funcionários com contrato na unidade durante o período
    cur.execute(
        """select e.id, e.full_name, c.job_position_id, c.start_date, c.end_date,
                  c.daily_minutes, c.work_days_per_week, c.remote_days_min, c.remote_days_max
           from public.employment_contracts c
           join public.employees e on e.tenant_id = c.tenant_id and e.id = c.employee_id
           where c.tenant_id = %s and c.establishment_id = %s and e.active
             and c.start_date <= %s and (c.end_date is null or c.end_date >= %s)
           order by e.id, c.start_date desc""",
        (tenant, est, end, start),
    )
    employees: dict[str, dict[str, Any]] = {}
    for r in cur.fetchall():
        eid = str(r["id"])
        if eid in employees:  # MVP: um contrato por funcionário no período (o mais recente)
            continue
        employees[eid] = {
            "id": eid,
            "name": r["full_name"],
            "position_id": pos_code[r["job_position_id"]],
            "regime": pos_regime.get(r["job_position_id"], "custom"),
            "contract_start": r["start_date"].isoformat(),
            "contract_end": r["end_date"].isoformat() if r["end_date"] else None,
            "daily_hours": r["daily_minutes"] / 60,
            "work_days_per_week": r["work_days_per_week"],
            "absences": [],
            "preferences": {},
            "allowed_shifts": [],
            "remote_days_min": r["remote_days_min"],
            "remote_days_max": r["remote_days_max"],
        }

    if employees:
        ids = list(employees)
        cur.execute(
            """select employee_id, type, start_date, end_date from public.employee_absences
               where tenant_id = %s and employee_id = any(%s::uuid[]) and status = 'APPROVED'
                 and start_date <= %s and end_date >= %s""",
            (tenant, ids, end, start),
        )
        for r in cur.fetchall():
            employees[str(r["employee_id"])]["absences"].append({
                "start": r["start_date"].isoformat(), "end": r["end_date"].isoformat(), "type": r["type"],
            })
        cur.execute(
            """select employee_id, shift_template_id from public.employee_allowed_shifts
               where tenant_id = %s and employee_id = any(%s::uuid[])""",
            (tenant, ids),
        )
        for r in cur.fetchall():
            code = shift_code.get(r["shift_template_id"])
            if code:  # turno inativo é ignorado
                employees[str(r["employee_id"])]["allowed_shifts"].append(code)
        cur.execute(
            """select employee_id, rest_weekdays, weight from public.employee_preferences
               where tenant_id = %s and employee_id = any(%s::uuid[])""",
            (tenant, ids),
        )
        for r in cur.fetchall():
            employees[str(r["employee_id"])]["preferences"] = {
                "rest_weekdays": list(r["rest_weekdays"]), "weight": r["weight"],
            }

    # ---- cobertura
    cur.execute(
        """select job_position_id, min_staff, max_staff, weekdays, specific_date, effective_from, effective_to,
                  shift_template_id
           from public.coverage_requirements
           where tenant_id = %s and establishment_id = %s
             and effective_from <= %s and (effective_to is null or effective_to >= %s)""",
        (tenant, est, end, start),
    )
    coverage = []
    for r in cur.fetchall():
        if r["shift_template_id"] and r["shift_template_id"] not in shift_code:
            continue  # cobertura de turno desativado
        item: dict[str, Any] = {"position_id": pos_code[r["job_position_id"]], "min": r["min_staff"],
                                "max": r["max_staff"], "weekdays": [], "dates": [],
                                "shift_id": shift_code.get(r["shift_template_id"])}
        eff_from, eff_to = r["effective_from"], r["effective_to"]
        if r["specific_date"]:
            item["dates"] = [r["specific_date"].isoformat()]
        elif eff_from <= start and (eff_to is None or eff_to >= end):
            item["weekdays"] = list(r["weekdays"])
        else:
            # vigência parcial: converte em datas explícitas dentro do período
            d, wds = start, set(r["weekdays"])
            while d <= end:
                if _overlaps(eff_from, eff_to, d, d) and (not wds or d.weekday() in wds):
                    item["dates"].append(d.isoformat())
                d += timedelta(days=1)
            if not item["dates"]:
                continue
        coverage.append(item)

    # ---- histórico e escala de referência (última versão publicada de cada período)
    published_sql = """
        with latest as (
          select distinct on (sp.period_id) sp.generation_id
          from public.schedule_publications sp
          join public.schedule_periods p on p.tenant_id = sp.tenant_id and p.id = sp.period_id
          where p.tenant_id = %s and p.establishment_id = %s and p.status <> 'ARCHIVED'
          order by sp.period_id, sp.version desc
        )
        select a.employee_id, a.work_date, a.type, st.code as shift_code
        from public.schedule_assignments a join latest l on l.generation_id = a.generation_id
        left join public.shift_templates st on st.id = a.shift_template_id
        where a.work_date between %s and %s and a.employee_id = any(%s::uuid[])"""
    ids = list(employees)
    lookback = 7
    for r in rules:
        if r["rule_type"] == "MAX_CONSECUTIVE_WORK_DAYS":
            lookback = max(lookback, int(r["params"]["days"]))
        if r["rule_type"] == "SUNDAY_REST_FREQUENCY":
            lookback = max(lookback, 7 * int(r["params"]["every_n_sundays"]))

    cur.execute(published_sql, (tenant, est, start - timedelta(days=lookback), start - timedelta(days=1), ids))
    history = [{"employee_id": str(r["employee_id"]), "date": r["work_date"].isoformat(), "type": r["type"],
                "shift_id": r["shift_code"]} for r in cur.fetchall()]
    cur.execute(published_sql, (tenant, est, start, end, ids))
    baseline = [{"employee_id": str(r["employee_id"]), "date": r["work_date"].isoformat(), "type": r["type"],
                 "shift_id": r["shift_code"]} for r in cur.fetchall()]

    # ---- dias de folga (fixa / proibida) e feriados da unidade
    cur.execute(
        """select id, kind, weekdays, job_position_id, employee_id from public.rest_day_rules
           where tenant_id = %s and establishment_id = %s""",
        (tenant, est),
    )
    rest_day_rules = []
    for r in cur.fetchall():
        emp_id = str(r["employee_id"]) if r["employee_id"] else None
        if emp_id and emp_id not in employees:
            continue  # pessoa fora desta escala
        rest_day_rules.append({
            "id": str(r["id"]), "kind": r["kind"], "weekdays": list(r["weekdays"]),
            "position_id": pos_code.get(r["job_position_id"]) if r["job_position_id"] else None,
            "employee_id": emp_id,
        })
    cur.execute(
        """select date, name, closed from public.holidays
           where tenant_id = %s and establishment_id = %s and date between %s and %s""",
        (tenant, est, start, end),
    )
    holidays = [{"date": r["date"].isoformat(), "name": r["name"], "closed": r["closed"]} for r in cur.fetchall()]

    # ---- domingos das escalas publicadas nas 12 semanas anteriores (para compensar entre meses)
    if ids:
        cur.execute(
            """with latest as (
                 select distinct on (sp.period_id) sp.generation_id
                 from public.schedule_publications sp
                 join public.schedule_periods p on p.tenant_id = sp.tenant_id and p.id = sp.period_id
                 where p.tenant_id = %s and p.establishment_id = %s and p.status <> 'ARCHIVED'
                 order by sp.period_id, sp.version desc
               )
               select a.employee_id,
                      count(*) filter (where a.type = 'REST') as off,
                      count(*) filter (where a.type in ('WORK', 'REST')) as available
               from public.schedule_assignments a join latest l on l.generation_id = a.generation_id
               where a.employee_id = any(%s::uuid[]) and extract(isodow from a.work_date) = 7
                 and a.work_date between %s and %s
               group by a.employee_id""",
            (tenant, est, ids, start - timedelta(weeks=12), start - timedelta(days=1)),
        )
        for r in cur.fetchall():
            emp = employees.get(str(r["employee_id"]))
            if emp:
                emp["past_sundays_off"] = r["off"]
                emp["past_sundays_available"] = r["available"]

    snapshot = {
        "establishment_id": str(est),
        "sunday_policy": period["sunday_policy"],
        "timezone": period_tz,
        "shifts": shifts,
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "week_start": period["week_start"],
        "employees": list(employees.values()),
        "coverage": coverage,
        "rules": rules,
        "rest_day_rules": rest_day_rules,
        "holidays": holidays,
        "history": history,
        "baseline": baseline,
    }
    # o motor não conhece "timezone": fica só no snapshot, para o worker gravar os horários
    ScheduleInput.model_validate({k: v for k, v in snapshot.items() if k != "timezone"})
    return snapshot
