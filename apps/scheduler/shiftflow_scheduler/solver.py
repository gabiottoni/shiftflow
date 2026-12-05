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
    Shift,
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
    PATTERN_DAYS,
    daily_limit_minutes,
    allowed_shifts,
    candidate_shifts,
    week_fully_in_period,
    day_minutes,
    gap_minutes,
    history_shift_index,
    shifts_by_id,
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

ALGORITHM_VERSION = "shiftflow-folgas/0.5.0"
SLACK_PENALTY = 1_000_000


def _fmt(d: date) -> str:
    return d.strftime("%d/%m/%Y")


class _Model:
    def __init__(self, inp: ScheduleInput, relax_coverage: bool):
        self.inp = inp
        self.m = cp_model.CpModel()
        self.hist = history_index(inp)
        self.x: dict[tuple[str, date], cp_model.IntVar] = {}
        # y[(e, d, turno)] = 1 se a pessoa trabalha naquele turno no dia
        self.y: dict[tuple[str, date, str], cp_model.IntVar] = {}
        self.cost: list = []
        self.slacks: list[tuple[str, date, str, cp_model.IntVar]] = []
        self.relax = relax_coverage
        self.days = inp.period_days()
        self.shifts = shifts_by_id(inp)
        self.hist_shift = history_shift_index(inp)
        self.allowed = {e.id: allowed_shifts(inp, e) for e in inp.employees}

        for e in inp.employees:
            for d in self.days:
                if fixed_state(inp, e, d) is None:
                    x = self.m.NewBoolVar(f"w_{e.id}_{d.isoformat()}")
                    self.x[(e.id, d)] = x
                    opts = self.allowed[e.id]
                    if inp.shifts and not opts:
                        self.m.Add(x == 0)  # nenhum turno cabe na jornada dela: precheck explica
                    if opts:
                        ys = []
                        for sh in opts:
                            y = self.m.NewBoolVar(f"y_{e.id}_{d.isoformat()}_{sh.id}")
                            self.y[(e.id, d, sh.id)] = y
                            ys.append(y)
                        self.m.Add(sum(ys) == x)  # trabalha = exatamente um turno

        self._forced_days()
        self._shift_rules()
        self._remote_days()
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

    def onsite(self, e: Employee, d: date):
        """1 se a pessoa está na unidade (trabalhando em turno presencial)."""
        if (e.id, d) in self.x and self.allowed[e.id]:
            return sum(self.y[(e.id, d, sh.id)] for sh in self.allowed[e.id] if not sh.remote)
        return self.work(e, d)

    def minutes(self, e: Employee, d: date):
        """Minutos de jornada (com hora noturna reduzida) da pessoa no dia."""
        s = self.state(e, d)
        if isinstance(s, cp_model.IntVar):
            if self.allowed[e.id]:
                return sum(self.y[(e.id, d, sh.id)] * sh.effective_min for sh in self.allowed[e.id])
            return s * e.daily_minutes
        if s == DayType.WORK:
            return day_minutes(e, self.shifts.get(self.hist_shift.get((e.id, d))))
        return 0

    def shift_terms(self, e: Employee, d: date) -> list[tuple[object, "Shift"]]:
        """Pares (termo, turno) possíveis no dia: variáveis no período, constante 1 no histórico."""
        if (e.id, d) in self.x:
            return [(self.y[(e.id, d, sh.id)], sh) for sh in self.allowed[e.id]]
        if d < self.inp.period_start and self.hist.get((e.id, d)) == DayType.WORK:
            sh = self.shifts.get(self.hist_shift.get((e.id, d)))
            if sh:
                return [(1, sh)]
        return []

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

    def _shift_rules(self) -> None:
        """Jornada diária por turno, 11h entre jornadas e 11h+24h em volta da folga."""
        inp, m = self.inp, self.m
        if not inp.shifts:
            return
        for e in inp.employees:
            for d in self.days:
                # turno acima do limite diário não pode ser usado
                limit = daily_limit_minutes(inp, e, d)
                if limit is not None and (e.id, d) in self.x:
                    for sh in self.allowed[e.id]:
                        if sh.effective_min > limit:
                            m.Add(self.y[(e.id, d, sh.id)] == 0)

                r = resolve(inp, RuleType.MIN_REST_BETWEEN_SHIFTS, d, e)
                if not r:
                    continue
                need = round(r.params["hours"] * 60)
                prev_d, prev2_d = d - timedelta(days=1), d - timedelta(days=2)
                nxt = self.shift_terms(e, d)
                # dia anterior x dia atual
                for pt, ps in self.shift_terms(e, prev_d):
                    for nt, ns in nxt:
                        if gap_minutes(ps, ns, 1) < need:
                            self._at_most_one(pt, nt)
                # dois dias antes x dia atual, com folga no meio: 24h + interjornada
                mid = self.state(e, prev_d)
                if isinstance(mid, cp_model.IntVar) or mid == DayType.REST:
                    for pt, ps in self.shift_terms(e, prev2_d):
                        for nt, ns in nxt:
                            if gap_minutes(ps, ns, 2) < need + 1440:
                                if isinstance(mid, cp_model.IntVar):
                                    m.Add(_as_expr(pt) + _as_expr(nt) - mid <= 1)
                                else:
                                    self._at_most_one(pt, nt)

    def _remote_days(self) -> None:
        """Trabalho híbrido: máximo (obrigatório) e mínimo (desejável) de dias remotos por semana."""
        inp, m = self.inp, self.m
        for e in inp.employees:
            remote = [sh for sh in self.allowed[e.id] if sh.remote]
            if e.remote_days_max is None and e.remote_days_min is None:
                continue
            for week in weeks_touching(inp):
                terms = [self.y[(e.id, d, sh.id)] for d in week for sh in remote if (e.id, d, sh.id) in self.y]
                if e.remote_days_max is not None and terms:
                    m.Add(sum(terms) <= e.remote_days_max)
                if e.remote_days_min and week_fully_in_period(inp, week):
                    short = m.NewIntVar(0, 7, f"rshort_{e.id}_{week[0].isoformat()}")
                    m.Add(short >= e.remote_days_min - (sum(terms) if terms else 0))
                    self.cost.append(inp.weights.remote_min_shortfall * short)

    def _at_most_one(self, a, b) -> None:
        if isinstance(a, int) and isinstance(b, int):
            return
        self.m.Add(_as_expr(a) + _as_expr(b) <= 1)

    def _hard_rules(self) -> None:
        inp, m = self.inp, self.m
        look = lookback_days(inp)
        for e in inp.employees:
            if e.is_12x36:
                self._twelve_36(e, look)
                continue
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
                minutes_expr = sum(self.minutes(e, d) for d in week)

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
                    m.Add(minutes_expr <= round(max_h * 60))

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

    def _twelve_36(self, e: Employee, look: int) -> None:
        """12x36: um dia de trabalho, um de folga, sempre alternando. Ausência, feriado ou
        fora de contrato interrompem a sequência. O descanso semanal já está embutido."""
        inp, m = self.inp, self.m
        start = inp.period_start - timedelta(days=1)
        days = [start + timedelta(days=i) for i in range((inp.period_end - start).days + 1)]
        for d0, d1 in zip(days, days[1:]):
            s0, s1 = self.state(e, d0), self.state(e, d1)
            ok0 = isinstance(s0, cp_model.IntVar) or s0 in PATTERN_DAYS
            ok1 = isinstance(s1, cp_model.IntVar) or s1 in PATTERN_DAYS
            if not (ok0 and ok1):
                continue
            if not (isinstance(s0, cp_model.IntVar) or isinstance(s1, cp_model.IntVar)):
                continue
            m.Add(self.work(e, d0) + self.work(e, d1) == 1)
        # domingo continua valendo
        for d in self.days:
            if d.weekday() != 6:
                continue
            r = resolve(inp, RuleType.SUNDAY_REST_FREQUENCY, d, e)
            if not r:
                continue
            n = int(r.params["every_n_sundays"])
            terms = [self.work(e, d - timedelta(days=7 * j)) for j in range(n)]
            if any(isinstance(t, cp_model.IntVar) for t in terms):
                m.Add(sum(terms) <= n - 1)

    def _coverage(self) -> None:
        inp, m = self.inp, self.m
        positions = sorted({e.position_id for e in inp.employees} | {c.position_id for c in inp.coverage})
        for d in self.days:
            for pos in positions:
                lo, hi = coverage_bounds(inp, pos, d)
                staff = [self.onsite(e, d) for e in inp.employees if e.position_id == pos]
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
            # cobertura por turno
            for pos in positions:
                for sh in inp.shifts:
                    lo, hi = coverage_bounds(inp, pos, d, sh.id)
                    if lo == 0 and hi is None:
                        continue
                    staff = [self.y[(e.id, d, sh.id)] for e in inp.employees
                             if e.position_id == pos and (e.id, d, sh.id) in self.y]
                    total = sum(staff) if staff else 0
                    tag = f"{pos}|{sh.id}"
                    if lo > 0:
                        if self.relax:
                            s_ = m.NewIntVar(0, lo, f"under_{pos}_{sh.id}_{d.isoformat()}")
                            m.Add(total + s_ >= lo)
                            self.cost.append(SLACK_PENALTY * s_)
                            self.slacks.append((tag, d, "under", s_))
                        else:
                            m.Add(total >= lo)
                    if hi is not None:
                        if self.relax:
                            s_ = m.NewIntVar(0, max(len(staff), 1), f"over_{pos}_{sh.id}_{d.isoformat()}")
                            m.Add(total - s_ <= hi)
                            self.cost.append(SLACK_PENALTY * s_)
                            self.slacks.append((tag, d, "over", s_))
                        else:
                            m.Add(total <= hi)

    # ---- preferências ---------------------------------------------------------
    def _soft(self) -> None:
        inp, m, w = self.inp, self.m, self.inp.weights
        baseline = {(b.employee_id, b.date): b.type for b in inp.baseline}
        baseline_shift = {(b.employee_id, b.date): b.shift_id for b in inp.baseline if b.shift_id}

        for e in inp.employees:
            p = e.preferences
            for d in self.days:
                v = self.x.get((e.id, d))
                if v is None:
                    continue
                if d.weekday() in p.rest_weekdays or d in p.rest_dates:
                    self.cost.append(p.weight * v)
                b = baseline.get((e.id, d))
                bs = baseline_shift.get((e.id, d))
                if b == DayType.WORK and bs and (e.id, d, bs) in self.y:
                    self.cost.append(w.stability * (1 - self.y[(e.id, d, bs)]))
                elif b in (DayType.WORK, DayType.REST):
                    # penaliza diferença em relação à escala de referência
                    self.cost.append(w.stability * (1 - v if b == DayType.WORK else v))

            # evitar troca de turno de um dia para o outro
            opts = self.allowed[e.id]
            if w.shift_change and len(opts) > 1:
                for d in self.days[:-1]:
                    d1 = d + timedelta(days=1)
                    if (e.id, d) not in self.x or (e.id, d1) not in self.x:
                        continue
                    ch = m.NewBoolVar(f"chg_{e.id}_{d.isoformat()}")
                    for a in opts:
                        for b2 in opts:
                            if a.id != b2.id:
                                m.Add(ch >= self.y[(e.id, d, a.id)] + self.y[(e.id, d1, b2.id)] - 1)
                    self.cost.append(w.shift_change * ch)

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

        self._sunday_fairness()

        # equilíbrio leve de feriados abertos trabalhados dentro de cada função
        open_holidays = {h.date for h in inp.holidays if not h.closed}
        sundays = [d for d in self.days if d in open_holidays]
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

        # noites divididas de forma justa entre quem faz rodízio com turno noturno
        nights = [sh for sh in inp.shifts if sh.is_night]
        if nights and w.night_balance:
            by_pos = {}
            for e in inp.employees:
                opts = self.allowed[e.id]
                if len(opts) > 1 and any(sh.is_night for sh in opts):
                    by_pos.setdefault(e.position_id, []).append(e)
            for pos, emps in by_pos.items():
                if len(emps) < 2:
                    continue
                counts = []
                for e in emps:
                    terms = [self.y[(e.id, d, sh.id)] for d in self.days for sh in nights if (e.id, d, sh.id) in self.y]
                    c = m.NewIntVar(0, len(self.days), f"night_{e.id}")
                    m.Add(c == sum(terms))
                    counts.append(c)
                hi = m.NewIntVar(0, len(self.days), f"nmax_{pos}")
                lo = m.NewIntVar(0, len(self.days), f"nmin_{pos}")
                m.AddMaxEquality(hi, counts)
                m.AddMinEquality(lo, counts)
                self.cost.append(w.night_balance * (hi - lo))

    def _sunday_fairness(self) -> None:
        """Divide os domingos de folga dentro de cada função conforme a política escolhida."""
        inp, m, w = self.inp, self.m, self.inp.weights
        sundays = [d for d in self.days if d.weekday() == 6]
        if not sundays:
            return
        weight = w.sunday_balance if inp.sunday_policy == "free" else w.sunday_fair
        if not weight:
            return
        by_pos: dict[str, list[Employee]] = {}
        for e in inp.employees:
            if e.is_12x36:
                continue  # no 12x36 os domingos seguem a alternância
            # só compara quem está disponível em todos os domingos do período
            if all(self.state(e, s) is not None and (isinstance(self.state(e, s), cp_model.IntVar)
                                                       or self.state(e, s) in (DayType.WORK, DayType.REST))
                   for s in sundays):
                by_pos.setdefault(e.position_id, []).append(e)
        free = inp.sunday_policy == "free"
        scale = 1 if free else 10  # décimos de domingo, para compensar proporcionalmente
        for pos, emps in by_pos.items():
            if len(emps) < 2:
                continue
            offsets = {e.id: 0 for e in emps}
            if inp.sunday_policy == "rotate":
                hist = [e for e in emps if e.past_sundays_available > 0]
                if hist:
                    ref = max(e.past_sundays_available for e in hist)
                    mean_rate = sum(e.past_sundays_off / e.past_sundays_available for e in hist) / len(hist)
                    for e in emps:
                        rate = (e.past_sundays_off / e.past_sundays_available
                                if e.past_sundays_available else mean_rate)
                        offsets[e.id] = round(rate * ref * scale)
            totals = []
            hi_bound = len(sundays) * scale + max(offsets.values()) + scale
            for e in emps:
                off = sum(1 - self.work(e, s) for s in sundays)  # domingos de folga no período
                t = m.NewIntVar(0, hi_bound, f"sunoff_{e.id}")
                m.Add(t == off * scale + offsets[e.id])
                totals.append(t)
            hi = m.NewIntVar(0, hi_bound, f"sunhi_{pos}")
            lo = m.NewIntVar(0, hi_bound, f"sunlo_{pos}")
            m.AddMaxEquality(hi, totals)
            m.AddMinEquality(lo, totals)
            if free:
                self.cost.append(weight * (hi - lo))  # equilíbrio leve, como antes
                continue
            # diferença de até 1 domingo custa pouco; acima disso, custa caro
            gap = m.NewIntVar(0, hi_bound, f"sungap_{pos}")
            m.Add(gap >= hi - lo - scale)
            self.cost.append(weight * gap)
            self.cost.append(2 * (hi - lo))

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
                    sid = None
                    if t == DayType.WORK:
                        sid = next((sh.id for sh in self.allowed[e.id] if solver.Value(self.y[(e.id, d, sh.id)])), None)
                    out.append(Assignment(employee_id=e.id, date=d, type=t, shift_id=sid))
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
        opts = allowed_shifts(inp, e)
        cands = candidate_shifts(inp, e)
        above = [sh for sh in cands if sh.work_min > e.daily_minutes]
        if cands and not opts:
            issues.append(Issue(code="SHIFT_ABOVE_CONTRACT", severity="ERROR",
                                message=f"{e.name}: nenhum turno dela cabe na jornada do contrato "
                                        f"({e.daily_hours:g}h/dia). Crie um turno menor ou ajuste o contrato.",
                                employee_id=e.id))
        elif above:
            issues.append(Issue(code="SHIFT_ABOVE_CONTRACT", severity="INFO",
                                message=f"{e.name}: turno(s) {', '.join(sh.abbr or sh.name for sh in above)} "
                                        f"passam da jornada de {e.daily_hours:g}h do contrato e não serão usados para ela.",
                                employee_id=e.id))
        if (e.remote_days_min or e.remote_days_max) and not any(sh.remote for sh in opts):
            issues.append(Issue(code="REMOTE_WITHOUT_SHIFT", severity="WARNING",
                                message=f"{e.name}: tem dias remotos combinados, mas nenhum turno remoto liberado para ela.",
                                employee_id=e.id))
        if e.regime == "6x1":
            late = [w for w in weeks_touching(inp)
                    if (strictest(inp, RuleType.MIN_REST_DAYS_PER_WEEK, w, e)[0] or 0) >= 2]
            if late:
                issues.append(Issue(code="REGIME_6X1_LAW", severity="WARNING",
                                    message=f"{e.name}: o regime 6x1 não cabe na regra de 2 folgas por semana "
                                            f"(EC 141/2026, a partir de 16/12/2026). A escala dá 2 folgas. Para manter "
                                            f"6x1 é preciso norma coletiva com compensação, cadastrada em Regras.",
                                    employee_id=e.id, dates=late[0]))
        r = resolve(inp, RuleType.MAX_DAILY_HOURS, sample, e)
        if e.is_12x36 and opts and all(sh.effective_min > 720 for sh in opts):
            issues.append(Issue(code="SHIFT_TOO_LONG", severity="ERROR",
                                message=f"{e.name}: no 12x36 o turno pode ter no máximo 12h (com hora noturna reduzida).",
                                employee_id=e.id))
        if r and opts and not e.is_12x36:
            limit = round(r.params["hours"] * 60)
            too_long = [sh for sh in opts if sh.effective_min > limit]
            if too_long and len(too_long) == len(opts):
                issues.append(Issue(code="SHIFT_TOO_LONG", severity="ERROR",
                                    message=f"{e.name}: nenhum turno permitido cabe no limite de {r.params['hours']:g}h/dia "
                                            f"(contando a hora noturna reduzida): "
                                            f"{', '.join(sh.label() for sh in too_long)}.",
                                    employee_id=e.id, rule_version_id=r.id))
            elif too_long:
                issues.append(Issue(code="SHIFT_TOO_LONG", severity="WARNING",
                                    message=f"{e.name}: o(s) turno(s) {', '.join(sh.name for sh in too_long)} passam de "
                                            f"{r.params['hours']:g}h/dia e não serão usados.",
                                    employee_id=e.id, rule_version_id=r.id))
        elif r and not opts and not e.is_12x36 and e.daily_hours > r.params["hours"] + 1e-9:
            issues.append(Issue(code="CONTRACT_DAILY_HOURS", severity="ERROR",
                                message=f"{e.name}: contrato de {e.daily_hours:g}h/dia acima do limite "
                                        f"de {r.params['hours']:g}h. Revise o contrato ou cadastre a "
                                        f"norma coletiva que autoriza.",
                                employee_id=e.id, rule_version_id=r.id))
        r = resolve(inp, RuleType.MIN_REST_DAYS_PER_WEEK, sample, e)
        if r and not e.is_12x36 and e.regime != "6x1" and e.work_days_per_week > 7 - int(r.params["days"]):
            issues.append(Issue(code="CONTRACT_WORK_DAYS", severity="WARNING",
                                message=f"{e.name}: meta de {e.work_days_per_week} dias/semana "
                                        f"incompatível com {r.params['days']} folgas semanais.",
                                employee_id=e.id, rule_version_id=r.id))
        r = resolve(inp, RuleType.MAX_WEEKLY_HOURS, sample, e)
        if r and not opts and not e.is_12x36 and e.work_days_per_week * e.daily_hours > r.params["hours"] + 1e-9:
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
            if week[0] < inp.period_start or week[-1] > inp.period_end or e.is_12x36:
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
            per_day = min((sh.effective_min for sh in allowed_shifts(inp, e)), default=e.daily_minutes)
            if max_h is not None and len(must_work) * per_day > round(max_h * 60):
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
            for sh in inp.shifts:
                lo, _ = coverage_bounds(inp, pos, d, sh.id)
                if lo == 0:
                    continue
                avail = sum(1 for e in inp.employees if e.position_id == pos and fixed_state(inp, e, d) is None
                            and any(a.id == sh.id for a in allowed_shifts(inp, e)))
                if avail < lo:
                    issues.append(Issue(code="COVERAGE_IMPOSSIBLE", severity="ERROR",
                                        message=f"{pos} no turno {sh.name} em {_fmt(d)}: só {avail} pessoa(s) podem "
                                                f"fazer esse turno, para mínimo de {lo}.",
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
            names = shifts_by_id(inp)
            for tag, d, kind, s in relaxed.slacks:
                v = rsolver.Value(s)
                if v > 0:
                    pos, _, sid = tag.partition("|")
                    where = f"{pos} no turno {names[sid].name}" if sid else pos
                    msg = (f"Faltam {v} pessoa(s) de {where} em {_fmt(d)} para cumprir a cobertura mínima "
                           f"respeitando folgas e limites legais."
                           if kind == "under" else
                           f"{where} em {_fmt(d)}: {v} pessoa(s) acima do máximo não puderam ser evitadas.")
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


def _as_expr(t):
    return t


def _dedupe(issues: list[Issue]) -> list[Issue]:
    seen, out = set(), []
    for i in issues:
        key = (i.code, i.employee_id, i.position_id, tuple(i.dates))
        if key not in seen:
            seen.add(key)
            out.append(i)
    return out
