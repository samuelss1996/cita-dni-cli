# Referencia de `cita-dni`

Opciones globales (delante o detrás del comando):

| Opción | Uso |
| --- | --- |
| `--format json\|pretty` (`-f`, o `CITA_DNI_FORMAT`) | `json` (por defecto): un documento en stdout con `ok` (código 0) y `status`. `pretty`: tablas y preguntas para personas |
| `--json` | Alias de `--format json`, por compatibilidad |
| `--profile NOMBRE` (`-P`, o `CITA_DNI_PROFILE`) | Persona para la que se actúa: su perfil y su sesión. Por defecto `default`. Minúsculas, cifras, `-` y `_` |
| `--min-interval S` | Pausa mínima entre peticiones (por defecto 1,5 s; mínimo 1 s) |
| `--dump-dir DIR` | Guarda las páginas recibidas para depurar, anonimizadas: documento, móvil, correo y números de cita sustituidos por valores ficticios; los PDF no se guardan |
| `--dump-raw` | Con `--dump-dir`, guarda las páginas tal cual. Contienen datos personales: no las compartas |
| `--version` | Versión |

Las fechas se aceptan como `AAAA-MM-DD` o `dd/mm/aaaa`, y la salida JSON las da en ISO.
`--tramite` admite `dni`, `pasaporte` o `ambos` (por defecto `dni`). Cada uno tiene su agenda;
`ambos` es una cita con dos expediciones («DNI+Pasaporte» en el resumen). La web fija la agenda
con el primer trámite elegido tras su menú, así que la CLI pasa por el menú antes de elegirlo.
`book` comprueba que el resumen es del trámite pedido; si no, código 7 y no reserva nada.

Las respuestas en stdout incluyen `ok`, `profile_name` (el perfil usado) y `status`.

Rutas: el perfil por defecto está en `~/.config/cita-dni/profile.toml` y los demás en
`~/.config/cita-dni/profiles/<nombre>.toml`. El estado (cookies, captcha, justificantes) está en
`~/.local/state/cita-dni/`, y el de cada perfil con nombre en `profiles/<nombre>/` dentro de
esa carpeta. Se pueden cambiar con `CITA_DNI_CONFIG_DIR` y `CITA_DNI_STATE_DIR`.

## Errores

Los estados que necesitan a la persona (`captcha_required`, `confirmation_required`, código 4)
y el resultado incierto de una reserva (`uncertain`, código 6) son resultados: salen en stdout.
Cualquier otro código distinto de 0 deja stdout vacío y escribe en stderr:

```json
{"error": {"type": "not_logged_in", "message": "...", "exit_code": 3, "hint": "..."}}
```

`type` es uno de `usage`, `not_logged_in`, `unavailable`, `blocked`, `site_changed`,
`rejected`, `profile`, `cancelled_by_user` o `error` (fallo interno). Una página vacía de la
web da `unavailable` (código 5): suele ser pasajero. Los errores de argumentos
que detecta el propio parser (opción que falta, valor fuera de rango) también siguen este
formato, con `type: "usage"`. Con `--format pretty` los errores son texto en stderr.

## `doctor [--offline]`

Comprueba la versión, que `cita-dni` esté en el PATH, el perfil (solo qué campos hay y sus
permisos), el directorio de estado, si hay otro comando en curso, la sesión local y, salvo con
`--offline`, que la web responda: una sola petición sin cookies a la pantalla de entrada, que
no toca la sesión. Termina con 0 si no hay fallos (los avisos no cuentan) o con el código del
primer fallo (9 sin perfil, 5 web caída, 7 web cambiada). La comprobación de la web incluye
que el formulario de entrada conserve sus campos y el captcha; si no, código 7.

Si el documento del perfil ha caducado o caduca en menos de 3 meses, añade un aviso
`validity` (`warn`, no cambia el código de salida).

```json
{"ok": true, "status": "ok", "checks": [
  {"name": "profile", "status": "ok", "detail": "DNI completo en ...; contacto: móvil, correo"},
  {"name": "site", "status": "ok", "detail": "La web responde («Entrada al Sistema»)."}]}
```

Cada `check` tiene `name`, `status` (`ok`, `warn` o `fail`), `detail`, y `hint` y `exit_code`
cuando hay algo que corregir.

## `profile set` / `profile show` / `profile list` / `profile remove NOMBRE`

`profile set` valida la letra del DNI y los formatos, y solo cambia los campos indicados. Sin
opciones, en una terminal, pregunta los datos para que no queden en el historial de la shell.
Opciones: `--dni` o `--nie`, `--team` (equipo de expedición, solo DNI), `--valid-until`,
`--support` (número de soporte), `--support-letter` (solo NIE: C o E), `--phone`, `--email`.
`profile show` devuelve los datos enmascarados:

```json
{"ok": true, "status": "ok", "path": "...",
 "profile": {"type": "dni", "document": "*****678Z", "valid_until": "**/**/2030",
   "validity": "valid", "...": "..."}}
```

