"""Testes do motor e do validador. IDs entre colchetes referem os critérios
de aceite da especificação (seção 12)."""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

import pytest

from shiftflow_scheduler import ScheduleInput, generate, validate
from shiftflow_scheduler.models import Absence, Assignment, DayType, SolveStatus

EXAMPLE = Path(__file__).parents[1] / "examples" / "loja_centro.json"

BASE_RULES = [
    {"id": "dsr2", "rule_type": "MIN_REST_DAYS_PER_WEEK", "params": {"days": 2}, "effective_from": "2026-01-01"},
    {"id": "h42", "rule_type": "MAX_WEEKLY_HOURS", "params": {"hours": 42}, "effective_from": "2026-01-01"},
    {"id": "d8", "rule_type": "MAX_DAILY_HOURS", "params": {"hours": 8}, "effective_from": "2026-01-01"},
    {"id": "c6", "rule_type": "MAX_CONSECUTIVE_WORK_DAYS", "params": {"days": 6}, "effective_from": "2026-01-01"},
    {"id": "dom3", "rule_type": "SUNDAY_REST_FREQUENCY", "params": {"every_n_sundays": 3},
     "effective_from": "2026-01-01"},
]


def make_input(n_emps=4, start="2027-02-01", weeks=2, coverage=None, rules=None, **extra) -> ScheduleInput:
    s = date.fromisoformat(start)
    data = {
        "establishment_id": "est1",
        "period_start": s.isoformat(),
        "period_end": (s + timedelta(days=7 * weeks - 1)).isoformat(),
        "employees": [{"id": f"e{i}", "name": f"Pessoa {i}", "position_id": "caixa"} for i in range(n_emps)],
        "coverage": coverage if coverage is not None else [{"position_id": "caixa", "min": 2}],
        "rules": rules if rules is not None else BASE_RULES,
        "time_limit_seconds": 10,
    }
    data.update(extra)
    return ScheduleInput.model_validate(data)


def errors(issues):
    return [i for i in issues if i.severity == "ERROR"]


def grid(result):
    return {(a.employee_id, a.date): a.type for a in result.assignments}


# ---------------------------------------------------------------- geração


def test_example_store_is_publishable():  # [SCH-001] [SCH-002]
    inp = ScheduleInput.model_validate_json(EXAMPLE.read_text(encoding="utf-8"))
    res = generate(inp)
    assert res.status in (SolveStatus.OPTIMAL, SolveStatus.FEASIBLE)
    assert res.publishable
    assert errors(validate(inp, res.assignments)) == []


def test_every_employee_has_one_assignment_per_day():
    inp = make_input()
    res = generate(inp)
    assert len(res.assignments) == len(inp.employees) * len(inp.period_days())
    assert len({(a.employee_id, a.date) for a in res.assignments}) == len(res.assignments)


def test_two_rests_per_week():
    inp = make_input(weeks=3)
    res = generate(inp)
    g = grid(res)
    for e in inp.employees:
        for w in range(3):
            week = [inp.period_start + timedelta(days=7 * w + i) for i in range(7)]
            assert sum(g[(e.id, d)] == DayType.REST for d in week) >= 2


def test_weekly_hours_limit_reduces_work_days():
    # 9h/dia × 5 = 45h > 42h: o motor deve limitar a 4 dias (36h) e avisar
    inp = make_input(rules=[r for r in BASE_RULES if r["id"] != "d8"],
                     coverage=[{"position_id": "caixa", "min": 1}])
    for e in inp.employees:
        e.daily_hours = 9
    res = generate(inp)
    assert res.publishable
    assert any(i.code == "CONTRACT_WEEKLY_HOURS" for i in res.issues)
    g = grid(res)
    for e in inp.employees:
        week = inp.period_days()[:7]
        assert sum(g[(e.id, d)] == DayType.WORK for d in week) <= 4


def test_daily_hours_above_limit_blocks_publication():
    # caso da etapa de 42h: 8h24/dia em 5 dias exige norma coletiva
    inp = make_input()
    inp.employees[0].daily_hours = 8.4
    res = generate(inp)
    assert not res.publishable
    assert any(i.code == "CONTRACT_DAILY_HOURS" for i in res.issues)


def test_rule_transition_uses_strictest_in_week():  # 44h -> 42h no meio da semana
    rules = [
        {"id": "dsr1", "rule_type": "MIN_REST_DAYS_PER_WEEK", "params": {"days": 1},
         "effective_from": "2026-01-01", "effective_to": "2026-12-15"},
        {"id": "dsr2", "rule_type": "MIN_REST_DAYS_PER_WEEK", "params": {"days": 2},
         "effective_from": "2026-12-16"},
    ]
    inp = make_input(start="2026-12-14", weeks=1, rules=rules, coverage=[])
    res = generate(inp)
    g = grid(res)
    for e in inp.employees:
        assert sum(g[(e.id, d)] == DayType.REST for d in inp.period_days()) >= 2


