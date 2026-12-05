"""Teste ponta a ponta: banco -> fila -> motor -> banco -> aprovação -> publicação.

Precisa de um Postgres com as migrations aplicadas (ver supabase/tests/run_local.sh):
    TEST_DATABASE_URL=postgresql:///shiftflow_test python -m pytest -q
"""

from __future__ import annotations

import json
import os
import uuid
from pathlib import Path

import psycopg
import pytest

from shiftflow_worker.snapshot import build_snapshot
from shiftflow_worker.worker import process_one

URL = os.environ.get("TEST_DATABASE_URL")
# motor conecta com o usuário de privilégio mínimo quando disponível
WORKER_URL = os.environ.get("TEST_WORKER_DATABASE_URL") or URL
pytestmark = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL não definido")

EXAMPLE = Path(__file__).parents[2] / "scheduler" / "examples" / "loja_centro.json"


def seed(conn, *, coverage_scale: int = 1) -> dict:
    ex = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    t, le, est = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    hr_user = uuid.uuid4()
    conn.execute("insert into auth.users (id) values (%s)", (hr_user,))
    conn.execute("insert into public.tenants (id, name) values (%s, 'Mercado Teste')", (t,))
    conn.execute("insert into public.tenant_memberships (tenant_id, user_id, role) values (%s, %s, 'hr_admin')",
                 (t, hr_user))
    conn.execute("insert into public.legal_entities (id, tenant_id, name) values (%s, %s, 'Mercado Ltda')", (le, t))
    conn.execute("""insert into public.establishments (id, tenant_id, legal_entity_id, name)
                    values (%s, %s, %s, 'Loja Centro')""", (est, t, le))

    positions = {}
    for code in sorted({e["position_id"] for e in ex["employees"]}):
        pid = uuid.uuid4()
        positions[code] = pid
        conn.execute("insert into public.job_positions (id, tenant_id, code, name) values (%s, %s, %s, %s)",
                     (pid, t, code, code.title()))

    emp_ids = {}
    for e in ex["employees"]:
        eid = uuid.uuid4()
        emp_ids[e["id"]] = eid
        conn.execute("""insert into public.employees (id, tenant_id, employee_code, full_name)
                        values (%s, %s, %s, %s)""", (eid, t, e["id"], e["name"]))
        conn.execute("""insert into public.employment_contracts
                          (tenant_id, employee_id, establishment_id, job_position_id, start_date,
                           daily_minutes, work_days_per_week)
                        values (%s, %s, %s, %s, %s, %s, %s)""",
                     (t, eid, est, positions[e["position_id"]], e["contract_start"],
                      int(e["daily_hours"] * 60), e["work_days_per_week"]))
        for a in e.get("absences", []):
            conn.execute("""insert into public.employee_absences (tenant_id, employee_id, type, start_date, end_date)
                            values (%s, %s, %s, %s, %s)""", (t, eid, a["type"], a["start"], a["end"]))
        wds = e.get("preferences", {}).get("rest_weekdays")
        if wds:
            conn.execute("""insert into public.employee_preferences (tenant_id, employee_id, rest_weekdays)
                            values (%s, %s, %s)""", (t, eid, wds))

    for c in ex["coverage"]:
        conn.execute("""insert into public.coverage_requirements
                          (tenant_id, establishment_id, job_position_id, min_staff, max_staff, weekdays)
                        values (%s, %s, %s, %s, %s, %s)""",
                     (t, est, positions[c["position_id"]], c.get("min", 0) * coverage_scale,
                      c.get("max"), c.get("weekdays", [])))

    for r in ex["rules"]:
        scope_est = est if r.get("scope", {}).get("establishment_id") else None
        conn.execute("""insert into public.rule_versions
                          (tenant_id, rule_type, params, effective_from, effective_to,
                           scope_establishment_id, source_ref, status, approved_at)
                        values (%s, %s, %s, %s, %s, %s, %s, 'APPROVED', now())""",
                     (t, r["rule_type"], json.dumps(r["params"]), r["effective_from"],
                      r.get("effective_to"), scope_est, r.get("source")))

    period = uuid.uuid4()
    conn.execute("""insert into public.schedule_periods (id, tenant_id, establishment_id, start_date, end_date)
                    values (%s, %s, %s, %s, %s)""", (period, t, est, ex["period_start"], ex["period_end"]))
    return {"tenant": t, "est": est, "period": period, "hr_user": hr_user, "emp_ids": emp_ids}


