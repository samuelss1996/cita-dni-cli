"""Rutas locales y perfil del solicitante (fuera de Git, permisos 600)."""

from __future__ import annotations

import json
import os
import re
import tomllib
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

from .errors import ProfileError, UsageError
from .parsing import mask_document

DNI_LETTERS = "TRWAGMYFPDXBNJZSQVHLCKE"
DEFAULT_PROFILE = "default"
# Estado aproximado de la validez: no se da la fecha exacta porque es un dato del login.
VALIDITY_TEXT = {
    "permanent": "permanente",
    "expired": "caducado",
    "within_30_days": "caduca en menos de 30 días",
    "within_90_days": "caduca en menos de 3 meses",
    "valid": "vigente",
    "unknown": "fecha de validez desconocida",
}
_PROFILE_NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")


def config_dir() -> Path:
    if env := os.environ.get("CITA_DNI_CONFIG_DIR"):
        return Path(env)
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "cita-dni"


def state_dir() -> Path:
    if env := os.environ.get("CITA_DNI_STATE_DIR"):
        return Path(env)
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base) / "cita-dni"


def check_profile_name(name: str | None) -> str:
    """Nombre de perfil: minúsculas, cifras, `-` y `_` (p. ej. `hijo`, `pareja`)."""
    value = (name or DEFAULT_PROFILE).strip().lower()
    if not _PROFILE_NAME.fullmatch(value):
        raise UsageError(
            f"Nombre de perfil no válido: {name!r}.",
            hint="Usa minúsculas, cifras, - o _ (hasta 32 caracteres), p. ej. hijo o pareja.",
        )
    return value


def profile_path(name: str = DEFAULT_PROFILE) -> Path:
    """El perfil por defecto sigue en `profile.toml`; los demás, en `profiles/<nombre>.toml`."""
    if name == DEFAULT_PROFILE:
        return config_dir() / "profile.toml"
    return config_dir() / "profiles" / f"{name}.toml"


def profile_state_dir(name: str = DEFAULT_PROFILE) -> Path:
    """Sesión, captcha y justificantes de cada perfil. El bloqueo y la pausa entre peticiones
    son comunes a todos (en `state_dir()`), para no hablar con la web en paralelo."""
    if name == DEFAULT_PROFILE:
        return state_dir()
    return state_dir() / "profiles" / name


def list_profiles() -> list[str]:
    names = [DEFAULT_PROFILE] if profile_path().exists() else []
    folder = config_dir() / "profiles"
    if folder.is_dir():
        stems = (p.stem for p in folder.glob("*.toml"))
        names += sorted(s for s in stems if _PROFILE_NAME.fullmatch(s) and s != DEFAULT_PROFILE)
    return names