def test_rule_scope_employee_overrides_establishment():
    rules = BASE_RULES + [{"id": "dsr3-e0", "rule_type": "MIN_REST_DAYS_PER_WEEK", "params": {"days": 3},
                           "effective_from": "2026-01-01", "scope": {"employee_id": "e0"}}]
    inp = make_input(rules=rules, coverage=[{"position_id": "caixa", "min": 1}])
    res = generate(inp)
    g = grid(res)
    week = inp.period_days()[:7]
    assert sum(g[("e0", d)] == DayType.REST for d in week) >= 3


def test_coverage_min_per_day_and_weekday():  # [SCH-003] [SCH-004]
    cov = [{"position_id": "caixa", "min": 2}, {"position_id": "caixa", "min": 3, "weekdays": [5]}]
    inp = make_input(n_emps=5, coverage=cov)
    res = generate(inp)
    g = grid(res)
    for d in inp.period_days():
        n = sum(g[(e.id, d)] == DayType.WORK for e in inp.employees)
        assert n >= (3 if d.weekday() == 5 else 2)


def test_coverage_max_is_respected():
    inp = make_input(n_emps=5, coverage=[{"position_id": "caixa", "min": 1, "max": 3}])
    res = generate(inp)
    g = grid(res)
    for d in inp.period_days():
        assert sum(g[(e.id, d)] == DayType.WORK for e in inp.employees) <= 3


def test_absence_is_never_work():  # [SCH-006]
    inp = make_input(n_emps=5)
    inp.employees[0].absences = [Absence(start=date(2027, 2, 3), end=date(2027, 2, 9), type="VACATION")]
    res = generate(inp)
    for a in res.assignments:
        if a.employee_id == "e0" and date(2027, 2, 3) <= a.date <= date(2027, 2, 9):
            assert a.type == DayType.ABSENCE
            assert a.absence_type == "VACATION"


def test_off_contract_days_are_not_scheduled():
    inp = make_input(n_emps=5)
    inp.employees[0].contract_start = date(2027, 2, 8)
    res = generate(inp)
    g = grid(res)
    assert all(g[("e0", d)] == DayType.OFF_CONTRACT for d in inp.period_days()[:7])


def test_infeasible_reports_coverage_gap():  # [SCH-007]
    # 2 pessoas, 2 folgas/semana cada, mas exigência de 2 pessoas todos os dias
    inp = make_input(n_emps=2, coverage=[{"position_id": "caixa", "min": 2}])
    res = generate(inp)
    assert res.status == SolveStatus.INFEASIBLE
    assert not res.publishable
    gaps = [i for i in res.issues if i.code == "COVERAGE_GAP_UNDER"]
    assert gaps, "deve explicar onde falta cobertura"
    assert all(i.position_id == "caixa" for i in gaps)


def test_impossible_coverage_detected_before_solving():
    inp = make_input(n_emps=2, coverage=[{"position_id": "caixa", "min": 3}])
    res = generate(inp)
    assert res.status == SolveStatus.INFEASIBLE
    assert any(i.code == "COVERAGE_IMPOSSIBLE" for i in res.issues)


def test_unmet_preference_is_warning_not_error():  # [SCH-008]
    # todos preferem folgar sábado, mas a loja precisa de 3 de 4 no sábado
    cov = [{"position_id": "caixa", "min": 1}, {"position_id": "caixa", "min": 3, "weekdays": [5]}]
    inp = make_input(n_emps=4, coverage=cov)
    for e in inp.employees:
        e.preferences.rest_weekdays = [5]
    res = generate(inp)
    assert res.publishable
    prefs = [i for i in res.issues if i.code == "PREFERENCE_UNMET"]
    assert prefs and all(i.severity == "WARNING" for i in prefs)


def test_preference_honored_when_possible():
    inp = make_input(n_emps=5)
    inp.employees[0].preferences.rest_weekdays = [6]
    res = generate(inp)
    g = grid(res)
    assert all(g[("e0", d)] == DayType.REST for d in inp.period_days() if d.weekday() == 6)


def test_history_consecutive_days_carry_over():  # [SCH-001] período não reinicia contagem
    # e0 trabalhou 6 dias seguidos antes do período: o 1º dia precisa ser folga
    start = date(2027, 2, 1)
    hist = [{"employee_id": "e0", "date": (start - timedelta(days=i)).isoformat(), "type": "WORK"}
            for i in range(1, 7)]
    hist.append({"employee_id": "e0", "date": (start - timedelta(days=7)).isoformat(), "type": "REST"})
    inp = make_input(n_emps=5, history=hist)
    res = generate(inp)
    assert grid(res)[("e0", start)] == DayType.REST


def test_history_sunday_rotation_carry_over():
    # e0 trabalhou os 2 domingos anteriores: o 1º domingo do período precisa ser folga
    start = date(2027, 2, 1)
    hist = []
    for i in range(1, 22):
        d = start - timedelta(days=i)
        hist.append({"employee_id": "e0", "date": d.isoformat(),
                     "type": "WORK" if d.weekday() in (6, 0, 1, 2) else "REST"})
    inp = make_input(n_emps=5, history=hist)
    res = generate(inp)
    assert grid(res)[("e0", date(2027, 2, 7))] == DayType.REST


