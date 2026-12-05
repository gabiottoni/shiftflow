"""Validador independente do solver.

Recebe a entrada e uma lista de atribuições (geradas pelo motor OU editadas à
mão pelo RH) e confere todas as regras obrigatórias. Não importa nada do
OR-Tools: é código Python simples, fácil de ler e de testar, e é a última
palavra antes de aprovar/publicar.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta

from .models import Assignment, DayType, Employee, Issue, RuleType, ScheduleInput
from .rules import (
    PATTERN_DAYS,
    daily_limit_minutes,
    allowed_shifts,
    week_fully_in_period,
    day_minutes,
    gap_minutes,
    history_shift_index,
    shifts_by_id,
    forced_day,
    coverage_bounds,
    fixed_state,
    history_index,
    lookback_days,
    resolve,
    strictest,
    weeks_touching,
)

NON_WORKING = {DayType.REST, DayType.ABSENCE, DayType.OFF_CONTRACT}


def _fmt(d: date) -> str:
    return d.strftime("%d/%m/%Y")


class _Timeline:
    """Estado de cada funcionário em cada dia: período (atribuições) + histórico."""

    def __init__(self, inp: ScheduleInput, assignments: list[Assignment]):
        self.inp = inp
        self.hist = history_index(inp)
        self.by_key: dict[tuple[str, date], list[Assignment]] = defaultdict(list)
        for a in assignments:
            self.by_key[(a.employee_id, a.date)].append(a)
        self.shifts = shifts_by_id(inp)
        self.hist_shift = history_shift_index(inp)

    def get(self, emp_id: str, d: date) -> DayType | None:
        """None = desconhecido (antes do período sem histórico, ou depois do período)."""
        if self.inp.period_start <= d <= self.inp.period_end:
            items = self.by_key.get((emp_id, d))
            return items[0].type if items else None
        if d < self.inp.period_start:
            return self.hist.get((emp_id, d))
        return None

    def is_work(self, emp_id: str, d: date) -> bool:
        return self.get(emp_id, d) == DayType.WORK

    def shift(self, emp_id: str, d: date):
        """Turno do dia (objeto Shift) ou None."""
        if self.inp.period_start <= d <= self.inp.period_end:
            items = self.by_key.get((emp_id, d))
            sid = items[0].shift_id if items else None
        elif d < self.inp.period_start:
            sid = self.hist_shift.get((emp_id, d))
        else:
            sid = None
        return self.shifts.get(sid) if sid else None

    def minutes(self, emp: Employee, d: date) -> int:
        return day_minutes(emp, self.shift(emp.id, d)) if self.is_work(emp.id, d) else 0


def validate(inp: ScheduleInput, assignments: list[Assignment]) -> list[Issue]:
    tl = _Timeline(inp, assignments)
    issues: list[Issue] = []
    days = inp.period_days()
    emp_ids = {e.id for e in inp.employees}

    # 1. Completude e coerência com contrato/ausências -------------------------
    for (emp_id, d), items in tl.by_key.items():
        if emp_id not in emp_ids:
            issues.append(Issue(code="UNKNOWN_EMPLOYEE", severity="ERROR",
                                message=f"Atribuição para funcionário desconhecido ({emp_id}).",
                                employee_id=emp_id, dates=[d]))
        if not (inp.period_start <= d <= inp.period_end):
            issues.append(Issue(code="OUT_OF_PERIOD", severity="ERROR",
                                message=f"Atribuição fora do período em {_fmt(d)}.",
                                employee_id=emp_id, dates=[d]))
        if len(items) > 1:
            issues.append(Issue(code="DUPLICATE_ASSIGNMENT", severity="ERROR",
                                message=f"Mais de uma atribuição no mesmo dia ({_fmt(d)}).",
                                employee_id=emp_id, dates=[d]))

    for emp in inp.employees:
        for d in days:
            got = tl.get(emp.id, d)
            if got is None:
                issues.append(Issue(code="MISSING_ASSIGNMENT", severity="ERROR",
                                    message=f"{emp.name} sem atribuição em {_fmt(d)}.",
                                    employee_id=emp.id, dates=[d]))
                continue
            fixed = fixed_state(inp, emp, d)
            if fixed == DayType.ABSENCE and got != DayType.ABSENCE:
                issues.append(Issue(code="ABSENCE_CONFLICT", severity="ERROR",
                                    message=f"{emp.name} tem ausência aprovada em {_fmt(d)} "
                                            f"mas está como {got.value}.",
                                    employee_id=emp.id, dates=[d]))
            elif fixed == DayType.HOLIDAY and got != DayType.HOLIDAY:
                issues.append(Issue(code="HOLIDAY_CONFLICT", severity="ERROR",
                                    message=f"{emp.name}: {_fmt(d)} é feriado com a unidade fechada, "
                                            f"mas está como {got.value}.",
                                    employee_id=emp.id, dates=[d]))
            elif fixed == DayType.OFF_CONTRACT and got != DayType.OFF_CONTRACT:
                issues.append(Issue(code="OFF_CONTRACT_CONFLICT", severity="ERROR",
                                    message=f"{emp.name} está fora da vigência do contrato em "
                                            f"{_fmt(d)} mas está como {got.value}.",
                                    employee_id=emp.id, dates=[d]))
            elif fixed is None and got in (DayType.ABSENCE, DayType.OFF_CONTRACT, DayType.HOLIDAY):
                issues.append(Issue(code="UNJUSTIFIED_ABSENCE", severity="ERROR",
                                    message=f"{emp.name} marcado como {got.value} em {_fmt(d)} "
                                            f"sem ausência ou fim de contrato cadastrado.",
                                    employee_id=emp.id, dates=[d]))

    # 2. Regras por funcionário ------------------------------------------------
    for emp in inp.employees:
        issues += _check_daily_hours(inp, tl, emp)
        issues += _check_weeks(inp, tl, emp)
        issues += _check_consecutive(inp, tl, emp)
        issues += _check_sundays(inp, tl, emp)
        issues += _check_preferences(inp, tl, emp)
        issues += _check_history(inp, tl, emp)
        issues += _check_forced_days(inp, tl, emp)
        issues += _check_shifts(inp, tl, emp)

    # 2a. Divisão dos domingos de folga
    issues += _check_sunday_fairness(inp, tl)

    # 2b. Feriados com a unidade aberta: quem trabalha precisa de folga compensatória ou pagamento em dobro
    for h in inp.holidays:
        if h.closed or not (inp.period_start <= h.date <= inp.period_end):
            continue
        names = [e.name for e in inp.employees if tl.is_work(e.id, h.date)]
        if names:
            issues.append(Issue(code="WORK_ON_HOLIDAY", severity="INFO",
                                message=f"{h.name} ({_fmt(h.date)}): {len(names)} pessoa(s) trabalham. Garanta folga "
                                        f"compensatória ou pagamento em dobro, conforme a lei e a convenção.",
                                dates=[h.date]))

    # 3. Cobertura -------------------------------------------------------------
    positions = sorted({e.position_id for e in inp.employees} | {c.position_id for c in inp.coverage})
    for d in days:
        for pos in positions:
            for sh in inp.shifts:
                lo, hi = coverage_bounds(inp, pos, d, sh.id)
                if lo == 0 and hi is None:
                    continue
                n = sum(1 for e in inp.employees if e.position_id == pos and tl.is_work(e.id, d)
                        and tl.shift(e.id, d) is not None and tl.shift(e.id, d).id == sh.id)
                if n < lo:
                    issues.append(Issue(code="COVERAGE_BELOW_MIN", severity="ERROR",
                                        message=f"Cobertura de {pos} no turno {sh.name} em {_fmt(d)}: {n} de {lo} mínimo.",
                                        position_id=pos, dates=[d]))
                if hi is not None and n > hi:
                    issues.append(Issue(code="COVERAGE_ABOVE_MAX", severity="ERROR",
                                        message=f"Cobertura de {pos} no turno {sh.name} em {_fmt(d)}: {n} acima do máximo {hi}.",
                                        position_id=pos, dates=[d]))
        for pos in positions:
            lo, hi = coverage_bounds(inp, pos, d)
            n = sum(1 for e in inp.employees if e.position_id == pos and tl.is_work(e.id, d)
                    and not (tl.shift(e.id, d) is not None and tl.shift(e.id, d).remote))
            if n < lo:
                issues.append(Issue(code="COVERAGE_BELOW_MIN", severity="ERROR",
                                    message=f"Cobertura presencial de {pos} em {_fmt(d)}: {n} de {lo} mínimo.",
                                    position_id=pos, dates=[d]))
            if hi is not None and n > hi:
                issues.append(Issue(code="COVERAGE_ABOVE_MAX", severity="ERROR",
                                    message=f"Cobertura de {pos} em {_fmt(d)}: {n} acima do máximo {hi}.",
                                    position_id=pos, dates=[d]))
    return issues


def _check_daily_hours(inp: ScheduleInput, tl: _Timeline, emp: Employee) -> list[Issue]:
    out = []
    bad = []
    rule_id = None
    limit = None
    for d in inp.period_days():
        if not tl.is_work(emp.id, d):
            continue
        lim = daily_limit_minutes(inp, emp, d)
        if lim is not None and tl.minutes(emp, d) > lim:
            r = resolve(inp, RuleType.MAX_DAILY_HOURS, d, emp)
            bad.append(d)
            rule_id, limit = (r.id if r else None), lim / 60
    if bad:
        out.append(Issue(code="MAX_DAILY_HOURS", severity="ERROR",
                         message=f"{emp.name}: jornada diária acima do limite de {limit:g}h "
                                 f"(com hora noturna reduzida) em {len(bad)} dia(s).",
                         employee_id=emp.id, dates=bad, rule_version_id=rule_id))
    return out


def _check_weeks(inp: ScheduleInput, tl: _Timeline, emp: Employee) -> list[Issue]:
    if emp.is_12x36:
        return _check_12x36(inp, tl, emp)
    out = []
    for week in weeks_touching(inp):
        states = [tl.get(emp.id, d) for d in week]
        work = sum(1 for s in states if s == DayType.WORK)
        rest = sum(1 for s in states if s == DayType.REST)
        unknown = sum(1 for s in states if s is None)
        unavailable = sum(1 for s in states if s in (DayType.ABSENCE, DayType.OFF_CONTRACT, DayType.HOLIDAY))

        min_rest, r = strictest(inp, RuleType.MIN_REST_DAYS_PER_WEEK, week, emp)
        if min_rest is not None:
            required = min(int(min_rest), 7 - unavailable)
            if rest + unknown < required:
                out.append(Issue(code="MIN_REST_PER_WEEK", severity="ERROR",
                                 message=f"{emp.name}: {rest} folga(s) na semana de {_fmt(week[0])}; "
                                         f"mínimo {required}.",
                                 employee_id=emp.id, dates=week, rule_version_id=r.id))
            elif rest < required:
                out.append(Issue(code="REST_PENDING_NEXT_PERIOD", severity="INFO",
                                 message=f"{emp.name}: semana de {_fmt(week[0])} precisa de "
                                         f"{required - rest} folga(s) fora deste período.",
                                 employee_id=emp.id, dates=week, rule_version_id=r.id))

        max_h, r = strictest(inp, RuleType.MAX_WEEKLY_HOURS, week, emp)
        week_min = sum(tl.minutes(emp, d) for d in week)
        if max_h is not None and week_min > round(max_h * 60):
            out.append(Issue(code="MAX_WEEKLY_HOURS", severity="ERROR",
                             message=f"{emp.name}: {week_min / 60:.1f}h na semana de "
                                     f"{_fmt(week[0])}; limite {max_h:g}h.",
                             employee_id=emp.id, dates=week, rule_version_id=r.id))

        if unknown == 0 and min_rest is not None:
            required = min(int(min_rest), 7 - unavailable)
            target = min(emp.work_days_per_week, 7 - unavailable - required)
            if work < target:
                extra = target - work
                rest_days = [d for d in week if tl.get(emp.id, d) == DayType.REST]
                out.append(Issue(code="EXCESS_REST", severity="WARNING",
                                 message=f"{emp.name}: {rest} folga(s) na semana de {_fmt(week[0])}, {extra} a mais "
                                         f"do que o regime {emp.regime_label()} pede. "
                                         f"Causa provável: {_excess_cause(inp, tl, emp, rest_days)}",
                                 employee_id=emp.id, dates=rest_days))
    return out


def _excess_cause(inp: ScheduleInput, tl: _Timeline, emp: Employee, rest_days: list[date]) -> str:
    """Explica por que a pessoa não foi escalada em dias de folga a mais."""
    full_days = []
    for d in rest_days:
        _, hi = coverage_bounds(inp, emp.position_id, d)
        if hi is not None:
            n = sum(1 for e in inp.employees if e.position_id == emp.position_id and tl.is_work(e.id, d)
                    and not (tl.shift(e.id, d) is not None and tl.shift(e.id, d).remote))
            if n >= hi:
                full_days.append((d, hi))
                continue
        shifts = allowed_shifts(inp, emp)
        if shifts:
            caps = [coverage_bounds(inp, emp.position_id, d, sh.id)[1] for sh in shifts]
            counts = [sum(1 for e in inp.employees if e.position_id == emp.position_id and tl.shift(e.id, d) is not None
                          and tl.shift(e.id, d).id == sh.id) for sh in shifts]
            if all(c is not None and n >= c for c, n in zip(caps, counts)):
                full_days.append((d, None))
    if full_days:
        dias = ", ".join(d.strftime("%d/%m") for d, _ in full_days[:5])
        return (f"o máximo de pessoas de {emp.position_id} já estava preenchido em {dias}. "
                f"Revise o máximo na cobertura ou o tamanho da equipe.")
    if inp.shifts and not allowed_shifts(inp, emp):
        return "nenhum turno cabe na jornada do contrato dela."
    return ("as regras obrigatórias (horas na semana, dias seguidos, domingos ou 11h entre jornadas) "
            "não deixaram encaixar mais dias de trabalho.")


def _check_12x36(inp: ScheduleInput, tl: _Timeline, emp: Employee) -> list[Issue]:
    """12x36: nunca dois dias seguidos de trabalho nem duas folgas seguidas."""
    out = []
    start = inp.period_start - timedelta(days=1)
    days = [start + timedelta(days=i) for i in range((inp.period_end - start).days + 1)]
    for d0, d1 in zip(days, days[1:]):
        s0, s1 = tl.get(emp.id, d0), tl.get(emp.id, d1)
        if s0 in PATTERN_DAYS and s0 == s1:
            what = "dois dias seguidos de trabalho" if s0 == DayType.WORK else "duas folgas seguidas"
            out.append(Issue(code="TWELVE36_PATTERN", severity="ERROR",
                             message=f"{emp.name}: {what} em {_fmt(d0)} e {_fmt(d1)}; no 12x36 trabalho e folga "
                                     f"se alternam.",
                             employee_id=emp.id, dates=[d0, d1]))
    return out


def _check_consecutive(inp: ScheduleInput, tl: _Timeline, emp: Employee) -> list[Issue]:
    out = []
    if emp.is_12x36:
        return out
    start = inp.period_start - timedelta(days=lookback_days(inp))
    streak = 0
    reported = False
    d = start
    while d <= inp.period_end:
        if tl.is_work(emp.id, d):
            streak += 1
        else:
            streak, reported = 0, False
        if d >= inp.period_start and streak:
            r = resolve(inp, RuleType.MAX_CONSECUTIVE_WORK_DAYS, d, emp)
            if r and streak > r.params["days"] and not reported:
                out.append(Issue(code="MAX_CONSECUTIVE_WORK_DAYS", severity="ERROR",
                                 message=f"{emp.name}: {streak} dias seguidos de trabalho até "
                                         f"{_fmt(d)}; máximo {r.params['days']}.",
                                 employee_id=emp.id, dates=[d], rule_version_id=r.id))
                reported = True
        d += timedelta(days=1)
    return out


def _check_sundays(inp: ScheduleInput, tl: _Timeline, emp: Employee) -> list[Issue]:
    out = []
    for d in inp.period_days():
        if d.weekday() != 6:
            continue
        r = resolve(inp, RuleType.SUNDAY_REST_FREQUENCY, d, emp)
        if not r:
            continue
        n = r.params["every_n_sundays"]
        window = [d - timedelta(days=7 * i) for i in range(n)]
        if all(tl.is_work(emp.id, s) for s in window):
            out.append(Issue(code="SUNDAY_REST_FREQUENCY", severity="ERROR",
                             message=f"{emp.name}: {n} domingos seguidos de trabalho até {_fmt(d)}; "
                                     f"precisa de folga em pelo menos 1 a cada {n}.",
                             employee_id=emp.id, dates=sorted(window), rule_version_id=r.id))
    return out


def _check_preferences(inp: ScheduleInput, tl: _Timeline, emp: Employee) -> list[Issue]:
    p = emp.preferences
    missed = [d for d in inp.period_days()
              if (d.weekday() in p.rest_weekdays or d in p.rest_dates) and tl.is_work(emp.id, d)]
    if not missed:
        return []
    return [Issue(code="PREFERENCE_UNMET", severity="WARNING",
                  message=f"{emp.name}: preferência de folga não atendida em {len(missed)} dia(s).",
                  employee_id=emp.id, dates=missed)]


def _check_history(inp: ScheduleInput, tl: _Timeline, emp: Employee) -> list[Issue]:
    first_needed = inp.period_start - timedelta(days=lookback_days(inp))
    if emp.contract_start and emp.contract_start >= inp.period_start:
        return []
    start = max(first_needed, emp.contract_start or first_needed)
    missing = [d for d in (start + timedelta(days=i) for i in range((inp.period_start - start).days))
               if tl.get(emp.id, d) is None]
    if not missing:
        return []
    return [Issue(code="MISSING_HISTORY", severity="INFO",
                  message=f"{emp.name}: sem histórico de {len(missing)} dia(s) antes do período; "
                          f"descanso entre períodos não pôde ser totalmente verificado.",
                  employee_id=emp.id, dates=[missing[0], missing[-1]])]


def _check_forced_days(inp: ScheduleInput, tl: _Timeline, emp: Employee) -> list[Issue]:
    worked_on_fixed, rested_on_blocked = [], []
    for d in inp.period_days():
        kind, _ = forced_day(inp, emp, d)
        got = tl.get(emp.id, d)
        if kind == "REST" and got == DayType.WORK:
            worked_on_fixed.append(d)
        elif kind == "WORK" and got == DayType.REST:
            rested_on_blocked.append(d)
    out = []
    if worked_on_fixed:
        out.append(Issue(code="FIXED_REST_DAY", severity="ERROR",
                         message=f"{emp.name}: escalado para trabalhar em dia de folga fixa ({len(worked_on_fixed)} dia(s)).",
                         employee_id=emp.id, dates=worked_on_fixed))
    if rested_on_blocked:
        out.append(Issue(code="NO_REST_DAY", severity="ERROR",
                         message=f"{emp.name}: folga em dia marcado como “sem folga” ({len(rested_on_blocked)} dia(s)).",
                         employee_id=emp.id, dates=rested_on_blocked))
    return out


def _check_shifts(inp: ScheduleInput, tl: _Timeline, emp: Employee) -> list[Issue]:
    """Turno informado e permitido, 11h entre jornadas e 24h+11h em volta da folga."""
    if not inp.shifts:
        return []
    out: list[Issue] = []
    allowed = {sh.id for sh in allowed_shifts(inp, emp)}
    for week in weeks_touching(inp):
        remote_days = [d for d in week if inp.period_start <= d <= inp.period_end and tl.is_work(emp.id, d)
                       and tl.shift(emp.id, d) is not None and tl.shift(emp.id, d).remote]
        if emp.remote_days_max is not None and len(remote_days) > emp.remote_days_max:
            out.append(Issue(code="REMOTE_DAYS_ABOVE_MAX", severity="ERROR",
                             message=f"{emp.name}: {len(remote_days)} dia(s) remoto(s) na semana de {_fmt(week[0])}; "
                                     f"máximo combinado {emp.remote_days_max}.",
                             employee_id=emp.id, dates=remote_days))
        if emp.remote_days_min and week_fully_in_period(inp, week) and len(remote_days) < emp.remote_days_min:
            out.append(Issue(code="REMOTE_DAYS_BELOW_MIN", severity="WARNING",
                             message=f"{emp.name}: {len(remote_days)} dia(s) remoto(s) na semana de {_fmt(week[0])}; "
                                     f"o combinado é pelo menos {emp.remote_days_min}.",
                             employee_id=emp.id, dates=week))
    for d in inp.period_days():
        if not tl.is_work(emp.id, d):
            continue
        sh = tl.shift(emp.id, d)
        if sh is None:
            out.append(Issue(code="SHIFT_MISSING", severity="ERROR",
                             message=f"{emp.name}: dia de trabalho sem turno em {_fmt(d)}.",
                             employee_id=emp.id, dates=[d]))
        elif sh.id not in allowed:
            out.append(Issue(code="SHIFT_NOT_ALLOWED", severity="ERROR",
                             message=f"{emp.name}: turno {sh.abbr or sh.name} em {_fmt(d)} não está entre os turnos "
                                     f"dela ou passa da jornada do contrato.",
                             employee_id=emp.id, dates=[d]))

    for d in inp.period_days():
        r = resolve(inp, RuleType.MIN_REST_BETWEEN_SHIFTS, d, emp)
        nxt = tl.shift(emp.id, d) if tl.is_work(emp.id, d) else None
        if not r or nxt is None:
            continue
        need = round(r.params["hours"] * 60)
        p1 = d - timedelta(days=1)
        prev = tl.shift(emp.id, p1) if tl.is_work(emp.id, p1) else None
        if prev is not None and gap_minutes(prev, nxt, 1) < need:
            g = gap_minutes(prev, nxt, 1)
            out.append(Issue(code="MIN_REST_BETWEEN_SHIFTS", severity="ERROR",
                             message=f"{emp.name}: só {g // 60}h{g % 60:02d} de descanso entre {prev.name} "
                                     f"({_fmt(p1)}) e {nxt.name} ({_fmt(d)}); mínimo {r.params['hours']:g}h.",
                             employee_id=emp.id, dates=[p1, d], rule_version_id=r.id))
        p2 = d - timedelta(days=2)
        if tl.get(emp.id, p1) == DayType.REST and tl.is_work(emp.id, p2):
            prev2 = tl.shift(emp.id, p2)
            if prev2 is not None and gap_minutes(prev2, nxt, 2) < need + 1440:
                g = gap_minutes(prev2, nxt, 2)
                out.append(Issue(code="WEEKLY_REST_HOURS", severity="ERROR",
                                 message=f"{emp.name}: a folga de {_fmt(p1)} ficou com só {g // 60}h de descanso "
                                         f"entre jornadas; mínimo {24 + r.params['hours']:g}h (24h + interjornada).",
                                 employee_id=emp.id, dates=[p2, p1, d], rule_version_id=r.id))
    return out


def _check_sunday_fairness(inp: ScheduleInput, tl: _Timeline) -> list[Issue]:
    """Avisa quando os domingos de folga ficaram desiguais além do combinado."""
    if inp.sunday_policy == "free":
        return []
    sundays = [d for d in inp.period_days() if d.weekday() == 6]
    if len(sundays) < 2:
        return []
    out = []
    by_pos: dict[str, list[tuple[Employee, float]]] = {}
    for e in inp.employees:
        if e.is_12x36:
            continue
        states = [tl.get(e.id, s) for s in sundays]
        if any(st not in (DayType.WORK, DayType.REST) for st in states):
            continue
        off = sum(1 for st in states if st == DayType.REST)
        total = float(off)
        if inp.sunday_policy == "rotate" and e.past_sundays_available:
            total = off + e.past_sundays_off * len(sundays) / e.past_sundays_available
        by_pos.setdefault(e.position_id, []).append((e, total))
    for pos, rows in by_pos.items():
        if len(rows) < 2:
            continue
        vals = [v for _, v in rows]
        if max(vals) - min(vals) > 1.0001:
            top = max(rows, key=lambda r: r[1])
            low = min(rows, key=lambda r: r[1])
            what = "no período" if inp.sunday_policy == "equal" else "somando os meses anteriores"
            out.append(Issue(code="SUNDAY_UNEVEN", severity="WARNING",
                             message=f"Domingos de folga desiguais em {pos} {what}: {top[0].name} ficou com "
                                     f"{top[1]:.0f} e {low[0].name} com {low[1]:.0f}. Provável causa: a cobertura "
                                     f"de domingo ou folgas fixas não deixaram igualar.",
                             position_id=pos, dates=sundays))
    return out
