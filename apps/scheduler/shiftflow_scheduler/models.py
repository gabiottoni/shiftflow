"""Contratos de entrada e saída do motor de escala de folgas.

Convenções:
- Datas são datas operacionais locais do estabelecimento (date, sem hora).
- Dia da semana segue Python: 0=segunda ... 6=domingo.
- Horas são guardadas em minutos inteiros para o solver (CP-SAT só trabalha com inteiros).
"""

from __future__ import annotations

from datetime import date, timedelta
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

SUNDAY = 6


class DayType(str, Enum):
    WORK = "WORK"          # dia de trabalho
    REST = "REST"          # folga
    ABSENCE = "ABSENCE"    # férias, afastamento, licença (não é folga)
    HOLIDAY = "HOLIDAY"    # feriado com a unidade fechada (não é folga nem trabalho)
    OFF_CONTRACT = "OFF_CONTRACT"  # fora da vigência do contrato


class RuleType(str, Enum):
    MIN_REST_DAYS_PER_WEEK = "MIN_REST_DAYS_PER_WEEK"        # params: {"days": int}
    MAX_CONSECUTIVE_WORK_DAYS = "MAX_CONSECUTIVE_WORK_DAYS"  # params: {"days": int}
    SUNDAY_REST_FREQUENCY = "SUNDAY_REST_FREQUENCY"          # params: {"every_n_sundays": int}
    MAX_WEEKLY_HOURS = "MAX_WEEKLY_HOURS"                    # params: {"hours": float}
    MAX_DAILY_HOURS = "MAX_DAILY_HOURS"                      # params: {"hours": float}
    MIN_REST_BETWEEN_SHIFTS = "MIN_REST_BETWEEN_SHIFTS"      # params: {"hours": float}


REQUIRED_PARAMS: dict[RuleType, tuple[str, type]] = {
    RuleType.MIN_REST_DAYS_PER_WEEK: ("days", int),
    RuleType.MAX_CONSECUTIVE_WORK_DAYS: ("days", int),
    RuleType.SUNDAY_REST_FREQUENCY: ("every_n_sundays", int),
    RuleType.MAX_WEEKLY_HOURS: ("hours", float),
    RuleType.MAX_DAILY_HOURS: ("hours", float),
    RuleType.MIN_REST_BETWEEN_SHIFTS: ("hours", float),
}

NIGHT_START = 22 * 60  # 22h
NIGHT_END = 5 * 60     # 5h
NIGHT_HOUR_FACTOR = 60 / 52.5  # hora noturna reduzida: 52min30s contam como 1h


def _hhmm(v: str) -> int:
    h, m = v.split(":")[:2]
    h, m = int(h), int(m)
    if not (0 <= h <= 23 and 0 <= m <= 59):
        raise ValueError(f"horário inválido: {v}")
    return h * 60 + m


class Shift(BaseModel):
    """Turno com horário local. Se a saída é antes da entrada, o turno passa da meia-noite."""

    id: str           # código estável dentro da unidade (ex.: "manha")
    name: str
    start: str        # "HH:MM"
    end: str          # "HH:MM"
    break_minutes: int = 0
    abbr: str | None = None   # sigla escolhida pelo RH (ex.: "M1")
    remote: bool = False      # trabalho remoto: não conta na cobertura presencial

    @model_validator(mode="after")
    def _check(self) -> "Shift":
        a, b = _hhmm(self.start), _hhmm(self.end)
        if a == b:
            raise ValueError(f"turno {self.name}: entrada e saída iguais")
        if self.break_minutes < 0 or self.break_minutes >= self.span_min:
            raise ValueError(f"turno {self.name}: intervalo inválido")
        return self

    @property
    def start_min(self) -> int:
        return _hhmm(self.start)

    @property
    def span_min(self) -> int:
        """Da entrada à saída, incluindo o intervalo."""
        return (_hhmm(self.end) - _hhmm(self.start)) % 1440

    @property
    def crosses_midnight(self) -> bool:
        return self.start_min + self.span_min > 1440

    @property
    def work_min(self) -> int:
        return self.span_min - self.break_minutes

    @property
    def night_min(self) -> int:
        """Minutos entre 22h e 5h dentro do turno (conservador: não desconta o intervalo)."""
        total = 0
        for k in range(self.span_min):
            t = (self.start_min + k) % 1440
            if t >= NIGHT_START or t < NIGHT_END:
                total += 1
        return min(total, self.work_min)

    @property
    def effective_min(self) -> int:
        """Duração para limites de jornada, com a hora noturna reduzida."""
        return self.work_min + round(self.night_min * (NIGHT_HOUR_FACTOR - 1))

    @property
    def is_night(self) -> bool:
        return self.night_min >= 60

    def label(self) -> str:
        return f"{self.abbr or self.name} ({self.start}–{self.end})"


class Absence(BaseModel):
    start: date
    end: date
    type: str = "OTHER_ABSENCE"  # VACATION, SICK_LEAVE, UNPAID_LEAVE, OTHER_ABSENCE

    @model_validator(mode="after")
    def _check(self) -> "Absence":
        if self.end < self.start:
            raise ValueError("ausência com fim antes do início")
        return self


