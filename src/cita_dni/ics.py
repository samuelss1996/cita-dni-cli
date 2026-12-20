"""Archivo de calendario (iCalendar, RFC 5545) para una cita reservada.

No incluye el documento ni datos de contacto: solo la oficina, la hora y el número de cita.
"""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from . import __version__
from .models import Appointment

# Las Palmas y Santa Cruz de Tenerife tienen una hora menos que la península.
_CANARY_PROVINCES = {"35", "38"}
DURATION = timedelta(minutes=30)  # la web no da la duración; es orientativa
SITE_URL = "https://www.citapreviadnie.es/citaPreviaDni/"


def office_timezone(office_code: str) -> ZoneInfo:
    if office_code[:2] in _CANARY_PROVINCES:
        return ZoneInfo("Atlantic/Canary")
    return ZoneInfo("Europe/Madrid")


def _escape(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\r\n", "\\n")
        .replace("\n", "\\n")
    )


def _fold(line: str) -> str:
    """Parte las líneas en trozos de 75 octetos como mucho, sin cortar caracteres UTF-8."""
    chunks: list[str] = []
    current = ""
    limit = 75
    for char in line:
        if len((current + char).encode("utf-8")) > limit:
            chunks.append(current)
            current = char
            limit = 74  # las líneas de continuación empiezan con un espacio
        else:
            current += char
    chunks.append(current)
    return "\r\n ".join(chunks)


def appointment_ics(
    appointment: Appointment,
    *,
    address: str = "",
    cancel_command: str = "",
    now: datetime | None = None,
) -> str:
    """`cancel_command` es el comando para anularla (con `--profile` si hace falta)."""
    tz = office_timezone(appointment.office_code)
    start = datetime.combine(appointment.date, time.fromisoformat(appointment.time), tz)
    stamp = (now or datetime.now(UTC)).astimezone(UTC)

    def utc(value: datetime) -> str:
        return value.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")

    location = f"{appointment.office_name}, {address}" if address else appointment.office_name
    description = "\n".join(
        line
        for line in (
            f"Número de cita: {appointment.number}",
            f"Trámite: {appointment.procedure}" if appointment.procedure else "",
            f"Pago de la tasa: {appointment.payment_status}" if appointment.payment_status else "",
            "Lleva tu documento actual y la documentación que indica la web.",
            "Si no puedes ir, anúlala: `"
            + (cancel_command or f"cita-dni cancel --number {appointment.number}")
            + f"` o {SITE_URL}",
        )
        if line
    )
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:-//cita-dni//cita-dni {__version__}//ES",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "BEGIN:VEVENT",
        f"UID:{appointment.number}@cita-dni",
        f"DTSTAMP:{utc(stamp)}",
        f"DTSTART:{utc(start)}",
        f"DTEND:{utc(start + DURATION)}",
        f"SUMMARY:{_escape(f'Cita {appointment.procedure or "DNI"} ({appointment.number})')}",
        f"LOCATION:{_escape(location)}",
        f"DESCRIPTION:{_escape(description)}",
        f"URL:{SITE_URL}",
        "BEGIN:VALARM",
        "ACTION:DISPLAY",
        "TRIGGER:-P1D",
        f"DESCRIPTION:{_escape('Mañana: cita del DNI o el pasaporte')}",
        "END:VALARM",
        "BEGIN:VALARM",
        "ACTION:DISPLAY",
        "TRIGGER:-PT2H",
        f"DESCRIPTION:{_escape('Dentro de 2 horas: cita del DNI o el pasaporte')}",
        "END:VALARM",
        "END:VEVENT",
        "END:VCALENDAR",
    ]
    return "\r\n".join(_fold(line) for line in lines) + "\r\n"
