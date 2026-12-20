from datetime import date

import pytest

from cita_dni import parsing as p
from cita_dni.errors import NotLoggedIn, SiteChanged, Unavailable
from cita_dni.parsing import PageKind
from conftest import fixture


@pytest.mark.parametrize(
    ("name", "kind"),
    [
        ("login_form.html", PageKind.LOGIN),
        ("login_bad_captcha.html", PageKind.LOGIN),
        ("menu.html", PageKind.MENU),
        ("provinces_dni.html", PageKind.PROVINCES),
        ("offices_coruna.html", PageKind.OFFICES),
        ("calendar_waiting.html", PageKind.WAITING),
        ("calendar_santiago.html", PageKind.CALENDAR),
        ("quick_filter.html", PageKind.FILTER),
        ("booking_form.html", PageKind.BOOKING_FORM),
        ("not_authenticated.html", PageKind.NOT_AUTHENTICATED),
        ("unavailable.html", PageKind.UNAVAILABLE),
        ("logout.html", PageKind.LOGOUT),
    ],
)
def test_classify(name: str, kind: PageKind) -> None:
    assert p.classify(p.soup(fixture(name))) is kind


def test_expect_maps_session_and_unavailable_pages_to_errors() -> None:
    with pytest.raises(NotLoggedIn):
        p.expect(p.soup(fixture("not_authenticated.html")), PageKind.OFFICES)
    with pytest.raises(Unavailable):
        p.expect(p.soup(fixture("unavailable.html")), PageKind.OFFICES)
    with pytest.raises(SiteChanged):
        p.expect(p.soup("<html><h1>Otra cosa</h1></html>"), PageKind.OFFICES)


def test_bad_captcha_error_message() -> None:
    errors = p.page_errors(p.soup(fixture("login_bad_captcha.html")))
    assert errors == ["Debe introducir un código de seguridad correcto."]


def test_waiting_page_refresh() -> None:
    delay, url = p.meta_refresh(p.soup(fixture("calendar_waiting.html"))) or (0, "")
    assert delay == 1
    assert "origen=oficina" in url and "equipo=15771L6D1" in url


def test_offices() -> None:
    offices = p.parse_offices(p.soup(fixture("offices_coruna.html")))
    assert [o.code for o in offices] == [
        "15181L6D1",
        "15341L6D1",
        "15381A6D1",
        "15381E6D1",
        "15721L6D1",
        "15771L6D1",
    ]
    santiago = offices[-1]
    assert santiago.name == "U.D. DE SANTIAGO DE COMPOSTELA"
    assert santiago.address.startswith("RUA FELICIANO BARRERA")
    assert santiago.hours.startswith("LMXJ 09:00-14:30")
    assert santiago.availability == "Media"
    assert santiago.province_code == "15"
    assert santiago.path.startswith("ObtenerFechaCitaEspera.action?op=obMeses")


def test_calendar_with_only_current_month() -> None:
    cal = p.parse_calendar(p.soup(fixture("calendar_santiago.html")), office_code="15771L6D1")
    assert cal.office_name == "U.D. DE SANTIAGO DE COMPOSTELA"
    assert cal.current_month == "Febrero"
    assert cal.months == ()
    assert cal.selected_day == date(2027, 2, 3)
    assert cal.days[0].date == date(2027, 2, 4)
    assert len(cal.days) == 12
    times = [s.time for s in cal.slots]
    assert times[0] == "11:48" and "13:48" in times and len(times) == 10
    assert cal.slots[0].free == 1
    assert all(s.date == date(2027, 2, 3) for s in cal.slots)


def test_calendar_month_links_and_unavailable_hours_ignored() -> None:
    cal = p.parse_calendar(p.soup(fixture("calendar_coruna.html")))
    assert [(m.number, m.name) for m in cal.months] == [(0, "Enero"), (1, "Febrero")]
    assert cal.current_month == "Diciembre"
    assert cal.selected_day == date(2026, 12, 21)
    # Las horas deshabilitadas (href="#") no son huecos.
    assert all(s.path.startswith("ConfigurarCita_solicitar.action") for s in cal.slots)
    assert "09:00" not in [s.time for s in cal.slots]


def test_quick_filter_and_results() -> None:
    options = p.parse_quick_filter(p.soup(fixture("quick_filter.html")))
    assert options.localities == (
        "A CORUÑA",
        "CARBALLO",
        "FERROL",
        "RIBEIRA",
        "SANTIAGO DE COMPOSTELA",
    )
    assert options.months == ((11, "Diciembre"), (0, "Enero"), (1, "Febrero"))
    assert options.weekdays == ("1", "2", "3", "4", "5", "6")
    assert "08,09" in options.hours

    slots, notice = p.parse_quick_results(p.soup(fixture("quick_results.html")))
    # Los enlaces duplicados dentro de comentarios HTML no cuentan.
    assert len(slots) == len({(s.date, s.time, s.office_code) for s in slots})
    first = min(slots, key=lambda s: (s.date, s.time))
    assert (first.date, first.time, first.office_code) == (date(2026, 12, 21), "14:12", "15381A6D1")
    assert notice == ""