`validity` resume la validez sin dar la fecha: `permanent`, `expired`, `within_30_days`,
`within_90_days`, `valid` o `unknown`.

Con `--profile NOMBRE`, `set` y `show` trabajan sobre ese perfil. `profile list` devuelve
`{"profiles": [{"name": "hijo", "type": "dni", "document": "*****321X", "validity": "valid",
"logged_in": false, "path": "..."}]}`. `profile remove NOMBRE` borra el perfil y su estado local (sesión, captcha y
justificantes); sin `--yes` devuelve `confirmation_required`. No anula sus citas en la web.

Un perfil que no existe da el código 9, con un `hint` que nombra el perfil.

El acceso con NIE está implementado según el formulario de la web, pero no se ha probado
con un NIE real.

## `login [--captcha TEXTO] [--new] [--audio] [--open] [--captcha-display MODO]`

- Sin `--captcha`: abre una sesión nueva y descarga el captcha. En una terminal interactiva lo
  dibuja y lo pregunta con `--format pretty`; en JSON (por defecto) o sin TTY devuelve el
  código 4:

  ```json
  {"ok": false, "status": "captcha_required",
   "captcha_image": "/home/u/.local/state/cita-dni/captcha.jpg",
   "expires_in_seconds": 600, "next_step": "..."}
  ```

- Si ya hay una sesión viva, responde `logged_in` con `already: true`. `--new` fuerza un
  captcha nuevo.
- `--captcha-display auto|kitty|iterm|sixel|blocks` (o `CITA_DNI_CAPTCHA_DISPLAY`): cómo se
  dibuja el captcha en la terminal. `auto` (por defecto) muestra la imagen real si la terminal
  admite el protocolo de Kitty (Kitty, Ghostty), el de iTerm2 (iTerm2, WezTerm) o sixel, y si
  no la dibuja con bloques de colores a tamaño completo. Dentro de tmux o screen usa bloques.
  Solo afecta al dibujo; el JSON no cambia.
- `--audio` descarga también `captcha.mp3` (`captcha_audio`), para quien no pueda ver la imagen.
- `--captcha TEXTO` completa el login: `{"status": "logged_in", "expires_in_seconds": 599}`. Si
  el texto es incorrecto, devuelve otra vez `captcha_required` con `previous_error`.

## `status` / `logout`

`status` comprueba la sesión en la web y la mantiene viva: `{"logged_in": true,
"expires_in_seconds": 600}`. `logout` cierra la sesión en la web y borra las cookies.

## `provinces`

Lista estática con los 52 códigos y nombres. No necesita sesión. `--province` acepta el código
(`15`), el nombre con o sin acentos (`A Coruña`, `coruna`) y alias como `La Coruña`.

## `offices --province P [--tramite T]`

```json
{"status": "ok", "province": {"code": "15", "name": "A Coruña"}, "procedure": "dni",
 "offices": [{"code": "15771L6D1", "name": "U.D. DE SANTIAGO DE COMPOSTELA",
   "address": "RUA FELICIANO BARRERA FERNANDEZ, 9C, (SANTIAGO DE COMPOSTELA)",
   "hours": "LMXJ 09:00-14:30/15:30-19:30; ...", "availability": "Media", "notes": []}]}
```

## `quick --province P [-l LOCALIDAD]... [--from FECHA] [-w DÍAS] [--hours H-H] [--tramite T]`

Es la «cita rápida» de la web: una sola consulta devuelve los primeros huecos de cada localidad.
`-w` admite `lun,mar,mie,jue,vie,sab`. `--hours 9-13` selecciona las franjas de la web que
tocan ese rango. La web no admite empezar hoy; si `--from` es anterior a la primera fecha que
acepta, se usa esa.

```json
{"status": "ok", "slots": [{"date": "2026-12-21", "time": "14:12", "office_code": "15381A6D1",
  "office_name": "A CORUÑA", "free": null}], "notice": null, "localities": ["A CORUÑA", "..."]}
```

## `slots --office CÓDIGO [--tramite T] [--from F] [--to F] [--days N]`

Recorre el calendario de la oficina día a día, con una petición por día y como mucho `--days`
días con hueco (por defecto 3, máximo 15). `more_days` lista los días con hueco que quedaron sin
consultar, y `more_months` (`AAAA-MM`) los meses con agenda que no se abrieron.

```json
{"status": "ok", "office": {"code": "15771L6D1", "...": "..."},
 "slots": [{"date": "2027-02-03", "time": "11:48", "office_code": "15771L6D1",
   "office_name": "U.D. DE SANTIAGO DE COMPOSTELA", "free": 1}],
 "more_days": ["2027-02-05"], "more_months": ["2027-03"]}
```

## `book --office C --date F --time HH:MM [--tramite T] [--phone] [--email] [--no-contact] [--receipt PDF] [--dry-run] [--yes]`

