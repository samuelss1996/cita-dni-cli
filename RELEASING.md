# Publicar una versión

1. Subir la versión en `pyproject.toml` y `src/cita_dni/__init__.py` (SemVer; mientras sea 0.x,
   un cambio incompatible en el JSON o en los códigos de salida sube la versión menor) y anotar
   los cambios en `CHANGELOG.md`.
2. `uv lock`, y los checks completos: `uv run pytest`, `uv run ruff check .`,
   `uv run ruff format --check .` y `uv run mypy`.
3. Commit, tag anotado y push:

   ```bash
   git tag -a vX.Y.Z -m "cita-dni vX.Y.Z"
   git push origin main vX.Y.Z
   ```

4. Comprobar la instalación limpia:
   `uv tool install git+https://github.com/samuelss1996/cita-dni-cli@vX.Y.Z` y
   `cita-dni doctor --offline`.