def test_booking_form_summary() -> None:
    summary = p.parse_booking_form(p.soup(fixture("booking_form.html")))
    assert summary.office_code == "15771L6D1"
    assert summary.office_name == "U.D. DE SANTIAGO DE COMPOSTELA"
    assert summary.date == date(2027, 2, 3)
    assert summary.time == "13:48"
    assert summary.expedition_type == "Individual"
    assert summary.procedure == "DNI"
    assert summary.document == "*****000T"
    assert summary.hidden_fields == {"op": "obMeses"}


def test_passport_booking_form_summary() -> None:
    summary = p.parse_booking_form(p.soup(fixture("booking_form_passport.html")))
    assert (summary.office_code, summary.date, summary.time) == (
        "15341L6D1",
        date(2026, 12, 21),
        "09:12",
    )
    assert (summary.procedure, summary.expeditions) == ("Pasaporte", "1")


def test_empty_page_is_unavailable_not_site_changed() -> None:
    with pytest.raises(Unavailable):
        p.expect(p.soup("<html><head></head><body></body></html>"), PageKind.OFFICES)


def test_unknown_page_is_site_changed_not_empty() -> None:
    with pytest.raises(SiteChanged):
        p.parse_calendar(p.soup("<html><h1>Selección de cita</h1></html>"))
    with pytest.raises(SiteChanged):
        p.parse_booking_form(p.soup("<html><h1>Solicitud de Trámite</h1></html>"))


def test_menu_with_and_without_appointment() -> None:
    menu = p.parse_menu(p.soup(fixture("menu.html")))
    assert menu.procedures == ("D", "P", "X") and menu.appointment_positions == ()
    menu = p.parse_menu(p.soup(fixture("menu_with_appointment.html")))
    assert menu.procedures == ("P",) and menu.appointment_positions == (0,)


@pytest.mark.parametrize(
    ("name", "kind"),
    [
        ("booking_confirmation.html", PageKind.BOOKED),
        ("appointment_consult.html", PageKind.APPOINTMENT),
        ("appointment_cancel.html", PageKind.CANCEL_FORM),
    ],
)
def test_appointment_pages(name: str, kind: PageKind) -> None:
    doc = p.soup(fixture(name))
    assert p.classify(doc) is kind
    appointment = p.parse_appointment(doc)
    assert appointment.number == "D654321"
    assert (appointment.office_code, appointment.date, appointment.time) == (
        "15771L6D1",
        date(2027, 2, 3),
        "12:48",
    )
    assert appointment.document == "*****000T"


def test_cancelled_page() -> None:
    doc = p.soup(fixture("appointment_cancelled.html"))
    assert p.classify(doc) is PageKind.CANCELLED
    assert "anulada correctamente" in p.main_text(doc)


def test_redact() -> None:
    text = "Documento: 12345678Z. NIE X1234567L tel 612345678 correo a.b@example.es"
    assert p.redact(text) == (
        "Documento: <documento>. NIE <documento> tel <teléfono> correo <correo>"
    )


def test_menu_with_absolute_links_and_unknown_menu() -> None:
    html = fixture("menu.html").replace(
        'href="InicioTramite.action', 'href="/citaPreviaDni/InicioTramite.action'
    )
    assert p.parse_menu(p.soup(html)).procedures == ("D", "P", "X")
    with pytest.raises(SiteChanged):
        p.parse_menu(
            p.soup("<html><div class='CONTENIDO'><h1>Selección de Operación</h1></div></html>")
        )


def test_calendar_with_unreadable_slot_links_is_site_changed() -> None:
    html = fixture("calendar_santiago.html").replace('<div class="hora">', '<div class="h">')
    with pytest.raises(SiteChanged):
        p.parse_calendar(p.soup(html))


def test_anonymize_keeps_structure_and_removes_personal_data() -> None:
    from cita_dni.parsing import anonymize

    text = (
        '<a href="Consultar.action;jsessionid=AB12CD.node1?x=1">Documento: 12345678Z</a> '
        "NIE X1234567L · ana.perez@correo.es · +34 611 222 333 · Nº de cita: D246813 · "
        "Equipo 15771L6D1 · Fecha 03/02/2027 · soporte BCD123456"
    )
    out = anonymize(text, {"BCD123456": "AAA000000", "12345678": "00000000"})
    for secret in ("12345678", "X1234567L", "ana.perez", "611", "D246813", "BCD123456", "AB12CD"):
        assert secret not in out
    assert "00000000T" in out and "X0000000T" in out and "persona@example.com" in out
    assert "600000000" in out and "D654321" in out and "AAA000000" in out
    assert "15771L6D1" in out and "03/02/2027" in out  # códigos y fechas públicos intactos
    assert 'href="Consultar.action?x=1"' in out


def test_login_form_fields_are_checked() -> None:
    from cita_dni.parsing import missing_login_fields

    page = fixture("login_form.html")
    assert missing_login_fields(p.soup(page)) == []
    changed = page.replace('name="codSeguridad"', 'name="captchaText"').replace(
        "jcaptcha.jpg", "captcha.png"
    )
    assert missing_login_fields(p.soup(changed)) == ["codSeguridad", "jcaptcha.jpg"]


def test_unexpected_appointment_number_is_site_changed() -> None:
    html = fixture("appointment_consult.html").replace("D654321.", "../../x.")
    with pytest.raises(SiteChanged):
        p.parse_appointment(p.soup(html))
