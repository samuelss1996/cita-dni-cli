"""Errores tipados y códigos de salida de la CLI."""

from __future__ import annotations

from typing import Any


class ExitCode:
    OK = 0
    INTERNAL = 1
    USAGE = 2
    NOT_LOGGED_IN = 3
    NEEDS_HUMAN = 4  # captcha o confirmación pendiente
    UNAVAILABLE = 5  # bloqueo, error de red o web no disponible
    UNCERTAIN = 6  # se pulsó «Confirmar» pero el resultado no es el esperado: comprobar
    SITE_CHANGED = 7
    REJECTED = 8  # la web rechazó los datos (captcha incorrecto, hueco ocupado...)
    PROFILE = 9  # falta el perfil o es inválido
    CANCELLED = 130  # la persona interrumpió el comando (Ctrl-C)


class CitaError(Exception):
    code = "error"
    exit_code = ExitCode.INTERNAL

    def __init__(
        self, message: str, *, hint: str | None = None, details: dict[str, Any] | None = None
    ) -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        """Cuerpo de `{"error": {...}}`, el formato de error común de los CLIs del grupo."""
        data: dict[str, Any] = {
            "type": self.code,
            "message": self.message,
            "exit_code": self.exit_code,
        }
        if self.hint:
            data["hint"] = self.hint
        for key, value in self.details.items():
            data.setdefault(key, value)
        return data


class UsageError(CitaError):
    code = "usage"
    exit_code = ExitCode.USAGE


class NotLoggedIn(CitaError):
    code = "not_logged_in"
    exit_code = ExitCode.NOT_LOGGED_IN

    def __init__(self, message: str = "No hay sesión iniciada o ha caducado.") -> None:
        super().__init__(
            message,
            hint="Ejecuta `cita-dni login`; la web cierra la sesión tras 10 minutos sin actividad.",
        )


class Unavailable(CitaError):
    code = "unavailable"
    exit_code = ExitCode.UNAVAILABLE


class Blocked(Unavailable):
    code = "blocked"


class SiteChanged(CitaError):
    code = "site_changed"
    exit_code = ExitCode.SITE_CHANGED

    def __init__(self, message: str, *, page: str | None = None) -> None:
        super().__init__(
            message,
            hint="La web ha devuelto una página inesperada; puede haber cambiado. "
            "Repite con --dump-dir para guardar las páginas y revisarlas.",
            details={"page": page} if page else None,
        )


class Rejected(CitaError):
    code = "rejected"
    exit_code = ExitCode.REJECTED


class ProfileError(CitaError):
    code = "profile"
    exit_code = ExitCode.PROFILE