class Preference(BaseModel):
    rest_weekdays: list[int] = Field(default_factory=list)  # ex.: [5, 6] = prefere sábado/domingo
    rest_dates: list[date] = Field(default_factory=list)
    weight: int = 10

    @field_validator("rest_weekdays")
    @classmethod
    def _weekdays(cls, v: list[int]) -> list[int]:
        if any(d < 0 or d > 6 for d in v):
            raise ValueError("dia da semana deve estar entre 0 (segunda) e 6 (domingo)")
        return v


class Employee(BaseModel):
    id: str
    name: str
    position_id: str
    contract_start: date | None = None
    contract_end: date | None = None
    daily_hours: float = 8.0
    work_days_per_week: int = 5  # meta contratual de dias trabalhados por semana
    allowed_shifts: list[str] = Field(default_factory=list)  # vazio = qualquer turno da unidade
    # Regime da função: 5x2 e 6x1 fixam os dias de trabalho por semana; 12x36 alterna
    # um dia de trabalho (até 12h) com um de folga; "custom" usa work_days_per_week.
    regime: Literal["5x2", "6x1", "12x36", "custom"] = "custom"
    # histórico para compensar domingos entre meses (escalas publicadas anteriores)
    past_sundays_off: int = 0        # domingos de folga
    past_sundays_available: int = 0  # domingos em que estava escalável (trabalho ou folga)
    remote_days_min: int | None = None  # trabalho híbrido: dias remotos por semana
    remote_days_max: int | None = None

    @model_validator(mode="after")
    def _apply_regime(self) -> "Employee":
        if self.regime == "5x2":
            self.work_days_per_week = 5
        elif self.regime == "6x1":
            self.work_days_per_week = 6
        return self

    @property
    def is_12x36(self) -> bool:
        return self.regime == "12x36"

    def regime_label(self) -> str:
        return self.regime if self.regime != "custom" else f"{self.work_days_per_week} dias por semana"

    @model_validator(mode="after")
    def _check_remote(self) -> "Employee":
        for v in (self.remote_days_min, self.remote_days_max):
            if v is not None and not 0 <= v <= 7:
                raise ValueError(f"{self.name}: dias remotos devem estar entre 0 e 7")
        if (self.remote_days_min is not None and self.remote_days_max is not None
                and self.remote_days_min > self.remote_days_max):
            raise ValueError(f"{self.name}: mínimo de dias remotos maior que o máximo")
        return self
    absences: list[Absence] = Field(default_factory=list)
    preferences: Preference = Field(default_factory=Preference)

    @property
    def daily_minutes(self) -> int:
        return int(round(self.daily_hours * 60))


class HistoryDay(BaseModel):
    """Dia já definido fora do período (escala anterior publicada/executada)."""

    employee_id: str
    date: date
    type: DayType
    shift_id: str | None = None


class CoverageRequirement(BaseModel):
    """Quantas pessoas de uma função precisam trabalhar em determinados dias.

    Se weekdays e dates forem ambos vazios, vale para todos os dias do período.
    Se houver várias exigências para o mesmo dia/função, vale a mais restritiva.
    """

    position_id: str
    min: int = 0
    max: int | None = None
    weekdays: list[int] = Field(default_factory=list)
    dates: list[date] = Field(default_factory=list)
    shift_id: str | None = None  # None = o dia todo; senão, só quem trabalha naquele turno

    def applies_to(self, d: date) -> bool:
        if not self.weekdays and not self.dates:
            return True
        return d.weekday() in self.weekdays or d in self.dates


class Holiday(BaseModel):
    date: date
    name: str
    closed: bool = True  # True = unidade fechada; False = abre normalmente


class RestDayRule(BaseModel):
    """Dias da semana em que a folga é obrigatória (FIXED_REST) ou proibida (NO_REST).

    Vale para uma função inteira (position_id) ou para uma pessoa (employee_id).
    A regra da pessoa tem prioridade sobre a da função.
    """

    id: str = ""
    kind: Literal["NO_REST", "FIXED_REST"]
    weekdays: list[int]
    position_id: str | None = None
    employee_id: str | None = None

    @model_validator(mode="after")
    def _check(self) -> "RestDayRule":
        if not self.weekdays or any(d < 0 or d > 6 for d in self.weekdays):
            raise ValueError("dias da semana devem estar entre 0 (segunda) e 6 (domingo)")
        if bool(self.position_id) == bool(self.employee_id):
            raise ValueError("a regra de dia de folga vale para uma função OU para uma pessoa")
        return self


class RuleScope(BaseModel):
    establishment_id: str | None = None
    position_id: str | None = None
    employee_id: str | None = None

    def specificity(self) -> int:
        if self.employee_id:
            return 3
        if self.position_id:
            return 2
        if self.establishment_id:
            return 1
        return 0


