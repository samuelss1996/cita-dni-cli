# Arquitectura

```text
src/cita_dni/
  cli.py             Comandos typer, salida JSON/pretty, errores en stderr, códigos de salida
  doctor.py          Comprobaciones de `cita-dni doctor` (instalación, perfil, estado, web)
  site.py            SiteClient: sesión HTTP, pausas, navegación, login, reserva y anulación
  parsing.py         Funciones puras HTML -> modelos; clasifica cada página por su <h1>;
                     anonimiza las páginas que se guardan con --dump-dir
  models.py          Province, Office, Slot, Calendar, BookingSummary, Appointment, Menu…
  ics.py             Archivo de calendario (.ics) de una cita, en UTC con la hora de la oficina
  config.py          Rutas, perfiles con nombre (TOML 600) y validación del documento
  session.py         Estado por perfil (cookies, sesión viva); bloqueo y pausa comunes
  captcha.py         Dibujo del captcha (Kitty, iTerm2, sixel o bloques) y visor del sistema
  errors.py          Errores tipados con código JSON y código de salida
  provinces*.py      Tabla estática de provincias y búsqueda por código o nombre
skills/cita-dni/     Skill para agentes (SKILL.md y referencia de comandos)
tests/               Pruebas sin red con páginas reales anonimizadas y una web simulada;
                     test_live.py (marca `live`) hace una petición real a la pantalla de entrada
.github/workflows/   ci.yml en cada push; site-check.yml los lunes ejecuta `pytest -m live`
```

## Principios

- `cli` solo habla con `site` mediante `SiteClient`. En los tests de la CLI se sustituye
  `cli._client` por un cliente con `httpx.MockTransport`.
- `site` no imprime ni pregunta nada: devuelve modelos o lanza errores de `errors.py`.
- `parsing` lanza `SiteChanged` cuando falta la estructura esperada. Una página inesperada nunca
  se interpreta como «sin huecos».
- Cada perfil (una persona) tiene su `SessionStore` en su propia carpeta de estado. El bloqueo
  (`lock`) y la hora de la última petición (`throttle.json`) están en la carpeta común, así que
  los perfiles nunca hablan con la web a la vez.
- Cada comando es un proceso nuevo. `SessionStore` guarda las cookies y la hora de la última
  petición, así que la pausa mínima se respeta también entre comandos.
- Confirmar una reserva o una anulación es siempre una llamada separada (`confirm_booking`,
  `confirm_cancel`), y la CLI solo la hace con `--yes` o con la confirmación interactiva.

## Flujos

1. **Login:**
   - `start_login` abre sesión nueva, pasa por las pantallas de entrada y descarga el captcha.
   - `finish_login` envía el perfil y el texto del captcha.
   - Los dos pasos pueden ser procesos distintos.
2. **Consulta:**
   - `offices`: `InicioTramite` (trámite) → `ObtenerOficinas`.
   - `slots`: `offices` → `ObtenerFechaCitaEspera`, siguiendo la espera → días y meses, hasta
     `max_days`.
   - `quick`: `offices` → `FiltroCitaRapida_configurar` → `POST FiltroCitaRapida_filtrar`.
3. **Reserva:**
   - `prepare_booking`: comprueba el menú → calendario → mes y día → hora → resumen, y verifica
     que el resumen coincide.
   - `book --first` busca antes el hueco con `quick` (provincia) o `slots(max_days=1)`
     (oficina) y sigue igual; la confirmación es otra llamada con `confirm_command`.
   - `confirm_booking`: `POST GestionarCita_solicitar`.
   - `booking_receipt`: descarga el PDF.
4. **Gestión:**
   - `appointments` lee las posiciones del menú y consulta cada cita.
   - `prepare_cancel` abre la pantalla de anulación de la cita con ese número.
   - `confirm_cancel` hace `POST GestionarCita_anular`.
