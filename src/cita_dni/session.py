"""Estado persistente entre invocaciones: cookies de la web y marcas de tiempo.

Cada comando es un proceso nuevo (pensado para agentes), así que la sesión de la
web se guarda en `state_dir()/session.json` con permisos 600.
"""

from __future__ import annotations

import fcntl
import json
import os
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .config import state_dir, write_private

SESSION_IDLE_SECONDS = 10 * 60  # la web cierra la sesión tras 10 minutos sin actividad


@dataclass
class SessionState:
    cookies: list[dict[str, str]] = field(default_factory=list)
    logged_in: bool = False
    last_request: float = 0.0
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
    def __init__(self, directory: Path | None = None) -> None:
        self.directory = directory or state_dir()
        self.path = self.directory / "session.json"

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

        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(self.directory / "lock", os.O_RDWR | os.O_CREAT, 0o600)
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

    def file(self, name: str) -> Path:
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        return self.directory / name