También `book --first (--province P | --office C) [filtros]`: ver más abajo.

1. Comprueba que el menú de la web ofrece ese trámite. Con una cita activa del mismo trámite no
   lo ofrece, y la CLI devuelve `rejected`.
2. Navega hasta el hueco y abre el resumen de la web, comprobando que coinciden oficina, fecha
   y hora.
3. Según las opciones:
   - Sin `--yes`: `confirmation_required` (código 4), con `summary` y `privacy_notice` (confirmar
     marca la casilla de la web «Confirmo que he leído este aviso»). Con `--format pretty`
     en una terminal interactiva, lo pregunta.
   - Con `--dry-run`: `dry_run` (código 0) y no envía nada.
   - Con `--yes`: confirma la cita y descarga el justificante.

El móvil y el correo salen del perfil salvo que se indiquen `--phone` o `--email`.
`--no-contact` no envía ninguno de los dos.

```json
{"status": "booked", "number": "D654321",
 "appointment": {"number": "D654321", "office_code": "15771L6D1", "date": "2027-02-03",
   "time": "12:48", "procedure": "DNI (Individual)", "...": "..."},
 "contact": {"phone": "******000", "email": "p***@example.com"},
 "receipt_pdf": "/home/u/.local/state/cita-dni/receipts/cita-D654321.pdf"}
```

Tras reservar, la CLI comprueba que la cita confirmada coincide con el resumen. Si no
coincide, o la página no es la confirmación esperada, devuelve `status: "uncertain"`
(código 6), con `mismatch` o `site_message` y la ruta de la página guardada (`raw_page`, 600).

La web solo ofrece el PDF justo después de reservar. Si la descarga falla, la cita sigue
reservada y aparece `receipt_error`.

Junto al PDF se guarda `cita-<número>.ics` (`calendar_ics`): un evento de 30 minutos en la hora
de la oficina (Canarias incluida), con la dirección, lo que hay que llevar, el estado del pago,
cómo anular y dos avisos (un día antes y dos horas antes). No incluye el número de documento.

Todas las respuestas de `book` (resumen, `dry_run`, reserva) llevan `confirm_command`: el comando
exacto para confirmar ese hueco, con `--profile` si se usó. Si se indicaron `--phone` o
`--email`, hay que añadirlos igual (no se copian para no repetir datos personales).

### `book --first`

Busca el primer hueco libre y prepara su reserva en la misma llamada:

- Con `--province P`: usa la cita rápida, con sus filtros `-l/--locality` (repetible), `--from`,
  `--to`, `-w/--weekday` y `--hours`.
- Con `--office C`: mira el primer día con huecos de esa oficina, desde `--from` y hasta `--to`.

No se combina con `--date`, `--time` ni `--yes`: devuelve `confirmation_required` (o `dry_run`)
con `chosen: "first"`, el `summary` del hueco elegido y `confirm_command`. Para reservar, la
persona revisa el resumen y se ejecuta `confirm_command`. En una terminal con `--format pretty`
lo pregunta directamente. Sin huecos que cumplan los filtros, código 8 con
`details.reason: "no_slots"` y, si la web lo da, su aviso en `hint`.

El móvil se acepta con o sin `+34` y con espacios.

## `appointments [--ics]`

Con `--ics`, guarda cada cita en `receipts/cita-<número>.ics` y añade `calendar_ics` a cada una.

```json
{"status": "ok", "appointments": [{"number": "D654321", "office_code": "15771L6D1",
  "office_name": "SANTIAGO DE COMPOSTELA", "date": "2027-02-03", "time": "12:48",
  "procedure": "DNI", "expeditions": "1", "payment_status": "No Pagado",
  "document": "*****000T"}]}
```

## `cancel --number N [--dry-run] [--yes]`

Abre la pantalla de anulación de esa cita y comprueba el número. Según las opciones:

- Sin `--yes`: devuelve `confirmation_required`.
- Con `--dry-run`: devuelve `dry_run` y no anula.
- Con `--yes`: la anula y devuelve `{"status": "cancelled"}`.

## Concurrencia

La web reserva o anula «lo último que se abrió» en la sesión, así que cada comando toma un
bloqueo exclusivo, común a todos los perfiles: nunca hay dos conversaciones con la web a la
vez, y la pausa entre peticiones también es común. Un segundo `cita-dni` espera hasta 30 s y
después sale con el código 5 («Hay otro comando cita-dni en curso»).

## No soportado (todavía)

- Modificar una cita: la web lo ofrece, pero la CLI no. Para cambiar de fecha, anula y reserva.
- Citas múltiples: la web permite al solicitante pedir cita para él y hasta tres acompañantes
  (menores o personas a su cargo, con o sin DNI) en una sola reserva. Mientras tanto, cada
  persona con DNI puede tener su propio perfil.
- El acceso con DNIe (certificado) o por pérdida o sustracción del documento.
- Pagar la tasa (se paga en la oficina o en la web, nunca desde la CLI).
