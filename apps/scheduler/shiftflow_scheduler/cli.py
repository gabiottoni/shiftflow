"""Linha de comando: gera a escala a partir de um JSON e imprime a tabela.

Uso:
    python -m shiftflow_scheduler.cli examples/loja_centro.json [-o resultado.json]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .models import DayType, ScheduleInput
from .solver import generate

SYMBOL = {DayType.WORK: "T", DayType.REST: "F", DayType.ABSENCE: "A", DayType.OFF_CONTRACT: "-", DayType.HOLIDAY: "H"}
WEEKDAY = "STQQSSD"  # seg..dom


def render_table(inp: ScheduleInput, result) -> str:
    days = inp.period_days()
    grid = {(a.employee_id, a.date): a.type for a in result.assignments}
    name_w = max(len(e.name) for e in inp.employees) + 2
    lines = [" " * name_w + " ".join(WEEKDAY[d.weekday()] for d in days),
             " " * name_w + " ".join(str(d.day % 10) for d in days)]
    for e in sorted(inp.employees, key=lambda e: (e.position_id, e.name)):
        row = " ".join(SYMBOL.get(grid.get((e.id, d)), "?") for d in days)
        lines.append(f"{e.name:<{name_w}}{row}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Gera escala de folgas ShiftFlow")
    ap.add_argument("input", type=Path)
    ap.add_argument("-o", "--output", type=Path)
    args = ap.parse_args(argv)

    inp = ScheduleInput.model_validate_json(args.input.read_text(encoding="utf-8"))
    result = generate(inp)

    print(f"Status: {result.status.value}  |  Publicável: {'sim' if result.publishable else 'não'}")
    print(f"Versão do algoritmo: {result.algorithm_version}  |  {result.stats}")
    if result.assignments:
        print()
        print(render_table(inp, result))
        print("\nT = trabalho  F = folga  A = ausência  - = fora do contrato")
    if result.issues:
        print("\nOcorrências:")
        for i in result.issues:
            print(f"  [{i.severity}] {i.code}: {i.message}")

    if args.output:
        args.output.write_text(result.model_dump_json(indent=2), encoding="utf-8")
        print(f"\nResultado salvo em {args.output}")
    return 0 if result.publishable else 1


if __name__ == "__main__":
    sys.exit(main())