def as_user(conn, user_id):
    conn.execute("set role authenticated")
    conn.execute("select set_config('request.jwt.claim.sub', %s, false)", (str(user_id),))


def reset(conn):
    conn.execute("reset role")


@pytest.fixture
def conn():
    with psycopg.connect(URL, autocommit=True) as c:
        # isola os testes: deixa só gerações deste teste na fila
        c.execute("update public.schedule_generations set status = 'FAILED' where status = 'QUEUED'")
        yield c


@pytest.fixture
def wconn():
    with psycopg.connect(WORKER_URL, autocommit=True) as c:
        yield c


def test_full_flow_generate_approve_publish(conn, wconn):
    s = seed(conn)
    as_user(conn, s["hr_user"])
    gen_id = conn.execute("select public.request_generation(%s)", (s["period"],)).fetchone()[0]
    reset(conn)

    assert process_one(wconn, time_limit=20) == str(gen_id)

    status, publishable, snap, solver = conn.execute(
        "select status, publishable, input_snapshot, solver_status from public.schedule_generations where id = %s",
        (gen_id,)).fetchone()
    assert status == "DONE" and publishable is True and solver in ("OPTIMAL", "FEASIBLE")
    assert len(snap["employees"]) == 10 and len(snap["rules"]) == 7  # a regra de 40h (2027) não toca o período
    assert {e["regime"] for e in snap["employees"]} == {"5x2"}
    assert snap["sunday_policy"] == "equal"

    n = conn.execute("select count(*) from public.schedule_assignments where generation_id = %s",
                     (gen_id,)).fetchone()[0]
    assert n == 10 * 28

    # férias da Ana viraram ausência
    ana = s["emp_ids"]["e01"]
    types = {r[0] for r in conn.execute(
        """select type from public.schedule_assignments
           where generation_id = %s and employee_id = %s and work_date between '2026-12-28' and '2027-01-03'""",
        (gen_id, ana)).fetchall()}
    assert types == {"ABSENCE"}

    as_user(conn, s["hr_user"])
    conn.execute("select public.approve_generation(%s)", (gen_id,))
    version = conn.execute("select public.publish_generation(%s)", (gen_id,)).fetchone()[0]
    reset(conn)
    assert version == 1


def test_second_generation_keeps_published_baseline(conn, wconn):
    s = seed(conn)
    as_user(conn, s["hr_user"])
    g1 = conn.execute("select public.request_generation(%s)", (s["period"],)).fetchone()[0]
    reset(conn)
    process_one(wconn, time_limit=20)
    as_user(conn, s["hr_user"])
    conn.execute("select public.approve_generation(%s)", (g1,))
    conn.execute("select public.publish_generation(%s)", (g1,))
    g2 = conn.execute("select public.request_generation(%s)", (s["period"],)).fetchone()[0]
    reset(conn)
    process_one(wconn, time_limit=20)

    snap = conn.execute("select input_snapshot from public.schedule_generations where id = %s", (g2,)).fetchone()[0]
    assert len(snap["baseline"]) == 10 * 28
    # o período publicado é o mesmo, então não entra no histórico de domingos (só períodos anteriores)
    assert all(e.get("past_sundays_available", 0) == 0 for e in snap["employees"])
    changed = conn.execute(
        """select count(*) from public.schedule_assignments a
           join public.schedule_assignments b on b.employee_id = a.employee_id and b.work_date = a.work_date
           where a.generation_id = %s and b.generation_id = %s and a.type <> b.type""",
        (g1, g2)).fetchone()[0]
    assert changed == 0, "sem mudança nos dados, a nova geração deve repetir a publicada"


