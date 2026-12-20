# Cambios

## Sin publicar

- Perfiles para varias personas: `--profile NOMBRE` (o `-P`, `CITA_DNI_PROFILE`), con su propio
  perfil y su propia sesión; `profile list` y `profile remove`. El bloqueo y la pausa entre
  peticiones son comunes a todos los perfiles.
- Las opciones globales (`--profile`, `--format`, `--json`) valen también detrás del comando.
- Todas las respuestas JSON incluyen `profile_name`.
- La pausa entre peticiones se guarda en `throttle.json`, no en la sesión.

## 0.1.0 — 2026-12-20

Primera versión pública.

- Comandos `profile set/show`, `login` (captcha resuelto por una persona, en dos pasos para
  agentes), `status`, `logout`, `provinces`, `offices`, `slots`, `quick`, `book` (resumen,
  confirmación, `--dry-run` y justificante PDF), `appointments`, `cancel` y `doctor`.
- JSON por defecto en stdout, errores en stderr como `{"error": {...}}`, `--format pretty` para
  personas y códigos de salida estables.
- Skill para agentes en `skills/cita-dni/`.
