"""Motor de geração da escala de folgas (Google OR-Tools CP-SAT).

Modelo: uma variável booleana por funcionário e dia livre do período
(1 = trabalha, 0 = folga). Dias de ausência, fora de contrato e histórico
são constantes. Dias desconhecidos (sem histórico ou depois do período)
contam como "não trabalho" — interpretação otimista que o validador sinaliza
com INFO quando relevante.

Fluxo:
1. Pré-checagens estáticas (dados impossíveis antes de rodar o solver).
2. Solve com todas as restrições obrigatórias como hard constraints.
3. Se INFEASIBLE: novo solve com folgas (slack) na cobertura, só para
   diagnosticar onde e quanto falta. Esse rascunho nunca é publicável.
4. Validador independente confere o resultado.
"""

from __future__ import annotations

import time
from datetime import date, timedelta

from ortools.sat.python import cp_model

from .models import (
    Assignment,
    DayType,
    Employee,
    Issue,
    RuleType,
    ScheduleInput,
    ScheduleResult,
    SolveStatus,
)
from .rules import (
    forced_day,
    absence_type_on,
    coverage_bounds,
    fixed_state,
    history_index,
    lookback_days,
    resolve,
    strictest,
    weeks_touching,
)
from .validator import validate

ALGORITHM_VERSION = "shiftflow-folgas/0.1.0"
SLACK_PENALTY = 1_000_000


def _fmt(d: date) -> str:
    return d.strftime("%d/%m/%Y")


