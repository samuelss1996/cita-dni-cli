# cita-dni-cli

CLI para consultar huecos y pedir, ver o anular la cita previa de renovación del DNI o el
pasaporte en la web oficial de la Policía Nacional
([citapreviadnie.es](https://www.citapreviadnie.es)). Sigue las convenciones de los CLIs de
servicios españoles pensados para agentes (como
[renfe-cli](https://github.com/luisgonzaleznf/renfe-cli) o
[vodafone-cli](https://github.com/luisgonzaleznf/vodafone-cli)): JSON por defecto, errores en
stderr, códigos de salida estables y una skill para agentes de IA.

- **El captcha lo resuelve siempre una persona.** La CLI lo descarga y lo muestra; no lo intenta
  leer.
- **Reservar y anular piden confirmación explícita** (`--yes` o pregunta interactiva), y hay
  `--dry-run`.
- **Va despacio y sin trucos:** una petición cada 1,5 s como mínimo, nada en paralelo y un
  User-Agent honesto.
- **Nunca paga la tasa.**

Proyecto independiente, sin relación con la Policía Nacional ni con el Ministerio del Interior.

## Instalación

Necesita Linux o macOS y [uv](https://docs.astral.sh/uv/):

```bash
uv tool install cita-dni      # desde PyPI (o: pipx install cita-dni)
cita-dni doctor --offline     # comprueba instalación y perfil
```

Para actualizar: `uv tool upgrade cita-dni`. La última versión de `main`:
`uv tool install git+https://github.com/samuelss1996/cita-dni-cli`. Desde una copia del
repositorio: `uv tool install --editable .`.

## Uso

La salida es JSON por defecto. Para usarla a mano, pide tablas y preguntas en la terminal con
`--format pretty` o, una vez para siempre:

```bash
export CITA_DNI_FORMAT=pretty
```

```bash
# 1. Una vez: datos del documento (se guardan en ~/.config/cita-dni/profile.toml, permisos 600).
#    Sin opciones los pregunta, así no quedan en el historial de la shell.
cita-dni profile set

# 2. Iniciar sesión: dibuja el captcha en la terminal y te lo pregunta
#    (imagen real en Kitty, Ghostty, iTerm2, WezTerm o terminales con sixel; si no, bloques)
cita-dni login

# 3. Buscar
cita-dni quick --province "A Coruña"                       # primeros huecos de la provincia
cita-dni offices --province 15
cita-dni slots --office 15771L6D1 --days 3                 # día a día en una oficina

# 4. Reservar: enseña el resumen de la web y pregunta antes de confirmar.
#    Deja el justificante en PDF y un .ics para el calendario.
cita-dni book --office 15771L6D1 --date 2027-02-03 --time 12:48
cita-dni book --first -p 15 -w lun,mar --hours 9-13        # o el primer hueco libre

# 5. Gestionar
cita-dni appointments [--ics]
cita-dni cancel --number D123456
cita-dni logout
```

### Varias personas

La web identifica a quien va a la cita por su propio documento. Para pedir cita a un hijo o a la
pareja, crea un perfil con sus datos y úsalo con `--profile`:

```bash
cita-dni --profile hijo profile set     # pregunta sus datos
cita-dni --profile hijo login           # su captcha y su sesión
cita-dni --profile hijo quick -p 15
cita-dni profile list
```

Cada perfil tiene su sesión, pero los comandos van de uno en uno: la pausa entre peticiones y
el bloqueo son comunes. `--profile` vale delante o detrás del comando, y también
`CITA_DNI_PROFILE`.

`-p` es `--province`: acepta el código INE (`15`) o el nombre (`"A Coruña"`).
`--tramite dni|pasaporte|ambos` elige la agenda (cada trámite tiene la suya; `ambos` es una
cita con las dos expediciones). La sesión de la web caduca tras 10 minutos sin
actividad. Si algo no funciona, `cita-dni doctor` revisa instalación, perfil, sesión y que la
web responda (una sola petición), sin mostrar datos personales, y avisa si el documento ha
caducado o caduca en menos de 3 meses.

## Usarla desde un agente de IA

La CLI está pensada para que un agente (Claude Code, Codex...) la use en nombre de una persona,
sin que el agente vea más datos de los necesarios:

- **stdout** lleva siempre un único documento JSON con `status`; **stderr**, los errores, como
  `{"error": {"type", "message", "exit_code", "hint"}}`.
- **Los pasos que necesitan a la persona no se quedan esperando:**
  - `login` devuelve `captcha_required` con la ruta de la imagen. El agente se la enseña a la
    persona y ejecuta `login --captcha <texto>` con lo que ella lea. El agente no debe
    intentar resolverlo.
  - `book` y `cancel` sin `--yes` devuelven `confirmation_required` con el resumen. El agente
    los repite con `--yes` solo si la persona lo confirma. `book --first` elige el primer
    hueco libre y devuelve `confirm_command`, el comando exacto para confirmar ese hueco.
- **El perfil lo crea la persona** con `cita-dni profile set` en su terminal; el agente solo ve
  los datos enmascarados. Para otras personas, `--profile NOMBRE`; cada respuesta incluye
  `profile_name`.

La skill está en [skills/cita-dni/SKILL.md](https://github.com/samuelss1996/cita-dni-cli/blob/main/skills/cita-dni/SKILL.md), con la referencia
completa en [skills/cita-dni/references/commands.md](https://github.com/samuelss1996/cita-dni-cli/blob/main/skills/cita-dni/references/commands.md).
En Claude Code se instala como plugin (este repositorio es también su marketplace):

```text
/plugin install cita-dni --marketplace samuelss1996/cita-dni-cli
```

En versiones anteriores de Claude Code, `/plugin marketplace add samuelss1996/cita-dni-cli` y
después `/plugin install cita-dni@cita-dni`. Para otros agentes, copia o enlaza
`skills/cita-dni/` donde el agente busque sus skills. La CLI se instala aparte (arriba).

### Códigos de salida

| Código | Significado |
| --- | --- |
| 0 | Correcto |
| 1 | Error interno |
| 2 | Uso incorrecto (argumentos) |
| 3 | Sin sesión o caducada: repetir `login` |
| 4 | Hace falta la persona: `captcha_required` o `confirmation_required` |
| 5 | Web no disponible, bloqueo temporal u otro `cita-dni` en curso: no reintentar en bucle |
| 6 | Reserva incierta: comprobar con `appointments`, sin repetir `--yes` |
| 7 | La web ha cambiado: la CLI necesita actualizarse |
| 8 | La web rechazó la operación (hueco ocupado, cita ya existente...) |
| 9 | Falta el perfil o no es válido |
| 130 | Cancelado por la persona (Ctrl-C) |

## Estado

Funciona contra la web real: login, búsqueda, reserva, consulta y anulación verificadas el
2026-12-20 con el DNI y también con una cita de pasaporte. «Ambos» está comprobado hasta el
resumen de la cita, sin reservar. El acceso con NIE está implementado según el formulario de la web, pero no se ha
probado con un NIE real. No hay modificación de cita (se anula y se vuelve a reservar), citas
múltiples (solicitante con acompañantes) ni vigilancia de huecos. Los cambios están en [CHANGELOG.md](https://github.com/samuelss1996/cita-dni-cli/blob/main/CHANGELOG.md).

Si la web cambia, la CLI termina con el código 7 (`site_changed`) en vez de dar resultados
vacíos. `--dump-dir DIR` guarda las páginas recibidas para depurar, anonimizadas (documento,
móvil, correo y números de cita ficticios), así que se pueden adjuntar a una incidencia tras
echarles un vistazo. `--dump-raw` las guarda tal cual, con datos personales. Una comprobación
semanal en GitHub Actions avisa si cambia la pantalla de entrada de la web.

## Desarrollo

```bash
uv sync && uv run pytest && uv run ruff check . && uv run mypy
uv run pytest -m live      # una petición a la web real: la pantalla de entrada sigue igual
```

Las reglas para contribuir (también para agentes de IA) están en [AGENTS.md](https://github.com/samuelss1996/cita-dni-cli/blob/main/AGENTS.md), la
estructura del código en [docs/architecture.md](https://github.com/samuelss1996/cita-dni-cli/blob/main/docs/architecture.md) y el proceso de versiones
en [RELEASING.md](https://github.com/samuelss1996/cita-dni-cli/blob/main/RELEASING.md).

## Licencia

[MIT](https://github.com/samuelss1996/cita-dni-cli/blob/main/LICENSE).
