"""Cliente de citapreviadnie.es: sesión, navegación y peticiones.

Sigue el mismo recorrido que una persona en el navegador, con una pausa mínima
entre peticiones, sin paralelismo y sin resolver captchas: el captcha se guarda
como imagen para que lo lea una persona.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path
from urllib.parse import quote, urljoin

import httpx
from bs4 import BeautifulSoup

from . import __version__
from . import parsing as p
from .config import Profile, write_private
from .errors import Blocked, NotLoggedIn, Rejected, SiteChanged, Unavailable, UsageError
from .models import (
    Appointment,
    BookingSummary,
    Calendar,
    Menu,
    Office,
    Procedure,
    QuickFilterOptions,
    Slot,
)
from .parsing import PageKind
from .provinces import Province, find_province
from .session import SessionState, SessionStore

BASE_URL = "https://www.citapreviadnie.es/citaPreviaDni/"
USER_AGENT = f"cita-dni/{__version__} (+https://github.com/samuelss1996/cita-dni-cli)"
DEFAULT_MIN_INTERVAL = 1.5
MAX_REFRESHES = 8
MAX_REFRESH_DELAY = 15.0


@dataclass
class CaptchaChallenge:
    image: Path
    audio: Path | None
    expires_in: int


@dataclass
class BookingResult:
    title: str
    message: str
    reference: str | None
    raw_path: Path | None
    errors: list[str] = field(default_factory=list)
    appointment: Appointment | None = None
    mismatch: list[str] = field(default_factory=list)  # diferencias con el resumen confirmado


class SiteClient:
    def __init__(
        self,
        store: SessionStore,
        *,
        min_interval: float = DEFAULT_MIN_INTERVAL,
        timeout: float = 30.0,
        dump_dir: Path | None = None,
        dump_raw: bool = False,
        dump_known: dict[str, str] | None = None,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.store = store
        self._lock_fd: int | None = store.lock()
        self.state: SessionState = store.load()
        self.min_interval = min_interval
        self.dump_dir = dump_dir
        self.dump_raw = dump_raw
        self.dump_known = dump_known or {}
        # La web fija la agenda (DNI, pasaporte o ambos) con el primer trámite que se elige tras
        # pasar por el menú; elegir otro después cambia los títulos, pero no los huecos.
        self._at_menu = False
        self._sleep = sleep
        self._clock = clock
        self._dump_counter = len(list(dump_dir.iterdir())) if dump_dir and dump_dir.exists() else 0
        self._referer = BASE_URL
        self._transport = transport
        self.http = httpx.Client(
            base_url=BASE_URL,
            headers={"User-Agent": USER_AGENT, "Accept-Language": "es-ES,es;q=0.9"},
            follow_redirects=True,
            timeout=timeout,
            transport=transport,
        )
        for cookie in self.state.cookies:
            self.http.cookies.set(
                cookie["name"],
                cookie["value"],
                domain=cookie.get("domain", ""),
                path=cookie.get("path", "/"),
            )

    # --- infraestructura ------------------------------------------------------

    def close(self) -> None:
        try:
            self._persist()
            self.http.close()
        finally:
            if self._lock_fd is not None:
                self.store.unlock(self._lock_fd)
                self._lock_fd = None

    def __enter__(self) -> SiteClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _persist(self) -> None:
        self.state.cookies = [
            {"name": c.name, "value": c.value or "", "domain": c.domain, "path": c.path}
            for c in self.http.cookies.jar
        ]
        self.store.save(self.state)

    def _throttle(self) -> None:
        # Común a todos los perfiles y procesos: la pausa se respeta aunque cambie la persona.
        wait = self.store.last_request() + self.min_interval - self._clock()
        if wait > 0:
            self._sleep(wait)
        self.store.mark_request(self._clock())

    def _request(
        self,
        method: str,
        path: str,
        data: dict[str, str | list[str]] | None = None,
        *,
        client: httpx.Client | None = None,
    ) -> httpx.Response:
        self._throttle()
        self._at_menu = False
        try:
            if client is None:
                response = self.http.request(
                    method, path, data=data, headers={"Referer": self._referer}
                )
            else:  # petición aparte, sin las cookies ni el recorrido de la sesión
                response = client.request(method, path, data=data)
        except httpx.TimeoutException as exc:
            raise Unavailable(
                "La web de cita previa no respondió a tiempo.",
                hint="Espera unos minutos antes de reintentar; no repitas en bucle.",
            ) from exc
        except httpx.TransportError as exc:
            raise Blocked(
                f"No se pudo conectar con la web de cita previa ({exc.__class__.__name__}).",
                hint="Puede ser un corte o un bloqueo temporal por exceso de peticiones. "
                "Espera antes de reintentar.",
            ) from exc
        finally:
            self._persist()
        if client is None:
            self._referer = str(response.url)
        if response.status_code in (403, 429):
            raise Blocked(
                f"La web ha rechazado la petición (HTTP {response.status_code}).",
                hint="Posible bloqueo por exceso de peticiones; espera antes de reintentar.",
            )
        if response.status_code >= 500:
            raise Unavailable(f"La web de cita previa ha fallado (HTTP {response.status_code}).")
        if response.status_code >= 400:
            raise SiteChanged(f"Respuesta HTTP {response.status_code} en {path}")
        self._dump(path, response)
        return response

    def _dump(self, path: str, response: httpx.Response) -> None:
        if not self.dump_dir:
            return
        self._dump_counter += 1
        name = re.sub(r"[^A-Za-z0-9_.-]+", "_", path.split("?")[0] or "index")[:60]
        kind = response.headers.get("content-type", "")
        stem = f"{self._dump_counter:02d}-{name}"
        if "image" in kind:
            write_private(self.dump_dir / f"{stem}.jpg", response.content)  # captcha: sin datos
        elif self.dump_raw:
            write_private(self.dump_dir / f"{stem}.html", response.content)
        elif response.content.startswith(b"%PDF") or "pdf" in kind or "download" in kind:
            note = "PDF omitido: contiene datos personales.\n"
            write_private(self.dump_dir / f"{stem}.txt", note)
        else:
            write_private(
                self.dump_dir / f"{stem}.html", p.anonymize(response.text, self.dump_known)
            )

    def _page(self, path: str, *, data: dict[str, str | list[str]] | None = None) -> BeautifulSoup:
        """Pide una página y sigue las pantallas de espera (`meta refresh`)."""
        response = self._request("POST" if data is not None else "GET", path, data)
        doc = p.soup(response.text)
        for _ in range(MAX_REFRESHES):
            refresh = p.meta_refresh(doc)
            if not refresh:
                break
            delay, url = refresh
            next_path = urljoin(str(response.url), url)
            if not next_path.startswith(BASE_URL) or "Salir.action" in next_path:
                raise SiteChanged(f"Pantalla de espera con un destino inesperado: {url!r}")
            self._sleep(min(max(0.0, delay - self.min_interval), MAX_REFRESH_DELAY))
            response = self._request("GET", next_path)
            doc = p.soup(response.text)
        else:
            if p.meta_refresh(doc):
                raise Unavailable(
                    "La web sigue en la pantalla de espera tras varios intentos.",
                    hint="Hay mucha demanda; vuelve a intentarlo más tarde.",
                )
        if p.classify(doc) not in (PageKind.LOGIN, PageKind.NOT_AUTHENTICATED, PageKind.LOGOUT):
            self.state.last_activity = self._clock()
        return doc

    def _require_session(self) -> None:
        if not self.state.logged_in:
            raise NotLoggedIn("No hay sesión iniciada.")
        if not self.state.is_alive(self._clock()):
            self.state.logged_in = False
            raise NotLoggedIn("La sesión ha caducado por inactividad (10 minutos).")

    def _expect(self, doc: BeautifulSoup, *kinds: PageKind) -> PageKind:
        try:
            return p.expect(doc, *kinds)
        except NotLoggedIn:
            self.state.logged_in = False
            raise

    # --- login ----------------------------------------------------------------

    def start_login(self, doc_type: str = "dni", *, audio: bool = False) -> CaptchaChallenge:
        """Abre una sesión nueva y descarga el captcha para que lo resuelva una persona."""
        self.http.cookies.clear()
        self.state = SessionState(doc_type=doc_type)
        self._referer = BASE_URL
        self._request("GET", BASE_URL.removesuffix("citaPreviaDni/"))
        self._request("GET", "Inicio.action")
        login_path = (
            "InicioDNINIE.action?documento=X&tipo=NIE"
            if doc_type == "nie"
            else "InicioDNINIE.action"
        )
        doc = self._page(login_path)
        self._expect(doc, PageKind.LOGIN)
        return self.new_captcha(audio=audio)

    def new_captcha(self, *, audio: bool = False) -> CaptchaChallenge:
        image = self._request("GET", "jcaptcha.jpg")
        if "image" not in image.headers.get("content-type", ""):
            raise SiteChanged("El captcha no es una imagen.")
        image_path = self.store.file("captcha.jpg")
        write_private(image_path, image.content)
        audio_path: Path | None = None
        if audio:
            sound = self._request("GET", f"scaptchaNew.mp3?t={int(self._clock() * 1000)}")
            audio_path = self.store.file("captcha.mp3")
            write_private(audio_path, sound.content)
        self.state.captcha_issued = self._clock()
        self.state.last_activity = self._clock()
        return CaptchaChallenge(image=image_path, audio=audio_path, expires_in=600)

    def finish_login(self, profile: Profile, captcha: str) -> None:
        if not self.state.captcha_issued:
            raise UsageError(
                "No hay un captcha pendiente.", hint="Ejecuta antes `cita-dni login` sin --captcha."
            )
        fields: dict[str, str | list[str]] = {
            "idDocumento": "X" if profile.doc_type == "nie" else "D",
            "numDocumento": profile.number,
            "letraDocumento": profile.letter,
            "fechaValidez": profile.valid_until,
            "numSoporte": profile.support_number,
            "codSeguridad": captcha.strip(),
            "tipoCaptcha": "",
        }
        if profile.doc_type == "nie":
            fields["letraNumSoporte"] = profile.support_letter
        else:
            fields["codEquipo"] = profile.team
        doc = self._page("Autentificar.action", data=fields)
        kind = p.classify(doc)
        if kind is PageKind.MENU:
            self.state.logged_in = True
            self.state.captcha_issued = 0.0
            self.state.last_activity = self._clock()
            return
        errors = p.page_errors(doc)
        if kind is PageKind.LOGIN and errors:
            if any(k in e.lower() for e in errors for k in ("seguridad", "captcha", "caracteres")):
                raise CaptchaInvalid(errors)
            raise Rejected("; ".join(errors), hint="Revisa los datos del perfil.")
        self._expect(doc, PageKind.MENU)

    def logout(self) -> None:
        try:
            if self.state.logged_in:
                self._request("GET", "Salir.action")
        finally:
            self.http.cookies.clear()
            self.state = SessionState()

    def ping(self) -> str:
        """Abre la pantalla de entrada con un cliente sin cookies (una sola petición):
        comprueba que la web responde y que la entrada sigue igual sin tocar la sesión."""
        with httpx.Client(
            base_url=BASE_URL,
            headers=dict(self.http.headers),
            follow_redirects=True,
            timeout=self.http.timeout,
            transport=self._transport,
        ) as fresh:
            response = self._request("GET", "InicioDNINIE.action", client=fresh)
        doc = p.soup(response.text)
        kind = p.classify(doc)
        if kind is PageKind.UNAVAILABLE:
            raise Unavailable("La web de cita previa dice que no está disponible ahora mismo.")
        if kind is not PageKind.LOGIN:
            raise SiteChanged("La pantalla de entrada no es la esperada.", page=kind.value)
        missing = p.missing_login_fields(doc)
        if missing:
            raise SiteChanged(f"El formulario de entrada ha cambiado: falta {', '.join(missing)}.")
        return p.page_title(doc)

    def check(self) -> bool:
        """Comprueba la sesión en la web (y la mantiene viva)."""
        if not self.state.logged_in:
            return False
        doc = self._page("SeleccionOperacion.action")
        if p.classify(doc) is PageKind.MENU:
            return True
        self.state.logged_in = False
        return False

    # --- consultas -------------------------------------------------------------

    def _select_procedure(self, procedure: Procedure) -> None:
        self._require_session()
        if not self._at_menu:
            self.menu()
        doc = self._page(f"InicioTramite.action?idDocumento={procedure.site_code}")
        self._expect(doc, PageKind.PROVINCES)

    def _offices_page(self, province: Province) -> BeautifulSoup:
        doc = self._page(
            f"ObtenerOficinas.action?provincia={province.code}"
            f"&nombre_provincia={quote(province.name)}"
        )
        self._expect(doc, PageKind.OFFICES)
        return doc

    def offices(self, province: Province, procedure: Procedure) -> list[Office]:
        self._select_procedure(procedure)
        return p.parse_offices(self._offices_page(province))

    def _open_calendar(self, office_code: str, procedure: Procedure) -> tuple[Office, Calendar]:
        province = find_province(office_code[:2])
        offices = self.offices(province, procedure)
        office = next((o for o in offices if o.code == office_code.upper()), None)
        if office is None:
            raise UsageError(
                f"La oficina {office_code} no aparece en {province.name} para {procedure.value}.",
                hint="Consulta los códigos con `cita-dni offices --province ...`.",
            )
        doc = self._page(office.path)
        self._expect(doc, PageKind.CALENDAR)
        return office, p.parse_calendar(doc, office_code=office.code)

    def _goto(self, path: str, office: Office) -> Calendar:
        doc = self._page(path)
        self._expect(doc, PageKind.CALENDAR)
        return p.parse_calendar(doc, office_code=office.code)

    def slots(
        self,
        office_code: str,
        procedure: Procedure,
        *,
        date_from: date | None = None,
        date_to: date | None = None,
        max_days: int = 3,
    ) -> tuple[Office, list[Slot], list[date], list[date]]:
        """Horas libres de una oficina, recorriendo como mucho `max_days` días con hueco.

        Devuelve también los días con hueco y los meses que no se consultaron por el límite.
        """
        office, calendar = self._open_calendar(office_code, procedure)
        found: list[Slot] = []
        visited: set[date] = set()
        pending: set[date] = set()

        def in_range(day: date) -> bool:
            return (date_from is None or day >= date_from) and (date_to is None or day <= date_to)

        def days_found() -> int:
            return len({s.date for s in found})

        def take(cal: Calendar) -> None:
            if cal.selected_day is None or cal.selected_day in visited:
                return
            visited.add(cal.selected_day)
            if in_range(cal.selected_day):
                found.extend(cal.slots)

        def process(cal: Calendar) -> None:
            take(cal)
            for day in cal.days:
                if day.date in visited or not in_range(day.date):
                    continue
                if days_found() >= max_days:
                    pending.add(day.date)
                    continue
                take(self._goto(day.path, office))

        process(calendar)
        more_months: list[date] = []
        for month in calendar.months:
            start = _month_start(date.today(), month.number)  # la agenda empieza hoy
            if date_to and start > date_to:
                break
            if date_from and _month_end(start) < date_from:
                continue
            if days_found() >= max_days:
                more_months.append(start)
                continue
            process(self._goto(month.path, office))
        found.sort(key=lambda s: (s.date, s.time))
        return office, found, sorted(pending), more_months

    def quick_options(self, province: Province, procedure: Procedure) -> QuickFilterOptions:
        self._select_procedure(procedure)
        self._offices_page(province)
        doc = self._page("FiltroCitaRapida_configurar.action")
        self._expect(doc, PageKind.FILTER)
        return p.parse_quick_filter(doc)

    def quick(
        self,
        province: Province,
        procedure: Procedure,
        *,
        localities: list[str] | None = None,
        date_from: date | None = None,
        weekdays: list[int] | None = None,
        hours: list[int] | None = None,
    ) -> tuple[list[Slot], str, QuickFilterOptions]:
        """Cita rápida: primeros huecos en las localidades de una provincia."""
        options = self.quick_options(province, procedure)
        chosen = _match_localities(localities, options.localities)
        # La web solo admite fechas desde la que propone (normalmente mañana).
        earliest = _month_start(date.today(), options.default_month).replace(
            day=options.default_day
        )
        start = max(date_from or earliest, earliest)
        month_value = start.month - 1
        offered = {_month_start(date.today(), m) for m, _ in options.months}
        if date(start.year, start.month, 1) not in offered:
            raise UsageError(
                f"La web solo permite buscar en: {', '.join(n for _, n in options.months)}."
            )
        site_weekdays = [
            v for v in options.weekdays if not weekdays or int(v) - 1 in weekdays
        ]  # la web usa 1=lunes ... 6=sábado
        site_hours = [
            v for v in options.hours if not hours or any(int(h) in hours for h in v.split(","))
        ]
        if not options.weekdays or not options.hours:
            raise SiteChanged("El filtro de cita rápida no ofrece días u horas.")
        if not site_weekdays or not site_hours:
            raise UsageError("El filtro de días u horas no deja ninguna opción de la web.")
        data: dict[str, str | list[str]] = {
            "dia_filtro": str(start.day),
            "mes_filtro": str(month_value),
            "localidades_filtro_selected": chosen,
            "__multiselect_localidades_filtro_selected": "",
            "diasSemana_filtro_selected": site_weekdays,
            "__multiselect_diasSemana_filtro_selected": "",
            "horas_filtro_selected": site_hours,
            "__multiselect_horas_filtro_selected": "",
        }
        doc = self._page("FiltroCitaRapida_filtrar.action", data=data)
        self._expect(doc, PageKind.FILTER)
        errors = p.page_errors(doc)
        if errors:
            raise Rejected("; ".join(errors))
        slots, notice = p.parse_quick_results(doc)
        slots.sort(key=lambda s: (s.date, s.time, s.office_name))
        if date_from:
            slots = [s for s in slots if s.date >= date_from]
        return slots, notice, options

    # --- reserva ---------------------------------------------------------------

    def prepare_booking(
        self, office_code: str, procedure: Procedure, day: date, time_: str
    ) -> BookingSummary:
        """Navega hasta el formulario de confirmación de un hueco concreto, sin confirmar."""
        menu = self.menu()
        if procedure.site_code not in menu.procedures:
            raise Rejected(
                f"La web no ofrece pedir cita de {procedure.value}: ya hay una cita activa que lo "
                "impide.",
                hint="Consulta tus citas con `cita-dni appointments` y anula la existente con "
                "`cita-dni cancel` si quieres otra fecha.",
                details={"offered": [_PROCEDURE_NAMES[c] for c in menu.procedures]},
            )
        office, calendar = self._open_calendar(office_code, procedure)
        if calendar.selected_day != day:
            month = next((m for m in calendar.months if m.number == day.month - 1), None)
            if month is not None:
                calendar = self._goto(month.path, office)
            if calendar.selected_day != day:
                link = next((d for d in calendar.days if d.date == day), None)
                if link is None:
                    raise Rejected(
                        f"El día {day.isoformat()} no tiene huecos en {office.name}.",
                        hint="Consulta los huecos con `cita-dni slots`.",
                    )
                calendar = self._goto(link.path, office)
        slot = next((s for s in calendar.slots if s.time == time_), None)
        if slot is None:
            raise Rejected(
                f"La hora {time_} del {day.isoformat()} ya no está libre en {office.name}.",
                hint="Consulta los huecos con `cita-dni slots`.",
                details={"available": [s.time for s in calendar.slots]},
            )
        doc = self._page(slot.path)
        self._expect(doc, PageKind.BOOKING_FORM)
        summary = p.parse_booking_form(doc)
        if summary.date != day or summary.time != time_ or summary.office_code != office.code:
            raise SiteChanged("El resumen de la cita no coincide con el hueco elegido.")
        expected = _SUMMARY_PROCEDURES[procedure.site_code]
        if summary.procedure.casefold() != expected.casefold():
            raise SiteChanged(
                f"El resumen es de «{summary.procedure}» y se pidió {procedure.value}; no se ha "
                "reservado nada."
            )
        return replace(summary, office_address=office.address)

    def confirm_booking(self, summary: BookingSummary, *, phone: str, email: str) -> BookingResult:
        """Pulsa «Confirmar». Solo debe llamarse tras la confirmación de la persona."""
        data: dict[str, str | list[str]] = dict(summary.hidden_fields)
        data.update({"telefono": phone, "email": email, "repeemail": email, "chkCertificado": "1"})
        response = self._request("POST", "GestionarCita_solicitar.action", data)
        raw = self.store.file("last-booking.html")
        write_private(raw, response.content)
        doc = p.soup(response.text)
        self.state.last_activity = self._clock()
        kind = p.classify(doc)
        if kind in (PageKind.NOT_AUTHENTICATED, PageKind.LOGIN):
            self.state.logged_in = False
            raise NotLoggedIn("La sesión caducó antes de confirmar; la cita no se ha reservado.")
        errors = p.page_errors(doc)
        text = p.main_text(doc)
        if kind is PageKind.BOOKING_FORM and errors:
            raise Rejected("; ".join(errors), hint="La cita no se ha reservado.")
        appointment: Appointment | None = None
        mismatch: list[str] = []
        if kind is PageKind.BOOKED:
            try:
                appointment = p.parse_appointment(doc)
            except SiteChanged:
                appointment = None  # reservada pero ilegible: se informa como incierta
        if appointment is not None:
            if appointment.date != summary.date:
                mismatch.append(f"fecha {appointment.date.isoformat()}")
            if appointment.time != summary.time:
                mismatch.append(f"hora {appointment.time}")
            if appointment.office_code != summary.office_code:
                mismatch.append(f"oficina {appointment.office_code}")
        return BookingResult(
            title=p.page_title(doc),
            message=p.redact(text)[:1500],
            reference=appointment.number if appointment else _find_reference(text),
            raw_path=raw,
            errors=errors,
            appointment=appointment,
            mismatch=mismatch,
        )

    # --- gestión de citas ------------------------------------------------------

    def menu(self) -> Menu:
        self._require_session()
        doc = self._page("SeleccionOperacion.action")
        self._expect(doc, PageKind.MENU)
        menu = p.parse_menu(doc)
        self._at_menu = True
        return menu

    def appointments(self) -> list[Appointment]:
        """Citas activas del documento con el que se ha iniciado sesión."""
        result: list[Appointment] = []
        for position in self.menu().appointment_positions:
            doc = self._page(f"ConsultarCitas.action?accion=consultar&posicion={position}")
            self._expect(doc, PageKind.APPOINTMENT)
            result.append(p.parse_appointment(doc, position=position))
        return result

    def _find_appointment(self, number: str) -> Appointment:
        found = [a for a in self.appointments() if a.number.upper() == number.strip().upper()]
        if not found:
            raise Rejected(
                f"No hay ninguna cita activa con el número {number}.",
                hint="Consulta los números con `cita-dni appointments`.",
            )
        return found[0]

    def prepare_cancel(self, number: str) -> Appointment:
        """Abre la pantalla de anulación de la cita indicada, sin anularla."""
        appointment = self._find_appointment(number)
        doc = self._page(f"ConsultarCitas.action?accion=anular&posicion={appointment.position}")
        self._expect(doc, PageKind.CANCEL_FORM)
        shown = p.parse_appointment(doc, position=appointment.position)
        if shown.number != appointment.number:
            raise SiteChanged("La pantalla de anulación muestra otra cita.")
        return shown

    def confirm_cancel(self, appointment: Appointment) -> str:
        """Pulsa «Anular Cita». Solo tras la confirmación de la persona."""
        doc = self._page("GestionarCita_anular.action", data={})
        self._expect(doc, PageKind.CANCELLED)
        text = p.main_text(doc)
        if "anulada correctamente" not in text.lower():
            raise SiteChanged(
                f"Respuesta de anulación inesperada: {p.redact(text)[:200]!r}. "
                "Comprueba con `cita-dni appointments` si la cita sigue activa."
            )
        return "La cita ha sido anulada correctamente."

    def booking_receipt(self, destination: Path) -> Path:
        """Descarga el justificante PDF. La web solo lo ofrece justo después de reservar."""
        response = self._request("GET", "GenerateDocument.pdf")
        if not response.content.startswith(b"%PDF"):
            raise SiteChanged("La web no devolvió un PDF como justificante.")
        write_private(destination, response.content)
        return destination


_PROCEDURE_NAMES = {"D": "dni", "P": "pasaporte", "X": "ambos"}
# Cómo nombra cada trámite el resumen de la web («Solicitud de Trámite para …»).
_SUMMARY_PROCEDURES = {"D": "DNI", "P": "Pasaporte", "X": "DNI+Pasaporte"}


class CaptchaInvalid(Rejected):
    code = "captcha_invalid"

    def __init__(self, errors: list[str]) -> None:
        super().__init__("; ".join(errors), hint="Pide un captcha nuevo con `cita-dni login`.")


def _find_reference(text: str) -> str | None:
    match = re.search(
        r"(?:n[úu]mero de cita|localizador|c[óo]digo de (?:la )?cita|n[ºo°]\.? de cita)"
        r"[\s:.ºo-]{0,10}"
        r"([A-Z0-9-]{4,})",
        text,
        re.IGNORECASE,
    )
    return match.group(1) if match else None


def _month_start(base: date, number: int) -> date:
    """Primer día del mes `number` (0 = enero) en o después del mes de `base`."""
    year = base.year + (1 if number + 1 < base.month else 0)
    return date(year, number + 1, 1)


def _month_end(start: date) -> date:
    following = date(start.year + start.month // 12, start.month % 12 + 1, 1)
    return date.fromordinal(following.toordinal() - 1)


def _normalize(value: str) -> str:
    import unicodedata

    return "".join(
        c for c in unicodedata.normalize("NFD", value.upper()) if unicodedata.category(c) != "Mn"
    ).strip()


def _match_localities(wanted: list[str] | None, available: tuple[str, ...]) -> list[str]:
    if not wanted:
        return list(available)
    chosen: list[str] = []
    for item in wanted:
        target = _normalize(item)
        matches = [a for a in available if _normalize(a) == target] or [
            a for a in available if target in _normalize(a)
        ]
        if not matches:
            raise UsageError(
                f"Localidad desconocida: {item!r}.",
                details={"available_localities": list(available)},
            )
        chosen.extend(m for m in matches if m not in chosen)
    return chosen
