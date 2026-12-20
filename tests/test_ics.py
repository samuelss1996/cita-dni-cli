from datetime import UTC, date, datetime

from cita_dni.ics import appointment_ics
from cita_dni.models import Appointment


def appointment(office_code: str, day: date, time: str) -> Appointment:
    return Appointment(
        number="D654321",
        office_name="U.D. DE SANTIAGO DE COMPOSTELA",
        office_code=office_code,
        date=day,
        time=time,
        procedure="DNI (Individual)",
        payment_status="No Pagado",
        document="*****000T",
    )


def test_ics_uses_the_office_time_zone_and_escapes_text() -> None:
    text = appointment_ics(
        appointment("15771L6D1", date(2027, 2, 3), "12:48"),
        address="RUA FELICIANO BARRERA FERNANDEZ, 9C, (SANTIAGO DE COMPOSTELA)",
        now=datetime(2026, 12, 20, tzinfo=UTC),
    )
    lines = text.split("\r\n")
    assert text.endswith("\r\n") and "\n" not in text.replace("\r\n", "")
    assert "DTSTART:20270203T114800Z" in lines  # 12:48 en Madrid (UTC+1 en invierno)
    assert "UID:D654321@cita-dni" in lines
    assert any(line.startswith("LOCATION:U.D. DE SANTIAGO DE COMPOSTELA\\, RUA") for line in lines)
    assert all(len(line.encode()) <= 75 for line in lines)
    assert "000T" not in text  # sin documento
    assert "TRIGGER:-P1D" in lines


def test_ics_canary_islands_are_one_hour_behind() -> None:
    text = appointment_ics(appointment("35016A1D1", date(2027, 7, 1), "10:00"))
    assert "DTSTART:20270701T090000Z" in text.split("\r\n")  # Atlantic/Canary, UTC+1 en verano
