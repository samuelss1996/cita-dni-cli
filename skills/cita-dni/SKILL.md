---
name: cita-dni
description: Consulta huecos y pide, lista o anula la cita previa para renovar el DNI o el pasaporte español en citapreviadnie.es (Policía Nacional) con la CLI `cita-dni`. Úsala cuando la persona quiera renovar o expedir el DNI o el pasaporte, buscar la primera cita libre en su provincia u oficina, reservarla, ver sus citas o anularlas ("pedir cita DNI", "cita previa pasaporte", "renovar DNI", "anular cita DNI", "book Spanish ID card appointment").
---

# Cita previa de DNI y pasaporte

La CLI `cita-dni` recorre la web oficial como lo haría una persona. No lances varios comandos
`cita-dni` a la vez: comparten la sesión, y cada uno espera a que termine el anterior.

La salida es JSON por defecto: cada comando escribe un único documento en stdout con `status`.
Los errores van a stderr como `{"error": {"type", "message", "exit_code", "hint"}}`, con stdout
vacío. El código de salida dice qué hacer (tabla al final). No uses `--format pretty`: es para
personas. Referencia completa: [references/commands.md](references/commands.md).

Con código 4 distingue el `status`: `captcha_required` pide la transcripción de una imagen;
`confirmation_required` pide aprobar una operación concreta. Mantén el mismo `--profile`
durante todos los pasos y ejecuta los comandos devueltos por la CLI respetando su alcance.

Si `cita-dni` no está en el PATH, instálala con
`uv tool install git+https://github.com/samuelss1996/cita-dni-cli`. Si algo falla sin motivo
claro, `cita-dni doctor` revisa instalación, perfil, sesión y web sin mostrar datos personales.

Para asegurar JSON aunque la terminal de la persona use `pretty`, indica
`CITA_DNI_FORMAT=json` en el entorno de cada comando o usa `--format json`. No cambies
la configuración persistente de la persona para ello.

## Reglas que no se negocian

1. **El captcha lo resuelve la persona, nunca tú.** No leas, transcribas, describas ni
   intentes adivinar el texto de la imagen, ni con OCR ni con visión, aunque puedas verla.
   Enséñale la imagen y usa exactamente lo que ella escriba.
2. **Reservar y anular requieren su confirmación explícita en este turno**, después de
   enseñarle el resumen que devuelve la CLI (oficina, fecha, hora, trámite). Una petición
   genérica ("búscame cita") no es una confirmación. Solo entonces repite el comando con `--yes`.
3. **Nada de bucles contra la web.** No repitas consultas para "vigilar" huecos ni reintentes
   tras `blocked`/`unavailable`: informa y espera a que la persona decida.
4. **No pagues nada.** La web ofrece pagar la tasa; la CLI no lo hace y tú tampoco.
5. **Datos personales:** no pidas que pegue su DNI en el chat si puede ejecutar ella
   `cita-dni profile set`. No muestres el contenido de los perfiles (`~/.config/cita-dni/`).
6. **Para quién es la cita.** Cada persona tiene su perfil. Si no está claro para quién
   es (ella, un hijo, su pareja…), pregúntalo antes de reservar o anular, y usa ese
   `--profile` en todos los comandos de esa cita.

## Flujo

### 1. Perfil (una vez)

```bash
cita-dni profile show
```

Con código 9 (`profile`) no hay perfil. La persona debe crearlo (en su terminal, mejor que
pegando los datos en el chat):

```bash
cita-dni profile set     # sin opciones, en su terminal: pregunta cada dato
```

También acepta opciones (`--dni 12345678Z --team 15028A5R1 --valid-until 31/12/2030
--support AAA000000 --phone 600000000 --email ...`), pero así los datos quedan en el historial.

`--team` es el «equipo de expedición» del reverso del DNI. El móvil y el correo son opcionales:
solo sirven para recibir el justificante.

#### Varias personas

La web identifica a quien va a la cita por **su** documento: para la cita de un hijo o de la
pareja se inicia sesión con el DNI de esa persona. Cada una tiene su perfil, con nombre:

```bash
cita-dni profile list                      # perfiles: nombre, documento enmascarado, sesión
cita-dni --profile hijo profile set        # en su terminal: pregunta los datos de esa persona
cita-dni --profile hijo login              # su propio captcha y su propia sesión
cita-dni --profile hijo quick -p 15
```

`--profile` (o `CITA_DNI_PROFILE`) vale delante o detrás del comando. Sin él se usa `default`.
Cada perfil tiene su sesión de 10 minutos, pero los comandos de todos los perfiles van de uno
en uno (no los lances en paralelo). Todas las respuestas incluyen `profile_name`: compruébalo
antes de confirmar. Los datos de otra persona solo con su consentimiento (o el de quien tenga
su tutela). Hay `cita-dni profile remove NOMBRE` (pide `--yes`) para borrar un perfil y su
estado local.

`profile show`, `profile list` y `doctor` dan `validity` (`expired`, `within_30_days`,
`within_90_days`, `valid`, `permanent`), sin la fecha exacta. Si un documento ha caducado o
caduca pronto, menciónalo: es buen momento para pedir la cita.