class _Model:
    def __init__(self, inp: ScheduleInput, relax_coverage: bool):
        self.inp = inp
        self.m = cp_model.CpModel()
        self.hist = history_index(inp)
        self.x: dict[tuple[str, date], cp_model.IntVar] = {}
        self.cost: list = []
        self.slacks: list[tuple[str, date, str, cp_model.IntVar]] = []
        self.relax = relax_coverage
        self.days = inp.period_days()

        for e in inp.employees:
            for d in self.days:
                if fixed_state(inp, e, d) is None:
                    self.x[(e.id, d)] = self.m.NewBoolVar(f"w_{e.id}_{d.isoformat()}")

        self._forced_days()
        self._hard_rules()
        self._coverage()
        self._soft()
        self.m.Minimize(sum(self.cost) if self.cost else 0)

    # ---- helpers ------------------------------------------------------------
    def state(self, e: Employee, d: date):
        """Retorna variável, ou constante DayType/None."""
        if (e.id, d) in self.x:
            return self.x[(e.id, d)]
        if d < self.inp.period_start:
            return self.hist.get((e.id, d))  # None = desconhecido
        if d > self.inp.period_end:
            return None
        return fixed_state(self.inp, e, d)

    def work(self, e: Employee, d: date):
        s = self.state(e, d)
        if isinstance(s, cp_model.IntVar):
            return s
        return 1 if s == DayType.WORK else 0

    # ---- restrições obrigatórias ----------------------------------------------
    def _forced_days(self) -> None:
        """Folga fixa e dias sem folga cadastrados pelo RH."""
        for e in self.inp.employees:
            for d in self.days:
                v = self.x.get((e.id, d))
                if v is None:
                    continue
                kind, _ = forced_day(self.inp, e, d)
                if kind == "WORK":
                    self.m.Add(v == 1)
                elif kind == "REST":
                    self.m.Add(v == 0)

    def _hard_rules(self) -> None:
        inp, m = self.inp, self.m
        look = lookback_days(inp)
        for e in inp.employees:
            # Semanas: folgas mínimas e horas máximas
            for week in weeks_touching(inp):
                states = [self.state(e, d) for d in week]
                vars_ = [s for s in states if isinstance(s, cp_model.IntVar)]
                consts = [s for s in states if not isinstance(s, cp_model.IntVar)]
                unavailable = sum(1 for s in consts if s in (DayType.ABSENCE, DayType.OFF_CONTRACT, DayType.HOLIDAY))
                unknown = sum(1 for s in consts if s is None)
                fixed_rest = sum(1 for s in consts if s == DayType.REST)
                fixed_work = sum(1 for s in consts if s == DayType.WORK)
                work_expr = sum(vars_) + fixed_work

                if not vars_:
                    continue  # semana sem decisão a tomar; o validador confere dados fixos
                min_rest, _ = strictest(inp, RuleType.MIN_REST_DAYS_PER_WEEK, week, e)
                required = None
                if min_rest is not None:
                    required = min(int(min_rest), 7 - unavailable)
                    rest_expr = (len(vars_) - sum(vars_)) + fixed_rest + unknown
                    m.Add(rest_expr >= required)

                max_h, _ = strictest(inp, RuleType.MAX_WEEKLY_HOURS, week, e)
                if max_h is not None:
                    m.Add(work_expr * e.daily_minutes <= round(max_h * 60))

                # meta contratual (soft) só em semanas totalmente conhecidas
                if unknown == 0 and required is not None:
                    target = min(e.work_days_per_week, 7 - unavailable - required)
                    short = m.NewIntVar(0, 7, f"short_{e.id}_{week[0].isoformat()}")
                    m.Add(short >= target - work_expr)
                    self.cost.append(inp.weights.work_target_shortfall * short)

            # Dias consecutivos: em toda janela de (max+1) dias, no máximo max de trabalho
            start = inp.period_start - timedelta(days=look)
            span = (inp.period_end - start).days + 1
            timeline = [start + timedelta(days=i) for i in range(span)]
            for i, d in enumerate(timeline):
                if d < inp.period_start:
                    continue
                r = resolve(inp, RuleType.MAX_CONSECUTIVE_WORK_DAYS, d, e)
                if not r:
                    continue
                k = int(r.params["days"])
                window = timeline[max(0, i - k): i + 1]
                if len(window) == k + 1:
                    terms = [self.work(e, wd) for wd in window]
                    if any(isinstance(t, cp_model.IntVar) for t in terms):
                        m.Add(sum(terms) <= k)

            # Domingos: pelo menos 1 folga a cada N domingos
            for d in self.days:
                if d.weekday() != 6:
                    continue
                r = resolve(inp, RuleType.SUNDAY_REST_FREQUENCY, d, e)
                if not r:
                    continue
                n = int(r.params["every_n_sundays"])
                window = [d - timedelta(days=7 * j) for j in range(n)]
                terms = [self.work(e, s) for s in window]
                if any(isinstance(t, cp_model.IntVar) for t in terms):
                    m.Add(sum(terms) <= n - 1)

    def _coverage(self) -> None:
        inp, m = self.inp, self.m
        positions = sorted({e.position_id for e in inp.employees} | {c.position_id for c in inp.coverage})
        for d in self.days:
            for pos in positions:
                lo, hi = coverage_bounds(inp, pos, d)
                staff = [self.work(e, d) for e in inp.employees if e.position_id == pos]
                total = sum(staff) if staff else 0
                if lo > 0:
                    if self.relax:
                        s = m.NewIntVar(0, lo, f"under_{pos}_{d.isoformat()}")
                        m.Add(total + s >= lo)
                        self.cost.append(SLACK_PENALTY * s)
                        self.slacks.append((pos, d, "under", s))
                    else:
                        m.Add(total >= lo)
                if hi is not None:
                    if self.relax:
                        s = m.NewIntVar(0, len(staff), f"over_{pos}_{d.isoformat()}")
                        m.Add(total - s <= hi)
                        self.cost.append(SLACK_PENALTY * s)
                        self.slacks.append((pos, d, "over", s))
                    else:
                        m.Add(total <= hi)

    # ---- preferências ---------------------------------------------------------
    def _soft(self) -> None:
        inp, m, w = self.inp, self.m, self.inp.weights
        baseline = {(b.employee_id, b.date): b.type for b in inp.baseline}

        for e in inp.employees:
            p = e.preferences
            for d in self.days:
                v = self.x.get((e.id, d))
                if v is None:
                    continue
                if d.weekday() in p.rest_weekdays or d in p.rest_dates:
                    self.cost.append(p.weight * v)
                b = baseline.get((e.id, d))
                if b in (DayType.WORK, DayType.REST):
                    # penaliza diferença em relação à escala de referência
                    self.cost.append(w.stability * (1 - v if b == DayType.WORK else v))

            # folgas emendadas (dias seguidos) ganham bônus
            if w.paired_rest:
                for d in self.days[:-1]:
                    a, b2 = self.x.get((e.id, d)), self.x.get((e.id, d + timedelta(days=1)))
                    if a is None or b2 is None:
                        continue
                    pair = m.NewBoolVar(f"pair_{e.id}_{d.isoformat()}")
                    m.Add(pair <= 1 - a)
                    m.Add(pair <= 1 - b2)
                    self.cost.append(-w.paired_rest * pair)

        # equilíbrio de domingos e feriados abertos trabalhados dentro de cada função
        open_holidays = {h.date for h in inp.holidays if not h.closed}
        sundays = [d for d in self.days if d.weekday() == 6 or d in open_holidays]
        if sundays and w.sunday_balance:
            by_pos: dict[str, list[Employee]] = {}
            for e in inp.employees:
                by_pos.setdefault(e.position_id, []).append(e)
            for pos, emps in by_pos.items():
                counts = []
                for e in emps:
                    terms = [self.work(e, s) for s in sundays]
                    if not any(isinstance(t, cp_model.IntVar) for t in terms):
                        continue
                    c = m.NewIntVar(0, len(sundays), f"sun_{e.id}")
                    m.Add(c == sum(terms))
                    counts.append(c)
                if len(counts) > 1:
                    hi = m.NewIntVar(0, len(sundays), f"sunmax_{pos}")
                    lo = m.NewIntVar(0, len(sundays), f"sunmin_{pos}")
                    m.AddMaxEquality(hi, counts)
                    m.AddMinEquality(lo, counts)
                    self.cost.append(w.sunday_balance * (hi - lo))

    # ---- execução -------------------------------------------------------------
    def solve(self) -> tuple[int, cp_model.CpSolver]:
        solver = cp_model.CpSolver()
        solver.parameters.max_time_in_seconds = self.inp.time_limit_seconds
        solver.parameters.random_seed = self.inp.random_seed
        solver.parameters.num_search_workers = 8
        status = solver.Solve(self.m)
        return status, solver

    def extract(self, solver: cp_model.CpSolver) -> list[Assignment]:
        out = []
        for e in self.inp.employees:
            for d in self.days:
                v = self.x.get((e.id, d))
                if v is not None:
                    t = DayType.WORK if solver.Value(v) else DayType.REST
                    out.append(Assignment(employee_id=e.id, date=d, type=t))
                else:
                    t = fixed_state(self.inp, e, d)
                    out.append(Assignment(employee_id=e.id, date=d, type=t,
                                          absence_type=absence_type_on(e, d) if t == DayType.ABSENCE else None))
        return out