def test_sunday_rest_at_least_once_every_three():
    inp = make_input(n_emps=4, weeks=6, coverage=[{"position_id": "caixa", "min": 2}])
    res = generate(inp)
    g = grid(res)
    sundays = [d for d in inp.period_days() if d.weekday() == 6]
    for e in inp.employees:
        for i in range(len(sundays) - 2):
            assert any(g[(e.id, s)] != DayType.WORK for s in sundays[i:i + 3])


def test_missing_history_is_flagged_as_info():
    inp = make_input()
    res = generate(inp)
    info = [i for i in res.issues if i.code == "MISSING_HISTORY"]
    assert info and all(i.severity == "INFO" for i in info)


def test_stability_keeps_baseline_when_possible():
    inp = make_input(n_emps=5)
    first = generate(inp)
    baseline = [{"employee_id": a.employee_id, "date": a.date.isoformat(), "type": a.type.value}
                for a in first.assignments]
    inp2 = make_input(n_emps=5, baseline=baseline)
    second = generate(inp2)
    changed = sum(1 for a, b in zip(first.assignments, second.assignments) if a.type != b.type)
    assert changed == 0


# ---------------------------------------------------------------- validador independente


def _all(inp, t=DayType.WORK):
    return [Assignment(employee_id=e.id, date=d, type=t) for e in inp.employees for d in inp.period_days()]


def test_validator_catches_hand_edited_violations():
    inp = make_input(n_emps=2, coverage=[{"position_id": "caixa", "min": 1}])
    issues = validate(inp, _all(inp, DayType.WORK))
    codes = {i.code for i in errors(issues)}
    assert {"MIN_REST_PER_WEEK", "MAX_CONSECUTIVE_WORK_DAYS", "MAX_WEEKLY_HOURS"} <= codes


def test_validator_catches_missing_and_duplicate():
    inp = make_input(n_emps=2)
    a = _all(inp, DayType.REST)
    a.append(a[0])       # duplicado
    a = a[2:]            # remove dias
    codes = {i.code for i in errors(validate(inp, a))}
    assert "MISSING_ASSIGNMENT" in codes
    assert "COVERAGE_BELOW_MIN" in codes


def test_validator_catches_work_during_absence():  # [SCH-006] edição manual
    inp = make_input(n_emps=3, coverage=[])
    inp.employees[0].absences = [Absence(start=date(2027, 2, 2), end=date(2027, 2, 2))]
    a = [x if not (x.employee_id == "e0" and x.date == date(2027, 2, 2)) else
         Assignment(employee_id="e0", date=x.date, type=DayType.WORK) for x in generate(inp).assignments]
    assert "ABSENCE_CONFLICT" in {i.code for i in errors(validate(inp, a))}


def test_validator_catches_sunday_violation():
    inp = make_input(n_emps=1, weeks=3, coverage=[])
    a = []
    for d in inp.period_days():
        t = DayType.WORK if d.weekday() in (6, 0, 1, 2, 3) else DayType.REST
        a.append(Assignment(employee_id="e0", date=d, type=t))
    assert "SUNDAY_REST_FREQUENCY" in {i.code for i in errors(validate(inp, a))}


# ---------------------------------------------------------------- entrada


def test_invalid_rule_params_rejected():
    with pytest.raises(ValueError):
        make_input(rules=[{"id": "x", "rule_type": "MAX_WEEKLY_HOURS", "params": {},
                           "effective_from": "2026-01-01"}])


def test_history_inside_period_rejected():
    with pytest.raises(ValueError):
        make_input(history=[{"employee_id": "e0", "date": "2027-02-02", "type": "WORK"}])


def test_result_is_json_serializable():
    res = generate(make_input())
    json.loads(res.model_dump_json())


# ---------------------------------------------------------------- folga fixa e dias sem folga


def test_fixed_rest_for_employee_is_always_rest():
    inp = make_input(n_emps=5, rest_day_rules=[{"kind": "FIXED_REST", "weekdays": [0], "employee_id": "e1"}])
    res = generate(inp)
    assert res.publishable
    g = grid(res)
    assert all(g[("e1", d)] == DayType.REST for d in inp.period_days() if d.weekday() == 0)


def test_no_rest_for_position_means_everyone_works():
    inp = make_input(n_emps=5, coverage=[{"position_id": "caixa", "min": 1}],
                     rest_day_rules=[{"kind": "NO_REST", "weekdays": [5], "position_id": "caixa"}])
    res = generate(inp)
    assert res.publishable
    g = grid(res)
    for d in inp.period_days():
        if d.weekday() == 5:
            assert all(g[(e.id, d)] == DayType.WORK for e in inp.employees)


