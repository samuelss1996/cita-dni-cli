"""Parseo de las páginas de citapreviadnie.es.

Funciones puras: reciben HTML y devuelven tipos de `models`. Si la página no tiene
la forma esperada lanzan `SiteChanged`, nunca devuelven una lista vacía engañosa.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from enum import StrEnum
from urllib.parse import parse_qs, urlsplit

from bs4 import BeautifulSoup, Tag

from .errors import NotLoggedIn, Rejected, SiteChanged, Unavailable
from .models import (
    Appointment,
    BookingSummary,
    Calendar,
    DayLink,
    Menu,
    MonthLink,
    Office,
    QuickFilterOptions,
    Slot,
)


class PageKind(StrEnum):
    LOGIN = "login"
    MENU = "menu"
    PROVINCES = "provinces"
    OFFICES = "offices"
    WAITING = "waiting"
    CALENDAR = "calendar"
    FILTER = "filter"
    BOOKING_FORM = "booking_form"
    NOT_AUTHENTICATED = "not_authenticated"
    UNAVAILABLE = "unavailable"
    LOGOUT = "logout"
    BOOKED = "booked"
    APPOINTMENT = "appointment"
    CANCEL_FORM = "cancel_form"
    CANCELLED = "cancelled"
    UNKNOWN = "unknown"


_TITLE_KINDS: tuple[tuple[str, PageKind], ...] = (
    ("entrada al sistema", PageKind.LOGIN),
    ("selección de operación", PageKind.MENU),
    ("selección de provincia", PageKind.PROVINCES),
    ("selección de unidad de documentación", PageKind.OFFICES),
    ("selección de cita", PageKind.CALENDAR),
    ("filtrado de cita", PageKind.FILTER),
    ("solicitud de trámite", PageKind.BOOKING_FORM),
    ("acceso no autorizado", PageKind.NOT_AUTHENTICATED),
    ("información no disponible", PageKind.UNAVAILABLE),
    ("fin de sesión", PageKind.LOGOUT),
    ("confirmación de la cita", PageKind.BOOKED),
    ("consulta de trámite", PageKind.APPOINTMENT),
    ("anulación de trámite", PageKind.CANCEL_FORM),
    ("anulación de la cita", PageKind.CANCELLED),
)

_DATE_RE = re.compile(r"(\d{2})/(\d{2})/(\d{4})")
_TIME_RE = re.compile(r"\b(\d{2}:\d{2})\b")


def soup(html: str) -> BeautifulSoup:
    return BeautifulSoup(html, "html.parser")


def clean(text: str) -> str:
    return " ".join(text.replace("\xa0", " ").split())


def parse_site_date(value: str) -> date:
    match = _DATE_RE.search(value)
    if not match:
        raise SiteChanged(f"Fecha con formato inesperado: {value!r}")
    day, month, year = match.groups()
    return date(int(year), int(month), int(day))


def query(href: str) -> dict[str, str]:
    """Parámetros de un enlace relativo de la web (el primero de cada nombre)."""
    return {k: v[0] for k, v in parse_qs(urlsplit(href).query, keep_blank_values=True).items()}


def page_title(doc: BeautifulSoup) -> str:
    for h1 in doc.find_all("h1"):
        if "aural" not in (h1.get("class") or []):
            return clean(h1.get_text(" "))
    return ""


def meta_refresh(doc: BeautifulSoup) -> tuple[float, str] | None:
    """Pantalla de espera: devuelve (segundos, url) del `meta refresh`."""
    for meta in doc.find_all("meta"):
        if str(meta.get("http-equiv", "")).lower() == "refresh":
            content = str(meta.get("content", ""))
            match = re.match(r"\s*(\d+(?:\.\d+)?)\s*;\s*url=(.+)", content, re.IGNORECASE)
            if match:
                return float(match.group(1)), match.group(2).strip()
    return None


def classify(doc: BeautifulSoup) -> PageKind:
    title = page_title(doc).lower()
    for prefix, kind in _TITLE_KINDS:
        if title.startswith(prefix):
            if kind is PageKind.OFFICES and meta_refresh(doc):
                return PageKind.WAITING
            return kind
    return PageKind.UNKNOWN


def page_errors(doc: BeautifulSoup) -> list[str]:
    """Mensajes de validación que la web muestra en `ul.pError`."""
    return [clean(li.get_text(" ")) for li in doc.select("ul.pError li") if clean(li.get_text())]


def expect(doc: BeautifulSoup, *kinds: PageKind) -> PageKind:
    """Comprueba que la página es de uno de los tipos esperados o lanza el error adecuado."""
    kind = classify(doc)
    if kind in kinds:
        return kind
    if kind in (PageKind.NOT_AUTHENTICATED, PageKind.LOGIN, PageKind.LOGOUT):
        raise NotLoggedIn()
    if kind is PageKind.UNAVAILABLE:
        raise Unavailable(
            "La web de cita previa dice que la información no está disponible temporalmente.",
            hint="Vuelve a intentarlo en unos minutos.",
        )
    if kind is PageKind.UNKNOWN and not clean(doc.get_text(" ")):
        raise Unavailable(
            "La web ha devuelto una página vacía.",
            hint="Suele ser pasajero: vuelve a intentarlo en unos segundos, sin repetir en bucle.",
        )
    errors = page_errors(doc)
    if errors:
        raise Rejected("; ".join(errors))
    raise SiteChanged(
        f"Se esperaba una página de tipo {', '.join(kinds)} y llegó: {page_title(doc)!r}",
        page=kind.value,
    )


def _href(tag: Tag) -> str:
    return str(tag.get("href", ""))


def _action(href: str) -> str:
    """Nombre de la acción de un enlace, sea relativo o absoluto."""
    return urlsplit(href).path.rsplit("/", 1)[-1]


def _booking_links(scope: Tag | BeautifulSoup) -> int:
    return sum(
        1 for a in scope.find_all("a") if _action(_href(a)) == "ConfigurarCita_solicitar.action"
    )


# --- Oficinas -----------------------------------------------------------------


def parse_offices(doc: BeautifulSoup) -> list[Office]:
    offices: list[Office] = []
    seen: set[str] = set()
    for link in doc.select('a[href^="ObtenerFechaCitaEspera.action"]'):
        params = query(_href(link))
        code = params.get("equipo", "")
        if not code or code in seen:
            continue
        seen.add(code)
        container = link.parent if isinstance(link.parent, Tag) else None
        notes = (
            [clean(s.get_text(" ")) for s in container.select("span.notas")] if container else []
        )
        address = notes[0] if notes else ""
        hours = notes[1] if len(notes) > 1 else ""
        availability = ""
        extra: list[str] = []
        for note in notes[2:]:
            if note.lower().startswith("disponibilidad de citas:"):
                availability = note.split(":", 1)[1].strip()
            elif note:
                extra.append(note.removesuffix(" CASOS").strip())
        offices.append(
            Office(
                code=code,
                name=params.get("nombre") or clean(link.get_text(" ")),
                address=address,
                hours=hours,
                availability=availability,
                notes=tuple(extra),
                path=_href(link),
            )
        )
    if not offices and "unidad de documentación" in page_title(doc).lower():
        raise SiteChanged("La página de oficinas no contiene ninguna oficina reconocible.")
    return offices


# --- Calendario ---------------------------------------------------------------


def _h2_with(doc: BeautifulSoup, text: str) -> Tag | None:
    for h2 in doc.find_all("h2"):
        if text.lower() in h2.get_text(" ").lower():
            return h2
    return None


def parse_calendar(doc: BeautifulSoup, *, office_code: str = "") -> Calendar:
    h1 = next((h for h in doc.find_all("h1") if "aural" not in (h.get("class") or [])), None)
    office_name = ""
    if h1 is not None and (span := h1.find("span")) is not None:
        office_name = clean(span.get_text(" ")).strip("()")

    months = tuple(
        MonthLink(number=int(q.get("numMes", "-1")), name=q.get("nomMes", ""), path=_href(a))
        for a in doc.select('a[href^="ObtenerFechaCita.action?numMes="]')
        for q in [query(_href(a))]
    )
    days_h2 = _h2_with(doc, "Dias disponibles")
    hours_h2 = _h2_with(doc, "Horas con citas disponibles")
    if days_h2 is None or hours_h2 is None:
        raise SiteChanged("El calendario no tiene las secciones de días u horas esperadas.")
    month_span = days_h2.find("span", class_="marron")
    current_month = clean(month_span.get_text()) if month_span else ""

    days = tuple(
        DayLink(date=parse_site_date(query(_href(a)).get("dia", "")), path=_href(a))
        for a in doc.select('a[href^="ObtenerFechaCita.action?dia="]')
    )
    selected_span = hours_h2.find("span", class_="marron")
    selected_day = parse_site_date(selected_span.get_text()) if selected_span else None

    slots: list[Slot] = []
    for link in doc.select("div.hora a"):
        href = _href(link)
        if not href.startswith("ConfigurarCita_solicitar.action"):
            continue
        params = query(href)
        text = clean(link.get_text(" "))
        free_match = re.search(r"\((\d+)\)", text)
        slots.append(
            Slot(
                date=parse_site_date(params.get("Dia", "")),
                time=params.get("Hora", ""),
                office_code=office_code,
                office_name=office_name,
                free=int(free_match.group(1)) if free_match else None,
                path=href,
            )
        )
    if len(slots) != _booking_links(doc):
        raise SiteChanged("El calendario tiene horas libres que no se han podido leer.")
    if not days and not slots and not months:
        raise SiteChanged("El calendario no muestra días, horas ni meses reconocibles.")
    return Calendar(
        office_name=office_name,
        current_month=current_month,
        months=months,
        days=days,
        selected_day=selected_day,
        slots=tuple(slots),
    )


# --- Cita rápida --------------------------------------------------------------


def parse_quick_filter(doc: BeautifulSoup) -> QuickFilterOptions:
    def values(name: str) -> tuple[str, ...]:
        return tuple(str(i.get("value", "")) for i in doc.select(f'input[name="{name}"]'))

    month_select = doc.find("select", attrs={"name": "mes_filtro"})
    if not isinstance(month_select, Tag):
        raise SiteChanged("El filtro de cita rápida no tiene selector de mes.")
    months = tuple(
        (int(str(o.get("value"))), clean(o.get_text())) for o in month_select.find_all("option")
    )
    day_select = doc.find("select", attrs={"name": "dia_filtro"})
    selected_day = day_select.find("option", selected=True) if isinstance(day_select, Tag) else None
    selected_month = month_select.find("option", selected=True)
    localities = values("localidades_filtro_selected")
    if not localities:
        raise SiteChanged("El filtro de cita rápida no ofrece localidades.")
    return QuickFilterOptions(
        localities=localities,
        months=months,
        weekdays=values("diasSemana_filtro_selected"),
        hours=values("horas_filtro_selected"),
        default_day=int(str(selected_day.get("value"))) if selected_day else 1,
        default_month=int(str(selected_month.get("value"))) if selected_month else months[0][0],
    )


def parse_quick_results(doc: BeautifulSoup) -> tuple[list[Slot], str]:
    """Huecos de la cita rápida y el texto de la sección de resultados (avisos)."""
    slots: list[Slot] = []
    for link in doc.select('table.resultadosCitaRapida a[href^="ConfigurarCita_solicitar.action"]'):
        params = query(_href(link))
        slots.append(
            Slot(
                date=parse_site_date(params.get("Dia", "")),
                time=params.get("Hora", ""),
                office_code=params.get("equipo", ""),
                office_name=params.get("nombre", ""),
                path=_href(link),
            )
        )
    if len(slots) != _booking_links(doc):
        raise SiteChanged("La cita rápida tiene huecos que no se han podido leer.")
    results = doc.find("div", class_="resultados")
    notice = clean(results.get_text(" ")) if isinstance(results, Tag) and not slots else ""
    return slots, notice


# --- Reserva ------------------------------------------------------------------


def _field(text: str, label: str) -> str:
    match = re.search(rf"{label}\s*:\s*(.*?)(?=\s+[A-ZÁÉÍÓÚÑ][\wáéíóúñ ]+\s*:|$)", text)
    return match.group(1).strip().rstrip(".") if match else ""


def mask_document(value: str) -> str:
    value = value.strip()
    return "*" * max(len(value) - 4, 0) + value[-4:] if len(value) > 4 else "****"


_MONTHS = {
    m: i + 1
    for i, m in enumerate(
        [
            "enero",
            "febrero",
            "marzo",
            "abril",
            "mayo",
            "junio",
            "julio",
            "agosto",
            "septiembre",
            "octubre",
            "noviembre",
            "diciembre",
        ]
    )
}


def parse_long_date(value: str) -> date:
    """'Miércoles, 3 de Febrero de 2027.' -> date(2027, 2, 3)."""
    match = re.search(r"(\d{1,2}) de (\w+) de (\d{4})", value)
    if not match or match.group(2).lower() not in _MONTHS:
        raise SiteChanged(f"Fecha larga con formato inesperado: {value!r}")
    return date(int(match.group(3)), _MONTHS[match.group(2).lower()], int(match.group(1)))


def parse_booking_form(doc: BeautifulSoup) -> BookingSummary:
    fieldset = None
    for fs in doc.find_all("fieldset"):
        legend = fs.find("legend")
        if legend and "datos de la cita" in legend.get_text().lower():
            fieldset = fs
            break
    form = doc.find("form", attrs={"name": "formulario"})
    if fieldset is None or not isinstance(form, Tag):
        raise SiteChanged("La página de solicitud no tiene los datos de la cita o el formulario.")
    text = clean(fieldset.get_text(" "))
    office = _field(text, "Equipo")
    office_match = re.match(r"(.*)\(([0-9A-Z]+)\)\s*$", office)
    time_match = _TIME_RE.search(_field(text, "Hora"))
    hidden = {
        str(i.get("name")): str(i.get("value", ""))
        for i in form.find_all("input", attrs={"type": "hidden"})
        if i.get("name")
    }
    return BookingSummary(
        document=mask_document(_field(text, "Documento")),
        office_name=office_match.group(1).strip() if office_match else office,
        office_code=office_match.group(2) if office_match else "",
        date=parse_long_date(_field(text, "Fecha")),
        time=time_match.group(1) if time_match else "",
        expedition_type=_field(text, "Tipo de Expedición"),
        expeditions=_field(text, "Número de Expediciones"),
        procedure=_field(text, "Trámite"),
        hidden_fields=hidden,
    )


_REDACTIONS = (
    (re.compile(r"\b[XYZ]?\d{7,8}[A-Z]\b"), "<documento>"),
    (re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "<correo>"),
    (re.compile(r"(?<![\d+])(?:\+34[\s.-]?)?[6-9]\d{2}(?:[\s.-]?\d{3}){2}(?!\d)"), "<teléfono>"),
)


def redact(text: str) -> str:
    """Quita documentos, correos y teléfonos de un texto de la web antes de mostrarlo."""
    for pattern, replacement in _REDACTIONS:
        text = pattern.sub(replacement, text)
    return text


# Valores sintéticos de las fixtures: las páginas anonimizadas siguen siendo HTML válido y
# se pueden usar tal cual en tests o adjuntar a una incidencia.
_ANONYMIZE = (
    (re.compile(r";jsessionid=[^\s\"'?#]*", re.IGNORECASE), ""),
    (re.compile(r"\b[XYZ]\d{7}[A-Z]\b"), "X0000000T"),
    (re.compile(r"\b\d{8}[A-Z]\b"), "00000000T"),
    (re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "persona@example.com"),
    (re.compile(r"(?<![\d+])(?:\+34[\s.-]?)?[6-9]\d{2}(?:[\s.-]?\d{3}){2}(?!\d)"), "600000000"),
    (re.compile(r"\b[A-Z]\d{6}\b"), "D654321"),  # números de cita
)


LOGIN_FIELDS = frozenset(
    {
        "idDocumento",
        "numDocumento",
        "letraDocumento",
        "codEquipo",
        "fechaValidez",
        "numSoporte",
        "codSeguridad",
        "tipoCaptcha",
    }
)


def missing_login_fields(doc: BeautifulSoup) -> list[str]:
    """Campos que envía el login (DNI) y que faltan en el formulario `Autentificar.action`,
    más `jcaptcha.jpg` si la página ya no muestra ese captcha."""
    form = next(
        (f for f in doc.find_all("form") if "Autentificar" in str(f.get("action", ""))), None
    )
    names = {str(i.get("name")) for i in form.find_all(["input", "select"])} if form else set()
    missing = sorted(LOGIN_FIELDS - names)
    if not doc.find("img", src=re.compile(r"jcaptcha\.jpg")):
        missing.append("jcaptcha.jpg")
    return missing


def anonymize(text: str, known: dict[str, str] | None = None) -> str:
    """Sustituye datos personales por los valores sintéticos de las fixtures.

    `known` son valores exactos del perfil (documento, soporte, validez...) y su sustituto; se
    aplican antes que los patrones genéricos.
    """
    for value, replacement in sorted((known or {}).items(), key=lambda kv: -len(kv[0])):
        if value:
            text = text.replace(value, replacement)
    for pattern, replacement in _ANONYMIZE:
        text = pattern.sub(replacement, text)
    return text


def main_text(doc: BeautifulSoup) -> str:
    content = doc.find("div", class_="CONTENIDO")
    return clean(content.get_text(" ")) if isinstance(content, Tag) else ""


def parse_datetime_text(value: str) -> datetime | None:
    match = re.search(r"(\d{2}/\d{2}/\d{4}).*?(\d{2}:\d{2})", value)
    if not match:
        return None
    return datetime.strptime(" ".join(match.groups()), "%d/%m/%Y %H:%M")


# --- Gestión de citas ---------------------------------------------------------


def parse_menu(doc: BeautifulSoup) -> Menu:
    content = doc.find("div", class_="CONTENIDO")
    scope = content if isinstance(content, Tag) else doc
    procedures: list[str] = []
    positions: list[int] = []
    for link in scope.find_all("a"):
        href = _href(link)
        params = query(href)
        name = _action(href)
        if name == "InicioTramite.action" and params.get("idDocumento"):
            code = params["idDocumento"]
            if code not in procedures:
                procedures.append(code)
        elif name == "ConsultarCitas.action" and params.get("posicion", "").isdigit():
            position = int(params["posicion"])
            if position not in positions:
                positions.append(position)
    if not procedures and not positions:
        raise SiteChanged("El menú no ofrece trámites ni gestión de citas reconocibles.")
    return Menu(procedures=tuple(procedures), appointment_positions=tuple(sorted(positions)))


def _labelled(scope: Tag) -> dict[str, str]:
    """Pares «Etiqueta: valor» de los <strong> de una zona de la página."""
    values: dict[str, str] = {}
    for strong in scope.find_all("strong"):
        label = clean(strong.get_text(" ")).rstrip(":").strip().lower()
        if not label or label in values:
            continue
        parts: list[str] = []
        for sibling in strong.next_siblings:
            if isinstance(sibling, Tag) and sibling.name in ("strong", "p", "br"):
                break
            parts.append(sibling.get_text(" ") if isinstance(sibling, Tag) else str(sibling))
        value = clean(" ".join(parts)).rstrip(".").strip()
        if value:
            values[label] = value
    return values


def parse_appointment(doc: BeautifulSoup, *, position: int | None = None) -> Appointment:
    """Confirmación tras reservar, consulta o pantalla de anulación de una cita."""
    content = doc.find("div", class_="informacionGeneral") or doc.find("div", class_="CONTENIDO")
    if not isinstance(content, Tag):
        raise SiteChanged("La página de la cita no tiene contenido reconocible.")
    values = _labelled(content)
    number = values.get("número de cita") or values.get("nº de cita") or ""
    office = values.get("equipo", "")
    office_match = re.match(r"(.*)\(([0-9A-Z]+)\)\s*$", office)
    time_match = _TIME_RE.search(values.get("hora", ""))
    procedure = values.get("datos del trámite") or values.get("trámite") or ""
    if not number or not office_match or "fecha" not in values:
        raise SiteChanged("No se encontraron el número, la oficina o la fecha de la cita.")
    number = number.split()[0].rstrip(".")
    # Hoy es una letra y seis cifras; se admite algo más, pero nunca caracteres que puedan
    # colarse en el nombre del justificante (`cita-<número>.pdf`).
    if not re.fullmatch(r"[A-Z0-9]{4,12}", number):
        raise SiteChanged("El número de cita no tiene el formato esperado.")
    return Appointment(
        number=number,
        office_name=office_match.group(1).strip(),
        office_code=office_match.group(2),
        date=parse_long_date(values["fecha"]),
        time=time_match.group(1) if time_match else "",
        procedure=procedure,
        expeditions=values.get("nº de expediciones") or values.get("número de expediciones", ""),
        payment_status=values.get("estado del pago", ""),
        document=mask_document(values.get("documento", "")),
        position=position,
    )
