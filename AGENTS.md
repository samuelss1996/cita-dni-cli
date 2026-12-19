# AGENTS.md

Instrucciones para agentes de IA (y personas) que contribuyan a `cita-dni`. Para *usar* la CLI
desde un agente, la guía es la skill de [skills/cita-dni/](skills/cita-dni/SKILL.md).

## Reglas que no se negocian

- **El captcha lo lee siempre una persona.** Nada de OCR, modelos de visión ni servicios de
  resolución. Una contribución que automatice el captcha no se acepta.
- **No se elude ninguna medida de la web:** ni captchas, ni colas, ni límites de frecuencia. Si
  la web bloquea, la CLI se detiene y lo explica.
- **Peticiones espaciadas y en serie:** todas pasan por `SiteClient._request` (pausa mínima
  persistente entre procesos y sin paralelismo).
- **Nunca se paga la tasa** ni se usa la pasarela de pago.
- **Reservar y anular** exigen `--yes` o una confirmación interactiva, y tienen `--dry-run`.
  Confirmar es siempre una llamada separada (`confirm_booking`, `confirm_cancel`).
- **Datos personales:** DNI, fecha de validez, soporte, móvil y correo no se imprimen completos,
  no se versionan y no aparecen en fixtures. Las páginas reales se anonimizan antes de guardarlas
  en `tests/fixtures/` (documento `00000000T`, móvil `600000000`, correo `persona@example.com`,
  soporte `AAA000000`).

## Desarrollo

```bash
uv sync
uv run pytest                 # sin red: páginas reales anonimizadas y una web simulada
uv run ruff check . && uv run ruff format --check .
uv run mypy                   # --strict
```

- Python 3.12, `httpx`, `beautifulsoup4` y `typer`. Estructura en
  [docs/architecture.md](docs/architecture.md).
- `site.py` no imprime ni pregunta; `cli.py` es la única capa que habla con la persona.
- `parsing.py` trabaja sobre el DOM y lanza `SiteChanged` si falta la estructura esperada:
  una página desconocida nunca se interpreta como «sin huecos».
- Salida: JSON por defecto en stdout, errores en stderr como `{"error": {...}}`,
  `--format pretty` para personas y códigos de salida estables. Cualquier cambio en comandos,
  JSON o códigos de salida se refleja en `skills/cita-dni/` y en el README.
- Pruebas de comportamiento: nada envía `GestionarCita_solicitar` ni `GestionarCita_anular` sin
  `--yes`, la salida no contiene datos completos y una página inesperada da `SiteChanged`.
- Textos para personas en español; identificadores de código en inglés.
