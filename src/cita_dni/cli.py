"""Interfaz de línea de comandos `cita-dni`.

Sigue las convenciones de los CLIs de servicios españoles pensados para agentes
(renfe-cli, vodafone-cli, booksy-cli...): por defecto cada comando escribe un único
documento JSON en stdout, los errores van a stderr como `{"error": {...}}` y el
código de salida está documentado. `--format pretty` es la salida para personas.
Los pasos que necesitan a una persona (captcha y confirmación de la cita) se
devuelven como estados (`captcha_required`, `confirmation_required`) en vez de
quedarse esperando.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, datetime
from pathlib import Path
from typing import Annotated, Any, NoReturn

import typer
from rich.console import Console
from rich.table import Table

from . import __version__
from .captcha import Display, detect_display, open_viewer, render
from .config import (
    DEFAULT_PROFILE,
    VALIDITY_TEXT,
    Profile,
    check_profile_name,
    list_profiles,
    load_profile,
    normalize_valid_until,
    profile_path,
    save_profile,
    split_document,
    write_private,
)
from .doctor import exit_code as doctor_exit_code
from .doctor import run_checks
from .errors import CitaError, ExitCode, ProfileError, Rejected, UsageError
from .ics import appointment_ics
from .models import Appointment, Office, Procedure, Slot
from .provinces import PROVINCES, find_province
from .session import SessionStore
from .site import DEFAULT_MIN_INTERVAL, CaptchaChallenge, CaptchaInvalid, SiteClient

app = typer.Typer(
    help="Cita previa para renovar el DNI o el pasaporte (citapreviadnie.es).\n\n"
    "Flujo típico: `profile set` una vez → `login` (captcha resuelto por una persona) → "
    "`quick`/`slots` → `book`.",
    no_args_is_help=True,
    add_completion=False,
    rich_markup_mode=None,
    pretty_exceptions_enable=False,
)
profile_app = typer.Typer(
    help="Datos del documento del solicitante (archivo local, permisos 600).", no_args_is_help=True
)
app.add_typer(profile_app, name="profile")

out = Console()
err = Console(stderr=True)

WEEKDAYS = {"lun": 0, "mar": 1, "mie": 2, "mié": 2, "jue": 3, "vie": 4, "sab": 5, "sáb": 5}


FORMATS = ("json", "pretty")
FORMAT_ENV = "CITA_DNI_FORMAT"
PROFILE_ENV = "CITA_DNI_PROFILE"


@dataclass
class Options:
    format: str = "json"
    dump_dir: Path | None = None
    min_interval: float = DEFAULT_MIN_INTERVAL
    profile: str = DEFAULT_PROFILE
    dump_raw: bool = False

    def command(self, rest: str) -> str:
        """Comando completo para sugerir, con `--profile` si no es el perfil por defecto."""
        if self.profile == DEFAULT_PROFILE:
            return f"cita-dni {rest}"
        return f"cita-dni --profile {self.profile} {rest}"

    def adapt(self, text: str) -> str:
        """Ajusta las sugerencias `cita-dni ...` de un texto al perfil en uso."""
        if self.profile == DEFAULT_PROFILE:
            return text
        # `profile list` y `profile remove` no dependen del perfil en uso.
        return re.sub(
            r"`cita-dni (?!profile (?:list|remove))", f"`cita-dni --profile {self.profile} ", text
        )

    @property
    def json(self) -> bool:
        return self.format == "json"

    @property
    def interactive(self) -> bool:
        """Preguntas en la terminal solo con salida para personas: en JSON (agentes,
        scripts) nunca se espera una respuesta por stdin."""
        return not self.json and sys.stdin.isatty() and sys.stdout.isatty()


def _write_json(stream: Any, payload: dict[str, Any]) -> None:
    stream.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    stream.flush()


def _opts(ctx: typer.Context) -> Options:
    obj = ctx.find_root().obj
    return obj if isinstance(obj, Options) else Options()


def _emit(
    opts: Options,
    data: dict[str, Any],
    human: Callable[[], None] | None = None,
    *,
    exit_code: int = ExitCode.OK,
) -> None:
    if opts.json:
        if isinstance(data.get("next_step"), str):
            data = {**data, "next_step": opts.adapt(data["next_step"])}
        _write_json(
            sys.stdout, {"ok": exit_code == ExitCode.OK, "profile_name": opts.profile, **data}
        )
    elif human:
        human()
    if exit_code:
        raise typer.Exit(exit_code)


def _then(*actions: Callable[[], object]) -> Callable[[], None]:
    def run() -> None:
        for action in actions:
            action()

    return run


def _fail(opts: Options, error: CitaError) -> NoReturn:
    """Errores: en JSON, `{"error": {...}}` en stderr y stdout vacío."""
    if error.hint:
        error.hint = opts.adapt(error.hint)
    if opts.json:
        _write_json(sys.stderr, {"error": error.to_dict()})
    else:
        err.print(f"[bold red]Error:[/] {error.message}", highlight=False)
        if error.hint:
            err.print(f"[dim]{error.hint}[/]", highlight=False)
        for key, value in error.details.items():
            err.print(f"[dim]{key}: {value}[/]", highlight=False)
    raise typer.Exit(error.exit_code)


def _run(ctx: typer.Context, fn: Callable[[Options], None]) -> None:
    opts = _opts(ctx)
    try:
        fn(opts)
    except typer.Exit:
        raise
    except CitaError as error:
        _fail(opts, error)
    except (KeyboardInterrupt, EOFError, typer.Abort):
        _fail(opts, _Cancelled("Cancelado por la persona usuaria."))
    except Exception as exc:  # pragma: no cover - red de seguridad
        _fail(opts, CitaError(f"Error inesperado: {exc.__class__.__name__}: {exc}"))


class _Cancelled(CitaError):
    code = "cancelled_by_user"
    exit_code = ExitCode.CANCELLED


def _client(opts: Options, store: SessionStore | None = None) -> SiteClient:
    return SiteClient(
        store or SessionStore(profile=opts.profile),
        min_interval=opts.min_interval,
        dump_dir=opts.dump_dir,
        dump_raw=opts.dump_raw,
        dump_known=_dump_known(opts) if opts.dump_dir and not opts.dump_raw else None,
    )


def _dump_known(opts: Options) -> dict[str, str]:
    """Valores exactos del perfil y su sustituto sintético, para anonimizar los volcados."""
    try:
        profile = load_profile(profile_path(opts.profile))
    except ProfileError:
        return {}
    return {
        profile.number + profile.letter: "00000000T",
        profile.number: "00000000",
        profile.support_number: "AAA000000",
        **({profile.valid_until: "01/01/2030"} if profile.valid_until != "PERMANENTE" else {}),
        profile.phone: "600000000",
        profile.email: "persona@example.com",
    }


def _load_profile(opts: Options) -> Profile:
    try:
        return load_profile(profile_path(opts.profile))
    except ProfileError as exc:
        if opts.profile != DEFAULT_PROFILE and not profile_path(opts.profile).exists():
            exc.message = f"No hay un perfil llamado {opts.profile!r}."
            exc.hint = (
                "Créalo con `cita-dni profile set` (en una terminal pregunta los datos de esa "
                "persona) o mira los que hay con `cita-dni profile list`."
            )
        raise


def _parse_date(value: str | None) -> date | None:
    if not value:
        return None
    value = value.strip().lower()
    if value in ("hoy", "today"):
        return date.today()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    raise UsageError(f"Fecha no válida: {value!r}. Usa AAAA-MM-DD o dd/mm/aaaa.")


def _parse_time(value: str) -> str:
    match = re.fullmatch(r"(\d{1,2}):(\d{2})", value.strip())
    if not match:
        raise UsageError(f"Hora no válida: {value!r}. Usa HH:MM.")
    return f"{int(match.group(1)):02d}:{match.group(2)}"


def _parse_weekdays(values: list[str] | None) -> list[int] | None:
    if not values:
        return None
    result: list[int] = []
    for raw in values:
        for item in raw.split(","):
            key = item.strip().lower()[:3]
            if key not in WEEKDAYS:
                raise UsageError(
                    f"Día de la semana no válido: {item!r} (lun, mar, mie, jue, vie, sab)."
                )
            result.append(WEEKDAYS[key])
    return result


def _parse_hours(value: str | None) -> list[int] | None:
    if not value:
        return None
    match = re.fullmatch(r"(\d{1,2})\s*-\s*(\d{1,2})", value.strip())
    if not match:
        raise UsageError("Las horas se indican como rango, por ejemplo 9-14.")
    start, end = int(match.group(1)), int(match.group(2))
    if not 0 <= start <= end <= 23:
        raise UsageError("Rango de horas no válido.")
    return list(range(start, end + 1))


def _procedure(value: str) -> Procedure:
    aliases = {
        "dni": "dni",
        "pasaporte": "pasaporte",
        "passport": "pasaporte",
        "ambos": "ambos",
        "both": "ambos",
        "dni+pasaporte": "ambos",
    }
    key = aliases.get(value.strip().lower())
    if not key:
        raise UsageError("Trámite no válido: usa dni, pasaporte o ambos.")
    return Procedure(key)


def _slots_table(slots: list[Slot], title: str) -> Table:
    table = Table(title=title, title_justify="left")
    table.add_column("Fecha")
    table.add_column("Hora")
    table.add_column("Oficina")
    table.add_column("Código")
    for slot in slots:
        table.add_row(_fmt_date(slot.date), slot.time, slot.office_name, slot.office_code)
    return table


ProcedureOpt = Annotated[
    str, typer.Option("--tramite", "-t", help="dni, pasaporte o ambos (agendas distintas).")
]


# --- opciones globales -----------------------------------------------------------


def _version(value: bool) -> None:
    if value:
        sys.stdout.write(f"cita-dni {__version__}\n")
        raise typer.Exit()


def _check_profile(value: str) -> str:
    try:
        return check_profile_name(value)
    except UsageError as exc:
        raise typer.BadParameter(exc.message) from None


def _check_format(value: str) -> str:
    value = value.strip().lower()
    if value not in FORMATS:
        raise typer.BadParameter(f"usa {' o '.join(FORMATS)}")
    return value


@app.callback()
def main_options(
    ctx: typer.Context,
    output_format: Annotated[
        str,
        typer.Option(
            "--format",
            "-f",
            envvar=FORMAT_ENV,
            callback=_check_format,
            help="json (por defecto: un documento por comando en stdout, errores en stderr) "
            "o pretty (tablas y preguntas para personas). Fíjalo con CITA_DNI_FORMAT.",
        ),
    ] = "json",
    json_output: Annotated[
        bool,
        typer.Option("--json", hidden=True, help="Alias de --format json."),
    ] = False,
    profile: Annotated[
        str,
        typer.Option(
            "--profile",
            "-P",
            envvar=PROFILE_ENV,
            callback=_check_profile,
            help="Persona para la que se actúa (perfil con sus datos y su propia sesión). "
            "Por defecto, `default`. Ver `cita-dni profile list`.",
        ),
    ] = DEFAULT_PROFILE,
    dump_dir: Annotated[
        Path | None,
        typer.Option(
            "--dump-dir",
            help="Guarda las páginas recibidas para depurar o adjuntarlas a una incidencia, "
            "anonimizadas (documento, móvil, correo, validez, soporte y números de cita "
            "sustituidos). Revísalas antes de compartirlas.",
        ),
    ] = None,
    dump_raw: Annotated[
        bool,
        typer.Option(
            "--dump-raw",
            help="Con --dump-dir, guarda las páginas tal cual, con tus datos. Solo para "
            "depurar en local: no las compartas.",
        ),
    ] = False,
    min_interval: Annotated[
        float,
        typer.Option(
            "--min-interval",
            min=1.0,
            envvar="CITA_DNI_MIN_INTERVAL",
            help="Segundos mínimos entre peticiones a la web.",
        ),
    ] = DEFAULT_MIN_INTERVAL,
    version: Annotated[
        bool,
        typer.Option("--version", callback=_version, is_eager=True, help="Muestra la versión."),
    ] = False,
) -> None:
    ctx.obj = Options(
        format="json" if json_output else output_format,
        dump_dir=dump_dir,
        min_interval=min_interval,
        profile=profile,
        dump_raw=dump_raw,
    )


# --- perfil ----------------------------------------------------------------------


@profile_app.command("set")
def profile_set(
    ctx: typer.Context,
    dni: Annotated[str | None, typer.Option(help="DNI con letra, p. ej. 12345678Z.")] = None,
    nie: Annotated[str | None, typer.Option(help="NIE con letras, p. ej. X1234567L.")] = None,
    team: Annotated[
        str | None,
        typer.Option("--team", help="Equipo de expedición (reverso del DNI, 9 caracteres)."),
    ] = None,
    valid_until: Annotated[
        str | None, typer.Option("--valid-until", help="Fecha de validez: dd/mm/aaaa o PERMANENTE.")
    ] = None,
    support: Annotated[
        str | None, typer.Option("--support", help="Número de soporte (anverso, p. ej. AAA000000).")
    ] = None,
    support_letter: Annotated[
        str | None, typer.Option("--support-letter", help="Solo NIE: letra del soporte, C o E.")
    ] = None,
    phone: Annotated[
        str | None, typer.Option(help="Móvil para el justificante (9 cifras).")
    ] = None,
    email: Annotated[str | None, typer.Option(help="Correo para el justificante.")] = None,
) -> None:
    """Crea o actualiza un perfil. Solo cambia los campos indicados.

    Sin opciones y en una terminal, pregunta los datos (no quedan en el historial). Para otra
    persona: `cita-dni --profile hijo profile set`.
    """

    def run(opts: Options) -> None:
        nonlocal dni, team, valid_until, support, phone, email
        given = (dni, nie, team, valid_until, support, support_letter, phone, email)
        if all(v is None for v in given) and opts.interactive:
            # Evita que los datos queden en el historial de la shell o en `ps`.
            who = "" if opts.profile == DEFAULT_PROFILE else f" del perfil {opts.profile!r}"
            err.print(f"Datos del DNI{who} (Enter deja el valor actual):")
            dni = typer.prompt("DNI con letra", default="", show_default=False, err=True) or None
            team = (
                typer.prompt("Equipo de expedición", default="", show_default=False, err=True)
                or None
            )
            valid_until = (
                typer.prompt(
                    "Fecha de validez (dd/mm/aaaa)", default="", show_default=False, err=True
                )
                or None
            )
            support = (
                typer.prompt("Número de soporte", default="", show_default=False, err=True) or None
            )
            phone = typer.prompt("Móvil", default="", show_default=False, err=True) or None
            email = typer.prompt("Correo", default="", show_default=False, err=True) or None
        target = profile_path(opts.profile)
        try:
            current = load_profile(target) if target.exists() else None
        except ProfileError:
            current = None
        if dni and nie:
            raise UsageError("Indica --dni o --nie, no ambos.")
        base = current or Profile(doc_type="nie" if nie else "dni", number="", letter="")
        changes: dict[str, str] = {}
        if dni or nie:
            doc_type = "nie" if nie else "dni"
            number, letter = split_document(str(nie or dni), doc_type)
            changes.update(doc_type=doc_type, number=number, letter=letter)
        if team is not None:
            changes["team"] = team.strip().upper()
        if valid_until is not None:
            changes["valid_until"] = normalize_valid_until(valid_until)
        if support is not None:
            changes["support_number"] = support.strip().upper()
        if support_letter is not None:
            changes["support_letter"] = support_letter.strip().upper()
        if phone is not None:
            changes["phone"] = _normalize_phone(phone) if phone.strip() else ""
        if email is not None:
            changes["email"] = email.strip()
        path = save_profile(replace(base, **changes), target)
        profile = load_profile(path)
        _emit(
            opts,
            {"status": "saved", "path": str(path), "profile": profile.masked()},
            lambda: out.print(f"Perfil guardado en {path}\n{profile.masked()}"),
        )

    _run(ctx, run)


@profile_app.command("show")
def profile_show(ctx: typer.Context) -> None:
    """Muestra el perfil con los datos enmascarados."""

    def run(opts: Options) -> None:
        profile = _load_profile(opts)
        path = profile_path(opts.profile)
        data = {"status": "ok", "path": str(path), "profile": profile.masked()}

        def human() -> None:
            out.print(f"Perfil {opts.profile}: {path}")
            for key, value in profile.masked().items():
                out.print(f"  {key}: {value}")

        _emit(opts, data, human)

    _run(ctx, run)


@profile_app.command("list")
def profile_list(ctx: typer.Context) -> None:
    """Lista los perfiles (una persona cada uno) con el documento enmascarado."""

    def run(opts: Options) -> None:
        items: list[dict[str, Any]] = []
        for name in list_profiles():
            item: dict[str, Any] = {"name": name, "path": str(profile_path(name))}
            try:
                masked = load_profile(profile_path(name)).masked()
                item.update(
                    type=masked["type"], document=masked["document"], validity=masked["validity"]
                )
            except ProfileError as exc:
                item["error"] = exc.message
            state = SessionStore(profile=name).load()
            item["logged_in"] = state.is_alive()
            items.append(item)

        def human() -> None:
            if not items:
                out.print("No hay perfiles: crea uno con `cita-dni profile set`.")
            for item in items:
                session = "sesión activa" if item["logged_in"] else "sin sesión"
                doc = item.get("document") or item.get("error", "")
                validity = VALIDITY_TEXT.get(item.get("validity", ""), "")
                out.print(f"{item['name']:<12} {doc:<12} {session:<14} {validity}", highlight=False)

        _emit(opts, {"status": "ok", "profiles": items}, human)

    _run(ctx, run)


@profile_app.command("remove")
def profile_remove(
    ctx: typer.Context,
    name: Annotated[str, typer.Argument(help="Perfil que se borra.")],
    yes: Annotated[bool, typer.Option("--yes", help="Borra sin preguntar.")] = False,
) -> None:
    """Borra un perfil y su estado local (sesión, captcha y justificantes PDF de esa persona).

    No toca las citas que tenga en la web: anúlalas antes con `cancel` si hace falta.
    """

    def run(opts: Options) -> None:
        target = check_profile_name(name)
        path = profile_path(target)
        store = SessionStore(profile=target)
        if not path.exists() and not store.path.exists():
            raise UsageError(
                f"No hay un perfil llamado {target!r}.",
                hint="Mira los que hay con `cita-dni profile list`.",
            )
        data: dict[str, Any] = {"removed_profile": target, "path": str(path)}
        if not yes:
            if not opts.interactive:
                _emit(
                    opts,
                    {
                        "status": "confirmation_required",
                        **data,
                        "next_step": "Borra datos personales de esa persona: pide confirmación "
                        "y repite con --yes.",
                    },
                    lambda: err.print("Repite con --yes para borrarlo."),
                    exit_code=ExitCode.NEEDS_HUMAN,
                )
            if not typer.confirm(f"¿Borrar el perfil {target!r}?", default=False, err=True):
                _emit(
                    opts,
                    {"status": "cancelled_by_user", **data},
                    lambda: out.print("No se ha borrado nada."),
                )
                return
        fd = store.lock()  # que ningún comando de esa persona esté usando la sesión
        try:
            path.unlink(missing_ok=True)
            store.clear_profile_files()
        finally:
            store.unlock(fd)
        _emit(
            opts,
            {"status": "removed", **data},
            lambda: out.print(f"Perfil {target!r} borrado."),
        )

    _run(ctx, run)


# --- sesión ----------------------------------------------------------------------


def _captcha_payload(
    challenge: CaptchaChallenge, previous_error: str | None = None
) -> dict[str, Any]:
    data: dict[str, Any] = {
        "status": "captcha_required",
        "captcha_image": str(challenge.image),
        "expires_in_seconds": challenge.expires_in,
        "next_step": "Muestra la imagen a la persona usuaria y ejecuta "
        "`cita-dni login --captcha <TEXTO>` con lo que ella lea. No intentes resolverlo tú.",
    }
    if challenge.audio:
        data["captcha_audio"] = str(challenge.audio)
    if previous_error:
        data["previous_error"] = previous_error
    return data


def _show_captcha(
    challenge: CaptchaChallenge, open_image: bool, display: Display = Display.AUTO
) -> None:
    err.print("\nCaptcha (escribe los caracteres que veas):")
    if err.is_terminal:
        with contextlib.suppress(Exception):  # la imagen sigue disponible en el archivo
            if display is Display.AUTO:
                display = detect_display()
            # Directo a la terminal: Rich contaría los códigos como texto y partiría las líneas.
            err.file.write(render(challenge.image, display, max_width=err.width) + "\n")
            err.file.flush()
    err.print(f"[dim]Imagen: {challenge.image}[/]")
    if challenge.audio:
        err.print(f"[dim]Audio: {challenge.audio}[/]")
    if open_image:
        open_viewer(challenge.image)


@app.command()
def login(
    ctx: typer.Context,
    captcha: Annotated[
        str | None,
        typer.Option("--captcha", "-c", help="Texto del captcha que ha leído una persona."),
    ] = None,
    new: Annotated[bool, typer.Option("--new", help="Empieza de cero aunque haya sesión.")] = False,
    audio: Annotated[
        bool, typer.Option("--audio", help="Descarga también el captcha en audio.")
    ] = False,
    open_image: Annotated[
        bool, typer.Option("--open", help="Abre la imagen con el visor.")
    ] = False,
    captcha_display: Annotated[
        Display,
        typer.Option(
            "--captcha-display",
            envvar="CITA_DNI_CAPTCHA_DISPLAY",
            case_sensitive=False,
            help="Cómo dibujar el captcha: auto (detecta la terminal), kitty, iterm, sixel o "
            "blocks (caracteres de colores, a tamaño completo).",
        ),
    ] = Display.AUTO,
) -> None:
    """Inicia sesión con los datos del perfil. El captcha lo resuelve siempre una persona.

    Sin --captcha (o en modo interactivo) descarga un captcha y lo muestra/guarda;
    con --captcha completa el login con el captcha descargado antes.
    """

    def run(opts: Options) -> None:
        profile = _load_profile(opts)
        with _client(opts) as client:
            if captcha:
                try:
                    client.finish_login(profile, captcha)
                except CaptchaInvalid as exc:
                    message = exc.message
                    challenge = client.new_captcha(audio=audio)
                    _emit(
                        opts,
                        _captcha_payload(challenge, exc.message),
                        _then(
                            lambda: _show_captcha(challenge, open_image, captcha_display),
                            lambda: err.print(f"[red]{message}[/] Vuelve a intentarlo."),
                        ),
                        exit_code=ExitCode.NEEDS_HUMAN,
                    )
                _logged_in(opts, client)
                return
            if not new and client.state.is_alive() and client.check():
                _logged_in(opts, client, already=True)
                return
            challenge = client.start_login(profile.doc_type, audio=audio)
            if not opts.interactive:
                _emit(
                    opts,
                    _captcha_payload(challenge),
                    _then(
                        lambda: _show_captcha(challenge, open_image, captcha_display),
                        lambda: err.print(
                            f"Completa con: {opts.command('login --captcha <TEXTO>')}"
                        ),
                    ),
                    exit_code=ExitCode.NEEDS_HUMAN,
                )
            for _ in range(5):
                _show_captcha(challenge, open_image, captcha_display)
                answer = typer.prompt(
                    "Captcha (vacío para pedir otro)", default="", show_default=False, err=True
                ).strip()
                if not answer:
                    challenge = client.new_captcha(audio=audio)
                    continue
                try:
                    client.finish_login(profile, answer)
                except CaptchaInvalid as exc:
                    err.print(f"[red]{exc.message}[/]")
                    challenge = client.new_captcha(audio=audio)
                    continue
                _logged_in(opts, client)
                return
            raise UsageError("Demasiados intentos de captcha; vuelve a ejecutar `cita-dni login`.")

    _run(ctx, run)


def _logged_in(opts: Options, client: SiteClient, *, already: bool = False) -> None:
    data = {
        "status": "logged_in",
        "already": already,
        "expires_in_seconds": client.state.expires_in(),
    }
    _emit(
        opts,
        data,
        lambda: out.print(
            "Sesión iniciada." if not already else "Ya había una sesión activa.",
            "Caduca tras 10 minutos sin actividad.",
        ),
    )


@app.command()
def status(ctx: typer.Context) -> None:
    """Comprueba si la sesión sigue activa en la web (y la mantiene viva)."""

    def run(opts: Options) -> None:
        with _client(opts) as client:
            alive = client.state.is_alive() and client.check()
            data = {
                "status": "logged_in" if alive else "logged_out",
                "logged_in": alive,
                "expires_in_seconds": client.state.expires_in() if alive else 0,
            }
            _emit(
                opts,
                data,
                lambda: out.print(
                    "Sesión activa." if alive else "Sin sesión: ejecuta `cita-dni login`."
                ),
            )

    _run(ctx, run)


@app.command()
def logout(ctx: typer.Context) -> None:
    """Cierra la sesión en la web y borra las cookies locales."""

    def run(opts: Options) -> None:
        with _client(opts) as client:
            client.logout()
        _emit(opts, {"status": "logged_out"}, lambda: out.print("Sesión cerrada."))

    _run(ctx, run)


@app.command()
def doctor(
    ctx: typer.Context,
    offline: Annotated[
        bool, typer.Option("--offline", help="No consulta la web (ninguna petición).")
    ] = False,
) -> None:
    """Comprueba instalación, perfil, estado local y que la web responde (1 petición).

    No enseña datos personales. Termina con 0 si no hay fallos (los avisos no cuentan).
    """

    def run(opts: Options) -> None:
        checks = run_checks(
            lambda store: _client(opts, store), offline=offline, profile=opts.profile
        )
        code = doctor_exit_code(checks)

        def human() -> None:
            marks = {"ok": "[green]✓[/]", "warn": "[yellow]![/]", "fail": "[red]✗[/]"}
            for check in checks:
                out.print(f"{marks[check.status]} {check.name}: {check.detail}", highlight=False)
                if check.hint and check.status != "ok":
                    out.print(f"    [dim]{check.hint}[/]", highlight=False)

        _emit(
            opts,
            {
                "status": "ok" if code == ExitCode.OK else "problems",
                "checks": [c.to_dict() for c in checks],
            },
            human,
            exit_code=code,
        )

    _run(ctx, run)


# --- consultas -------------------------------------------------------------------


@app.command()
def provinces(ctx: typer.Context) -> None:
    """Lista las provincias y sus códigos (no necesita sesión)."""

    def run(opts: Options) -> None:
        def human() -> None:
            for province in PROVINCES:
                out.print(f"{province.code}  {province.name}")

        _emit(opts, {"status": "ok", "provinces": [p.to_dict() for p in PROVINCES]}, human)

    _run(ctx, run)


@app.command()
def offices(
    ctx: typer.Context,
    province: Annotated[str, typer.Option("--province", "-p", help="Código o nombre.")],
    tramite: ProcedureOpt = "dni",
) -> None:
    """Lista las oficinas (unidades de documentación) de una provincia."""

    def run(opts: Options) -> None:
        prov = find_province(province)
        procedure = _procedure(tramite)
        with _client(opts) as client:
            result = client.offices(prov, procedure)

        def human() -> None:
            table = Table(
                title=f"Oficinas de {prov.name} ({procedure.value})", title_justify="left"
            )
            for col in ("Código", "Oficina", "Dirección", "Horario", "Disponibilidad"):
                table.add_column(col)
            for o in result:
                table.add_row(o.code, o.name, o.address, o.hours, o.availability)
            out.print(table)

        _emit(
            opts,
            {
                "status": "ok",
                "province": prov.to_dict(),
                "procedure": procedure.value,
                "offices": [o.to_dict() for o in result],
            },
            human,
        )

    _run(ctx, run)


@app.command()
def slots(
    ctx: typer.Context,
    office: Annotated[str, typer.Option("--office", "-o", help="Código de la oficina.")],
    tramite: ProcedureOpt = "dni",
    date_from: Annotated[str | None, typer.Option("--from", help="Desde (AAAA-MM-DD).")] = None,
    date_to: Annotated[str | None, typer.Option("--to", help="Hasta (AAAA-MM-DD).")] = None,
    days: Annotated[
        int,
        typer.Option(
            "--days",
            min=1,
            max=15,
            help="Máximo de días con hueco a consultar (1 petición por día).",
        ),
    ] = 3,
) -> None:
    """Horas libres de una oficina, día a día."""

    def run(opts: Options) -> None:
        procedure = _procedure(tramite)
        start, end = _parse_date(date_from), _parse_date(date_to)
        with _client(opts) as client:
            off, found, pending, more_months = client.slots(
                office.upper(), procedure, date_from=start, date_to=end, max_days=days
            )

        def human() -> None:
            if found:
                out.print(_slots_table(found, f"Huecos en {off.name} ({procedure.value})"))
            else:
                out.print(f"No hay huecos en {off.name} con esos filtros.")
            if pending:
                out.print(
                    f"Más días con hueco sin consultar: "
                    f"{', '.join(d.strftime('%d/%m') for d in pending)} (usa --days o --from)"
                )

        _emit(
            opts,
            {
                "status": "ok",
                "procedure": procedure.value,
                "office": _office(off),
                "slots": [s.to_dict() for s in found],
                "more_days": [d.isoformat() for d in pending],
                "more_months": [m.strftime("%Y-%m") for m in more_months],
            },
            human,
        )

    _run(ctx, run)


def _office(office: Office) -> dict[str, Any]:
    return office.to_dict()


@app.command()
def quick(
    ctx: typer.Context,
    province: Annotated[str, typer.Option("--province", "-p", help="Código o nombre.")],
    locality: Annotated[
        list[str] | None,
        typer.Option(
            "--locality",
            "-l",
            help="Localidad (repetible). Por defecto, todas las de la provincia.",
        ),
    ] = None,
    tramite: ProcedureOpt = "dni",
    date_from: Annotated[str | None, typer.Option("--from", help="Desde (AAAA-MM-DD).")] = None,
    weekday: Annotated[
        list[str] | None,
        typer.Option(
            "--weekday", "-w", help="lun, mar, mie, jue, vie, sab (repetible o separado por comas)."
        ),
    ] = None,
    hours: Annotated[
        str | None, typer.Option("--hours", help="Rango de horas, p. ej. 9-14.")
    ] = None,
) -> None:
    """Cita rápida: primeros huecos libres en las localidades de una provincia (1 consulta)."""

    def run(opts: Options) -> None:
        prov = find_province(province)
        procedure = _procedure(tramite)
        with _client(opts) as client:
            found, notice, options = client.quick(
                prov,
                procedure,
                localities=locality,
                date_from=_parse_date(date_from),
                weekdays=_parse_weekdays(weekday),
                hours=_parse_hours(hours),
            )

        def human() -> None:
            if found:
                out.print(
                    _slots_table(found, f"Primeros huecos en {prov.name} ({procedure.value})")
                )
            else:
                out.print(notice or "No hay huecos con esos filtros.")

        _emit(
            opts,
            {
                "status": "ok",
                "province": prov.to_dict(),
                "procedure": procedure.value,
                "slots": [s.to_dict() for s in found],
                "notice": notice or None,
                "localities": list(options.localities),
            },
            human,
        )

    _run(ctx, run)


# --- reserva ---------------------------------------------------------------------


@app.command()
def book(
    ctx: typer.Context,
    office: Annotated[
        str | None, typer.Option("--office", "-o", help="Código de la oficina.")
    ] = None,
    day: Annotated[str | None, typer.Option("--date", "-d", help="Fecha (AAAA-MM-DD).")] = None,
    time_: Annotated[str | None, typer.Option("--time", help="Hora (HH:MM).")] = None,
    first: Annotated[
        bool,
        typer.Option(
            "--first",
            help="Busca y prepara el primer hueco libre: con --province (cita rápida; admite "
            "-l, --from, --to, -w y --hours) o con --office (admite --from y --to). Siempre se "
            "detiene en el resumen; se confirma con el comando exacto que devuelve.",
        ),
    ] = False,
    province: Annotated[
        str | None, typer.Option("--province", "-p", help="Con --first: código o nombre.")
    ] = None,
    locality: Annotated[
        list[str] | None,
        typer.Option("--locality", "-l", help="Con --first y --province: localidad (repetible)."),
    ] = None,
    date_from: Annotated[
        str | None, typer.Option("--from", help="Con --first: desde (AAAA-MM-DD).")
    ] = None,
    date_to: Annotated[
        str | None, typer.Option("--to", help="Con --first: hasta (AAAA-MM-DD).")
    ] = None,
    weekday: Annotated[
        list[str] | None,
        typer.Option("--weekday", "-w", help="Con --first y --province: lun, mar, mie..."),
    ] = None,
    hours: Annotated[
        str | None, typer.Option("--hours", help="Con --first y --province: p. ej. 9-14.")
    ] = None,
    tramite: ProcedureOpt = "dni",
    phone: Annotated[str | None, typer.Option(help="Móvil (por defecto, el del perfil).")] = None,
    email: Annotated[str | None, typer.Option(help="Correo (por defecto, el del perfil).")] = None,
    no_contact: Annotated[
        bool, typer.Option("--no-contact", help="No enviar móvil ni correo (sin justificante).")
    ] = False,
    receipt: Annotated[
        Path | None,
        typer.Option(
            "--receipt",
            help="Dónde guardar el justificante PDF (por defecto, en el directorio "
            "de estado: receipts/cita-<número>.pdf).",
        ),
    ] = None,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Llega al resumen de la web pero no confirma.")
    ] = False,
    yes: Annotated[
        bool,
        typer.Option(
            "--yes",
            help="Confirma la cita sin preguntar. Úsalo solo con el visto bueno de la "
            "persona usuaria.",
        ),
    ] = False,
) -> None:
    """Reserva una cita. Sin --yes se detiene en el resumen y pide confirmación.

    Con un hueco concreto: --office, --date y --time. Con --first, el primer hueco libre.
    """

    def run(opts: Options) -> None:
        procedure = _procedure(tramite)
        filters = {
            "--province": province,
            "--locality": locality,
            "--from": date_from,
            "--to": date_to,
            "--weekday": weekday,
            "--hours": hours,
        }
        when: date | None = None
        hour = ""
        if first:
            if day or time_:
                raise UsageError("Con --first no se indican --date ni --time.")
            if yes:
                raise UsageError(
                    "--first no se combina con --yes: el hueco podría cambiar entre la búsqueda "
                    "y la confirmación.",
                    hint="Ejecuta --first sin --yes y confirma con el comando exacto que devuelve "
                    "(`confirm_command`).",
                )
            if bool(province) == bool(office):
                raise UsageError("Con --first indica --province o --office (uno de los dos).")
            if office and (locality or weekday or hours):
                raise UsageError("Con --office solo se pueden filtrar fechas (--from y --to).")
        else:
            used = [name for name, value in filters.items() if value]
            if used:
                raise UsageError(f"{', '.join(used)} solo se usan con --first.")
            if not office or not day or not time_:
                raise UsageError(
                    "Indica --office, --date y --time, o usa --first para el primer hueco libre."
                )
            when = _parse_date(day)
            if when is None:
                raise UsageError("Indica la fecha con --date AAAA-MM-DD.")
            hour = _parse_time(time_)
        start, end = _parse_date(date_from), _parse_date(date_to)
        profile = _load_profile(opts)
        contact_phone = "" if no_contact else (phone if phone is not None else profile.phone)
        contact_email = "" if no_contact else (email if email is not None else profile.email)
        if phone is not None and not no_contact:
            contact_phone = _normalize_phone(phone)
        if email is not None and email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            raise UsageError("El correo electrónico no parece válido.")
        with _client(opts) as client:
            chosen: Slot | None = None
            if first:
                chosen = _first_slot(
                    client,
                    procedure,
                    province=province,
                    office=office,
                    localities=locality,
                    date_from=start,
                    date_to=end,
                    weekdays=_parse_weekdays(weekday),
                    hours=_parse_hours(hours),
                )
                summary = client.prepare_booking(
                    chosen.office_code, procedure, chosen.date, chosen.time
                )
            else:
                assert office is not None and when is not None
                summary = client.prepare_booking(office.upper(), procedure, when, hour)
            confirm = opts.command(
                f"book --office {summary.office_code} --date {summary.date.isoformat()} "
                f"--time {summary.time} --tramite {procedure.value}"
                + (" --no-contact" if no_contact else "")
                + " --yes"
            )
            data: dict[str, Any] = {
                "summary": summary.to_dict(),
                "contact": {"phone": _hide(contact_phone), "email": _hide(contact_email)},
                "privacy_notice": PRIVACY_NOTICE,
                "confirm_command": confirm,
            }
            if first:
                data["chosen"] = "first"

            def show_summary() -> None:
                out.print("[bold]Resumen de la cita[/]")
                out.print(f"  Oficina: {summary.office_name} ({summary.office_code})")
                out.print(f"  Fecha:   {_fmt_date(summary.date)} a las {summary.time}")
                out.print(f"  Trámite: {summary.procedure} · {summary.expedition_type}")
                out.print(f"  Documento: {summary.document}")
                out.print(
                    f"  Justificante a: {_hide(contact_phone) or '-'} / "
                    f"{_hide(contact_email) or '-'}"
                )
                out.print(f"[dim]  {PRIVACY_NOTICE}[/]")

            if dry_run:
                _emit(
                    opts,
                    {"status": "dry_run", **data},
                    _then(
                        show_summary, lambda: out.print("[dim]--dry-run: no se ha confirmado.[/]")
                    ),
                )
                return
            if not yes:
                if not opts.interactive:
                    _emit(
                        opts,
                        {
                            "status": "confirmation_required",
                            **data,
                            "next_step": "Enseña el resumen (y el aviso de privacidad) a la "
                            "persona usuaria, pide su confirmación explícita y ejecuta "
                            "`confirm_command`"
                            + (
                                ", con las mismas --phone/--email."
                                if phone is not None or email is not None
                                else "."
                            ),
                        },
                        _then(show_summary, lambda: err.print(f"Para confirmar: {confirm}")),
                        exit_code=ExitCode.NEEDS_HUMAN,
                    )
                show_summary()
                if not typer.confirm("¿Confirmar esta cita?", default=False, err=True):
                    _emit(
                        opts,
                        {"status": "cancelled_by_user", **data},
                        lambda: out.print("No se ha reservado nada."),
                    )
                    return
            result = client.confirm_booking(summary, phone=contact_phone, email=contact_email)
            receipt_path: Path | None = None
            receipt_error: str | None = None
            ics_path: Path | None = None
            if result.appointment:
                target = receipt or client.store.file("receipts") / (
                    f"cita-{result.appointment.number}.pdf"
                )
                try:
                    receipt_path = client.booking_receipt(target)
                except CitaError as exc:  # la cita ya está reservada: solo avisar
                    receipt_error = exc.message
                if not result.mismatch:
                    ics_path = target.with_suffix(".ics")
                    write_private(
                        ics_path,
                        appointment_ics(
                            result.appointment,
                            address=summary.office_address,
                            cancel_command=opts.command(
                                f"cancel --number {result.appointment.number}"
                            ),
                        ),
                    )
        booked = result.appointment if not result.mismatch else None
        payload: dict[str, Any] = {
            "status": "booked" if booked else "uncertain",
            **data,
            "number": result.reference,
            "site_title": result.title,
            "raw_page": str(result.raw_path),
        }
        if booked:
            payload["appointment"] = booked.to_dict()
            payload["receipt_pdf"] = str(receipt_path.resolve()) if receipt_path else None
            payload["calendar_ics"] = str(ics_path.resolve()) if ics_path else None
            if receipt_error:
                payload["receipt_error"] = receipt_error
        else:
            if result.appointment:
                payload["appointment"] = result.appointment.to_dict()
                payload["mismatch"] = result.mismatch
            else:
                payload["site_message"] = result.message
            payload["next_step"] = (
                "Se pulsó «Confirmar» pero la web no mostró la confirmación esperada (o reservó "
                "algo distinto al resumen). Comprueba con `cita-dni appointments` qué cita "
                "existe y avisa a la persona usuaria antes de hacer nada más; no repitas --yes."
            )

        def human() -> None:
            if booked:
                out.print(f"[bold green]Cita reservada. Número de cita: {booked.number}[/]")
                out.print(f"  {booked.office_name} · {_fmt_date(booked.date)} a las {booked.time}")
                out.print(f"  Justificante PDF: {receipt_path or receipt_error}")
                if ics_path:
                    out.print(f"  Calendario (.ics): {ics_path}")
            else:
                out.print("[bold red]Resultado incierto: revisa tus citas.[/]")
                if result.mismatch:
                    out.print(
                        f"La web reservó algo distinto al resumen: {', '.join(result.mismatch)}"
                    )
                else:
                    out.print(result.message)
                out.print("Comprueba con `cita-dni appointments` qué cita existe.")

        _emit(opts, payload, human, exit_code=ExitCode.OK if booked else ExitCode.UNCERTAIN)

    _run(ctx, run)


def _first_slot(
    client: SiteClient,
    procedure: Procedure,
    *,
    province: str | None,
    office: str | None,
    localities: list[str] | None,
    date_from: date | None,
    date_to: date | None,
    weekdays: list[int] | None,
    hours: list[int] | None,
) -> Slot:
    if province:
        prov = find_province(province)
        found, notice, _ = client.quick(
            prov,
            procedure,
            localities=localities,
            date_from=date_from,
            weekdays=weekdays,
            hours=hours,
        )
        where = prov.name
    else:
        assert office is not None
        off, found, _, _ = client.slots(
            office.upper(), procedure, date_from=date_from, date_to=date_to, max_days=1
        )
        notice, where = "", off.name
    if date_to:
        found = [s for s in found if s.date <= date_to]
    if not found:
        raise Rejected(
            f"No hay huecos libres en {where} con esos filtros.",
            hint=notice or "Prueba otras fechas, localidades u horas.",
            details={"reason": "no_slots"},
        )
    return min(found, key=lambda s: (s.date, s.time))


PRIVACY_NOTICE = (
    "Al confirmar se marca en la web la casilla «Confirmo que he leído este aviso» sobre el "
    "tratamiento de datos (gestión de la cita previa por la Dirección General de la Policía, "
    "LO 3/2018): https://www.citapreviadnie.es/citaPreviaDni/doc/InfoAdicionalProteccionDatos.pdf"
)


def _normalize_phone(value: str) -> str:
    digits = re.sub(r"\D", "", value)
    if digits.startswith("34") and len(digits) == 11:
        digits = digits[2:]
    if not re.fullmatch(r"[6-9]\d{8}", digits):
        raise UsageError("El móvil debe tener 9 cifras (con o sin +34).")
    return digits


_WEEKDAY_NAMES = ("lun", "mar", "mié", "jue", "vie", "sáb", "dom")


def _fmt_date(value: date) -> str:
    return f"{_WEEKDAY_NAMES[value.weekday()]} {value.strftime('%d/%m/%Y')}"


def _appointments_table(items: list[Appointment]) -> Table:
    table = Table(title="Citas activas", title_justify="left")
    for col in ("Número", "Fecha", "Hora", "Oficina", "Trámite", "Pago"):
        table.add_column(col)
    for a in items:
        table.add_row(
            a.number,
            _fmt_date(a.date),
            a.time,
            f"{a.office_name} ({a.office_code})",
            a.procedure,
            a.payment_status,
        )
    return table


@app.command()
def appointments(
    ctx: typer.Context,
    ics: Annotated[
        bool,
        typer.Option(
            "--ics", help="Guarda cada cita como archivo de calendario (.ics) para importarla."
        ),
    ] = False,
) -> None:
    """Lista las citas activas del documento del perfil."""

    def run(opts: Options) -> None:
        files: dict[str, Path] = {}
        with _client(opts) as client:
            items = client.appointments()
            if ics:
                for item in items:
                    path = client.store.file("receipts") / f"cita-{item.number}.ics"
                    cancel_command = opts.command(f"cancel --number {item.number}")
                    write_private(path, appointment_ics(item, cancel_command=cancel_command))
                    files[item.number] = path.resolve()

        def human() -> None:
            if items:
                out.print(_appointments_table(items))
                for number, path in files.items():
                    out.print(f"  {number}: {path}")
            else:
                out.print("No hay citas activas.")

        listed = [
            {**a.to_dict(), **({"calendar_ics": str(files[a.number])} if a.number in files else {})}
            for a in items
        ]
        _emit(opts, {"status": "ok", "appointments": listed}, human)

    _run(ctx, run)


@app.command()
def cancel(
    ctx: typer.Context,
    number: Annotated[str, typer.Option("--number", "-n", help="Número de cita (p. ej. D123456).")],
    yes: Annotated[
        bool,
        typer.Option(
            "--yes",
            help="Anula sin preguntar. Úsalo solo con el visto bueno de la persona usuaria.",
        ),
    ] = False,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Llega a la pantalla de anulación pero no anula.")
    ] = False,
) -> None:
    """Anula una cita. Sin --yes se detiene en la pantalla de anulación y pide confirmación."""

    def run(opts: Options) -> None:
        with _client(opts) as client:
            appointment = client.prepare_cancel(number)
            data = {"appointment": appointment.to_dict()}

            def show() -> None:
                out.print(_appointments_table([appointment]))

            if dry_run:
                _emit(
                    opts,
                    {"status": "dry_run", **data},
                    _then(show, lambda: out.print("[dim]--dry-run: no se ha anulado.[/]")),
                )
                return

            if not yes:
                if not opts.interactive:
                    _emit(
                        opts,
                        {
                            "status": "confirmation_required",
                            **data,
                            "next_step": "Pide confirmación explícita a la persona usuaria "
                            "y repite con --yes.",
                        },
                        _then(show, lambda: err.print("Repite con --yes para anular.")),
                        exit_code=ExitCode.NEEDS_HUMAN,
                    )
                show()
                if not typer.confirm("¿Anular esta cita?", default=False, err=True):
                    _emit(
                        opts,
                        {"status": "cancelled_by_user", **data},
                        lambda: out.print("No se ha anulado nada."),
                    )
                    return
            message = client.confirm_cancel(appointment)
        _emit(
            opts,
            {"status": "cancelled", **data, "site_message": message},
            lambda: out.print(f"[bold green]{message}[/]"),
        )

    _run(ctx, run)


def _hide(value: str) -> str:
    if not value:
        return ""
    if "@" in value:
        user, domain = value.split("@", 1)
        return f"{user[:1]}***@{domain}"
    return "*" * max(len(value) - 3, 0) + value[-3:]


def _format_from_argv(argv: list[str]) -> str:
    """Formato pedido, para los errores que Typer detecta antes de ejecutar el comando."""
    fmt = os.environ.get(FORMAT_ENV, "json").strip().lower()
    for i, arg in enumerate(argv):
        if arg == "--json":
            return "json"
        if arg in ("--format", "-f") and i + 1 < len(argv):
            fmt = argv[i + 1].strip().lower()
        elif arg.startswith("--format="):
            fmt = arg.split("=", 1)[1].strip().lower()
    return fmt if fmt in FORMATS else "json"


_GLOBAL_WITH_VALUE = ("--profile", "-P", "--format", "-f")
_GLOBAL_FLAGS = ("--json",)


def _hoist_globals(args: list[str]) -> list[str]:
    """Permite las opciones globales en cualquier posición (`cita-dni login --profile hijo`),
    como otros CLIs del grupo: se mueven delante del comando antes de que Typer las lea."""
    front: list[str] = []
    rest: list[str] = []
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--":
            rest += args[i:]
            break
        if arg in _GLOBAL_WITH_VALUE and i + 1 < len(args):
            front += args[i : i + 2]
            i += 2
            continue
        if arg in _GLOBAL_FLAGS or arg.startswith(("--profile=", "--format=")):
            front.append(arg)
        else:
            rest.append(arg)
        i += 1
    return front + rest


def main(argv: list[str] | None = None) -> None:
    args = _hoist_globals(sys.argv[1:] if argv is None else argv)
    try:
        code = app(args=args, prog_name="cita-dni", standalone_mode=False)
    except typer.TyperException as exc:  # errores de uso que detecta Typer (exit 2)
        exit_code = getattr(exc, "exit_code", ExitCode.USAGE)
        if _format_from_argv(args) == "json" and type(exc).__name__ != "NoArgsIsHelpError":
            error = UsageError(exc.format_message(), hint="Consulta `cita-dni <comando> --help`.")
            error.exit_code = exit_code
            _write_json(sys.stderr, {"error": error.to_dict()})
        else:
            show = getattr(exc, "show", None)
            if callable(show):
                show()
            else:  # pragma: no cover
                sys.stderr.write(f"Error: {exc.format_message()}\n")
        sys.exit(exit_code)
    except typer.Abort:
        opts = Options(format=_format_from_argv(args))
        with contextlib.suppress(typer.Exit):
            _fail(opts, _Cancelled("Cancelado por la persona usuaria."))
        sys.exit(ExitCode.CANCELLED)
    sys.exit(code if isinstance(code, int) else 0)


if __name__ == "__main__":
    main()
