"""`cita-dni doctor`: comprueba instalación, perfil, estado local y acceso a la web.

No muestra datos personales: del perfil solo dice qué campos hay. La comprobación
de la web es una única petición sin cookies, que no toca la sesión guardada.
"""

from __future__ import annotations

import fcntl
import os
import platform
import shutil
from collections.abc import Callable
from dataclasses import asdict, dataclass

from . import __version__
from .config import (
    DEFAULT_PROFILE,
    VALIDITY_TEXT,
    list_profiles,
    load_profile,
    profile_path,
    state_dir,
)
from .errors import CitaError, ExitCode
from .session import SessionStore
from .site import SiteClient


@dataclass
class Check:
    name: str
    status: str  # ok | warn | fail
    detail: str
    hint: str | None = None
    exit_code: int = ExitCode.OK  # código con el que termina `doctor` si falla

    def to_dict(self) -> dict[str, object]:
        data = asdict(self)
        if not self.hint:
            del data["hint"]
        if self.status != "fail":
            del data["exit_code"]
        return data


def _installation() -> list[Check]:
    checks = [Check("version", "ok", f"cita-dni {__version__}, Python {platform.python_version()}")]
    found = shutil.which("cita-dni")
    if found:
        checks.append(Check("path", "ok", f"`cita-dni` está en el PATH: {found}"))
    else:
        checks.append(
            Check(
                "path",
                "warn",
                "`cita-dni` no está en el PATH (¿se está ejecutando con `uv run`?).",
                hint="uv tool install git+https://github.com/samuelss1996/cita-dni-cli",
            )
        )
    return checks


def _profile(name: str) -> list[Check]:
    path = profile_path(name)
    others = [p for p in list_profiles() if p != name]
    try:
        profile = load_profile(path)
    except CitaError as exc:
        return [
            Check(
                "profile",
                "fail",
                exc.message,
                hint="Crea el perfil con `cita-dni profile set`"
                + (f"; otros perfiles: {', '.join(others)}." if others else "."),
                exit_code=exc.exit_code,
            )
        ]
    fields = (("móvil", profile.phone), ("correo", profile.email))
    contact = [name for name, value in fields if value]
    detail = f"Perfil {name}: {profile.doc_type.upper()} completo en {path}" + (
        f"; contacto: {', '.join(contact)}" if contact else "; sin móvil ni correo"
    )
    if others:
        detail += f". Otros perfiles: {', '.join(others)}"
    checks = [Check("profile", "ok", detail)]
    validity = profile.validity()
    if validity in ("expired", "within_30_days", "within_90_days"):
        checks.append(
            Check(
                "validity",
                "warn",
                f"El documento del perfil {name}: {VALIDITY_TEXT[validity]}.",
                hint="Pide cita para renovarlo: `cita-dni quick --province ...`.",
            )
        )
    if path.stat().st_mode & 0o077:
        checks.append(
            Check(
                "profile_permissions",
                "warn",
                "El perfil se puede leer por otros usuarios.",
                hint=f"chmod 600 {path}",
            )
        )
    return checks


def _lock_free(store: SessionStore) -> bool:
    store.shared_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(store.shared_dir / "lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    else:
        fcntl.flock(fd, fcntl.LOCK_UN)
        return True
    finally:
        os.close(fd)


def _state(store: SessionStore) -> tuple[list[Check], bool]:
    directory = state_dir()
    try:
        free = _lock_free(store)
    except OSError as exc:
        return [
            Check(
                "state_dir",
                "fail",
                f"No se puede usar el directorio de estado {directory}: {exc.strerror}",
                hint="Comprueba los permisos o fija otro con CITA_DNI_STATE_DIR.",
                exit_code=ExitCode.INTERNAL,
            )
        ], False
    checks = [Check("state_dir", "ok", f"Directorio de estado: {directory}")]
    if not free:
        checks.append(
            Check(
                "lock",
                "warn",
                "Hay otro comando cita-dni en curso con la misma sesión.",
                hint="Espera a que termine (o responde a su pregunta).",
            )
        )
    state = store.load()
    if state.is_alive():
        checks.append(
            Check(
                "session",
                "ok",
                f"Sesión local activa (caduca en {state.expires_in()} s sin actividad); "
                "`cita-dni status` la confirma con la web.",
            )
        )
    else:
        checks.append(
            Check("session", "ok", "Sin sesión iniciada: `cita-dni login` cuando haga falta.")
        )
    return checks, free


def _site(make_client: Callable[[SessionStore], SiteClient], store: SessionStore) -> Check:
    try:
        with make_client(store) as client:
            title = client.ping()
    except CitaError as exc:
        return Check("site", "fail", exc.message, hint=exc.hint, exit_code=exc.exit_code)
    return Check("site", "ok", f"La web responde («{title}»).")


def run_checks(
    make_client: Callable[[SessionStore], SiteClient],
    *,
    offline: bool = False,
    profile: str = DEFAULT_PROFILE,
) -> list[Check]:
    store = SessionStore(profile=profile)
    checks = [*_installation(), *_profile(profile)]
    state_checks, lock_free = _state(store)
    checks += state_checks
    if offline:
        checks.append(Check("site", "ok", "Sin comprobar (--offline)."))
    elif not lock_free:
        checks.append(Check("site", "warn", "Sin comprobar: hay otro comando en curso."))
    else:
        checks.append(_site(make_client, store))
    return checks


def exit_code(checks: list[Check]) -> int:
    return next((c.exit_code for c in checks if c.status == "fail"), ExitCode.OK)
