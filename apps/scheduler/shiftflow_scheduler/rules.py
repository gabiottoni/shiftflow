"""Resolução de regras por vigência e escopo, e utilitários de calendário.

Usado tanto pelo solver quanto pelo validador. Mantido pequeno e sem
dependência do OR-Tools para poder ser testado isoladamente.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Iterable

from .models import DayType, Employee, RuleType, RuleVersion, ScheduleInput, Shift

STRICTEST_IS_MAX = {RuleType.MIN_REST_DAYS_PER_WEEK}
PARAM_KEY = {
    RuleType.MIN_REST_DAYS_PER_WEEK: "days",
    RuleType.MAX_CONSECUTIVE_WORK_DAYS: "days",
    RuleType.SUNDAY_REST_FREQUENCY: "every_n_sundays",
    RuleType.MAX_WEEKLY_HOURS: "hours",
    RuleType.MAX_DAILY_HOURS: "hours",
    RuleType.MIN_REST_BETWEEN_SHIFTS: "hours",
}


def resolve(inp: ScheduleInput, rule_type: RuleType, d: date, emp: Employee) -> RuleVersion | None:
    """Regra vigente em `d` para o funcionário. Escopo mais específico vence;
    empate é desfeito pela vigência mais recente."""
    best: RuleVersion | None = None
    for r in inp.rules:
        if r.rule_type != rule_type or not r.is_effective(d):
            continue
        s = r.scope
        if s.employee_id and s.employee_id != emp.id:
            continue
        if s.position_id and s.position_id != emp.position_id:
            continue
        if s.establishment_id and s.establishment_id != inp.establishment_id:
            continue
        if best is None or (s.specificity(), r.effective_from, r.id) > (
            best.scope.specificity(),
            best.effective_from,
            best.id,
        ):
            best = r
    return best


def strictest(
    inp: ScheduleInput, rule_type: RuleType, days: Iterable[date], emp: Employee
) -> tuple[float | int | None, RuleVersion | None]:
    """Valor mais restritivo entre as regras vigentes nos dias informados.

    Usado em semanas que atravessam uma mudança de vigência (ex.: 44h -> 42h em
    16/12/2026): aplica-se o limite mais protetivo à semana inteira.
    """
    key = PARAM_KEY[rule_type]
    chosen: tuple[float | int, RuleVersion] | None = None
    for d in days:
        r = resolve(inp, rule_type, d, emp)
        if r is None:
            continue
        v = r.params[key]
        if chosen is None:
            chosen = (v, r)
        elif rule_type in STRICTEST_IS_MAX and v > chosen[0]:
            chosen = (v, r)
        elif rule_type not in STRICTEST_IS_MAX and v < chosen[0]:
            chosen = (v, r)
    return (chosen[0], chosen[1]) if chosen else (None, None)


def week_start_of(d: date, week_start: int) -> date:
    return d - timedelta(days=(d.weekday() - week_start) % 7)


def weeks_touching(inp: ScheduleInput) -> list[list[date]]:
    """Semanas civis (7 dias) que têm pelo menos um dia no período."""
    first = week_start_of(inp.period_start, inp.week_start)
    weeks = []
    cur = first
    while cur <= inp.period_end:
        weeks.append([cur + timedelta(days=i) for i in range(7)])
        cur += timedelta(days=7)
    return weeks


def lookback_days(inp: ScheduleInput) -> int:
    """Quantos dias de histórico antes do período são relevantes para as regras."""
    n = 7
    for r in inp.rules:
        if r.rule_type == RuleType.MAX_CONSECUTIVE_WORK_DAYS:
            n = max(n, int(r.params["days"]))
        elif r.rule_type == RuleType.SUNDAY_REST_FREQUENCY:
            n = max(n, 7 * int(r.params["every_n_sundays"]))
    return n


def fixed_state(inp: ScheduleInput, emp: Employee, d: date) -> DayType | None:
    """Estado já determinado de um dia (contrato, ausência, histórico).

    Retorna None quando o dia está livre para o solver (dentro do período)
    ou é desconhecido (fora do período e sem histórico).
    """
    if emp.contract_start and d < emp.contract_start:
        return DayType.OFF_CONTRACT
    if emp.contract_end and d > emp.contract_end:
        return DayType.OFF_CONTRACT
    for a in emp.absences:
        if a.start <= d <= a.end:
            return DayType.ABSENCE
    for h in inp.holidays:
        if h.closed and h.date == d:
            return DayType.HOLIDAY
    return None


def closed_on(inp: ScheduleInput, d: date) -> bool:
    return any(h.closed and h.date == d for h in inp.holidays)


def absence_type_on(emp: Employee, d: date) -> str | None:
    for a in emp.absences:
        if a.start <= d <= a.end:
            return a.type
    return None


def history_index(inp: ScheduleInput) -> dict[tuple[str, date], DayType]:
    return {(h.employee_id, h.date): h.type for h in inp.history}


def coverage_bounds(inp: ScheduleInput, position_id: str, d: date,
                    shift_id: str | None = None) -> tuple[int, int | None]:
    """Mínimo e máximo exigidos para uma função num dia, no dia todo (shift_id=None)
    ou num turno específico. Vale o mais restritivo."""
    lo, hi = 0, None
    if closed_on(inp, d):
        return 0, None
    for c in inp.coverage:
        if c.position_id != position_id or c.shift_id != shift_id or not c.applies_to(d):
            continue
        lo = max(lo, c.min)
        if c.max is not None:
            hi = c.max if hi is None else min(hi, c.max)
    return lo, hi


def forced_day(inp: ScheduleInput, emp: Employee, d: date) -> tuple[str | None, str | None]:
    """Retorna ("WORK" | "REST" | "CONFLICT" | None, id da regra).

    Regras da pessoa têm prioridade sobre as da função.
    """
    wd = d.weekday()
    own = [r for r in inp.rest_day_rules if r.employee_id == emp.id and wd in r.weekdays]
    pos = [r for r in inp.rest_day_rules if r.position_id and r.position_id == emp.position_id and wd in r.weekdays]
    chosen = own or pos
    if not chosen:
        return None, None
    kinds = {r.kind for r in chosen}
    if len(kinds) > 1:
        return "CONFLICT", chosen[0].id
    return ("WORK" if kinds == {"NO_REST"} else "REST"), chosen[0].id


def shifts_by_id(inp: ScheduleInput) -> dict[str, Shift]:
    return {s.id: s for s in inp.shifts}


def candidate_shifts(inp: ScheduleInput, emp: Employee) -> list[Shift]:
    """Turnos marcados para a pessoa (ou todos), antes do filtro de jornada contratual."""
    if not inp.shifts:
        return []
    if emp.allowed_shifts:
        ids = set(emp.allowed_shifts)
        return [s for s in inp.shifts if s.id in ids]
    return list(inp.shifts)


def allowed_shifts(inp: ScheduleInput, emp: Employee) -> list[Shift]:
    """Turnos que a pessoa pode fazer: os marcados para ela que cabem na jornada do contrato
    (ex.: contrato de 6h nunca recebe turno de 8h). Sem turnos cadastrados, lista vazia."""
    return [s for s in candidate_shifts(inp, emp) if s.work_min <= emp.daily_minutes]


def week_fully_in_period(inp: ScheduleInput, week: list[date]) -> bool:
    return week[0] >= inp.period_start and week[-1] <= inp.period_end


def gap_minutes(prev: Shift, nxt: Shift, days_between: int = 1) -> int:
    """Minutos entre a saída de `prev` e a entrada de `nxt`, `days_between` dias depois."""
    return days_between * 1440 + nxt.start_min - (prev.start_min + prev.span_min)


def day_minutes(emp: Employee, shift: Shift | None) -> int:
    """Minutos que contam para os limites de jornada num dia de trabalho."""
    return shift.effective_min if shift else emp.daily_minutes


def history_shift_index(inp: ScheduleInput) -> dict[tuple[str, date], str]:
    return {(h.employee_id, h.date): h.shift_id for h in inp.history if h.shift_id}


TWELVE_36_DAILY_MINUTES = 12 * 60
PATTERN_DAYS = (DayType.WORK, DayType.REST)


def daily_limit_minutes(inp: ScheduleInput, emp: Employee, d: date) -> int | None:
    """Limite diário em minutos. No 12x36 vale 12h (art. 59-A CLT, com acordo ou convenção)."""
    if emp.is_12x36:
        return TWELVE_36_DAILY_MINUTES
    r = resolve(inp, RuleType.MAX_DAILY_HOURS, d, emp)
    return round(r.params["hours"] * 60) if r else None