def precheck(inp: ScheduleInput) -> list[Issue]:
    """Erros detectáveis sem rodar o solver: explicam inviabilidades óbvias."""
    issues: list[Issue] = []
    for e in inp.employees:
        sample = inp.period_start
        r = resolve(inp, RuleType.MAX_DAILY_HOURS, sample, e)
        if r and e.daily_hours > r.params["hours"] + 1e-9:
            issues.append(Issue(code="CONTRACT_DAILY_HOURS", severity="ERROR",
                                message=f"{e.name}: contrato de {e.daily_hours:g}h/dia acima do limite "
                                        f"de {r.params['hours']:g}h. Revise o contrato ou cadastre a "
                                        f"norma coletiva que autoriza.",
                                employee_id=e.id, rule_version_id=r.id))
        r = resolve(inp, RuleType.MIN_REST_DAYS_PER_WEEK, sample, e)
        if r and e.work_days_per_week > 7 - int(r.params["days"]):
            issues.append(Issue(code="CONTRACT_WORK_DAYS", severity="WARNING",
                                message=f"{e.name}: meta de {e.work_days_per_week} dias/semana "
                                        f"incompatível com {r.params['days']} folgas semanais.",
                                employee_id=e.id, rule_version_id=r.id))
        r = resolve(inp, RuleType.MAX_WEEKLY_HOURS, sample, e)
        if r and e.work_days_per_week * e.daily_hours > r.params["hours"] + 1e-9:
            issues.append(Issue(code="CONTRACT_WEEKLY_HOURS", severity="WARNING",
                                message=f"{e.name}: {e.work_days_per_week} dias × {e.daily_hours:g}h = "
                                        f"{e.work_days_per_week * e.daily_hours:g}h/semana, acima do "
                                        f"limite de {r.params['hours']:g}h. O motor vai reduzir dias.",
                                employee_id=e.id, rule_version_id=r.id))

    # folga fixa x dias sem folga, e excesso de dias sem folga na semana
    for e in inp.employees:
        conflicts = [d for d in inp.period_days() if forced_day(inp, e, d)[0] == "CONFLICT"]
        if conflicts:
            issues.append(Issue(code="REST_DAY_CONFLICT", severity="ERROR",
                                message=f"{e.name}: há regra de folga fixa e de dia sem folga no mesmo dia da semana.",
                                employee_id=e.id, dates=conflicts[:7]))
        for week in weeks_touching(inp):
            if week[0] < inp.period_start or week[-1] > inp.period_end:
                continue
            free = [d for d in week if fixed_state(inp, e, d) is None]
            must_work = [d for d in free if forced_day(inp, e, d)[0] == "WORK"]
            unavailable = 7 - len(free)
            min_rest, r = strictest(inp, RuleType.MIN_REST_DAYS_PER_WEEK, week, e)
            if min_rest is not None and len(must_work) > 7 - unavailable - min(int(min_rest), 7 - unavailable):
                issues.append(Issue(code="NO_REST_TOO_MANY", severity="ERROR",
                                    message=f"{e.name}: os dias marcados como “sem folga” não deixam espaço para "
                                            f"{int(min_rest)} folgas na semana de {_fmt(week[0])}.",
                                    employee_id=e.id, dates=must_work, rule_version_id=r.id if r else None))
            max_h, r = strictest(inp, RuleType.MAX_WEEKLY_HOURS, week, e)
            if max_h is not None and len(must_work) * e.daily_minutes > round(max_h * 60):
                issues.append(Issue(code="NO_REST_HOURS", severity="ERROR",
                                    message=f"{e.name}: trabalhar em todos os dias sem folga passa de {max_h:g}h "
                                            f"na semana de {_fmt(week[0])}.",
                                    employee_id=e.id, dates=must_work, rule_version_id=r.id if r else None))

    positions = {c.position_id for c in inp.coverage}
    for d in inp.period_days():
        for pos in positions:
            lo, _ = coverage_bounds(inp, pos, d)
            avail = sum(1 for e in inp.employees
                        if e.position_id == pos and fixed_state(inp, e, d) is None)
            if avail < lo:
                issues.append(Issue(code="COVERAGE_IMPOSSIBLE", severity="ERROR",
                                    message=f"{pos} em {_fmt(d)}: só {avail} pessoa(s) disponível(is) "
                                            f"para mínimo de {lo}.",
                                    position_id=pos, dates=[d]))
    return issues


