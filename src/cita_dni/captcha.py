"""Mostrar el captcha a una persona. La CLI nunca intenta resolverlo."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path


def render_ansi(image_path: Path, max_width: int | None = None) -> str:
    """Dibuja la imagen en la terminal con medios bloques y color de 24 bits."""
    from PIL import Image

    columns = max_width or shutil.get_terminal_size((100, 24)).columns
    with Image.open(image_path) as img:
        rgb = img.convert("RGB")
        width = min(rgb.width, max(30, columns - 2))
        height = max(2, round(rgb.height * width / rgb.width))
        height += height % 2
        rgb = rgb.resize((width, height), Image.Resampling.LANCZOS)
        data = list(rgb.getdata())
        lines: list[str] = []
        for y in range(0, height, 2):
            row: list[str] = []
            for x in range(width):
                top = data[y * width + x]
                bottom = data[(y + 1) * width + x]
                row.append(
                    f"\x1b[38;2;{top[0]};{top[1]};{top[2]}m"
                    f"\x1b[48;2;{bottom[0]};{bottom[1]};{bottom[2]}m▀"
                )
            lines.append("".join(row) + "\x1b[0m")
    return "\n".join(lines)


def open_viewer(path: Path) -> bool:
    """Abre la imagen con el visor del sistema, si lo hay."""
    for command in ("xdg-open", "open"):
        if shutil.which(command):
            subprocess.Popen(
                [command, str(path)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            return True
    return False
