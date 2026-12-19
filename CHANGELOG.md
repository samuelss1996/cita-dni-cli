# Cambios

## 0.1.0 — 2026-12-20

Primera versión pública.

- Comandos `profile set/show`, `login` (captcha resuelto por una persona, en dos pasos para
  agentes), `status`, `logout`, `provinces`, `offices`, `slots`, `quick`, `book` (resumen,
  confirmación, `--dry-run` y justificante PDF), `appointments`, `cancel` y `doctor`.
- JSON por defecto en stdout, errores en stderr como `{"error": {...}}`, `--format pretty` para
  personas y códigos de salida estables.
- Skill para agentes en `skills/cita-dni/`.