def test_employee_rule_overrides_position_rule():
    rules = [{"kind": "NO_REST", "weekdays": [5], "position_id": "caixa"},
             {"kind": "FIXED_REST", "weekdays": [5], "employee_id": "e2"}]
    inp = make_input(n_emps=5, coverage=[{"position_id": "caixa", "min": 1}], rest_day_rules=rules)
    res = generate(inp)
    assert res.publishable
    g = grid(res)
    sat = [d for d in inp.period_days() if d.weekday() == 5]
    assert all(g[("e2", d)] == DayType.REST for d in sat)
    assert all(g[("e0", d)] == DayType.WORK for d in sat)


def test_too_many_no_rest_days_is_explained():
    inp = make_input(n_emps=3, coverage=[],
                     rest_day_rules=[{"kind": "NO_REST", "weekdays": [0, 1, 2, 3, 4, 5], "employee_id": "e0"}])
    res = generate(inp)
    assert not res.publishable
    assert any(i.code == "NO_REST_TOO_MANY" for i in res.issues)


def test_conflicting_rules_for_same_person_are_explained():
    rules = [{"kind": "NO_REST", "weekdays": [3], "employee_id": "e0"},
             {"kind": "FIXED_REST", "weekdays": [3], "employee_id": "e0"}]
    res = generate(make_input(n_emps=3, coverage=[], rest_day_rules=rules))
    assert any(i.code == "REST_DAY_CONFLICT" for i in res.issues)


def test_fixed_rest_vs_coverage_shows_gap():
    # todos os caixas com folga fixa no sábado, mas a loja exige 2 no sábado
    inp = make_input(n_emps=3, coverage=[{"position_id": "caixa", "min": 2, "weekdays": [5]}],
                     rest_day_rules=[{"kind": "FIXED_REST", "weekdays": [5], "position_id": "caixa"}])
    res = generate(inp)
    assert res.status == SolveStatus.INFEASIBLE
    assert any(i.code == "COVERAGE_GAP_UNDER" for i in res.issues)


def test_validator_flags_manual_edit_against_fixed_rest():
    inp = make_input(n_emps=3, coverage=[], rest_day_rules=[{"kind": "FIXED_REST", "weekdays": [0], "employee_id": "e0"}])
    a = [Assignment(employee_id=x.employee_id, date=x.date,
                    type=DayType.WORK if (x.employee_id == "e0" and x.date.weekday() == 0) else x.type)
         for x in generate(inp).assignments]
    assert "FIXED_REST_DAY" in {i.code for i in errors(validate(inp, a))}


def test_rest_day_rule_needs_exactly_one_target():
    with pytest.raises(ValueError):
        make_input(rest_day_rules=[{"kind": "NO_REST", "weekdays": [1]}])


# ---------------------------------------------------------------- feriados


def test_closed_holiday_nobody_works_and_it_is_not_counted_as_rest():
    inp = make_input(n_emps=4, coverage=[{"position_id": "caixa", "min": 2}],
                     holidays=[{"date": "2027-02-03", "name": "Feriado municipal", "closed": True}])
    res = generate(inp)
    assert res.publishable
    g = grid(res)
    assert all(g[(e.id, date(2027, 2, 3))] == DayType.HOLIDAY for e in inp.employees)
    week = inp.period_days()[:7]
    for e in inp.employees:  # as 2 folgas continuam garantidas fora do feriado
        assert sum(g[(e.id, d)] == DayType.REST for d in week) >= 2


def test_open_holiday_is_flagged_for_compensation():
    inp = make_input(n_emps=4, holidays=[{"date": "2027-02-03", "name": "Feriado X", "closed": False}])
    res = generate(inp)
    assert any(i.code == "WORK_ON_HOLIDAY" and i.severity == "INFO" for i in res.issues)


def test_validator_flags_work_on_closed_holiday():
    inp = make_input(n_emps=3, coverage=[], holidays=[{"date": "2027-02-03", "name": "F", "closed": True}])
    a = [Assignment(employee_id=x.employee_id, date=x.date, type=DayType.WORK if x.date == date(2027, 2, 3) else x.type)
         for x in generate(inp).assignments]
    assert "HOLIDAY_CONFLICT" in {i.code for i in errors(validate(inp, a))}


# ---------------------------------------------------------------- turnos

SHIFTS = [
    {"id": "manha", "name": "Manhã", "start": "06:00", "end": "14:20", "break_minutes": 60},
    {"id": "tarde", "name": "Tarde", "start": "14:00", "end": "22:20", "break_minutes": 60},
    {"id": "noite", "name": "Noite", "start": "22:00", "end": "06:00", "break_minutes": 60},
]
RULES_11H = BASE_RULES + [{"id": "inter", "rule_type": "MIN_REST_BETWEEN_SHIFTS", "params": {"hours": 11},
                           "effective_from": "2026-01-01"}]


def shift_input(n=6, weeks=2, coverage=None, **extra):
    inp = make_input(n_emps=n, weeks=weeks, rules=RULES_11H, shifts=SHIFTS,
                     coverage=coverage if coverage is not None else [
                         {"position_id": "caixa", "min": 1, "shift_id": "manha"},
                         {"position_id": "caixa", "min": 1, "shift_id": "tarde"},
                         {"position_id": "caixa", "min": 1, "shift_id": "noite"}], **extra)
    return inp


