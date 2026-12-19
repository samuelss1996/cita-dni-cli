"""Web de cita previa simulada con las páginas reales capturadas (anonimizadas)."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

import httpx
import pytest

from cita_dni.config import Profile, save_profile
from cita_dni.session import SessionStore
from cita_dni.site import SiteClient

FIXTURES = Path(__file__).parent / "fixtures"


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


CAPTCHA_JPEG = (FIXTURES / "captcha_sample.jpg").read_bytes()


@dataclass
class FakeSite:
    """Responde según la ruta; `routes` admite sustituir páginas en cada test."""

    captcha_answer: str = "AB12"
    routes: dict[str, Callable[[httpx.Request], httpx.Response]] = field(default_factory=dict)
    requests: list[httpx.Request] = field(default_factory=list)
    logged_in: bool = False
    has_appointment: bool = False
    cancelled: bool = False

    def paths(self) -> list[str]:
        return [r.url.path.rsplit("/", 1)[-1] for r in self.requests]

    def html(self, name: str) -> httpx.Response:
        return httpx.Response(200, text=fixture(name), headers={"content-type": "text/html"})

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path.rsplit("/", 1)[-1]
        params = dict(request.url.params)
        if path in self.routes:
            return self.routes[path](request)
        if path in ("", "citaPreviaDni"):
            return httpx.Response(200, text="<html></html>")
        if path == "Inicio.action":
            return httpx.Response(200, text="<html><h1>Solicitud</h1></html>")
        if path == "InicioDNINIE.action":
            return self.html("login_form.html")
        if path == "jcaptcha.jpg":
            return httpx.Response(200, content=CAPTCHA_JPEG, headers={"content-type": "image/jpeg"})
        if path == "Autentificar.action":
            form = dict(httpx.QueryParams(request.content.decode()))
            if form.get("codSeguridad") == self.captcha_answer:
                self.logged_in = True
                return self.html("menu.html")
            return self.html("login_bad_captcha.html")
        if not self.logged_in:
            return self.html("not_authenticated.html")
        if path == "SeleccionOperacion.action":
            return self.html("menu_with_appointment.html" if self.has_appointment else "menu.html")
        if path == "ConsultarCitas.action":
            if params.get("accion") == "anular":
                return self.html("appointment_cancel.html")
            return self.html("appointment_consult.html")
        if path == "GestionarCita_anular.action":
            self.has_appointment = False
            self.cancelled = True
            return self.html("appointment_cancelled.html")
        if path == "GenerateDocument.pdf":
            return httpx.Response(
                200, content=b"%PDF-1.4 fake", headers={"content-type": "application/x-download"}
            )
        if path == "InicioTramite.action":
            return self.html("provinces_dni.html")
        if path == "ObtenerOficinas.action":
            return self.html("offices_coruna.html")
        if path == "ObtenerFechaCitaEspera.action":
            if params.get("origen") == "oficina":
                if params.get("equipo") == "15381A6D1":
                    return self.html("calendar_coruna.html")
                return self.html("calendar_santiago.html")
            return self.html("calendar_waiting.html")
        if path == "ObtenerFechaCita.action":
            if params.get("numMes") == "0" or params.get("dia", "").endswith("01/2027"):
                return self.html("calendar_coruna_enero.html")
            return self.html("calendar_coruna.html")
        if path == "FiltroCitaRapida_configurar.action":
            return self.html("quick_filter.html")
        if path == "FiltroCitaRapida_filtrar.action":
            return self.html("quick_results.html")
        if path == "ConfigurarCita_solicitar.action":
            # La captura es de las 13:48; se adapta a la hora pedida.
            page = fixture("booking_form.html").replace("13:48", params.get("Hora", "13:48"))
            return httpx.Response(200, text=page, headers={"content-type": "text/html"})
        if path == "GestionarCita_solicitar.action":
            self.has_appointment = True
            return self.html("booking_confirmation.html")
        if path == "Salir.action":
            self.logged_in = False
            return self.html("logout.html")
        return httpx.Response(404, text="not found")


@pytest.fixture
def site() -> FakeSite:
    return FakeSite()


@pytest.fixture
def dirs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("CITA_DNI_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("CITA_DNI_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("CITA_DNI_FORMAT", raising=False)
    return tmp_path


@pytest.fixture
def profile(dirs: Path) -> Profile:
    data = Profile(
        doc_type="dni",
        number="12345678",
        letter="Z",
        team="15771L6D1",
        valid_until="01/01/2030",
        support_number="AAA000000",
        phone="600000000",
        email="persona@example.com",
    )
    save_profile(data)
    return data


@pytest.fixture
def make_client(site: FakeSite, dirs: Path) -> Iterator[Callable[[], SiteClient]]:
    clients: list[SiteClient] = []

    def make() -> SiteClient:
        client = SiteClient(
            SessionStore(), transport=httpx.MockTransport(site.handler), sleep=lambda _: None
        )
        clients.append(client)
        return client

    yield make
    for client in clients:
        client.close()
