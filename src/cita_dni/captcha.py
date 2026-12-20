"""Mostrar el captcha a una persona. La CLI nunca intenta resolverlo.

Si la terminal sabe mostrar imágenes (protocolo de Kitty, de iTerm2 o sixel), se envía la imagen
con sus píxeles reales; si no, se dibuja con medios bloques de colores. Lo que se muestra lo
pinta la terminal de la persona, así que también funciona por SSH.
"""

from __future__ import annotations

import base64
import contextlib
import io
import os
import re
import select
import shutil
import subprocess
import sys
import time
from enum import StrEnum
from pathlib import Path


class Display(StrEnum):
    AUTO = "auto"
    KITTY = "kitty"
    ITERM = "iterm"
    SIXEL = "sixel"
    BLOCKS = "blocks"


def render_ansi(image_path: Path, max_width: int | None = None) -> str:
    """Dibuja la imagen en la terminal con medios bloques y color de 24 bits."""
    from PIL import Image

    columns = max_width or shutil.get_terminal_size((100, 24)).columns
    with Image.open(image_path) as img:
        rgb = img.convert("RGB")
        width = min(rgb.width, max(30, columns - 2))
        height = max(2, round(rgb.height * width / rgb.width))
        height += height % 2
        if (width, height) != rgb.size:
            rgb = rgb.resize((width, height), Image.Resampling.LANCZOS)
        data = rgb.tobytes()
    lines: list[str] = []
    for y in range(0, height, 2):
        row: list[str] = []
        for x in range(width):
            top = 3 * (y * width + x)
            bottom = top + 3 * width
            row.append(
                f"\x1b[38;2;{data[top]};{data[top + 1]};{data[top + 2]}m"
                f"\x1b[48;2;{data[bottom]};{data[bottom + 1]};{data[bottom + 2]}m▀"
            )
        lines.append("".join(row) + "\x1b[0m")
    return "\n".join(lines)


def render_kitty(image_path: Path) -> str:
    """Imagen en PNG con el protocolo gráfico de Kitty (también Ghostty y WezTerm)."""
    from PIL import Image

    buffer = io.BytesIO()
    with Image.open(image_path) as img:
        img.convert("RGB").save(buffer, format="PNG")
    payload = base64.standard_b64encode(buffer.getvalue()).decode("ascii")
    chunks = [payload[i : i + 4096] for i in range(0, len(payload), 4096)]
    parts: list[str] = []
    for i, chunk in enumerate(chunks):
        more = 1 if i < len(chunks) - 1 else 0
        # q=2: que la terminal no conteste, para no ensuciar lo que escribe la persona.
        control = f"a=T,f=100,q=2,m={more}" if i == 0 else f"m={more}"
        parts.append(f"\x1b_G{control};{chunk}\x1b\\")
    return "".join(parts)


def render_iterm(image_path: Path) -> str:
    """Imagen tal cual con el protocolo de iTerm2 (también WezTerm)."""
    raw = image_path.read_bytes()
    payload = base64.standard_b64encode(raw).decode("ascii")
    return f"\x1b]1337;File=inline=1;size={len(raw)};preserveAspectRatio=1:{payload}\x07"


def render_sixel(image_path: Path) -> str:
    """Imagen en sixel, con una paleta de hasta 256 colores."""
    from PIL import Image

    with Image.open(image_path) as img:
        indexed = img.convert("RGB").quantize(colors=256)
    width, height = indexed.size
    data = indexed.tobytes()
    palette = indexed.getpalette() or []
    out = ["\x1bPq", f'"1;1;{width};{height}']
    for color in sorted(set(data)):
        r, g, b = (round(v * 100 / 255) for v in palette[3 * color : 3 * color + 3])
        out.append(f"#{color};2;{r};{g};{b}")
    for band in range(0, height, 6):
        rows = range(band, min(band + 6, height))
        colors = sorted({data[y * width + x] for y in rows for x in range(width)})
        for n, color in enumerate(colors):
            line = "".join(
                chr(63 + sum(1 << k for k, y in enumerate(rows) if data[y * width + x] == color))
                for x in range(width)
            )
            out.append(f"#{color}{_sixel_runs(line)}{'$' if n < len(colors) - 1 else ''}")
        out.append("-")
    out.append("\x1b\\")
    return "".join(out)


def _sixel_runs(line: str) -> str:
    """Comprime las repeticiones de un carácter sixel (`!N` + carácter)."""
    runs: list[str] = []
    for match in re.finditer(r"(.)\1*", line):
        char, count = match.group(1), len(match.group(0))
        runs.append(f"!{count}{char}" if count > 3 else char * count)
    return "".join(runs)


def render(image_path: Path, display: Display, max_width: int | None = None) -> str:
    if display is Display.KITTY:
        return render_kitty(image_path)
    if display is Display.ITERM:
        return render_iterm(image_path)
    if display is Display.SIXEL:
        return render_sixel(image_path)
    return render_ansi(image_path, max_width=max_width)


def detect_display(env: dict[str, str] | None = None) -> Display:
    """Elige cómo mostrar imágenes en esta terminal: primero por el entorno y, si no basta,
    preguntándole a la propia terminal (sirve aunque SSH no reenvíe sus variables)."""
    env = dict(os.environ) if env is None else env
    if env.get("TMUX") or env.get("STY"):
        return Display.BLOCKS  # tmux y screen no dejan pasar las imágenes sin configurarlos
    term = env.get("TERM", "")
    program = env.get("TERM_PROGRAM", "")
    if term == "dumb":
        return Display.BLOCKS
    if term in ("xterm-kitty", "xterm-ghostty") or env.get("KITTY_WINDOW_ID"):
        return Display.KITTY
    if program == "iTerm.app" or env.get("LC_TERMINAL") == "iTerm2" or program == "WezTerm":
        return Display.ITERM
    reply = _query_terminal()
    return parse_reply(reply) if reply else Display.BLOCKS


# Pregunta si admite el protocolo de Kitty y, después, los atributos del dispositivo (DA1),
# que contesta cualquier terminal: así se sabe cuándo ha terminado la respuesta.
_QUERY = "\x1b_Gi=31,s=1,v=1,a=q,t=d,f=24;AAAA\x1b\\\x1b[c"
_DA1 = re.compile(r"\x1b\[\?([\d;]*)c")


def parse_reply(reply: str) -> Display:
    if "\x1b_Gi=31;OK" in reply:
        return Display.KITTY
    match = _DA1.search(reply)
    if match and "4" in match.group(1).split(";"):
        return Display.SIXEL
    return Display.BLOCKS


def _query_terminal(timeout: float = 0.5) -> str:
    if not (sys.stdin.isatty() and sys.stderr.isatty()):
        return ""
    try:
        import termios
        import tty
    except ImportError:  # Windows
        return ""
    with contextlib.suppress(OSError), open("/dev/tty", "r+b", buffering=0) as terminal:
        fd = terminal.fileno()
        saved = termios.tcgetattr(fd)
        try:
            tty.setcbreak(fd)
            terminal.write(_QUERY.encode("ascii"))
            reply = b""
            deadline = time.monotonic() + timeout
            while not _DA1.search(reply.decode("latin-1")):
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not select.select([fd], [], [], remaining)[0]:
                    break
                reply += os.read(fd, 1024)
            return reply.decode("latin-1")
        finally:
            termios.tcsetattr(fd, termios.TCSAFLUSH, saved)
    return ""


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