def test_infeasible_generation_is_done_but_not_publishable(conn, wconn):
    s = seed(conn, coverage_scale=3)  # exige o triplo de gente
    as_user(conn, s["hr_user"])
    gen_id = conn.execute("select public.request_generation(%s)", (s["period"],)).fetchone()[0]
    reset(conn)
    process_one(wconn, time_limit=20)

    status, publishable, solver = conn.execute(
        "select status, publishable, solver_status from public.schedule_generations where id = %s",
        (gen_id,)).fetchone()
    assert status == "DONE" and publishable is False and solver == "INFEASIBLE"
    errors = conn.execute(
        "select count(*) from public.validation_issues where generation_id = %s and severity = 'ERROR'",
        (gen_id,)).fetchone()[0]
    assert errors > 0

    as_user(conn, s["hr_user"])
    with pytest.raises(psycopg.errors.RaiseException):
        conn.execute("select public.approve_generation(%s)", (gen_id,))
    reset(conn)


def test_snapshot_is_frozen(conn, wconn):
    s = seed(conn)
    snap1 = build_snapshot(conn, str(s["period"]))
    as_user(conn, s["hr_user"])
    g = conn.execute("select public.request_generation(%s)", (s["period"],)).fetchone()[0]
    reset(conn)
    process_one(wconn, time_limit=20)
    # mudança posterior no cadastro não altera a geração já feita
    conn.execute("update public.employees set full_name = 'Nome Novo' where tenant_id = %s", (s["tenant"],))
    stored = conn.execute("select input_snapshot from public.schedule_generations where id = %s", (g,)).fetchone()[0]
    assert {e["name"] for e in stored["employees"]} == {e["name"] for e in snap1["employees"]}


def test_worker_role_cannot_touch_people_data(wconn):
    if WORKER_URL == URL:
        pytest.skip("sem usuário de motor separado")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        wconn.execute("update public.employees set full_name = 'x'")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        wconn.execute("select * from public.audit_logs")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        wconn.execute("delete from public.schedule_assignments")


def test_rest_day_rules_and_holidays_reach_the_engine(conn, wconn):
    s = seed(conn)
    ana = s["emp_ids"]["e01"]
    caixa = conn.execute("select id from public.job_positions where tenant_id = %s and code = 'caixa'",
                         (s["tenant"],)).fetchone()[0]
    bruno = s["emp_ids"]["e02"]
    conn.execute("""insert into public.rest_day_rules (tenant_id, establishment_id, kind, weekdays, employee_id)
                    values (%s, %s, 'FIXED_REST', '{0}', %s)""", (s["tenant"], s["est"], bruno))
    conn.execute("""insert into public.holidays (tenant_id, establishment_id, date, name, closed)
                    values (%s, %s, '2026-12-25', 'Natal', true), (%s, %s, '2027-01-01', 'Ano Novo', false)""",
                 (s["tenant"], s["est"], s["tenant"], s["est"]))
    as_user(conn, s["hr_user"])
    gen = conn.execute("select public.request_generation(%s)", (s["period"],)).fetchone()[0]
    reset(conn)
    process_one(wconn, time_limit=20)

    snap, status = conn.execute("select input_snapshot, solver_status from public.schedule_generations where id = %s",
                                (gen,)).fetchone()
    assert len(snap["holidays"]) == 2 and len(snap["rest_day_rules"]) == 1
    assert status in ("OPTIMAL", "FEASIBLE")
    natal = {r[0] for r in conn.execute(
        "select type from public.schedule_assignments where generation_id = %s and work_date = '2026-12-25'", (gen,))}
    assert natal == {"HOLIDAY"}
    bruno_mondays = {r[0] for r in conn.execute(
        """select type from public.schedule_assignments where generation_id = %s and employee_id = %s
           and extract(isodow from work_date) = 1""", (gen, bruno))}
    assert bruno_mondays == {"REST"}
    assert ana and caixa


