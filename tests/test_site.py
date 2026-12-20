from collections.abc import Callable
from datetime import date
from pathlib import Path

import httpx
import pytest

from cita_dni.config import Profile
from cita_dni.errors import Blocked, NotLoggedIn, Rejected
from cita_dni.models import Procedure
from cita_dni.provinces import find_province
from cita_dni.site import CaptchaInvalid, SiteClient
from conftest import FakeSite, fixture


def login(client: SiteClient, profile: Profile, answer: str = "AB12") -> None:
    challenge = client.start_login()
    assert challenge.image.read_bytes()[:2] == b"\xff\xd8"
    client.finish_login(profile, answer)


def test_login_sends_profile_and_captcha(
    site: FakeSite, profile: Profile, make_client: Callable[[], SiteClient]
) -> None:
    client = make_client()
    login(client, profile)
    assert client.state.logged_in
    post = next(r for r in site.requests if r.url.path.endswith("Autentificar.action"))
    form = dict(httpx.QueryParams(post.content.decode()))
    assert form["numDocumento"] == "12345678"
    assert form["letraDocumento"] == "Z"
    assert form["codEquipo"] == "15771L6D1"
    assert form["codSeguridad"] == "AB12"
    assert site.paths()[:4] == ["", "Inicio.action", "InicioDNINIE.action", "jcaptcha.jpg"]


def test_wrong_captcha_is_reported_and_session_survives_processes(
    site: FakeSite, profile: Profile, make_client: Callable[[], SiteClient]
) -> None:
    first = make_client()
    first.start_login()
    first.close()
    second = make_client()  # otro proceso: recupera cookies y captcha pendiente
    with pytest.raises(CaptchaInvalid):
        second.finish_login(profile, "XXXX")
    assert not second.state.logged_in
    second.new_captcha()
    second.finish_login(profile, "AB12")
    assert second.state.logged_in


def test_commands_require_login(profile: Profile, make_client: Callable[[], SiteClient]) -> None:
    client = make_client()
    with pytest.raises(NotLoggedIn):
        client.offices(find_province("15"), Procedure.DNI)


def test_expired_server_session_marks_logged_out(
    site: FakeSite, profile: Profile, make_client: Callable[[], SiteClient]
) -> None:
    client = make_client()
    login(client, profile)
    site.logged_in = False  # la web caducó la sesión
    with pytest.raises(NotLoggedIn):
        client.offices(find_province("15"), Procedure.DNI)
    assert not client.state.logged_in


def test_throttle_spaces_requests(profile: Profile, site: FakeSite, dirs: object) -> None:
    from cita_dni.session import SessionStore

    now = [1000.0]
    waits: list[float] = []

    def sleep(seconds: float) -> None:
        waits.append(seconds)
        now[0] += seconds

    client = SiteClient(
        SessionStore(),
        transport=httpx.MockTransport(site.handler),
        sleep=sleep,
        clock=lambda: now[0],
        min_interval=2.0,
    )
    client.start_login()
    assert len(waits) == 3 and all(w == pytest.approx(2.0) for w in waits)


def test_blocked_status_raises(
    profile: Profile, site: FakeSite, make_client: Callable[[], SiteClient]
) -> None:
    site.routes["InicioDNINIE.action"] = lambda r: httpx.Response(429)
    with pytest.raises(Blocked):
        make_client().start_login()


def test_offices_and_calendar_follow_waiting_page(
    site: FakeSite, profile: Profile, make_client: Callable[[], SiteClient]
) -> None:
    client = make_client()
    login(client, profile)
    office, slots, more, _ = client.slots("15771L6D1", Procedure.DNI, max_days=1)
    assert office.name == "U.D. DE SANTIAGO DE COMPOSTELA"
    assert {s.date for s in slots} == {date(2027, 2, 3)}
    assert more[0] == date(2027, 2, 4)
    assert site.paths().count("ObtenerFechaCitaEspera.action") == 2  # espera + calendario