def write_private(path: Path, content: str | bytes) -> None:
    """Escribe con permisos 600 desde el primer momento y de forma atómica (tmp + rename)."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    data = content.encode("utf-8") if isinstance(content, str) else content
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    os.chmod(path, 0o600)


@dataclass(frozen=True)
class Profile:
    doc_type: str  # "dni" | "nie"
    number: str  # DNI: 8 cifras; NIE: tal como lo pide la web
    letter: str
    team: str = ""  # equipo de expedición (DNI)
    valid_until: str = ""  # dd/mm/aaaa o PERMANENTE
    support_number: str = ""
    support_letter: str = ""  # NIE: C o E
    phone: str = ""
    email: str = ""

    def validity(self, today: date | None = None) -> str:
        """`permanent`, `expired`, `within_30_days`, `within_90_days`, `valid` o `unknown`."""
        if self.valid_until == "PERMANENTE":
            return "permanent"
        try:
            until = datetime.strptime(self.valid_until, "%d/%m/%Y").date()
        except ValueError:
            return "unknown"
        left = (until - (today or date.today())).days
        if left < 0:
            return "expired"
        if left <= 30:
            return "within_30_days"
        if left <= 90:
            return "within_90_days"
        return "valid"

    def masked(self) -> dict[str, Any]:
        def hide(value: str, keep: int = 3) -> str:
            return "*" * max(len(value) - keep, 0) + value[-keep:] if value else ""

        email = self.email
        if "@" in email:
            user, domain = email.split("@", 1)
            email = f"{user[:1]}***@{domain}"
        return {
            "type": self.doc_type,
            "document": mask_document(self.number + self.letter),
            "team": hide(self.team),
            "valid_until": (
                self.valid_until
                if self.valid_until == "PERMANENTE"
                else "**/**/" + self.valid_until[-4:]
            ),
            "validity": self.validity(),
            "support_number": hide(self.support_number),
            "phone": hide(self.phone),
            "email": email,
        }

    def to_toml(self) -> str:
        def q(value: str) -> str:
            return json.dumps(value, ensure_ascii=False)

        return (
            "# Perfil local de cita-dni. Contiene datos personales: no versionar ni compartir.\n"
            "[document]\n"
            f"type = {q(self.doc_type)}\n"
            f"number = {q(self.number)}\n"
            f"letter = {q(self.letter)}\n"
            f"team = {q(self.team)}\n"
            f"valid_until = {q(self.valid_until)}\n"
            f"support_number = {q(self.support_number)}\n"
            f"support_letter = {q(self.support_letter)}\n\n"
            "[contact]\n"
            f"phone = {q(self.phone)}\n"
            f"email = {q(self.email)}\n"
        )


def split_document(value: str, doc_type: str) -> tuple[str, str]:
    value = re.sub(r"[\s.-]", "", value).upper()
    if doc_type == "dni":
        match = re.fullmatch(r"(\d{8})([A-Z])", value)
        if not match:
            raise ProfileError("El DNI debe tener 8 cifras y una letra (ej. 12345678Z).")
        number, letter = match.groups()
        if DNI_LETTERS[int(number) % 23] != letter:
            raise ProfileError("La letra del DNI no corresponde al número; revisa el documento.")
        return number, letter
    match = re.fullmatch(r"([XYZ]\d{7})([A-Z])", value)
    if not match:
        raise ProfileError("El NIE debe tener el formato X1234567L.")
    number, letter = match.groups()
    digits = "XYZ".index(number[0]).__str__() + number[1:]
    if DNI_LETTERS[int(digits) % 23] != letter:
        raise ProfileError("La letra del NIE no corresponde al número; revisa el documento.")
    return number, letter


def normalize_valid_until(value: str) -> str:
    value = value.strip().upper()
    if value == "PERMANENTE":
        return value
    match = re.fullmatch(r"(\d{1,2})[/-](\d{1,2})[/-](\d{4})", value)
    if match:
        d, m, y = match.groups()
        return f"{int(d):02d}/{int(m):02d}/{y}"
    match = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", value)
    if match:
        y, m, d = match.groups()
        return f"{d}/{m}/{y}"
    raise ProfileError("La fecha de validez debe ser dd/mm/aaaa, aaaa-mm-dd o PERMANENTE.")


def validate(profile: Profile) -> Profile:
    split_document(profile.number + profile.letter, profile.doc_type)
    if not profile.valid_until:
        raise ProfileError("Falta la fecha de validez del documento.")
    if profile.doc_type == "dni" and not re.fullmatch(r"[0-9A-Z]{9}", profile.team):
        raise ProfileError("El equipo de expedición del DNI tiene 9 caracteres (ej. 15028A5R1).")
    if profile.doc_type == "nie" and profile.support_letter not in ("", "C", "E"):
        raise ProfileError("La letra del soporte del NIE es C o E.")
    if profile.support_number and not re.fullmatch(r"[A-Z0-9]{9}", profile.support_number):
        raise ProfileError("El número de soporte tiene 9 caracteres (ej. AAA000000).")
    if profile.phone and not re.fullmatch(r"[6-9]\d{8}", profile.phone):
        raise ProfileError("El móvil debe tener 9 cifras (sin prefijo +34).")
    if profile.email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", profile.email):
        raise ProfileError("El correo electrónico no parece válido.")
    return profile


def load_profile(path: Path | None = None) -> Profile:
    path = path or profile_path()
    if not path.exists():
        raise ProfileError(
            "No hay perfil con los datos del documento.",
            hint="Créalo con `cita-dni profile set --dni 12345678Z --team ... --valid-until ...`.",
        )
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ProfileError(f"El perfil {path} no es TOML válido: {exc}") from exc
    doc = data.get("document", {})
    contact = data.get("contact", {})
    profile = Profile(
        doc_type=str(doc.get("type", "dni")).lower(),
        number=str(doc.get("number", "")).upper(),
        letter=str(doc.get("letter", "")).upper(),
        team=str(doc.get("team", "")).upper(),
        valid_until=str(doc.get("valid_until", "")).upper(),
        support_number=str(doc.get("support_number", "")).upper(),
        support_letter=str(doc.get("support_letter", "")).upper(),
        phone=str(contact.get("phone", "")),
        email=str(contact.get("email", "")),
    )
    return validate(profile)


def save_profile(profile: Profile, path: Path | None = None) -> Path:
    path = path or profile_path()
    write_private(path, validate(profile).to_toml())
    return path
