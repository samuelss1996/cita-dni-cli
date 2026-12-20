import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from typer.testing import CliRunner

from cita_dni import cli
from cita_dni.config import Profile, load_profile
from cita_dni.errors import ExitCode
from cita_dni.session import SessionStore
from cita_dni.site import SiteClient
from conftest import FakeSite

runner = CliRunner()


@pytest.fixture(autouse=True)
def fake_client(site: FakeSite, dirs: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def make(opts: cli.Options, store: SessionStore | None = None) -> SiteClient:
        return SiteClient(
            store or SessionStore(profile=opts.profile),
            transport=httpx.MockTransport(site.handler),
            sleep=lambda _: None,
            dump_dir=opts.dump_dir,
            dump_raw=opts.dump_raw,
            dump_known=cli._dump_known(opts) if opts.dump_dir and not opts.dump_raw else None,
        )

    monkeypatch.setattr(cli, "_client", make)


def run(*args: str) -> tuple[int, dict[str, Any]]:
    """Salida por defecto (JSON): resultados en stdout; errores en stderr y stdout vacío."""
    result = runner.invoke(cli.app, list(args))
    if result.stdout.strip():
        return result.exit_code, json.loads(result.stdout)
    data = json.loads(result.stderr)
    assert set(data) == {"error"} and data["error"]["exit_code"] == result.exit_code
    return result.exit_code, data


def test_provinces_without_session() -> None:
    code, data = run("provinces")
    assert code == 0 and data["ok"] is True
    assert {"code": "15", "name": "A Coruña"} in data["provinces"]


def test_profile_set_validates_and_masks(dirs: Path) -> None:
    code, data = run(
        "profile", "set", "--dni", "12345678A", "--team", "15771L6D1", "--valid-until", "2030-01-01"
    )
    assert code == ExitCode.PROFILE and data["error"]["type"] == "profile"

    code, data = run(
        "profile",
        "set",
        "--dni",
        "12345678-z",
        "--team",
        "15771l6d1",
        "--valid-until",
        "2030-01-01",
        "--phone",
        "+34 600 000 000",
    )
    assert code == 0
    assert data["profile"]["document"] == "*****678Z"
    assert "12345678" not in json.dumps(data)
    saved = load_profile()
    assert (saved.valid_until, saved.team, saved.phone) == ("01/01/2030", "15771L6D1", "600000000")
    assert (dirs / "config" / "profile.toml").stat().st_mode & 0o077 == 0


def test_nie_profile_logs_in_through_the_nie_form(dirs: Path, site: FakeSite) -> None:
    nie = ("--nie", "X1234567L", "--valid-until", "2030-01-01", "--support", "E00000000")
    code, data = run("profile", "set", *nie, "--support-letter", "X")
    assert code == ExitCode.PROFILE  # la letra del soporte solo puede ser C o E
    code, data = run("profile", "set", "--nie", "X1234567A", "--valid-until", "2030-01-01")
    assert code == ExitCode.PROFILE  # la letra no corresponde al número

    code, data = run("profile", "set", *nie, "--support-letter", "e")
    assert code == 0 and data["profile"]["type"] == "nie"
    assert "X1234567" not in json.dumps(data)

    code, data = run("login")
    assert code == ExitCode.NEEDS_HUMAN and data["status"] == "captcha_required"
    form_page = next(r for r in site.requests if r.url.path.endswith("InicioDNINIE.action"))
    assert dict(form_page.url.params) == {"documento": "X", "tipo": "NIE"}

    code, data = run("login", "--captcha", "AB12")
    assert code == 0 and data["status"] == "logged_in"
    post = next(r for r in site.requests if r.url.path.endswith("Autentificar.action"))
    form = dict(httpx.QueryParams(post.content.decode()))
    assert form["idDocumento"] == "X"
    assert (form["numDocumento"], form["letraDocumento"]) == ("X1234567", "L")
    assert (form["numSoporte"], form["letraNumSoporte"]) == ("E00000000", "E")
    assert form["fechaValidez"] == "01/01/2030"
    assert "codEquipo" not in form  # el equipo de expedición solo existe en el DNI


def test_login_two_steps_for_agents(profile: Profile, site: FakeSite) -> None:
    code, data = run("login")
    assert code == ExitCode.NEEDS_HUMAN
    assert data["status"] == "captcha_required"
    assert Path(data["captcha_image"]).exists()
    assert "No intentes resolverlo" in data["next_step"]

    code, data = run("login", "--captcha", "WRONG")
    assert code == ExitCode.NEEDS_HUMAN
    assert data["status"] == "captcha_required" and data["previous_error"]

    code, data = run("login", "--captcha", "AB12")
    assert code == 0 and data["status"] == "logged_in"

    code, data = run("status")
    assert code == 0 and data["logged_in"] is True


def test_commands_without_session_exit_3(profile: Profile) -> None:
    code, data = run("offices", "--province", "15")
    assert code == ExitCode.NOT_LOGGED_IN
    assert data["error"]["type"] == "not_logged_in"
    assert "cita-dni login" in data["error"]["hint"]


def logged_in() -> None:
    run("login")
    code, _ = run("login", "--captcha", "AB12")
    assert code == 0


def test_offices_slots_quick(profile: Profile) -> None:
    logged_in()
    code, data = run("offices", "--province", "coruña")
    assert code == 0 and len(data["offices"]) == 6

    code, data = run("slots", "--office", "15771l6d1", "--days", "1")
    assert code == 0
    assert data["slots"][0] == {
        "date": "2027-02-03",
        "time": "11:48",
        "office_code": "15771L6D1",
        "office_name": "U.D. DE SANTIAGO DE COMPOSTELA",
        "free": 1,
    }
    assert data["more_days"]

    code, data = run("quick", "--province", "15", "--tramite", "ambos", "-w", "lun,mar")
    assert code == 0 and data["slots"][0]["date"] == "2026-12-21"


def test_book_requires_explicit_yes(profile: Profile, site: FakeSite) -> None:
    logged_in()
    args = ("book", "--office", "15771L6D1", "--date", "2027-02-03", "--time", "12:48")
    code, data = run(*args)
    assert code == ExitCode.NEEDS_HUMAN
    assert data["status"] == "confirmation_required"
    assert data["summary"]["time"] == "12:48"
    assert "Confirmo que he leído este aviso" in data["privacy_notice"]
    assert data["contact"]["email"] == "p***@example.com"
    assert "GestionarCita_solicitar.action" not in site.paths()

    code, data = run(*args, "--dry-run")
    assert code == 0 and data["status"] == "dry_run"
    assert "GestionarCita_solicitar.action" not in site.paths()

    code, data = run(*args, "--yes")
    assert code == 0 and data["status"] == "booked" and data["number"] == "D654321"
    assert data["appointment"]["date"] == "2027-02-03"
    assert Path(data["receipt_pdf"]).read_bytes().startswith(b"%PDF")
    assert "00000000" not in json.dumps(data)  # sin el documento completo
    assert site.paths().count("GestionarCita_solicitar.action") == 1

    # Con una cita de DNI activa la web ya no ofrece DNI: no se intenta reservar otra.
    code, data = run(*args, "--yes")
    assert code == ExitCode.REJECTED and "appointments" in data["error"]["hint"]
    assert site.paths().count("GestionarCita_solicitar.action") == 1


def test_book_rejects_bad_input(profile: Profile) -> None:
    code, data = run("book", "--office", "X", "--date", "mañana", "--time", "10:00")
    assert code == ExitCode.USAGE and data["error"]["type"] == "usage"


def test_appointments_cancel_and_receipt(profile: Profile, site: FakeSite, dirs: Path) -> None:
    logged_in()
    code, data = run("appointments")
    assert code == 0 and data["appointments"] == []

    site.has_appointment = True
    code, data = run("appointments")
    assert [a["number"] for a in data["appointments"]] == ["D654321"]
    assert data["appointments"][0]["payment_status"] == "No Pagado"

    code, data = run("cancel", "--number", "X999")
    assert code == ExitCode.REJECTED

    code, data = run("cancel", "--number", "d654321")
    assert code == ExitCode.NEEDS_HUMAN and data["status"] == "confirmation_required"
    assert not site.cancelled and "GestionarCita_anular.action" not in site.paths()

    code, data = run("cancel", "--number", "D654321", "--yes")
    assert code == 0 and data["status"] == "cancelled" and site.cancelled


def test_uncertain_booking_exit_6(profile: Profile, site: FakeSite) -> None:
    logged_in()
    site.routes["GestionarCita_solicitar.action"] = lambda r: httpx.Response(
        200,
        text="<html><div class='CONTENIDO'><h1>Algo raro</h1>"
        "<p>Documento 12345678Z</p></div></html>",
    )
    code, data = run(
        "book", "--office", "15771L6D1", "--date", "2027-02-03", "--time", "12:48", "--yes"
    )
    assert code == 6 and data["status"] == "uncertain"
    assert "appointments" in data["next_step"]
    assert "12345678Z" not in json.dumps(data)


def test_cancel_dry_run_and_profile_mask(profile: Profile, site: FakeSite) -> None:
    logged_in()
    site.has_appointment = True
    code, data = run("cancel", "--number", "D654321", "--dry-run")
    assert code == 0 and data["status"] == "dry_run" and not site.cancelled
    code, data = run("profile", "show")
    assert data["profile"]["valid_until"] == "**/**/2030"


def test_bad_inputs_are_usage_errors(profile: Profile) -> None:
    logged_in()
    code, _ = run("book", "--office", "15771L6D1", "--date", "", "--time", "12:48")
    assert code == ExitCode.USAGE
    code, _ = run(
        "book", "--office", "15771L6D1", "--date", "2027-02-03", "--time", "12:48", "--phone", "123"
    )
    assert code == ExitCode.USAGE


def test_errors_go_to_stderr_as_json(profile: Profile) -> None:
    result = runner.invoke(cli.app, ["offices", "--province", "15"])
    assert result.exit_code == ExitCode.NOT_LOGGED_IN and result.stdout == ""
    error = json.loads(result.stderr)["error"]
    assert error["type"] == "not_logged_in" and error["exit_code"] == ExitCode.NOT_LOGGED_IN


def test_pretty_format_for_people(monkeypatch: pytest.MonkeyPatch) -> None:
    result = runner.invoke(cli.app, ["--format", "pretty", "provinces"])
    assert result.exit_code == 0 and "15  A Coruña" in result.stdout
    monkeypatch.setenv("CITA_DNI_FORMAT", "pretty")
    assert "15  A Coruña" in runner.invoke(cli.app, ["provinces"]).stdout
    # --json (alias de compatibilidad) gana a la variable de entorno
    assert json.loads(runner.invoke(cli.app, ["--json", "provinces"]).stdout)["ok"] is True


def test_typer_usage_errors_are_json_on_stderr(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        cli.main(["offices"])  # falta --province
    assert exit_info.value.code == ExitCode.USAGE
    captured = capsys.readouterr()
    assert captured.out == ""
    error = json.loads(captured.err)["error"]
    assert error["type"] == "usage" and "--province" in error["message"]

    with pytest.raises(SystemExit) as exit_info:
        cli.main(["--format", "xml", "provinces"])
    assert exit_info.value.code == ExitCode.USAGE
    assert "pretty" in json.loads(capsys.readouterr().err)["error"]["message"]

    with pytest.raises(SystemExit) as exit_info:
        cli.main(["--format", "pretty", "offices"])
    assert exit_info.value.code == ExitCode.USAGE
    captured = capsys.readouterr()
    assert "--province" in captured.err and not captured.err.lstrip().startswith("{")


def test_doctor(dirs: Path, site: FakeSite) -> None:
    code, data = run("doctor", "--offline")
    assert code == ExitCode.PROFILE and data["status"] == "problems"
    failed = [c for c in data["checks"] if c["status"] == "fail"]
    assert [c["name"] for c in failed] == ["profile"] and not site.requests


def test_doctor_checks_site_without_touching_session(profile: Profile, site: FakeSite) -> None:
    logged_in()
    before = len(site.requests)
    code, data = run("doctor")
    assert code == 0 and data["status"] == "ok"
    checks = {c["name"]: c for c in data["checks"]}
    assert checks["profile"]["status"] == "ok" and checks["site"]["status"] == "ok"
    assert "entrada al sistema" in checks["site"]["detail"].lower()
    ping = site.requests[before:]
    assert [r.url.path.rsplit("/", 1)[-1] for r in ping] == ["InicioDNINIE.action"]
    assert "cookie" not in ping[0].headers
    assert "00000000" not in json.dumps(data)
    code, data = run("status")
    assert data["logged_in"] is True


HIJO = (
    "--profile", "hijo", "profile", "set", "--dni", "87654321X", "--team", "15771L6D1",
    "--valid-until", "01/01/2031", "--support", "BBB000000",
)  # fmt: skip


def test_profiles_keep_people_apart(profile: Profile, site: FakeSite, dirs: Path) -> None:
    code, data = run(*HIJO)
    assert code == 0 and data["profile_name"] == "hijo"
    assert data["path"].endswith("profiles/hijo.toml")
    assert load_profile().number == "12345678"  # el perfil por defecto no cambia

    code, data = run("profile", "list")
    assert [(p["name"], p["document"]) for p in data["profiles"]] == [
        ("default", "*****678Z"),
        ("hijo", "*****321X"),
    ]

    code, data = run("--profile", "hijo", "login")
    assert code == ExitCode.NEEDS_HUMAN
    assert "cita-dni --profile hijo login --captcha" in data["next_step"]
    assert data["captcha_image"].endswith("profiles/hijo/captcha.jpg")
    code, data = run("--profile", "hijo", "login", "--captcha", "AB12")
    assert code == 0 and data["profile_name"] == "hijo"
    sent = [r for r in site.requests if r.url.path.endswith("Autentificar.action")][-1]
    assert "numDocumento=87654321" in sent.content.decode()

    # Cada persona tiene su sesión: la del perfil por defecto sigue sin iniciar.
    assert run("status")[1]["logged_in"] is False
    assert run("--profile", "hijo", "status")[1]["logged_in"] is True
    assert (dirs / "state" / "profiles" / "hijo" / "session.json").exists()


def test_profile_hints_name_the_profile(profile: Profile) -> None:
    code, data = run("--profile", "pareja", "login")
    assert code == ExitCode.PROFILE and "'pareja'" in data["error"]["message"]
    assert "`cita-dni --profile pareja profile set`" in data["error"]["hint"]
    assert "`cita-dni profile list`" in data["error"]["hint"]

    run(*HIJO)
    code, data = run("--profile", "hijo", "offices", "--province", "15")
    assert code == ExitCode.NOT_LOGGED_IN
    assert "`cita-dni --profile hijo login`" in data["error"]["hint"]


def test_profile_option_anywhere_and_validated(
    profile: Profile, capsys: pytest.CaptureFixture[str]
) -> None:
    run(*HIJO)
    with pytest.raises(SystemExit) as exit_info:
        cli.main(["profile", "show", "--profile", "hijo"])
    assert exit_info.value.code == 0
    data = json.loads(capsys.readouterr().out)
    assert data["profile_name"] == "hijo" and data["profile"]["document"] == "*****321X"

    with pytest.raises(SystemExit) as exit_info:
        cli.main(["provinces", "--profile", "Mi Hijo"])
    assert exit_info.value.code == ExitCode.USAGE
    assert json.loads(capsys.readouterr().err)["error"]["type"] == "usage"


def test_profile_remove_needs_confirmation(profile: Profile, dirs: Path) -> None:
    run(*HIJO)
    run("--profile", "hijo", "login")
    hijo_state = dirs / "state" / "profiles" / "hijo"
    assert hijo_state.exists()

    code, data = run("profile", "remove", "hijo")
    assert code == ExitCode.NEEDS_HUMAN and data["status"] == "confirmation_required"
    assert (dirs / "config" / "profiles" / "hijo.toml").exists()

    code, data = run("profile", "remove", "hijo", "--yes")
    assert code == 0 and data["status"] == "removed"
    assert not (dirs / "config" / "profiles" / "hijo.toml").exists() and not hijo_state.exists()
    assert load_profile().number == "12345678"
    assert [p["name"] for p in run("profile", "list")[1]["profiles"]] == ["default"]

    code, _ = run("profile", "remove", "hijo", "--yes")
    assert code == ExitCode.USAGE


def test_booking_saves_a_calendar_file(profile: Profile, site: FakeSite) -> None:
    logged_in()
    code, data = run(
        "book", "--office", "15771L6D1", "--date", "2027-02-03", "--time", "12:48", "--yes"
    )
    assert code == 0 and data["calendar_ics"].endswith("receipts/cita-D654321.ics")
    text = Path(data["calendar_ics"]).read_text()
    assert "UID:D654321@cita-dni" in text and "FELICIANO BARRERA" in text
    assert data["summary"]["office_address"].startswith("RUA FELICIANO")

    code, data = run("appointments", "--ics")
    assert Path(data["appointments"][0]["calendar_ics"]).exists()


def test_calendar_file_tells_how_to_cancel_with_the_right_profile(
    profile: Profile, site: FakeSite
) -> None:
    run(*HIJO)
    run("--profile", "hijo", "login")
    run("--profile", "hijo", "login", "--captcha", "AB12")
    code, data = run(
        "--profile", "hijo", "book", "--office", "15771L6D1", "--date", "2027-02-03",
        "--time", "12:48", "--yes",
    )  # fmt: skip
    assert code == 0
    unfolded = Path(data["calendar_ics"]).read_bytes().decode().replace("\r\n ", "")
    assert "`cita-dni --profile hijo cancel --number D654321`" in unfolded

    code, data = run("--profile", "hijo", "appointments", "--ics")
    unfolded = (
        Path(data["appointments"][0]["calendar_ics"]).read_bytes().decode().replace("\r\n ", "")
    )
    assert "`cita-dni --profile hijo cancel --number D654321`" in unfolded


def test_book_first_stops_at_the_summary(profile: Profile, site: FakeSite) -> None:
    logged_in()
    code, data = run("book", "--first", "--office", "15771l6d1")
    assert code == ExitCode.NEEDS_HUMAN and data["status"] == "confirmation_required"
    assert data["chosen"] == "first" and data["summary"]["time"] == "11:48"
    assert data["confirm_command"] == (
        "cita-dni book --office 15771L6D1 --date 2027-02-03 --time 11:48 --tramite dni --yes"
    )
    assert "GestionarCita_solicitar.action" not in site.paths()


def test_book_first_validates_its_options(profile: Profile) -> None:
    for args in (
        ("--first", "--office", "15771L6D1", "--yes"),  # el hueco podría cambiar
        ("--first", "--office", "15771L6D1", "--date", "2027-02-03"),
        ("--first",),
        ("--first", "--office", "15771L6D1", "--province", "15"),
        ("--first", "--office", "15771L6D1", "-w", "lun"),
        ("--office", "15771L6D1", "--date", "2027-02-03", "--time", "12:48", "-p", "15"),
        ("--office", "15771L6D1"),
    ):
        code, _ = run("book", *args)
        assert code == ExitCode.USAGE, args


def test_first_slot_picks_the_earliest_and_filters(profile: Profile) -> None:
    from datetime import date

    from cita_dni.errors import Rejected
    from cita_dni.models import Procedure, Slot

    slots = [
        Slot(date(2027, 1, 12), "10:00", "15381A6D1", "A CORUÑA"),
        Slot(date(2027, 1, 11), "12:00", "15771L6D1", "SANTIAGO"),
        Slot(date(2027, 1, 11), "09:30", "15381A6D1", "A CORUÑA"),
    ]

    class Stub:
        def quick(self, *args: object, **kwargs: object) -> tuple[list[Slot], str, None]:
            return list(slots), "", None

    def first(**kwargs: Any) -> Slot:
        options: dict[str, Any] = dict(
            province="15", office=None, localities=None, date_from=None, date_to=None,
            weekdays=None, hours=None,
        )  # fmt: skip
        options.update(kwargs)
        return cli._first_slot(Stub(), Procedure.DNI, **options)  # type: ignore[arg-type]

    assert (first().date, first().time) == (date(2027, 1, 11), "09:30")
    slots.clear()
    with pytest.raises(Rejected) as info:
        first()
    assert info.value.details["reason"] == "no_slots"


def test_profile_list_and_doctor_warn_before_expiry(profile: Profile) -> None:
    from datetime import date, timedelta

    soon = (date.today() + timedelta(days=20)).strftime("%d/%m/%Y")
    run(*HIJO[:-4], "--valid-until", soon, "--support", "BBB000000")
    listed = {p["name"]: p for p in run("profile", "list")[1]["profiles"]}
    assert listed["default"]["validity"] == "valid"
    assert listed["hijo"]["validity"] == "within_30_days"
    assert soon not in json.dumps(listed)  # no se da la fecha exacta

    _, data = run("--profile", "hijo", "doctor", "--offline")
    warn = [c for c in data["checks"] if c["name"] == "validity"]
    assert warn and warn[0]["status"] == "warn" and "30 días" in warn[0]["detail"]


def test_dumps_are_anonymized_unless_raw(profile: Profile, site: FakeSite, dirs: Path) -> None:
    from conftest import fixture

    logged_in()
    secret = "Documento 12345678Z · persona.real@correo.es · 611222333 · cita D246813"
    page = fixture("menu.html").replace("</body>", f"<p>{secret}</p></body>")
    site.routes["SeleccionOperacion.action"] = lambda r: httpx.Response(200, text=page)

    dump = dirs / "dump"
    code, _ = run("--dump-dir", str(dump), "status")
    assert code == 0
    saved = "".join(p.read_text() for p in dump.iterdir())
    assert "12345678" not in saved and "persona.real" not in saved and "611222333" not in saved
    assert "D246813" not in saved and "00000000T" in saved

    raw = dirs / "raw"
    run("--dump-dir", str(raw), "--dump-raw", "status")
    assert "12345678Z" in "".join(p.read_text() for p in raw.iterdir())


def test_captcha_drawing_keeps_one_terminal_line_per_row(monkeypatch: pytest.MonkeyPatch) -> None:
    import io

    from rich.console import Console

    from cita_dni.captcha import render_ansi
    from cita_dni.site import CaptchaChallenge

    image = Path(__file__).parent / "fixtures" / "captcha_sample.jpg"
    buffer = io.StringIO()
    console = Console(file=buffer, width=80, force_terminal=True, color_system="truecolor")
    monkeypatch.setattr(cli, "err", console)

    cli._show_captcha(CaptchaChallenge(image=image, audio=None, expires_in=600), open_image=False)

    drawing = render_ansi(image, max_width=80)
    assert drawing in buffer.getvalue()
    assert all(len(line.split("\x1b[38;2;")) - 1 <= 78 for line in drawing.splitlines())


def test_captcha_display_option_sends_the_real_image(
    profile: Profile, monkeypatch: pytest.MonkeyPatch
) -> None:
    import io

    from rich.console import Console

    buffer = io.StringIO()
    console = Console(file=buffer, width=200, force_terminal=True, color_system="truecolor")
    monkeypatch.setattr(cli, "err", console)
    monkeypatch.setattr(cli.Options, "interactive", property(lambda self: False))

    result = runner.invoke(cli.app, ["--format", "pretty", "login", "--captcha-display", "kitty"])

    assert result.exit_code == ExitCode.NEEDS_HUMAN
    assert "\x1b_Ga=T,f=100,q=2" in buffer.getvalue()
    assert "▀" not in buffer.getvalue()