def test_slots_walks_days_and_months_within_limit(
    site: FakeSite, profile: Profile, make_client: Callable[[], SiteClient]
) -> None:
    client = make_client()
    login(client, profile)
    _, slots, _, _ = client.slots("15381A6D1", Procedure.BOTH, max_days=2)
    assert len({s.date for s in slots}) <= 2
    assert slots == sorted(slots, key=lambda s: (s.date, s.time))


def test_quick_posts_filter_and_returns_slots(
    site: FakeSite, profile: Profile, make_client: Callable[[], SiteClient]
) -> None:
    client = make_client()
    login(client, profile)
    slots, _, options = client.quick(
        find_province("coruña"),
        Procedure.BOTH,
        localities=["santiago"],
        weekdays=[0, 1],
        hours=[9, 10],
    )
    assert slots and "SANTIAGO DE COMPOSTELA" in options.localities
    post = site.requests[-1]
    form = httpx.QueryParams(post.content.decode())
    assert form.get_list("localidades_filtro_selected") == ["SANTIAGO DE COMPOSTELA"]
    assert form.get_list("diasSemana_filtro_selected") == ["1", "2"]
    assert form.get_list("horas_filtro_selected") == ["08,09", "10,11"]


def test_unknown_locality_is_usage_error(
    site: FakeSite, profile: Profile, make_client: Callable[[], SiteClient]
) -> None:
    from cita_dni.errors import UsageError

    client = make_client()
    login(client, profile)
    with pytest.raises(UsageError):
        client.quick(find_province("15"), Procedure.DNI, localities=["Lugo"])


def test_prepare_booking_never_confirms(
    site: FakeSite, profile: Profile, make_client: Callable[[], SiteClient]
) -> None:
    client = make_client()
    login(client, profile)
    summary = client.prepare_booking("15771L6D1", Procedure.DNI, date(2027, 2, 3), "13:48")
    assert (summary.office_code, summary.time) == ("15771L6D1", "13:48")
    assert "GestionarCita_solicitar.action" not in site.paths()
    summary = client.prepare_booking("15771L6D1", Procedure.DNI, date(2027, 2, 3), "11:48")
    assert summary.time == "11:48"
    assert "GestionarCita_solicitar.action" not in site.paths()


def test_prepare_booking_rejects_missing_slot(
    site: FakeSite, profile: Profile, make_client: Callable[[], SiteClient]
) -> None:
    client = make_client()
    login(client, profile)
    with pytest.raises(Rejected):
        client.prepare_booking("15771L6D1", Procedure.DNI, date(2027, 2, 3), "09:00")


def test_prepare_booking_detects_summary_mismatch(
    site: FakeSite, profile: Profile, make_client: Callable[[], SiteClient]
) -> None:
    from cita_dni.errors import SiteChanged

    site.routes["ConfigurarCita_solicitar.action"] = lambda r: site.html("booking_form.html")
    client = make_client()
    login(client, profile)
    # El formulario capturado es de las 13:48; pedir las 11:48 debe detectar la discrepancia.
    with pytest.raises(SiteChanged):
        client.prepare_booking("15771L6D1", Procedure.DNI, date(2027, 2, 3), "11:48")


def test_prepare_booking_checks_the_procedure(
    site: FakeSite, profile: Profile, make_client: Callable[[], SiteClient]
) -> None:
    from cita_dni.errors import SiteChanged

    passport = fixture("booking_form.html").replace("DNI.", "Pasaporte.")
    site.routes["ConfigurarCita_solicitar.action"] = lambda r: httpx.Response(200, text=passport)
    client = make_client()
    login(client, profile)
    with pytest.raises(SiteChanged, match="Pasaporte"):
        client.prepare_booking("15771L6D1", Procedure.DNI, date(2027, 2, 3), "13:48")