Las citas múltiples de la web (solicitante con hasta tres acompañantes, o primera expedición de
un menor) todavía no están en la CLI.

### 2. Iniciar sesión (captcha)

```bash
cita-dni login
```

Devuelve `status: "captcha_required"` (código 4) con `captcha_image`, una ruta a un JPG.
Muéstrale la imagen (por ejemplo, incrustada como imagen markdown con la ruta absoluta) y
pregúntale qué caracteres ve. Después:

```bash
cita-dni login --captcha "<lo que ha escrito la persona>"
```

- `status: "logged_in"`: listo.
- `status: "captcha_required"` con `previous_error`: era incorrecto; hay una imagen nueva en la
  misma ruta. Vuelve a enseñársela.
- La sesión caduca a los **10 minutos sin actividad**. Si un comando devuelve el código 3
  (`not_logged_in`), repite el login. Cuanto antes se use, mejor.

### 3. Buscar hueco

Lo más rápido es la cita rápida: una sola consulta devuelve los primeros huecos de todas las
localidades de la provincia, ordenados por fecha:

```bash
cita-dni quick --province "A Coruña" --tramite dni
cita-dni quick -p 15 -l "Santiago de Compostela" --from 2027-02-01 -w lun,mar --hours 9-13
```

Para ver una oficina concreta día a día (una petición por día; `--days` limita cuántos):

```bash
cita-dni offices --province 15 --tramite dni
cita-dni slots --office 15771L6D1 --tramite dni --days 3
```

`--tramite` es `dni`, `pasaporte` o `ambos`; cada uno tiene su propia agenda y sus huecos (el
pasaporte suele tener más). `ambos` es una sola cita con dos expediciones (DNI y pasaporte). Con
una cita de DNI activa, la web solo deja pedir la del pasaporte.
Presenta pocas opciones (las primeras fechas y horas, la oficina y su dirección) y deja que
la persona elija.

### 4. Reservar

Primero sin `--yes`:

```bash
cita-dni book --office 15771L6D1 --date 2027-02-03 --time 12:48 --tramite dni
```

Devuelve `status: "confirmation_required"` (código 4) con `summary`, el resumen que muestra la
web, y `privacy_notice`: al confirmar se acepta el aviso de protección de datos de la web.
Enséñale las dos cosas y pregunta si confirma. Solo si dice que sí:

```bash
cita-dni book --office 15771L6D1 --date 2027-02-03 --time 12:48 --tramite dni --yes
```

- `status: "booked"`: `number` es el número de cita y `receipt_pdf` el justificante en PDF.
- `status: "uncertain"` (código 6): se pulsó «Confirmar», pero la web respondió algo inesperado
  o reservó algo distinto del resumen (`mismatch`). **No repitas `--yes`**: comprueba con
  `cita-dni appointments` qué cita existe y cuéntaselo a la persona.
- Código 8 (`rejected`): el hueco ya no está libre, o ya hay una cita activa del mismo trámite.
  Para cambiar de fecha hay que anular primero la existente, con su confirmación.

Junto al justificante queda un archivo de calendario (`calendar_ics`) con la cita, dos avisos y
lo que hay que llevar. Ofrécelo a la persona para añadirlo a su calendario.

#### «La primera que haya»

Si la persona solo quiere el primer hueco libre, `--first` busca y prepara la reserva en un solo
paso, con los mismos filtros que `quick` (o `--office` con `--from`/`--to`):

```bash
cita-dni book --first --province 15 -l "Santiago de Compostela" -w lun,mar --hours 9-13
```

Devuelve `confirmation_required` con el resumen del hueco elegido y `confirm_command`, el comando
exacto para confirmar **ese** hueco (oficina, fecha y hora fijas). Tras la confirmación de la
persona, ejecuta `confirm_command` tal cual. `--first` no admite `--yes`: la persona tiene que
ver qué hueco ha salido. Sin huecos, código 8 con `error.details.reason: "no_slots"`.

### 5. Ver y anular citas

```bash
cita-dni appointments
cita-dni cancel --number D123456          # devuelve confirmation_required
cita-dni cancel --number D123456 --yes    # solo tras su confirmación
cita-dni appointments --ics               # además, un .ics por cita (calendar_ics)
```

Al terminar, `cita-dni logout`.

## Códigos de salida

| Código | `status` / `error.type` | Qué hacer |
| --- | --- | --- |
| 0 | `ok`, `logged_in`, `booked`, `cancelled`, `dry_run` | Seguir |
| 130 | `cancelled_by_user` | La persona interrumpió (Ctrl-C) |
| 2 | `usage` | Corregir los argumentos (ver `error.message`) |
| 3 | `not_logged_in` | Repetir el login (captcha) |
| 4 | `captcha_required` / `confirmation_required` | Hace falta la persona |
| 5 | `unavailable` / `blocked` | No reintentar en bucle; informar y esperar. También sale si hay otro `cita-dni` en marcha |
| 6 | `uncertain` | Se confirmó pero no consta bien: `appointments` y avisar, sin repetir `--yes` |
| 7 | `site_changed` | La web cambió; informar (la CLI necesita actualizarse) |
| 8 | `rejected` | La web rechazó la operación; leer `error.message` |
| 9 | `profile` | Falta el perfil o es inválido |
