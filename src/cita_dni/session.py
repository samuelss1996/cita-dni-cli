"""Estado persistente entre invocaciones: cookies de la web y marcas de tiempo.

Cada comando es un proceso nuevo (pensado para agentes), así que la sesión de la
web se guarda en `state_dir()/session.json` con permisos 600.
"""

from __future__ import annotations

import fcntl
import json
import os
import shutil
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .config import DEFAULT_PROFILE, profile_state_dir, state_dir, write_private

SESSION_IDLE_SECONDS = 10 * 60  # la web cierra la sesión tras 10 minutos sin actividad


@dataclass
class SessionState:
    cookies: list[dict[str, str]] = field(default_factory=list)
    logged_in: bool = False
    last_activity: float = 0.0
    captcha_issued: float = 0.0
    doc_type: str = "dni"

    def idle_seconds(self, now: float | None = None) -> float:
        return (now or time.time()) - self.last_activity

    def is_alive(self, now: float | None = None) -> bool:
        return self.logged_in and self.idle_seconds(now) < SESSION_IDLE_SECONDS

    def expires_in(self, now: float | None = None) -> int:
        return max(0, int(SESSION_IDLE_SECONDS - self.idle_seconds(now)))


class SessionStore:
    """Estado de un perfil en `directory`. El bloqueo y la hora de la última petición viven en
    `shared_dir`, comunes a todos los perfiles: una sola conversación con la web a la vez."""

    def __init__(
        self,
        directory: Path | None = None,
        *,
        shared_dir: Path | None = None,
        profile: str = DEFAULT_PROFILE,
    ) -> None:
        self.profile = profile
        self.directory = directory or profile_state_dir(profile)
        self.shared_dir = shared_dir or state_dir()
        self.path = self.directory / "session.json"
        self._throttle_path = self.shared_dir / "throttle.json"

    def last_request(self) -> float:
        try:
            data = json.loads(self._throttle_path.read_text(encoding="utf-8"))
            return float(data.get("last_request", 0.0))
        except (FileNotFoundError, json.JSONDecodeError, TypeError, ValueError):
            return 0.0

    def mark_request(self, when: float) -> None:
        write_private(self._throttle_path, json.dumps({"last_request": when}))

    def load(self) -> SessionState:
        try:
            data: dict[str, Any] = json.loads(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            return SessionState()
        known = SessionState.__dataclass_fields__
        return SessionState(**{k: v for k, v in data.items() if k in known})

    def save(self, state: SessionState) -> None:
        write_private(self.path, json.dumps(asdict(state), indent=2))

    def lock(self, timeout: float = 30.0) -> int:
        """Bloqueo exclusivo entre procesos: la web reserva o anula «lo último abierto» en
        la sesión, así que dos comandos a la vez podrían actuar sobre otra cita."""
        from .errors import Unavailable

        self.shared_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(self.shared_dir / "lock", os.O_RDWR | os.O_CREAT, 0o600)
        deadline = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return fd
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    os.close(fd)
                    raise Unavailable(
                        "Hay otro comando cita-dni en curso con la misma sesión.",
                        hint="Espera a que termine (o responde a su pregunta) y repite.",
                    ) from None
                time.sleep(0.2)

    @staticmethod
    def unlock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)

    def clear(self) -> None:
        self.path.unlink(missing_ok=True)

    PROFILE_FILES = ("session.json", "captcha.jpg", "captcha.mp3", "last-booking.html")

    def clear_profile_files(self) -> None:
        """Borra el estado local de este perfil; el bloqueo y la pausa comunes se conservan."""
        if self.directory != self.shared_dir:
            shutil.rmtree(self.directory, ignore_errors=True)
            return
        for name in self.PROFILE_FILES:
            (self.directory / name).unlink(missing_ok=True)
        shutil.rmtree(self.directory / "receipts", ignore_errors=True)

    def file(self, name: str) -> Path:
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        return self.directory / name