def test_procedure_is_chosen_right_after_the_menu(
    site: FakeSite, profile: Profile, make_client: Callable[[], SiteClient]
) -> None:
    # La web fija la agenda con el primer trámite elegido tras el menú: sin volver a pasar por
    # él, pedir otro trámite enseñaría los huecos del anterior.
    client = make_client()
    login(client, profile)
    client.offices(find_province("15"), Procedure.DNI)
    client.offices(find_province("15"), Procedure.PASSPORT)
    paths = site.paths()
    starts = [i for i, path in enumerate(paths) if path == "InicioTramite.action"]
    assert len(starts) == 2
    assert all(paths[i - 1] == "SeleccionOperacion.action" for i in starts)
    client.prepare_booking("15771L6D1", Procedure.DNI, date(2027, 2, 3), "13:48")
    assert site.paths().count("SeleccionOperacion.action") == 3  # sin visitas repetidas


def test_confirm_booking_posts_contact_and_consent(
    site: FakeSite, profile: Profile, make_client: Callable[[], SiteClient]
) -> None:
    client = make_client()
    login(client, profile)
    summary = client.prepare_booking("15771L6D1", Procedure.DNI, date(2027, 2, 3), "12:48")
    result = client.confirm_booking(summary, phone="600000000", email="persona@example.com")
    form = dict(httpx.QueryParams(site.requests[-1].content.decode()))
    assert form == {
        "op": "obMeses",
        "telefono": "600000000",
        "email": "persona@example.com",
        "repeemail": "persona@example.com",
        "chkCertificado": "1",
    }
    assert result.reference == "D654321"
    assert result.appointment is not None and result.appointment.time == "12:48"
    assert result.mismatch == []
    assert "00000000" not in result.message
    assert result.raw_path is not None and result.raw_path.stat().st_mode & 0o077 == 0


def test_second_process_waits_for_lock(
    site: FakeSite, profile: Profile, make_client: Callable[[], SiteClient]
) -> None:
    from cita_dni.errors import Unavailable
    from cita_dni.session import SessionStore

    holder = make_client()  # p. ej. una persona respondiendo a «¿Confirmar esta cita?»
    with pytest.raises(Unavailable):
        SessionStore().lock(timeout=0.3)
    holder.close()
    SessionStore.unlock(SessionStore().lock(timeout=0.3))


def test_booking_different_from_summary_is_flagged(
    site: FakeSite, profile: Profile, make_client: Callable[[], SiteClient]
) -> None:
    client = make_client()
    login(client, profile)
    summary = client.prepare_booking("15771L6D1", Procedure.DNI, date(2027, 2, 3), "13:48")
    # La confirmación capturada es de las 12:48: la web habría reservado otra hora.
    result = client.confirm_booking(summary, phone="", email="")
    assert result.mismatch == ["hora 12:48"]


def test_dump_files_are_private(site: FakeSite, profile: Profile, dirs: Path) -> None:
    from cita_dni.session import SessionStore

    dump = dirs / "dump"
    client = SiteClient(
        SessionStore(),
        transport=httpx.MockTransport(site.handler),
        sleep=lambda _: None,
        dump_dir=dump,
    )
    client.start_login()
    client.close()
    files = list(dump.iterdir())
    assert files and all(f.stat().st_mode & 0o077 == 0 for f in files)
    assert dump.stat().st_mode & 0o077 == 0


def test_profiles_share_throttle_and_lock(profile: Profile, site: FakeSite, dirs: Path) -> None:
    from cita_dni.errors import Unavailable
    from cita_dni.session import SessionStore

    now = [1000.0]
    waits: list[float] = []

    def sleep(seconds: float) -> None:
        waits.append(seconds)
        now[0] += seconds

    def client(name: str) -> SiteClient:
        return SiteClient(
            SessionStore(profile=name),
            transport=httpx.MockTransport(site.handler),
            sleep=sleep,
            clock=lambda: now[0],
            min_interval=2.0,
        )

    first = client("default")
    first.ping()
    # Otra persona no puede usar la web mientras el primer comando sigue en marcha...
    with pytest.raises(Unavailable):
        SessionStore(profile="hijo").lock(timeout=0.3)
    first.close()
    # ...y su primera petición respeta la pausa de la anterior, aunque sea otro perfil.
    second = client("hijo")
    second.ping()
    second.close()
    assert waits == [pytest.approx(2.0)]
    assert second.store.directory == dirs / "state" / "profiles" / "hijo"
