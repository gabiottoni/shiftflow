"""Worker: processa a fila de gerações de escala.

Conecta direto no Postgres do Supabase com um usuário de serviço (ignora RLS),
por isso roda só no servidor, nunca no navegador.

Uso:
    DATABASE_URL=postgresql://... python -m shiftflow_worker.worker          # loop contínuo
    DATABASE_URL=postgresql://... python -m shiftflow_worker.worker --once   # processa 1 e sai
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import sys
import time
import traceback
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import psycopg
from psycopg.types.json import Jsonb

from shiftflow_scheduler import ALGORITHM_VERSION, ScheduleInput, generate, validate
from shiftflow_scheduler.models import Assignment, DayType

from .snapshot import build_snapshot

log = logging.getLogger("shiftflow.worker")


def _hash(snapshot: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()


def process_one(conn: psycopg.Connection, time_limit: float = 60.0) -> str | None:
    """Pega uma geração da fila e processa. Retorna o id ou None se a fila estiver vazia."""
    with conn.transaction():
        row = conn.execute("select id, tenant_id, period_id from public.claim_next_generation()").fetchone()
    if not row or row[0] is None:
        return None
    gen_id, tenant_id, period_id = row
    log.info("geração %s: iniciando", gen_id)

    try:
        source, base_id, changes = conn.execute(
            "select source, base_generation_id, manual_changes from public.schedule_generations where id = %s",
            (gen_id,)).fetchone()
        if source == "manual":
            snapshot, inp, result = _manual(conn, tenant_id, base_id, changes, time_limit)
            with conn.transaction():
                conn.execute(
                    "update public.schedule_generations set input_snapshot = %s, input_hash = %s where id = %s",
                    (Jsonb(snapshot), _hash(snapshot), gen_id),
                )
        else:
            with conn.transaction():
                snapshot = build_snapshot(conn, str(period_id))
                conn.execute(
                    "update public.schedule_generations set input_snapshot = %s, input_hash = %s where id = %s",
                    (Jsonb(snapshot), _hash(snapshot), gen_id),
                )
            engine_input = {k: v for k, v in snapshot.items() if k != "timezone"}
            inp = ScheduleInput.model_validate({**engine_input, "time_limit_seconds": time_limit})
            result = generate(inp)

        with conn.transaction():
            pos = dict(conn.execute("select code, id from public.job_positions where tenant_id = %s",
                                    (tenant_id,)).fetchall())
            est_id = snapshot["establishment_id"]
            shift_ids = dict(conn.execute(
                "select code, id from public.shift_templates where tenant_id = %s and establishment_id = %s",
                (tenant_id, est_id)).fetchall())
            shifts = {sh.id: sh for sh in inp.shifts}
            tz = ZoneInfo(snapshot.get("timezone") or "America/Sao_Paulo")

            def times(a):
                """Início e fim reais (timestamptz) no fuso da unidade; o fim pode cair no dia seguinte."""
                sh = shifts.get(a.shift_id) if a.shift_id else None
                if not sh:
                    return None, None
                h, m = map(int, sh.start.split(":"))
                st = datetime(a.date.year, a.date.month, a.date.day, h, m, tzinfo=tz)
                return st, st + timedelta(minutes=sh.span_min)

            emp_ids = {e["id"] for e in snapshot["employees"]}
            rule_ids = {r["id"] for r in snapshot["rules"]}

            with conn.cursor() as cur:
                cur.executemany(
                    """insert into public.schedule_assignments
                         (tenant_id, generation_id, employee_id, work_date, type, absence_type,
                          shift_template_id, starts_at, ends_at)
                       values (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                    [(tenant_id, gen_id, a.employee_id, a.date, a.type.value, a.absence_type,
                      shift_ids.get(a.shift_id) if a.shift_id else None, *times(a))
                     for a in result.assignments],
                )
                cur.executemany(
                    """insert into public.validation_issues
                         (tenant_id, generation_id, code, severity, message, employee_id,
                          job_position_id, dates, rule_version_id)
                       values (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                    [(tenant_id, gen_id, i.code, i.severity, i.message,
                      i.employee_id if i.employee_id in emp_ids else None,
                      pos.get(i.position_id), i.dates,
                      i.rule_version_id if i.rule_version_id in rule_ids else None)
                     for i in result.issues],
                )
            conn.execute(
                """update public.schedule_generations
                   set status = 'DONE', solver_status = %s, publishable = %s,
                       algorithm_version = %s, stats = %s, finished_at = now()
                   where id = %s""",
                (getattr(result.status, "value", result.status), result.publishable, result.algorithm_version,
                 Jsonb({**result.stats, "objective": result.objective}), gen_id),
            )
        log.info("geração %s: %s, publicável=%s", gen_id, getattr(result.status, "value", result.status),
                 result.publishable)
    except Exception as exc:  # registra a falha sem derrubar o worker
        log.error("geração %s falhou: %s", gen_id, exc)
        conn.rollback()
        with conn.transaction():
            conn.execute(
                """update public.schedule_generations
                   set status = 'FAILED', error_message = %s, finished_at = now() where id = %s""",
                (f"{type(exc).__name__}: {exc}"[:2000], gen_id),
            )
        log.debug(traceback.format_exc())
    return str(gen_id)


class _ManualResult:
    """Resultado de uma versão editada à mão: só o validador roda."""

    def __init__(self, assignments, issues, changes_count):
        self.assignments = assignments
        self.issues = issues
        self.status = "MANUAL"
        self.publishable = not any(i.severity == "ERROR" for i in issues)
        self.algorithm_version = f"{ALGORITHM_VERSION}+manual"
        self.stats = {"manual_changes": changes_count}
        self.objective = None


def _manual(conn: psycopg.Connection, tenant_id, base_id, changes: list[dict], time_limit: float):
    """Aplica as alterações do RH sobre a versão base e valida, usando o snapshot congelado da base."""
    snapshot = conn.execute("select input_snapshot from public.schedule_generations where id = %s",
                            (base_id,)).fetchone()[0]
    engine_input = {k: v for k, v in snapshot.items() if k != "timezone"}
    inp = ScheduleInput.model_validate({**engine_input, "time_limit_seconds": time_limit})
    est_id = snapshot["establishment_id"]
    code_of = {str(i): c for c, i in conn.execute(
        "select code, id from public.shift_templates where tenant_id = %s and establishment_id = %s",
        (tenant_id, est_id)).fetchall()}
    rows = conn.execute(
        """select a.employee_id, a.work_date, a.type, a.absence_type, st.code
           from public.schedule_assignments a left join public.shift_templates st on st.id = a.shift_template_id
           where a.generation_id = %s""", (base_id,)).fetchall()
    current = {(str(r[0]), r[1].isoformat()): Assignment(
        employee_id=str(r[0]), date=r[1], type=DayType(r[2]), absence_type=r[3], shift_id=r[4]) for r in rows}

    from shiftflow_scheduler.models import Issue
    notes = []
    applied = 0
    for ch in changes:
        key = (ch["employee_id"], ch["date"])
        a = current.get(key)
        if a is None:
            notes.append(Issue(code="MANUAL_UNKNOWN_DAY", severity="WARNING",
                               message=f"Alteração ignorada: pessoa ou dia fora desta escala ({ch['date']}).",
                               employee_id=ch["employee_id"]))
            continue
        if a.type not in (DayType.WORK, DayType.REST):
            notes.append(Issue(code="MANUAL_LOCKED_DAY", severity="WARNING",
                               message=f"Alteração ignorada em {a.date.strftime('%d/%m')}: o dia é ausência, "
                                       f"feriado ou fora do contrato. Mude isso no cadastro.",
                               employee_id=a.employee_id, dates=[a.date]))
            continue
        sid = ch.get("shift_template_id")
        current[key] = Assignment(employee_id=a.employee_id, date=a.date, type=DayType(ch["type"]),
                                  shift_id=code_of.get(str(sid)) if (sid and ch["type"] == "WORK") else None)
        applied += 1

    assignments = sorted(current.values(), key=lambda x: (x.employee_id, x.date))
    issues = notes + validate(inp, assignments)
    issues.insert(0, Issue(code="MANUAL_EDIT", severity="INFO",
                           message=f"Versão editada à mão: {applied} alteração(ões) sobre a versão anterior, "
                                   f"conferidas pelo validador."))
    return snapshot, inp, _ManualResult(assignments, issues, applied)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true", help="processa no máximo uma geração e sai")
    ap.add_argument("--poll", type=float, default=3.0, help="segundos entre consultas à fila")
    ap.add_argument("--time-limit", type=float, default=60.0)
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    url = os.environ.get("DATABASE_URL")
    if not url:
        print("Defina DATABASE_URL", file=sys.stderr)
        return 2
    with psycopg.connect(url, autocommit=True) as conn:
        while True:
            done = process_one(conn, args.time_limit)
            if args.once:
                return 0
            if done is None:
                time.sleep(args.poll)


if __name__ == "__main__":
    sys.exit(main())
