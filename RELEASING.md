# Publicar una versión

1. Subir la versión en `pyproject.toml`, `src/cita_dni/__init__.py` y
   `.claude-plugin/plugin.json` (SemVer; mientras sea 0.x,
   un cambio incompatible en el JSON o en los códigos de salida sube la versión menor) y anotar
   los cambios en `CHANGELOG.md`.
2. `uv lock`, y los checks completos: `uv run pytest`, `uv run ruff check .`,
   `uv run ruff format --check .` y `uv run mypy`.
3. Commit, tag anotado y push:

   ```bash
   git tag -a vX.Y.Z -m "cita-dni vX.Y.Z"
   git push origin main vX.Y.Z
   ```

4. Si se publica en PyPI (aún no): desde el commit de la tag, con un token de PyPI en `UV_PUBLISH_TOKEN`:

   ```bash
   rm -rf dist && uv build && uv publish
   ```

5. Crear la release en GitHub con las notas del CHANGELOG:
   `gh release create vX.Y.Z --title "cita-dni vX.Y.Z" --notes-file <notas>`.
6. Comprobar la instalación limpia:
   `uv tool install git+https://github.com/samuelss1996/cita-dni-cli@vX.Y.Z` y
   `cita-dni doctor --offline`; y el plugin con `claude plugin validate .`.