def shift_grid(res):
    return {(a.employee_id, a.date): a.shift_id for a in res.assignments}


def test_shift_math_night_and_midnight():
    from shiftflow_scheduler.models import Shift
    n = Shift(id="n", name="Noite", start="22:00", end="06:00", break_minutes=60)
    assert n.crosses_midnight and n.work_min == 420 and n.night_min == 420
    assert n.effective_min == 480  # 7h de relógio = 8h com hora noturna reduzida
    m = Shift(id="m", name="Manhã", start="06:00", end="14:20", break_minutes=60)
    assert not m.crosses_midnight and m.effective_min == 440


def test_every_work_day_gets_an_allowed_shift():
    inp = shift_input()
    res = generate(inp)
    assert res.publishable
    for a in res.assignments:
        assert (a.shift_id is not None) == (a.type == DayType.WORK)


def test_fixed_shift_employee_always_same_shift():
    inp = shift_input()
    inp.employees[0].allowed_shifts = ["manha"]
    res = generate(inp)
    sg = shift_grid(res)
    assert {sg[("e0", d)] for d in inp.period_days() if sg[("e0", d)]} == {"manha"}


def test_coverage_per_shift():
    cov = [{"position_id": "caixa", "min": 2, "shift_id": "manha"}, {"position_id": "caixa", "min": 1, "shift_id": "tarde"}]
    inp = make_input(n_emps=6, rules=RULES_11H, shifts=SHIFTS[:2], coverage=cov)
    res = generate(inp)
    assert res.publishable
    sg = shift_grid(res)
    for d in inp.period_days():
        assert sum(sg[(e.id, d)] == "manha" for e in inp.employees) >= 2
        assert sum(sg[(e.id, d)] == "tarde" for e in inp.employees) >= 1


def test_eleven_hours_between_shifts():
    inp = shift_input(n=7)
    res = generate(inp)
    assert res.publishable
    sg = shift_grid(res)
    days = inp.period_days()
    for e in inp.employees:
        for d0, d1 in zip(days, days[1:]):
            # noite (sai 6h) seguida de manhã (entra 6h) ou tarde (14h) no dia seguinte é proibido
            if sg[(e.id, d0)] == "noite":
                assert sg[(e.id, d1)] in (None, "noite")
            # tarde (sai 22h20) seguida de manhã (6h) dá só 7h40
            if sg[(e.id, d0)] == "tarde":
                assert sg[(e.id, d1)] != "manha"


def test_weekly_rest_has_35_hours_around_single_rest_day():
    inp = shift_input(n=7)
    res = generate(inp)
    g, sg = grid(res), shift_grid(res)
    days = inp.period_days()
    from shiftflow_scheduler.models import Shift
    S = {s["id"]: Shift(**s) for s in SHIFTS}
    for e in inp.employees:
        for i in range(1, len(days) - 1):
            a, mid, b = days[i - 1], days[i], days[i + 1]
            if g[(e.id, mid)] == DayType.REST and sg[(e.id, a)] and sg[(e.id, b)]:
                gap = 2 * 1440 + S[sg[(e.id, b)]].start_min - (S[sg[(e.id, a)]].start_min + S[sg[(e.id, a)]].span_min)
                assert gap >= 35 * 60


def test_history_night_shift_blocks_morning_on_first_day():
    start = date(2027, 2, 1)
    hist = [{"employee_id": "e0", "date": (start - timedelta(days=1)).isoformat(), "type": "WORK", "shift_id": "noite"}]
    inp = shift_input(history=hist)
    inp.employees[0].allowed_shifts = ["manha", "noite"]
    res = generate(inp)
    assert shift_grid(res)[("e0", start)] in (None, "noite")


def test_shift_too_long_with_night_reduction_is_blocked():
    long_night = [{"id": "noite", "name": "Noite longa", "start": "21:00", "end": "06:00", "break_minutes": 60}]
    inp = make_input(n_emps=3, rules=RULES_11H, shifts=long_night, coverage=[])
    res = generate(inp)
    assert any(i.code == "SHIFT_TOO_LONG" and i.severity == "ERROR" for i in res.issues)
    assert not res.publishable


def test_night_shift_counts_reduced_hours_in_weekly_limit():
    # 5 noites de 7h de relógio = 40h efetivas: cabe em 42h; com limite de 39h, só 4 noites
    rules = [r for r in RULES_11H if r["id"] != "h42"] + [
        {"id": "h39", "rule_type": "MAX_WEEKLY_HOURS", "params": {"hours": 39}, "effective_from": "2026-01-01"}]
    inp = make_input(n_emps=4, rules=rules, shifts=[SHIFTS[2]], coverage=[])
    res = generate(inp)
    sg = shift_grid(res)
    for e in inp.employees:
        assert sum(1 for d in inp.period_days()[:7] if sg[(e.id, d)] == "noite") <= 4


