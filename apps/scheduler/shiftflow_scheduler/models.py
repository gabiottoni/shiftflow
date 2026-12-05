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


REQUIRED_PARAMS: dict[RuleType, tuple[str, type]] = {
    RuleType.MIN_REST_DAYS_PER_WEEK: ("days", int),
    RuleType.MAX_CONSECUTIVE_WORK_DAYS: ("days", int),
    RuleType.SUNDAY_REST_FREQUENCY: ("every_n_sundays", int),
    RuleType.MAX_WEEKLY_HOURS: ("hours", float),
    RuleType.MAX_DAILY_HOURS: ("hours", float),
}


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
    sunday_balance: int = 5           # diferença entre quem mais e menos trabalha domingos
    paired_rest: int = 2              # bônus por folgas em dias seguidos
    stability: int = 20               # mudança em relação a uma escala de referência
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
