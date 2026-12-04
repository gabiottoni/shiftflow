"""Gera examples/loja_centro.json: loja fictícia passando pela transição
6x1 -> 5x2 de 16/12/2026. Os parâmetros legais aqui são exemplos e precisam
de validação jurídica antes de uso real."""

import json
from datetime import date, timedelta
from pathlib import Path

PERIOD_START = date(2026, 12, 14)   # segunda
PERIOD_END = date(2027, 1, 10)      # domingo (4 semanas)

employees = [
    # id, nome, função, folga semanal no histórico 6x1 (0=seg ... 6=dom)
    ("e01", "Ana Souza", "caixa", 6),
    ("e02", "Bruno Lima", "caixa", 0),
    ("e03", "Carla Dias", "caixa", 2),
    ("e04", "Diego Alves", "caixa", 4),
    ("e05", "Elisa Rocha", "repositor", 6),
    ("e06", "Fábio Nunes", "repositor", 1),
    ("e07", "Gabi Torres", "repositor", 3),
    ("e08", "Hugo Pires", "fiscal", 6),
    ("e09", "Íris Melo", "fiscal", 2),
]

emps = []
history = []
for idx, (eid, name, pos, rest_wd) in enumerate(employees):
    emps.append({"id": eid, "name": name, "position_id": pos, "daily_hours": 8,
                 "work_days_per_week": 5, "contract_start": "2025-03-01"})
    d = PERIOD_START - timedelta(days=21)
    while d < PERIOD_START:
        week_idx = (d - PERIOD_START).days // 7
        sunday_off = d.weekday() == 6 and (week_idx + idx) % 3 == 0  # rodízio de domingo
        rest = d.weekday() == rest_wd or sunday_off
        history.append({"employee_id": eid, "date": d.isoformat(), "type": "REST" if rest else "WORK"})
        d += timedelta(days=1)

# novo caixa contratado no meio do período
emps.append({"id": "e10", "name": "João Prado", "position_id": "caixa", "daily_hours": 8,
             "work_days_per_week": 5, "contract_start": "2026-12-21"})

emps[0]["absences"] = [{"start": "2026-12-28", "end": "2027-01-03", "type": "VACATION"}]
emps[1]["preferences"] = {"rest_weekdays": [6], "weight": 10}
emps[2]["preferences"] = {"rest_dates": ["2026-12-24", "2026-12-31"], "weight": 15}

coverage = [
    {"position_id": "caixa", "min": 2},
    {"position_id": "caixa", "min": 3, "weekdays": [4, 5]},
    {"position_id": "repositor", "min": 1},
    {"position_id": "repositor", "min": 2, "weekdays": [0]},
    {"position_id": "fiscal", "min": 1},
    {"position_id": "fiscal", "max": 1, "weekdays": [6]},
]

rules = [
    {"id": "dsr-l605", "rule_type": "MIN_REST_DAYS_PER_WEEK", "params": {"days": 1},
     "effective_from": "2000-01-01", "effective_to": "2026-12-15",
     "source": "Lei 605/1949 (regra anterior) — validar"},
    {"id": "dsr-ec141", "rule_type": "MIN_REST_DAYS_PER_WEEK", "params": {"days": 2},
     "effective_from": "2026-12-16", "source": "EC 141/2026 + Decreto 13.173/2026 — validar"},
    {"id": "hsem-44", "rule_type": "MAX_WEEKLY_HOURS", "params": {"hours": 44},
     "effective_from": "1988-10-05", "effective_to": "2026-12-15", "source": "CF art. 7º, XIII (redação anterior)"},
    {"id": "hsem-42", "rule_type": "MAX_WEEKLY_HOURS", "params": {"hours": 42},
     "effective_from": "2026-12-16", "effective_to": "2027-12-15", "source": "EC 141/2026 — etapa intermediária — validar"},
    {"id": "hsem-40", "rule_type": "MAX_WEEKLY_HOURS", "params": {"hours": 40},
     "effective_from": "2027-12-16", "source": "EC 141/2026 — etapa final — validar"},
    {"id": "hdia-8", "rule_type": "MAX_DAILY_HOURS", "params": {"hours": 8},
     "effective_from": "1988-10-05", "source": "CF art. 7º, XIII — salvo norma coletiva — validar"},
    {"id": "consec-6", "rule_type": "MAX_CONSECUTIVE_WORK_DAYS", "params": {"days": 6},
     "effective_from": "2000-01-01", "source": "OJ 410 SDI-1 TST — validar"},
    {"id": "dom-3", "rule_type": "SUNDAY_REST_FREQUENCY", "params": {"every_n_sundays": 3},
     "effective_from": "2000-01-01", "scope": {"establishment_id": "loja-centro"},
     "source": "Lei 10.101/2000, art. 6º, par. único (comércio) — validar"},
]

data = {
    "establishment_id": "loja-centro",
    "period_start": PERIOD_START.isoformat(),
    "period_end": PERIOD_END.isoformat(),
    "week_start": 0,
    "employees": emps,
    "coverage": coverage,
    "rules": rules,
    "history": history,
    "time_limit_seconds": 20,
}

out = Path(__file__).with_name("loja_centro.json")
out.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
print(f"gerado {out}")