def test_shift_coverage_gap_is_explained_with_shift_name():
    cov = [{"position_id": "caixa", "min": 3, "shift_id": "noite"}]
    inp = make_input(n_emps=3, rules=RULES_11H, shifts=SHIFTS, coverage=cov)
    res = generate(inp)
    assert res.status == SolveStatus.INFEASIBLE
    assert any("turno Noite" in i.message for i in res.issues if i.code.startswith("COVERAGE_GAP"))


def test_validator_catches_manual_interjornada_violation():
    inp = shift_input(n=7)
    res = generate(inp)
    d0, d1 = inp.period_days()[0], inp.period_days()[1]
    edited = []
    for a in res.assignments:
        if a.employee_id == "e0" and a.date == d0:
            a = Assignment(employee_id="e0", date=d0, type=DayType.WORK, shift_id="tarde")
        elif a.employee_id == "e0" and a.date == d1:
            a = Assignment(employee_id="e0", date=d1, type=DayType.WORK, shift_id="manha")
        edited.append(a)
    assert "MIN_REST_BETWEEN_SHIFTS" in {i.code for i in errors(validate(inp, edited))}


def test_validator_catches_shift_not_allowed_and_missing():
    inp = shift_input()
    inp.employees[0].allowed_shifts = ["manha"]
    res = generate(inp)
    d0 = next(a.date for a in res.assignments if a.employee_id == "e0" and a.type == DayType.WORK)
    edited = [Assignment(employee_id=a.employee_id, date=a.date, type=a.type,
                         shift_id=("noite" if (a.employee_id == "e0" and a.date == d0) else a.shift_id))
              for a in res.assignments]
    edited = [Assignment(employee_id=a.employee_id, date=a.date, type=a.type,
                         shift_id=(None if (a.employee_id == "e1" and a.type == DayType.WORK) else a.shift_id))
              for a in edited]
    codes = {i.code for i in errors(validate(inp, edited))}
    assert {"SHIFT_NOT_ALLOWED", "SHIFT_MISSING"} <= codes


def test_fewer_shift_changes_than_random():
    inp = shift_input(n=7, weeks=2)
    res = generate(inp)
    sg = shift_grid(res)
    days = inp.period_days()
    changes = sum(1 for e in inp.employees for a, b in zip(days, days[1:])
                  if sg[(e.id, a)] and sg[(e.id, b)] and sg[(e.id, a)] != sg[(e.id, b)])
    worked_pairs = sum(1 for e in inp.employees for a, b in zip(days, days[1:]) if sg[(e.id, a)] and sg[(e.id, b)])
    assert changes <= worked_pairs * 0.25


def test_unknown_shift_in_input_rejected():
    with pytest.raises(ValueError):
        make_input(shifts=SHIFTS, employees=[{"id": "e0", "name": "A", "position_id": "caixa", "allowed_shifts": ["xx"]}])


# ---------------------------------------------------------------- jornada da pessoa, siglas e trabalho híbrido

OFFICE = [
    {"id": "m1", "abbr": "M1", "name": "Manhã 1", "start": "09:00", "end": "18:00", "break_minutes": 60},
    {"id": "m2", "abbr": "M2", "name": "Manhã 2", "start": "10:00", "end": "19:00", "break_minutes": 60},
    {"id": "r6", "abbr": "R6", "name": "Reduzido 6h", "start": "09:00", "end": "15:15", "break_minutes": 15},
    {"id": "ho", "abbr": "HO", "name": "Home office", "start": "09:00", "end": "18:00", "break_minutes": 60, "remote": True},
]


def test_reduced_hours_contract_only_gets_short_shift():
    inp = make_input(n_emps=4, rules=RULES_11H, shifts=OFFICE, coverage=[{"position_id": "caixa", "min": 1}])
    inp.employees[0].daily_hours = 6  # mãe com jornada reduzida
    res = generate(inp)
    assert res.publishable
    sg = shift_grid(res)
    assert {sg[("e0", d)] for d in inp.period_days() if sg[("e0", d)]} == {"r6"}
    assert any(i.code == "SHIFT_ABOVE_CONTRACT" for i in res.issues)


def test_contract_with_no_fitting_shift_is_explained():
    inp = make_input(n_emps=3, rules=RULES_11H, shifts=OFFICE[:2], coverage=[])
    inp.employees[0].daily_hours = 6
    res = generate(inp)
    assert any(i.code == "SHIFT_ABOVE_CONTRACT" and i.severity == "ERROR" for i in res.issues)
    assert all(a.type != DayType.WORK for a in res.assignments if a.employee_id == "e0")


def test_intern_personal_weekly_limit_30h():
    rules = RULES_11H + [
        {"id": "est-d", "rule_type": "MAX_DAILY_HOURS", "params": {"hours": 6}, "effective_from": "2026-01-01", "scope": {"employee_id": "e0"}},
        {"id": "est-w", "rule_type": "MAX_WEEKLY_HOURS", "params": {"hours": 30}, "effective_from": "2026-01-01", "scope": {"employee_id": "e0"}},
    ]
    inp = make_input(n_emps=4, rules=rules, shifts=OFFICE, coverage=[{"position_id": "caixa", "min": 1}])
    inp.employees[0].daily_hours = 6
    res = generate(inp)
    assert res.publishable
    sg = shift_grid(res)
    from shiftflow_scheduler.models import Shift
    S = {s["id"]: Shift(**s) for s in OFFICE}
    week = inp.period_days()[:7]
    assert sum(S[sg[("e0", d)]].effective_min for d in week if sg[("e0", d)]) <= 30 * 60


