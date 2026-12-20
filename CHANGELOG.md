# Cambios

## Sin publicar

- El `.ics` de un perfil con nombre indica el comando de anulación con su `--profile`.
- Un número de cita con un formato inesperado se trata como cambio de la web (código 7) y
  nunca llega al nombre del justificante.
- `profile set` rechaza una letra de soporte del NIE que no sea C o E.
- El captcha se ve con sus píxeles reales en las terminales que muestran imágenes (protocolos
  de Kitty e iTerm2, y sixel), también por SSH; en las demás se dibuja con bloques a tamaño
  completo, ya sin partirse en cientos de líneas. `login --captcha-display` (o
  `CITA_DNI_CAPTCHA_DISPLAY`) fuerza un modo.
- Skill: aclarada la distinción entre captcha pendiente y confirmación de una operación,
  manteniendo el perfil en los distintos pasos.
- Perfiles para varias personas: `--profile NOMBRE` (o `-P`, `CITA_DNI_PROFILE`), con su propio
  perfil y su propia sesión; `profile list` y `profile remove`. El bloqueo y la pausa entre
  peticiones son comunes a todos los perfiles.
- Las opciones globales (`--profile`, `--format`, `--json`) valen también detrás del comando.
- Todas las respuestas JSON incluyen `profile_name`.
- La pausa entre peticiones se guarda en `throttle.json`, no en la sesión.
- `book --first`: busca el primer hueco libre (en una provincia, con los filtros de `quick`, o en
  una oficina) y prepara su reserva. Nunca confirma solo: devuelve `confirm_command`, que todas
  las respuestas de `book` incluyen ahora.
- Archivo de calendario `.ics` junto al justificante (`calendar_ics`), con la hora de la oficina,
  la dirección, qué llevar y dos avisos. `appointments --ics` lo genera para las citas
  existentes. El resumen de `book` incluye `office_address`.
- `validity` en `profile show`, `profile list` y `doctor`: avisa si el documento ha caducado o
  caduca en menos de 30 días o 3 meses, sin dar la fecha.
- `--dump-dir` anonimiza las páginas (documento, soporte, validez, móvil, correo, números de cita)
  y no guarda PDF; `--dump-raw` las guarda tal cual.
- `doctor` comprueba también que el formulario de entrada conserve sus campos y el captcha.
- Pasaporte y «ambos» comprobados contra la web real hasta el resumen de la cita.
- Corregido: al cambiar de trámite en la misma sesión, `slots` enseñaba los huecos del trámite
  anterior (la web fija la agenda con el primer trámite elegido tras el menú). La CLI pasa ahora
  por el menú antes de elegir el trámite.
- `book` comprueba que el resumen de la web es del trámite pedido.
- Una página vacía de la web da `unavailable` (código 5) en vez de `site_changed`.
- Prueba `pytest -m live` y comprobación semanal en GitHub Actions contra la pantalla de entrada
  real; plantilla de incidencia.

## 0.1.0 — 2026-12-20

Primera versión pública.

- Comandos `profile set/show`, `login` (captcha resuelto por una persona, en dos pasos para
  agentes), `status`, `logout`, `provinces`, `offices`, `slots`, `quick`, `book` (resumen,
  confirmación, `--dry-run` y justificante PDF), `appointments`, `cancel` y `doctor`.
- JSON por defecto en stdout, errores en stderr como `{"error": {...}}`, `--format pretty` para
  personas y códigos de salida estables.
- Skill para agentes en `skills/cita-dni/`.
