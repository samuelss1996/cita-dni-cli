from pathlib import Path

import pytest

from cita_dni.captcha import (
    Display,
    detect_display,
    parse_reply,
    render_ansi,
    render_iterm,
    render_kitty,
    render_sixel,
)

IMAGE = Path(__file__).parent / "fixtures" / "captcha_sample.jpg"


def test_blocks_keep_full_resolution_when_the_terminal_is_wide() -> None:
    rows = render_ansi(IMAGE, max_width=300).splitlines()
    assert len(rows) == 30  # 60 píxeles de alto, dos por carácter
    assert all(row.count("▀") == 180 for row in rows)


def test_blocks_shrink_only_to_fit_a_narrow_terminal() -> None:
    rows = render_ansi(IMAGE, max_width=80).splitlines()
    assert all(row.count("▀") == 78 for row in rows)


def test_kitty_sends_the_png_in_chunks_without_asking_for_replies() -> None:
    out = render_kitty(IMAGE)
    chunks = out.split("\x1b\\")[:-1]
    assert chunks[0].startswith("\x1b_Ga=T,f=100,q=2,m=")
    assert chunks[-1].split(";", 1)[0].endswith("m=0")  # el último cierra la imagen
    assert all(c.split(";", 1)[0].endswith("m=1") for c in chunks[:-1])
    assert all(len(c.split(";", 1)[1]) <= 4096 for c in chunks)


def test_iterm_sends_the_image_file() -> None:
    out = render_iterm(IMAGE)
    assert out.startswith(f"\x1b]1337;File=inline=1;size={IMAGE.stat().st_size};")
    assert out.endswith("\x07")


def test_sixel_has_the_image_size_and_one_band_per_six_rows() -> None:
    out = render_sixel(IMAGE)
    assert out.startswith('\x1bPq"1;1;180;60')
    assert out.endswith("\x1b\\")
    assert out.count("-") >= 10  # 60 / 6 bandas (los "-" no aparecen en los datos sixel)


@pytest.mark.parametrize(
    ("env", "expected"),
    [
        ({"TERM": "xterm-kitty"}, Display.KITTY),
        ({"TERM": "xterm-ghostty"}, Display.KITTY),
        ({"TERM": "xterm-256color", "LC_TERMINAL": "iTerm2"}, Display.ITERM),
        ({"TERM": "xterm-kitty", "TMUX": "/tmp/tmux-1000/default,1,0"}, Display.BLOCKS),
        ({"TERM": "dumb"}, Display.BLOCKS),
    ],
)
def test_display_is_detected_from_the_environment(env: dict[str, str], expected: Display) -> None:
    assert detect_display(env) is expected


def test_without_hints_and_without_a_terminal_it_falls_back_to_blocks() -> None:
    assert detect_display({"TERM": "xterm-256color"}) is Display.BLOCKS


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        ("\x1b_Gi=31;OK\x1b\\\x1b[?62;22c", Display.KITTY),
        ("\x1b[?62;4;22c", Display.SIXEL),
        ("\x1b[?65;1;9c", Display.BLOCKS),
        ("\x1b_Gi=31;ENOTSUPPORTED\x1b\\\x1b[?62;22c", Display.BLOCKS),
    ],
)
def test_terminal_reply_is_understood(reply: str, expected: Display) -> None:
    assert parse_reply(reply) is expected