def test_remote_does_not_count_for_onsite_coverage():
    # 3 pessoas, todas poderiam ficar em casa, mas a loja precisa de 2 presenciais todo dia
    inp = make_input(n_emps=4, rules=RULES_11H, shifts=[OFFICE[0], OFFICE[3]], coverage=[{"position_id": "caixa", "min": 2}])
    res = generate(inp)
    assert res.publishable
    sg = shift_grid(res)
    for d in inp.period_days():
        assert sum(1 for e in inp.employees if sg[(e.id, d)] == "m1") >= 2


def test_hybrid_min_and_max_remote_days():
    inp = make_input(n_emps=4, rules=RULES_11H, shifts=[OFFICE[0], OFFICE[3]], coverage=[{"position_id": "caixa", "min": 1}])
    inp.employees[0].remote_days_min = 2
    inp.employees[0].remote_days_max = 2
    inp.employees[1].remote_days_max = 0
    res = generate(inp)
    assert res.publishable
    sg = shift_grid(res)
    for w in range(2):
        week = inp.period_days()[7 * w: 7 * w + 7]
        assert sum(sg[("e0", d)] == "ho" for d in week) == 2
        assert sum(sg[("e1", d)] == "ho" for d in week) == 0


def test_validator_flags_too_many_remote_days():
    inp = make_input(n_emps=3, rules=RULES_11H, shifts=[OFFICE[0], OFFICE[3]], coverage=[])
    inp.employees[0].remote_days_max = 1
    res = generate(inp)
    edited = [Assignment(employee_id=a.employee_id, date=a.date, type=a.type,
                         shift_id=("ho" if a.employee_id == "e0" and a.type == DayType.WORK else a.shift_id))
              for a in res.assignments]
    assert "REMOTE_DAYS_ABOVE_MAX" in {i.code for i in errors(validate(inp, edited))}


def test_invalid_remote_range_rejected():
    with pytest.raises(ValueError):
        make_input(employees=[{"id": "e0", "name": "A", "position_id": "caixa", "remote_days_min": 3, "remote_days_max": 1}])


# ---------------------------------------------------------------- regimes e folga em excesso


def test_regime_5x2_sets_five_work_days():
    inp = make_input(n_emps=6, coverage=[{"position_id": "caixa", "min": 1}],
                     employees=[{"id": f"e{i}", "name": f"P{i}", "position_id": "caixa", "regime": "5x2",
                                 "work_days_per_week": 3} for i in range(6)])
    assert all(e.work_days_per_week == 5 for e in inp.employees)
    res = generate(inp)
    g = grid(res)
    for e in inp.employees:
        assert sum(g[(e.id, d)] == DayType.WORK for d in inp.period_days()[:7]) == 5


def test_6x1_after_ec141_warns_and_gives_two_rests():
    inp = make_input(n_emps=5, start="2027-02-01", coverage=[{"position_id": "caixa", "min": 1}],
                     employees=[{"id": f"e{i}", "name": f"P{i}", "position_id": "caixa", "regime": "6x1"} for i in range(5)])
    res = generate(inp)
    assert res.publishable
    assert any(i.code == "REGIME_6X1_LAW" for i in res.issues)
    g = grid(res)
    for e in inp.employees:
        assert sum(g[(e.id, d)] == DayType.REST for d in inp.period_days()[:7]) >= 2


def test_6x1_before_ec141_works_six_days():
    rules = [{"id": "dsr1", "rule_type": "MIN_REST_DAYS_PER_WEEK", "params": {"days": 1}, "effective_from": "2026-01-01"},
             {"id": "h44", "rule_type": "MAX_WEEKLY_HOURS", "params": {"hours": 48}, "effective_from": "2026-01-01"}]
    inp = make_input(n_emps=4, start="2026-11-02", rules=rules, coverage=[{"position_id": "caixa", "min": 1}],
                     employees=[{"id": f"e{i}", "name": f"P{i}", "position_id": "caixa", "regime": "6x1"} for i in range(4)])
    res = generate(inp)
    g = grid(res)
    assert not any(i.code == "REGIME_6X1_LAW" for i in res.issues)
    for e in inp.employees:
        assert sum(g[(e.id, d)] == DayType.WORK for d in inp.period_days()[:7]) == 6