def test_shifts_end_to_end_with_real_times(conn, wconn):
    s = seed(conn)
    t, est = s["tenant"], s["est"]
    manha = conn.execute("""insert into public.shift_templates (tenant_id, establishment_id, code, name, start_time, end_time, break_minutes)
                            values (%s, %s, 'manha', 'Manhã', '06:00', '14:20', 60) returning id""", (t, est)).fetchone()[0]
    conn.execute("update public.shift_templates set abbr = 'M1' where id = %s", (manha,))
    noite = conn.execute("""insert into public.shift_templates (tenant_id, establishment_id, code, name, start_time, end_time, break_minutes)
                            values (%s, %s, 'noite', 'Noite', '22:00', '06:00', 60) returning id""", (t, est)).fetchone()[0]
    conn.execute("""insert into public.rule_versions (tenant_id, rule_type, params, effective_from, status, approved_at)
                    values (%s, 'MIN_REST_BETWEEN_SHIFTS', '{"hours": 11}', '2000-01-01', 'APPROVED', now())""", (t,))
    fiscal = conn.execute("select id from public.job_positions where tenant_id = %s and code = 'fiscal'", (t,)).fetchone()[0]
    # Hugo (e08) fixo na noite; Íris (e09) só manhã
    conn.execute("insert into public.employee_allowed_shifts values (%s, %s, %s), (%s, %s, %s)",
                 (t, s["emp_ids"]["e08"], noite, t, s["emp_ids"]["e09"], manha))
    as_user(conn, s["hr_user"])
    gen = conn.execute("select public.request_generation(%s)", (s["period"],)).fetchone()[0]
    reset(conn)
    process_one(wconn, time_limit=30)

    status, solver, snap = conn.execute(
        "select status, solver_status, input_snapshot from public.schedule_generations where id = %s", (gen,)).fetchone()
    assert status == "DONE", conn.execute("select error_message from public.schedule_generations where id=%s", (gen,)).fetchone()
    assert len(snap["shifts"]) == 2 and snap["timezone"] == "America/Sao_Paulo"
    assert {x["abbr"] for x in snap["shifts"]} == {"M1", "NOIT"}
    rows = conn.execute(
        """select employee_id, work_date, type, shift_template_id, starts_at, ends_at
           from public.schedule_assignments where generation_id = %s""", (gen,)).fetchall()
    hugo = [r for r in rows if r[0] == s["emp_ids"]["e08"] and r[2] == "WORK"]
    assert hugo and all(r[3] == noite for r in hugo)
    # turno da noite termina no dia seguinte, no horário de Brasília (UTC-3)
    r = hugo[0]
    assert (r[5] - r[4]).total_seconds() == 8 * 3600
    assert r[4].utcoffset() is not None
    assert r[4].astimezone(__import__("zoneinfo").ZoneInfo("America/Sao_Paulo")).hour == 22
    assert r[5].astimezone(__import__("zoneinfo").ZoneInfo("America/Sao_Paulo")).date() > r[1]
    # sem turno em dia que não é de trabalho
    assert all(x[3] is None and x[4] is None for x in rows if x[2] != "WORK")
    assert fiscal


def test_next_period_gets_sunday_history(conn, wconn):
    s = seed(conn)
    conn.execute("update public.establishments set sunday_policy = 'rotate' where id = %s", (s["est"],))
    as_user(conn, s["hr_user"])
    g1 = conn.execute("select public.request_generation(%s)", (s["period"],)).fetchone()[0]
    reset(conn)
    process_one(wconn, time_limit=20)
    as_user(conn, s["hr_user"])
    conn.execute("select public.approve_generation(%s)", (g1,))
    conn.execute("select public.publish_generation(%s)", (g1,))
    reset(conn)
    p2 = uuid.uuid4()
    conn.execute("""insert into public.schedule_periods (id, tenant_id, establishment_id, start_date, end_date)
                    values (%s, %s, %s, '2027-01-11', '2027-02-07')""", (p2, s["tenant"], s["est"]))
    as_user(conn, s["hr_user"])
    g2 = conn.execute("select public.request_generation(%s)", (p2,)).fetchone()[0]
    reset(conn)
    process_one(wconn, time_limit=20)
    snap, status = conn.execute("select input_snapshot, status from public.schedule_generations where id = %s",
                                (g2,)).fetchone()
    assert status == "DONE" and snap["sunday_policy"] == "rotate"
    hist = [e for e in snap["employees"] if e.get("past_sundays_available")]
    assert len(hist) >= 8  # quem estava na escala anterior tem histórico de 4 domingos
    assert all(e["past_sundays_available"] <= 4 for e in hist)
    assert sum(e["past_sundays_off"] for e in hist) > 0


def _done_generation(conn, wconn, s):
    as_user(conn, s["hr_user"])
    g = conn.execute("select public.request_generation(%s)", (s["period"],)).fetchone()[0]
    reset(conn)
    process_one(wconn, time_limit=20)
    return g