_STATUS = {
    cp_model.OPTIMAL: SolveStatus.OPTIMAL,
    cp_model.FEASIBLE: SolveStatus.FEASIBLE,
    cp_model.INFEASIBLE: SolveStatus.INFEASIBLE,
    cp_model.MODEL_INVALID: SolveStatus.INVALID_INPUT,
    cp_model.UNKNOWN: SolveStatus.UNKNOWN,
}


def generate(inp: ScheduleInput) -> ScheduleResult:
    t0 = time.perf_counter()
    issues = precheck(inp)

    model = _Model(inp, relax_coverage=False)
    status, solver = model.solve()
    st = _STATUS.get(status, SolveStatus.UNKNOWN)
    stats = {
        "employees": len(inp.employees),
        "days": len(model.days),
        "variables": len(model.x),
        "solve_seconds": round(solver.WallTime(), 3),
    }

    if st in (SolveStatus.OPTIMAL, SolveStatus.FEASIBLE):
        assignments = model.extract(solver)
        issues += validate(inp, assignments)
        errors = [i for i in issues if i.severity == "ERROR"]
        stats["total_seconds"] = round(time.perf_counter() - t0, 3)
        return ScheduleResult(status=st, publishable=not errors, algorithm_version=ALGORITHM_VERSION,
                              assignments=assignments, issues=_dedupe(issues),
                              objective=solver.ObjectiveValue(), stats=stats)

    if st == SolveStatus.INFEASIBLE:
        # diagnóstico: onde falta (ou sobra) gente se relaxarmos a cobertura
        relaxed = _Model(inp, relax_coverage=True)
        rstatus, rsolver = relaxed.solve()
        assignments: list[Assignment] = []
        if rstatus in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            assignments = relaxed.extract(rsolver)
            for pos, d, kind, s in relaxed.slacks:
                v = rsolver.Value(s)
                if v > 0:
                    msg = (f"Faltam {v} pessoa(s) de {pos} em {_fmt(d)} para cumprir a cobertura mínima "
                           f"respeitando folgas e limites legais."
                           if kind == "under" else
                           f"{pos} em {_fmt(d)}: {v} pessoa(s) acima do máximo não puderam ser evitadas.")
                    issues.append(Issue(code=f"COVERAGE_GAP_{kind.upper()}", severity="ERROR",
                                        message=msg, position_id=pos, dates=[d]))
        else:
            issues.append(Issue(code="RULES_CONFLICT", severity="ERROR",
                                message="As regras de folga/jornada são incompatíveis entre si mesmo sem "
                                        "exigir cobertura. Verifique contratos, histórico e regras vigentes."))
        stats["total_seconds"] = round(time.perf_counter() - t0, 3)
        return ScheduleResult(status=st, publishable=False, algorithm_version=ALGORITHM_VERSION,
                              assignments=assignments, issues=_dedupe(issues), stats=stats)

    issues.append(Issue(code="SOLVER_TIMEOUT", severity="ERROR",
                        message="O motor não concluiu no tempo limite. Aumente o tempo ou reduza o período."))
    stats["total_seconds"] = round(time.perf_counter() - t0, 3)
    return ScheduleResult(status=st, publishable=False, algorithm_version=ALGORITHM_VERSION,
                          issues=issues, stats=stats)


def _dedupe(issues: list[Issue]) -> list[Issue]:
    seen, out = set(), []
    for i in issues:
        key = (i.code, i.employee_id, i.position_id, tuple(i.dates))
        if key not in seen:
            seen.add(key)
            out.append(i)
    return out
