"""Comprobaciones contra la web real, de solo lectura y sin login.

No se ejecutan por defecto: `uv run pytest -m live`. La CI las lanza una vez por semana
(`.github/workflows/site-check.yml`) para enterarse de un cambio de la web antes que los
usuarios. Hacen una sola petición, sin cookies, a la pantalla de entrada.
"""

from pathlib import Path

import pytest

from cita_dni.errors import Unavailable
from cita_dni.session import SessionStore
from cita_dni.site import SiteClient


@pytest.mark.live
def test_login_page_keeps_its_structure(tmp_path: Path) -> None:
    store = SessionStore(tmp_path, shared_dir=tmp_path)
    try:
        with SiteClient(store) as client:
            title = client.ping()  # SiteChanged si cambia la página o el formulario
    except Unavailable as exc:  # incluye Blocked: no es un cambio de la web
        pytest.skip(f"La web no respondió: {exc.message}")
    assert "entrada" in title.lower()