def test_manual_edit_creates_new_validated_version(conn, wconn):
    s = seed(conn)
    g1 = _done_generation(conn, wconn, s)
    ana = s["emp_ids"]["e01"]
    # troca: Ana trabalha num dia em que folgava, e folga num dia em que trabalhava
    rows = conn.execute("""select work_date, type from public.schedule_assignments
                           where generation_id = %s and employee_id = %s and type in ('WORK','REST')
                           order by work_date""", (g1, ana)).fetchall()
    rest_day = next(r[0] for r in rows if r[1] == "REST")
    work_day = next(r[0] for r in rows if r[1] == "WORK")
    changes = [{"employee_id": str(ana), "date": rest_day.isoformat(), "type": "WORK", "shift_template_id": None},
               {"employee_id": str(ana), "date": work_day.isoformat(), "type": "REST", "shift_template_id": None}]
    as_user(conn, s["hr_user"])
    g2 = conn.execute("select public.request_manual_generation(%s, %s)", (g1, json.dumps(changes))).fetchone()[0]
    reset(conn)
    process_one(wconn, time_limit=20)

    status, solver, number, src = conn.execute(
        "select status, solver_status, number, source from public.schedule_generations where id = %s", (g2,)).fetchone()
    assert status == "DONE" and solver == "MANUAL" and number == 2 and src == "manual"
    new = dict(conn.execute("""select work_date, type from public.schedule_assignments
                               where generation_id = %s and employee_id = %s""", (g2, ana)).fetchall())
    assert new[rest_day] == "WORK" and new[work_day] == "REST"
    # a versão original continua intacta
    old = dict(conn.execute("""select work_date, type from public.schedule_assignments
                               where generation_id = %s and employee_id = %s""", (g1, ana)).fetchall())
    assert old[rest_day] == "REST" and old[work_day] == "WORK"
    codes = {r[0] for r in conn.execute("select code from public.validation_issues where generation_id = %s", (g2,))}
    assert "MANUAL_EDIT" in codes


def test_manual_edit_breaking_rules_is_not_publishable(conn, wconn):
    s = seed(conn)
    g1 = _done_generation(conn, wconn, s)
    hugo = s["emp_ids"]["e08"]
    days = [r[0] for r in conn.execute("""select work_date from public.schedule_assignments
                                          where generation_id = %s and employee_id = %s and type in ('WORK','REST')
                                          order by work_date limit 14""", (g1, hugo))]
    changes = [{"employee_id": str(hugo), "date": d.isoformat(), "type": "WORK"} for d in days]  # 14 dias seguidos
    as_user(conn, s["hr_user"])
    g2 = conn.execute("select public.request_manual_generation(%s, %s)", (g1, json.dumps(changes))).fetchone()[0]
    reset(conn)
    process_one(wconn, time_limit=20)
    publishable = conn.execute("select publishable from public.schedule_generations where id = %s", (g2,)).fetchone()[0]
    assert publishable is False
    codes = {r[0] for r in conn.execute(
        "select code from public.validation_issues where generation_id = %s and severity = 'ERROR'", (g2,))}
    assert "MAX_CONSECUTIVE_WORK_DAYS" in codes
    as_user(conn, s["hr_user"])
    with pytest.raises(psycopg.errors.RaiseException):
        conn.execute("select public.approve_generation(%s)", (g2,))
    reset(conn)


def test_manual_edit_rejects_bad_input_and_other_tenants(conn, wconn):
    s = seed(conn)
    g1 = _done_generation(conn, wconn, s)
    as_user(conn, s["hr_user"])
    with pytest.raises(psycopg.errors.RaiseException):
        conn.execute("select public.request_manual_generation(%s, %s)",
                     (g1, json.dumps([{"employee_id": str(uuid.uuid4()), "date": "2026-12-20", "type": "WORK"}])))
    with pytest.raises(psycopg.errors.RaiseException):
        conn.execute("select public.request_manual_generation(%s, %s)",
                     (g1, json.dumps([{"employee_id": str(s["emp_ids"]["e01"]), "date": "2030-01-01", "type": "WORK"}])))
    reset(conn)
    other = seed(conn)
    as_user(conn, other["hr_user"])
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        conn.execute("select public.request_manual_generation(%s, %s)",
                     (g1, json.dumps([{"employee_id": str(s["emp_ids"]["e01"]), "date": "2026-12-20", "type": "REST"}])))
    reset(conn)