def test_12x36_alternates_with_12h_shift():
    shifts = [{"id": "d12", "abbr": "D", "name": "Diurno 12h", "start": "07:00", "end": "19:00", "break_minutes": 60},
              {"id": "n12", "abbr": "N", "name": "Noturno 12h", "start": "19:00", "end": "07:00", "break_minutes": 60}]
    emps = [{"id": f"e{i}", "name": f"P{i}", "position_id": "vig", "regime": "12x36", "daily_hours": 12} for i in range(4)]
    cov = [{"position_id": "vig", "min": 1, "shift_id": "d12"}, {"position_id": "vig", "min": 1, "shift_id": "n12"}]
    inp = make_input(rules=RULES_11H, shifts=shifts, coverage=cov, employees=emps, weeks=2)
    res = generate(inp)
    assert res.publishable, [i.message for i in res.issues if i.severity == "ERROR"]
    g = grid(res)
    days = inp.period_days()
    for e in inp.employees:
        for a, b in zip(days, days[1:]):
            assert (g[(e.id, a)] == DayType.WORK) != (g[(e.id, b)] == DayType.WORK)


def test_12x36_pattern_violation_is_caught():
    shifts = [{"id": "d12", "abbr": "D", "name": "Diurno 12h", "start": "07:00", "end": "19:00", "break_minutes": 60}]
    emps = [{"id": "e0", "name": "Vigia", "position_id": "vig", "regime": "12x36", "daily_hours": 12}]
    inp = make_input(rules=RULES_11H, shifts=shifts, coverage=[], employees=emps)
    d = inp.period_days()
    a = [Assignment(employee_id="e0", date=x, type=DayType.WORK, shift_id="d12") for x in d]
    assert "TWELVE36_PATTERN" in {i.code for i in errors(validate(inp, a))}


def test_excess_rest_is_explained_by_coverage_max():
    # 6 caixas, mas máximo de 2 por dia: sobram folgas e o motivo é o máximo
    inp = make_input(n_emps=6, coverage=[{"position_id": "caixa", "min": 1, "max": 2}],
                     employees=[{"id": f"e{i}", "name": f"P{i}", "position_id": "caixa", "regime": "5x2"} for i in range(6)])
    res = generate(inp)
    ex = [i for i in res.issues if i.code == "EXCESS_REST"]
    assert ex and all(i.severity == "WARNING" for i in ex)
    assert any("máximo de pessoas de caixa" in i.message for i in ex)
    assert all(i.dates for i in ex)


# ---------------------------------------------------------------- divisão dos domingos de folga


def sunday_offs(inp, res):
    g = grid(res)
    sundays = [d for d in inp.period_days() if d.weekday() == 6]
    return {e.id: sum(g[(e.id, s)] == DayType.REST for s in sundays) for e in inp.employees}


def five_cashiers(policy, weeks=5, **extra):
    emps = [{"id": f"e{i}", "name": f"P{i}", "position_id": "caixa", "regime": "5x2",
             "preferences": {"rest_weekdays": [6] if i == 0 else []}, **extra.get("emp_extra", {}).get(i, {})}
            for i in range(5)]
    return make_input(weeks=weeks, employees=emps, sunday_policy=policy,
                      coverage=[{"position_id": "caixa", "min": 2}, {"position_id": "caixa", "min": 3, "weekdays": [6]}])


def test_equal_sundays_within_one():
    inp = five_cashiers("equal")
    res = generate(inp)
    assert res.publishable
    offs = sunday_offs(inp, res)
    assert max(offs.values()) - min(offs.values()) <= 1, offs
    assert not any(i.code == "SUNDAY_UNEVEN" for i in res.issues)


def test_rotate_compensates_previous_months():
    # e0 folgou 4 de 4 domingos antes; e1 nenhum: agora e1 deve folgar mais domingos que e0
    extra = {"emp_extra": {0: {"past_sundays_off": 4, "past_sundays_available": 4},
                           1: {"past_sundays_off": 0, "past_sundays_available": 4},
                           2: {"past_sundays_off": 2, "past_sundays_available": 4},
                           3: {"past_sundays_off": 2, "past_sundays_available": 4},
                           4: {"past_sundays_off": 2, "past_sundays_available": 4}}}
    inp = five_cashiers("rotate", weeks=4, **extra)
    res = generate(inp)
    assert res.publishable
    offs = sunday_offs(inp, res)
    assert offs["e1"] > offs["e0"], offs


def test_uneven_sundays_warned_when_coverage_forces_it():
    # só 2 pessoas e a loja precisa das 2 em quase todo domingo: impossível igualar com a folga fixa de uma
    emps = [{"id": "e0", "name": "A", "position_id": "caixa"}, {"id": "e1", "name": "B", "position_id": "caixa"},
            {"id": "e2", "name": "C", "position_id": "caixa"}]
    inp = make_input(weeks=4, employees=emps, sunday_policy="equal", rules=[r for r in BASE_RULES if r["id"] != "dom3"],
                     coverage=[{"position_id": "caixa", "min": 1}, {"position_id": "caixa", "min": 2, "weekdays": [6]}],
                     rest_day_rules=[{"kind": "FIXED_REST", "weekdays": [6], "employee_id": "e0"}])
    res = generate(inp)
    assert any(i.code == "SUNDAY_UNEVEN" for i in res.issues)
