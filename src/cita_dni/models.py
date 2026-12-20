"""Tipos compartidos entre el cliente de la web y la CLI."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date
from enum import StrEnum
from typing import Any


class Procedure(StrEnum):
    """Trámite: la web tiene agendas separadas para cada uno."""

    DNI = "dni"
    PASSPORT = "pasaporte"
    BOTH = "ambos"

    @property
    def site_code(self) -> str:
        return {"dni": "D", "pasaporte": "P", "ambos": "X"}[self.value]


@dataclass(frozen=True)
class Province:
    code: str
    name: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class Office:
    code: str
    name: str
    address: str = ""
    hours: str = ""
    availability: str = ""
    notes: tuple[str, ...] = ()
    path: str = ""  # enlace relativo de la web para abrir su calendario

    @property
    def province_code(self) -> str:
        return self.code[:2]

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "name": self.name,
            "address": self.address,
            "hours": self.hours,
            "availability": self.availability,
            "notes": list(self.notes),
        }


@dataclass(frozen=True)
class Slot:
    date: date
    time: str  # HH:MM
    office_code: str = ""
    office_name: str = ""
    free: int | None = None  # citas libres consecutivas que indica la web, si lo hace
    path: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "date": self.date.isoformat(),
            "time": self.time,
            "office_code": self.office_code,
            "office_name": self.office_name,
            "free": self.free,
        }


@dataclass(frozen=True)
class MonthLink:
    number: int  # 0 = enero, como en la web
    name: str
    path: str


@dataclass(frozen=True)
class DayLink:
    date: date
    path: str


@dataclass(frozen=True)
class Calendar:
    """Una pantalla del calendario de una oficina: mes y día mostrados y sus horas."""

    office_name: str
    current_month: str
    months: tuple[MonthLink, ...]
    days: tuple[DayLink, ...]
    selected_day: date | None
    slots: tuple[Slot, ...]


@dataclass(frozen=True)
class QuickFilterOptions:
    localities: tuple[str, ...]
    months: tuple[tuple[int, str], ...]  # (valor de la web, nombre)
    weekdays: tuple[str, ...]
    hours: tuple[str, ...]
    default_day: int = 1  # día propuesto por la web (el primero que admite)
    default_month: int = 0


@dataclass(frozen=True)
class BookingSummary:
    document: str  # enmascarado
    office_name: str
    office_code: str
    date: date
    time: str
    expedition_type: str
    expeditions: str
    procedure: str
    hidden_fields: dict[str, str] = field(default_factory=dict)
    office_address: str = ""  # de la lista de oficinas; el resumen de la web no la trae

    def to_dict(self) -> dict[str, Any]:
        return {
            "document": self.document,
            "office_code": self.office_code,
            "office_name": self.office_name,
            "office_address": self.office_address,
            "date": self.date.isoformat(),
            "time": self.time,
            "expedition_type": self.expedition_type,
            "expeditions": self.expeditions,
            "procedure": self.procedure,
        }


@dataclass(frozen=True)
class Appointment:
    """Una cita reservada, tal como la muestran la confirmación o la consulta."""

    number: str
    office_name: str
    office_code: str
    date: date
    time: str
    procedure: str
    expeditions: str = ""
    payment_status: str = ""
    document: str = ""  # enmascarado
    position: int | None = None  # índice que usa la web en ConsultarCitas.action

    def to_dict(self) -> dict[str, Any]:
        return {
            "number": self.number,
            "office_code": self.office_code,
            "office_name": self.office_name,
            "date": self.date.isoformat(),
            "time": self.time,
            "procedure": self.procedure,
            "expeditions": self.expeditions,
            "payment_status": self.payment_status,
            "document": self.document,
        }


@dataclass(frozen=True)
class Menu:
    """Opciones del menú principal tras el login."""

    procedures: tuple[str, ...]  # códigos de la web disponibles: D, P, X
    appointment_positions: tuple[int, ...]
