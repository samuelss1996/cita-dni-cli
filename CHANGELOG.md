# Cambios

## Sin publicar

- La instalación vuelve a ser desde GitHub: `cita-dni` aún no está en PyPI.

## 0.2.0 — 2026-12-20

### Novedades

- En PyPI (`uv tool install cita-dni`) y como plugin de Claude Code: este repositorio es también
  su marketplace (`/plugin install cita-dni --marketplace samuelss1996/cita-dni-cli`).
- Perfiles para varias personas: `--profile NOMBRE` (o `-P`, `CITA_DNI_PROFILE`), con su propio
  perfil y su propia sesión; `profile list` y `profile remove`. El bloqueo y la pausa entre
  peticiones son comunes a todos los perfiles. Todas las respuestas JSON incluyen
  `profile_name`, y las opciones globales (`--profile`, `--format`, `--json`) valen también
  detrás del comando.
- `book --first`: busca el primer hueco libre (en una provincia, con los filtros de `quick`, o en
  una oficina) y prepara su reserva. Nunca confirma solo: devuelve `confirm_command`, que todas
  las respuestas de `book` incluyen ahora.
- Archivo de calendario `.ics` junto al justificante (`calendar_ics`), con la hora de la oficina,
  la dirección, cómo anularla y dos avisos. `appointments --ics` lo genera para las citas
  existentes. El resumen de `book` incluye `office_address`.
- `validity` en `profile show`, `profile list` y `doctor`: avisa si el documento ha caducado o
  caduca en menos de 30 días o 3 meses, sin dar la fecha.
- El captcha se ve con sus píxeles reales en las terminales que muestran imágenes (protocolos
  de Kitty e iTerm2, y sixel), también por SSH; en las demás se dibuja con bloques a tamaño
  completo. `login --captcha-display` (o `CITA_DNI_CAPTCHA_DISPLAY`) fuerza un modo.
- `--dump-dir` anonimiza las páginas (documento, soporte, validez, móvil, correo, números de cita)
  y no guarda PDF; `--dump-raw` las guarda tal cual.
- `doctor` comprueba también que el formulario de entrada conserve sus campos y el captcha.
- Prueba `pytest -m live` y comprobación semanal en GitHub Actions contra la pantalla de entrada
  real; plantilla de incidencia.

### Cambios

- La pausa entre peticiones se guarda en `throttle.json`, no en la sesión.
- `book` comprueba que el resumen de la web es del trámite pedido.
- `profile set` rechaza una letra de soporte del NIE que no sea C o E.
- Un número de cita con un formato inesperado se trata como cambio de la web (código 7) y
  nunca llega al nombre del justificante.
- Una página vacía de la web da `unavailable` (código 5) en vez de `site_changed`.
- Skill: aclarada la distinción entre captcha pendiente y confirmación de una operación,
  manteniendo el perfil en los distintos pasos, e instalación desde PyPI.
- Reserva y anulación de pasaporte verificadas contra la web real; «ambos», hasta el resumen.

### Corregido

- Al cambiar de trámite en la misma sesión, `slots` enseñaba los huecos del trámite anterior (la
  web fija la agenda con el primer trámite elegido tras el menú). La CLI pasa ahora por el menú
  antes de elegir el trámite.
- El captcha dibujado en la terminal salía partido en cientos de líneas.
- El `.ics` de un perfil con nombre indicaba el comando de anulación sin su `--profile`.

## 0.1.0 — 2026-12-20

Primera versión pública.

- Comandos `profile set/show`, `login` (captcha resuelto por una persona, en dos pasos para
  agentes), `status`, `logout`, `provinces`, `offices`, `slots`, `quick`, `book` (resumen,
  confirmación, `--dry-run` y justificante PDF), `appointments`, `cancel` y `doctor`.
- JSON por defecto en stdout, errores en stderr como `{"error": {...}}`, `--format pretty` para
  personas y códigos de salida estables.
- Skill para agentes en `skills/cita-dni/`.
