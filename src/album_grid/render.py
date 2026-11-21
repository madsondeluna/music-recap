"""Montagem do grid com Pillow."""

from __future__ import annotations

import textwrap
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

from .aggregate import AlbumStat

EMPTY_COLOR = (0, 0, 0)
MISSING_COLOR = (28, 28, 30)
MISSING_TEXT = (200, 200, 200)

# Fontes do sistema no macOS, em ordem de preferencia; se nenhuma existir
# usa a fonte embutida do Pillow (escalavel a partir do Pillow 10.1).
_FONT_CANDIDATES = (
    "/System/Library/Fonts/HelveticaNeue.ttc",
    "/System/Library/Fonts/Helvetica.ttc",
    "/System/Library/Fonts/SFNS.ttf",
    "/Library/Fonts/Arial Unicode.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
)


@lru_cache(maxsize=16)
def load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    for path in _FONT_CANDIDATES:
        if Path(path).exists():
            try:
                # index 1 do .ttc da Helvetica Neue e a variante Bold.
                index = 1 if bold and path.endswith(".ttc") else 0
                return ImageFont.truetype(path, size, index=index)
            except OSError:
                continue
    return ImageFont.load_default(size=size)


def square_cover(path: Path, tile: int) -> Image.Image:
    with Image.open(path) as im:
        im = ImageOps.exif_transpose(im)
        # Paleta e transparencia (PNG P/RGBA) viram RGB sobre fundo preto.
        if im.mode in ("RGBA", "LA", "P"):
            im = im.convert("RGBA")
            bg = Image.new("RGBA", im.size, (0, 0, 0, 255))
            im = Image.alpha_composite(bg, im)
        im = im.convert("RGB")
        # ImageOps.fit faz o recorte central para quadrado e o resize.
        return ImageOps.fit(im, (tile, tile), Image.LANCZOS, centering=(0.5, 0.5))


def _fit_text(draw: ImageDraw.ImageDraw, text: str, font, max_width: int) -> str:
    # Corta com reticencias ate caber na largura disponivel.
    if draw.textlength(text, font=font) <= max_width:
        return text
    while text and draw.textlength(text + "...", font=font) > max_width:
        text = text[:-1]
    return text.rstrip() + "..."


def draw_label(tile_img: Image.Image, text: str) -> None:
    """Nome do artista no canto superior esquerdo, branco com sombra."""
    tile = tile_img.width
    size = max(11, round(tile * 0.05))
    font = load_font(size, bold=True)
    pad = max(4, round(tile * 0.03))
    probe = ImageDraw.Draw(tile_img)
    text = _fit_text(probe, text, font, tile - 2 * pad)

    # Sombra: o texto em preto numa camada propria, borrado e composto
    # por baixo do texto branco. Legivel sobre capas claras e escuras.
    # Duas camadas: halo largo e difuso para escurecer o fundo em volta, e
    # contorno estreito e firme para recortar a letra sobre capas claras.
    radius = max(2, size // 5)
    black = Image.new("RGB", tile_img.size, (0, 0, 0))
    halo = Image.new("L", tile_img.size, 0)
    ImageDraw.Draw(halo).text((pad, pad + 1), text, font=font, fill=200,
                              stroke_width=radius * 2, stroke_fill=200)
    tile_img.paste(black, (0, 0), halo.filter(ImageFilter.GaussianBlur(radius * 2)))
    edge = Image.new("L", tile_img.size, 0)
    ImageDraw.Draw(edge).text((pad, pad + 1), text, font=font, fill=255,
                              stroke_width=max(1, radius // 2), stroke_fill=255)
    tile_img.paste(black, (0, 0), edge.filter(ImageFilter.GaussianBlur(max(1, radius // 2))))
    ImageDraw.Draw(tile_img).text((pad, pad), text, font=font, fill=(255, 255, 255))


def missing_tile(stat: AlbumStat, tile: int) -> Image.Image:
    """Tile escuro com artista e album em texto, para album sem capa."""
    im = Image.new("RGB", (tile, tile), MISSING_COLOR)
    d = ImageDraw.Draw(im)
    pad = round(tile * 0.08)
    big = load_font(max(12, round(tile * 0.075)), bold=True)
    small = load_font(max(11, round(tile * 0.06)))
    # Quebra aproximada pelo numero de caracteres que cabem na largura.
    chars = max(8, int((tile - 2 * pad) / (big.size * 0.55)))
    lines = [(l, big, (255, 255, 255)) for l in textwrap.wrap(stat.artist, chars)[:3]]
    chars_s = max(8, int((tile - 2 * pad) / (small.size * 0.55)))
    lines += [(l, small, MISSING_TEXT) for l in textwrap.wrap(stat.album, chars_s)[:4]]
    heights = [f.size * 1.25 for _, f, _ in lines]
    y = (tile - sum(heights)) / 2
    for (text, font, color), h in zip(lines, heights):
        text = _fit_text(d, text, font, tile - 2 * pad)
        w = d.textlength(text, font=font)
        d.text(((tile - w) / 2, y), text, font=font, fill=color)
        y += h
    return im


def build_grid(
    stats: list[AlbumStat],
    cover_paths: list[Path | None],
    cols: int,
    rows: int,
    tile: int,
    labels: bool = True,
) -> Image.Image:
    """Grid sem margens, preenchido da esquerda para a direita e de cima
    para baixo. Celulas sem album ficam pretas."""
    canvas = Image.new("RGB", (cols * tile, rows * tile), EMPTY_COLOR)
    for i, (stat, path) in enumerate(zip(stats[: cols * rows], cover_paths)):
        if path is not None:
            try:
                im = square_cover(path, tile)
            except Exception:
                im = missing_tile(stat, tile)
                path = None
        else:
            im = missing_tile(stat, tile)
        # No tile sem capa o artista ja aparece no centro.
        if labels and path is not None:
            draw_label(im, stat.artist)
        r, c = divmod(i, cols)
        canvas.paste(im, (c * tile, r * tile))
    return canvas