class RuleVersion(BaseModel):
    id: str
    rule_type: RuleType
    params: dict[str, Any]
    effective_from: date
    effective_to: date | None = None  # inclusivo; None = sem fim
    scope: RuleScope = Field(default_factory=RuleScope)
    source: str | None = None  # dispositivo/URL da norma, CCT etc.

    @model_validator(mode="after")
    def _check(self) -> "RuleVersion":
        key, typ = REQUIRED_PARAMS[self.rule_type]
        if key not in self.params:
            raise ValueError(f"regra {self.id}: parâmetro obrigatório '{key}' ausente")
        try:
            self.params[key] = typ(self.params[key])
        except (TypeError, ValueError) as exc:
            raise ValueError(f"regra {self.id}: parâmetro '{key}' inválido") from exc
        if self.effective_to and self.effective_to < self.effective_from:
            raise ValueError(f"regra {self.id}: vigência com fim antes do início")
        return self

    def is_effective(self, d: date) -> bool:
        return self.effective_from <= d and (self.effective_to is None or d <= self.effective_to)


class SoftWeights(BaseModel):
    """Pesos das preferências (soft constraints). Maior = mais importante."""

    work_target_shortfall: int = 50   # dias abaixo da meta contratual
    sunday_balance: int = 5           # diferença entre quem mais e menos trabalha domingos (modo livre)
    sunday_fair: int = 300            # modos "iguais" e "compensar": peso forte
    paired_rest: int = 2              # bônus por folgas em dias seguidos
    stability: int = 20               # mudança em relação a uma escala de referência
    shift_change: int = 3             # trocar de turno de um dia para o outro
    remote_min_shortfall: int = 30    # dias remotos abaixo do mínimo combinado
    night_balance: int = 4            # diferença de noites entre quem faz rodízio
    # preferência individual usa Preference.weight


class ScheduleInput(BaseModel):
    establishment_id: str
    period_start: date
    period_end: date
    week_start: int = 0  # 0=segunda; use 6 para semanas domingo-sábado
    employees: list[Employee]
    coverage: list[CoverageRequirement] = Field(default_factory=list)
    rules: list[RuleVersion]
    rest_day_rules: list[RestDayRule] = Field(default_factory=list)
    holidays: list[Holiday] = Field(default_factory=list)
    shifts: list[Shift] = Field(default_factory=list)
    # Como dividir os domingos de folga dentro de cada função:
    #   equal  = mesma quantidade no período (diferença máxima de 1)
    #   rotate = compensa com o histórico: quem folgou mais domingos antes folga menos agora
    #   free   = só o mínimo legal, equilíbrio leve
    sunday_policy: Literal["equal", "rotate", "free"] = "free"
    history: list[HistoryDay] = Field(default_factory=list)
    baseline: list[HistoryDay] = Field(default_factory=list)  # escala anterior para estabilidade
    weights: SoftWeights = Field(default_factory=SoftWeights)
    time_limit_seconds: float = 30.0
    random_seed: int = 42

    @model_validator(mode="after")
    def _check(self) -> "ScheduleInput":
        if self.period_end < self.period_start:
            raise ValueError("período com fim antes do início")
        if (self.period_end - self.period_start).days > 92:
            raise ValueError("período máximo de 93 dias por geração")
        ids = [e.id for e in self.employees]
        if len(ids) != len(set(ids)):
            raise ValueError("ids de funcionários duplicados")
        sids = [x.id for x in self.shifts]
        if len(sids) != len(set(sids)):
            raise ValueError("códigos de turno duplicados")
        for e in self.employees:
            bad = [x for x in e.allowed_shifts if x not in sids]
            if bad:
                raise ValueError(f"{e.name}: turno desconhecido {bad[0]}")
        for c in self.coverage:
            if c.shift_id and c.shift_id not in sids:
                raise ValueError(f"cobertura refere turno desconhecido: {c.shift_id}")
        known = set(ids)
        for h in self.history:
            if h.employee_id not in known:
                raise ValueError(f"histórico refere funcionário desconhecido: {h.employee_id}")
            if h.date >= self.period_start:
                raise ValueError("histórico deve conter apenas dias antes do período")
        return self

    def period_days(self) -> list[date]:
        n = (self.period_end - self.period_start).days + 1
        return [self.period_start + timedelta(days=i) for i in range(n)]


# ---------------------------------------------------------------- saída

Severity = Literal["ERROR", "WARNING", "INFO"]


class Issue(BaseModel):
    code: str
    severity: Severity
    message: str
    employee_id: str | None = None
    position_id: str | None = None
    dates: list[date] = Field(default_factory=list)
    rule_version_id: str | None = None


class Assignment(BaseModel):
    employee_id: str
    date: date
    type: DayType
    absence_type: str | None = None
    shift_id: str | None = None


class SolveStatus(str, Enum):
    OPTIMAL = "OPTIMAL"
    FEASIBLE = "FEASIBLE"
    INFEASIBLE = "INFEASIBLE"
    UNKNOWN = "UNKNOWN"
    INVALID_INPUT = "INVALID_INPUT"


class ScheduleResult(BaseModel):
    status: SolveStatus
    publishable: bool  # True só quando há solução e o validador não achou ERROR
    algorithm_version: str
    assignments: list[Assignment] = Field(default_factory=list)
    issues: list[Issue] = Field(default_factory=list)
    objective: float | None = None
    stats: dict[str, Any] = Field(default_factory=dict)
