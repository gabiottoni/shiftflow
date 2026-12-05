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

from shiftflow_scheduler import ScheduleInput, generate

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
                (result.status.value, result.publishable, result.algorithm_version,
                 Jsonb({**result.stats, "objective": result.objective}), gen_id),
            )
        log.info("geração %s: %s, publicável=%s", gen_id, result.status.value, result.publishable)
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
