"""Estilo Liquid Glass: cartao de resumo com cabecalho, artistas e albuns.

Tudo e desenhado em RGBA na resolucao final. As medidas derivam de
u = tile / 300, entao --tile escala o cartao inteiro de forma proporcional.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

from .aggregate import AlbumStat, ArtistStat

SF_PRO = "/System/Library/Fonts/SFNS.ttf"
SS = 4  # supersampling das mascaras, para bordas suaves


@dataclass(frozen=True)
class Theme:
    name: str
    base: tuple[int, int, int]  # cor de fundo para onde a arte esmaece
    tint: tuple[int, int, int, int]  # veu sobre o fundo desfocado
    label: tuple[int, int, int, int]  # texto principal
    secondary: tuple[int, int, int, int]
    glass_fill: tuple[int, int, int]
    glass_alpha: float
    rim: float  # intensidade do brilho especular na borda do vidro
    shadow: int  # alpha maximo das sombras
    placeholder: tuple[int, int, int, int]


# Cores de sistema da Apple: label #1d1d1f / branco, secondaryLabel com
# 60% de opacidade, fundo agrupado #f5f5f7 no claro e preto no escuro.
DARK = Theme(
    "dark", (0, 0, 0), (0, 0, 0, 120), (255, 255, 255, 255), (235, 235, 245, 158),
    (255, 255, 255), 0.10, 0.55, 150, (255, 255, 255, 20),
)
LIGHT = Theme(
    "light", (245, 245, 247), (255, 255, 255, 150), (29, 29, 31, 255), (60, 60, 67, 158),
    (255, 255, 255), 0.55, 0.95, 70, (0, 0, 0, 14),
)
THEMES = {"dark": DARK, "light": LIGHT}


@dataclass
class Summary:
    title: str
    period: str
    user: str | None
    total_plays: int
    albums: list[AlbumStat]
    album_covers: list[Path | None]
    album_count: int
    artists: list[ArtistStat]
    artist_images: list[Path | None]
    artist_count: int
    genres: list[tuple[str, float]]


# Tipografia

@lru_cache(maxsize=64)
def sf(size: int, weight: int = 400) -> ImageFont.FreeTypeFont:
    try:
        f = ImageFont.truetype(SF_PRO, size)
        # Eixos do SF Pro variavel: largura, tamanho optico, GRAD, peso.
        f.set_variation_by_axes([100, max(17, min(96, size * 0.75)), 400, weight])
        return f
    except (OSError, ValueError):
        from .render import load_font

        return load_font(size, bold=weight >= 600)


def fit(text: str, font, max_w: float) -> str:
    if font.getlength(text) <= max_w:
        return text
    while text and font.getlength(text + "…") > max_w:
        text = text[:-1]
    return text.rstrip() + "…"


def draw_text(canvas: Image.Image, xy, text: str, font, fill, anchor: str = "la") -> None:
    # Texto numa camada propria e composto com alpha: ImageDraw sobre RGBA
    # substitui pixels em vez de misturar cores translucidas.
    layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    ImageDraw.Draw(layer).text(xy, text, font=font, fill=fill, anchor=anchor)
    bbox = layer.getbbox()
    if bbox:
        canvas.alpha_composite(layer.crop(bbox), bbox[:2])


# Mascaras e materiais

def rounded_mask(w: int, h: int, r: float) -> Image.Image:
    big = Image.new("L", (w * SS, h * SS), 0)
    ImageDraw.Draw(big).rounded_rectangle((0, 0, w * SS - 1, h * SS - 1), r * SS, fill=255)
    mask = big.resize((w, h), Image.LANCZOS)
    # O raio fica guardado na mascara para desenhar aneis concentricos.
    mask.info["radius"] = r
    return mask


def circle_mask(d: int) -> Image.Image:
    # Circulo e um quadrado com raio igual a metade do lado: a mesma
    # geometria serve para bordas e brilhos.
    return rounded_mask(d, d, d / 2)


def ring(mask: Image.Image, width: float) -> Image.Image:
    """Anel concentrico de espessura constante junto a borda da forma.

    Erodir a mascara com MinFilter usa nucleo quadrado e engrossa o anel
    nas curvas (meia-lua visivel nos cantos); aqui o contorno interno e um
    retangulo arredondado recuado com raio r - width, desenhado em
    supersampling.
    """
    w, h = mask.size
    r = mask.info.get("radius", min(w, h) / 2)
    big = Image.new("L", (w * SS, h * SS), 0)
    d = ImageDraw.Draw(big)
    d.rounded_rectangle((0, 0, w * SS - 1, h * SS - 1), r * SS, fill=255)
    k = width * SS
    d.rounded_rectangle((k, k, w * SS - 1 - k, h * SS - 1 - k), max(0.0, r - width) * SS, fill=0)
    return big.resize((w, h), Image.LANCZOS)


@lru_cache(maxsize=4)
def _light_field(strength: float) -> Image.Image:
    # Luz vinda do canto superior esquerdo: forte nessa borda, some no
    # meio e devolve um reflexo fraco no canto oposto.
    n = 64
    field = Image.new("L", (n, n))
    for y in range(n):
        for x in range(n):
            t = (x + y) / (2 * (n - 1))
            v = 1.0 - t / 0.42 if t < 0.42 else (0.2 * (t - 0.72) / 0.28 if t > 0.72 else 0.0)
            field.putpixel((x, y), int(255 * max(0.0, v) * strength))
    return field


def drop_shadow(canvas: Image.Image, box, mask: Image.Image, blur: float, alpha: int, dy: float) -> None:
    x0, y0 = int(box[0]), int(box[1])
    m = int(blur * 3)
    layer = Image.new("L", (mask.width + 2 * m, mask.height + 2 * m), 0)
    layer.paste(mask, (m, m))
    layer = layer.filter(ImageFilter.GaussianBlur(blur)).point(lambda v: v * alpha // 255)
    black = Image.new("RGBA", layer.size, (0, 0, 0, 255))
    black.putalpha(layer)
    canvas.alpha_composite(black, (x0 - m, int(y0 - m + dy)))


def rim(mask: Image.Image, width: float, theme: Theme) -> Image.Image:
    """Brilho especular da borda, com espessura constante e luz diagonal."""
    light = _light_field(theme.rim).resize(mask.size, Image.BILINEAR)
    return ImageChops.multiply(ring(mask, width), light)


def glass(
    canvas: Image.Image,
    box,
    mask: Image.Image,
    theme: Theme,
    u: float,
    blur: float = 24,
    lens: float = 0.0,
    shadow: bool = True,
    darken: float = 0.0,
) -> None:
    """Painel de vidro: o que esta atras e desfocado, saturado, clareado
    pelo tom do tema e recebe borda especular. lens > 0 amplia o conteudo
    de fundo, imitando a refracao de uma lente espessa."""
    x0, y0 = int(box[0]), int(box[1])
    w, h = mask.size
    if shadow:
        drop_shadow(canvas, (x0, y0), mask, 14 * u, theme.shadow // 2, 6 * u)
    region = canvas.crop((x0, y0, x0 + w, y0 + h)).convert("RGB")
    if lens:
        dx, dy = int(w * lens / 2), int(h * lens / 2)
        region = region.crop((dx, dy, w - dx, h - dy)).resize((w, h), Image.BICUBIC)
    region = region.filter(ImageFilter.GaussianBlur(blur * u))
    region = ImageEnhance.Color(region).enhance(1.5)
    region = Image.blend(region, Image.new("RGB", (w, h), theme.glass_fill), theme.glass_alpha)
    if darken:
        region = Image.blend(region, Image.new("RGB", (w, h), (0, 0, 0)), darken)
    canvas.paste(region, (x0, y0), mask)
    # Brilho interno difuso: da espessura ao vidro.
    glow = ring(mask, 8 * u).filter(ImageFilter.GaussianBlur(4 * u)).point(lambda v: v * 34 // 255)
    glow = ImageChops.multiply(glow, mask)
    white = Image.new("RGBA", (w, h), (255, 255, 255, 255))
    white.putalpha(glow)
    canvas.alpha_composite(white, (x0, y0))
    spec = Image.new("RGBA", (w, h), (255, 255, 255, 255))
    spec.putalpha(rim(mask, 1.6 * u, theme))
    canvas.alpha_composite(spec, (x0, y0))


# Fundo

def background(size, covers: list[Path | None], theme: Theme) -> Image.Image:
    """Arte das capas mais ouvidas, muito desfocada, como o fundo da tela
    Tocando Agora do Apple Music, esmaecendo para a cor base do tema."""
    w, h = size
    paths = [p for p in covers if p][:9]
    if paths:
        # Poucas capas dao cor mais viva; nove viram um cinza medio.
        n = 2 if len(paths) >= 4 else 1
        cell = 48
        mosaic = Image.new("RGB", (n * cell, n * cell))
        for i, p in enumerate(paths[: n * n]):
            with Image.open(p) as im:
                mosaic.paste(ImageOps.fit(im.convert("RGB"), (cell, cell)), ((i % n) * cell, (i // n) * cell))
        small = mosaic.resize((max(8, w // 16), max(8, h // 16)), Image.BICUBIC)
        small = small.filter(ImageFilter.GaussianBlur(max(w, h) / 90))
        bg = small.resize((w, h), Image.BICUBIC)
        bg = ImageEnhance.Color(bg).enhance(1.6)
    else:
        bg = Image.new("RGB", (w, h), (90, 90, 100))
    bg = bg.convert("RGBA")
    bg.alpha_composite(Image.new("RGBA", (w, h), theme.tint))
    # Fade vertical: a arte fica viva no topo e se dissolve na cor base
    # ate o fim do cartao. Mais vinheta nas laterais.
    fade = Image.new("L", (1, 256))
    for y in range(256):
        t = y / 255
        fade.putpixel((0, y), int(255 * min(1.0, max(0.0, (t - 0.15) / 0.85)) ** 1.4 * 0.9))
    fade = fade.resize((w, h), Image.BILINEAR)
    vign = Image.new("L", (256, 1))
    for x in range(256):
        d = abs(x / 255 - 0.5) * 2
        vign.putpixel((x, 0), int(255 * max(0.0, d - 0.55) / 0.45 * 0.5))
    vign = vign.resize((w, h), Image.BILINEAR)
    base = Image.new("RGBA", (w, h), theme.base + (255,))
    base.putalpha(ImageChops.lighter(fade, vign))
    bg.alpha_composite(base)
    return bg


# Componentes

def chip_rows(items: list[str], font, u: float, max_w: float) -> list[list[tuple[str, float]]]:
    padx, gapx = 22 * u, 12 * u
    rows: list[list[tuple[str, float]]] = [[]]
    x = 0.0
    for t in items:
        cw = font.getlength(t) + 2 * padx
        if rows[-1] and x + cw > max_w:
            rows.append([])
            x = 0.0
        rows[-1].append((t, cw))
        x += cw + gapx
    return [r for r in rows if r]


def draw_chips(canvas, rows, x0, y0, font, theme, u) -> float:
    h, gapx, gapy = 50 * u, 12 * u, 12 * u
    y = y0
    for row in rows:
        x = x0
        for text, cw in row:
            mask = rounded_mask(int(cw), int(h), h / 2)
            glass(canvas, (x, y), mask, theme, u, blur=16, shadow=False)
            draw_text(canvas, (x + cw / 2, y + h / 2), text, sf(int(22 * u), 590), theme.label, "mm")
            x += cw + gapx
        y += h + gapy
    return y - gapy


def monogram(name: str, d: int) -> Image.Image:
    # Monograma no estilo dos Contatos: iniciais brancas sobre cinza.
    im = Image.new("RGB", (d, d), (142, 142, 147))
    initials = "".join(w[0] for w in name.split()[:2] if w[:1].isalnum()).upper() or "?"
    rgba = im.convert("RGBA")
    draw_text(rgba, (d / 2, d / 2), initials, sf(int(d * 0.38), 600), (255, 255, 255, 255), "mm")
    return rgba.convert("RGB")


def missing_cover(t: int, theme: Theme) -> Image.Image:
    im = Image.new("RGBA", (t, t), (58, 58, 60, 255) if theme.name == "dark" else (229, 229, 234, 255))
    draw_text(im, (t / 2, t / 2), "♪", sf(int(t * 0.4), 300),
              (142, 142, 147, 255), "mm")
    return im.convert("RGB")


def album_tile(stat: AlbumStat, path: Path | None, rank: int, t: int, theme: Theme, u: float, labels: bool) -> Image.Image:
    if path is not None:
        try:
            with Image.open(path) as im:
                img = ImageOps.fit(ImageOps.exif_transpose(im).convert("RGB"), (t, t), Image.LANCZOS)
        except Exception:
            img = missing_cover(t, theme)
    else:
        img = missing_cover(t, theme)
    tile = img.convert("RGBA")
    if not labels:
        return tile
    # Desfoque progressivo na base, como a borda de rolagem do iOS 26: a
    # arte perde nitidez e escurece gradualmente onde entra o texto, o que
    # garante leitura mesmo sobre capas brancas.
    ramp = Image.new("L", (1, 256))
    for y in range(256):
        tt = y / 255
        ramp.putpixel((0, y), int(255 * min(1.0, max(0.0, (tt - 0.5) / 0.3))))
    ramp = ramp.resize((t, t), Image.BILINEAR)
    blurred = tile.filter(ImageFilter.GaussianBlur(14 * u))
    tile = Image.composite(blurred, tile, ramp)
    fade = Image.new("L", (1, 256))
    for y in range(256):
        tt = y / 255
        fade.putpixel((0, y), int(255 * 0.72 * max(0.0, (tt - 0.45) / 0.55) ** 1.2))
    fade = fade.resize((t, t), Image.BILINEAR)
    black = Image.new("RGBA", (t, t), (0, 0, 0, 255))
    black.putalpha(fade)
    tile.alpha_composite(black)
    pad = 16 * u
    maxw = t - 2 * pad
    album_f, meta_f = sf(int(21 * u), 650), sf(int(18 * u), 450)
    draw_text(tile, (pad, t - pad - 24 * u), fit(stat.album, album_f, maxw), album_f, (255, 255, 255, 255), "ls")
    draw_text(tile, (pad, t - pad), fit(stat.artist, meta_f, maxw), meta_f, (255, 255, 255, 200), "ls")
    # Selo de posicao em vidro liquido, com lente.
    d = int(46 * u)
    glass(tile, (pad * 0.75, pad * 0.75), circle_mask(d), DARK, u, blur=10, lens=0.35, shadow=True, darken=0.38)
    draw_text(tile, (pad * 0.75 + d / 2, pad * 0.75 + d / 2 + 1 * u), str(rank),
              sf(int(21 * u), 700), (255, 255, 255, 255), "mm")
    return tile


# Montagem

def format_title_size(u: float) -> int:
    return int(68 * u)


SECTIONS = ("artists", "albums")


def build_summary(
    s: Summary,
    cols: int,
    rows: int,
    tile: int,
    theme: Theme,
    labels: bool = True,
    sections: tuple[str, ...] = SECTIONS,
) -> Image.Image:
    """Cartao com cabecalho e as secoes pedidas, na ordem artistas, albuns.

    sections=("artists",) ou ("albums",) gera as imagens separadas do
    --layout split, com o mesmo cabecalho.
    """
    u = tile / 300
    pad, gap = int(56 * u), int(22 * u)
    W = 2 * pad + cols * tile + (cols - 1) * gap
    inner = W - 2 * pad
    cpad = int(40 * u)

    # Medidas do cabecalho antes de criar o canvas.
    user_f, title_f, period_f = sf(int(24 * u), 600), sf(format_title_size(u), 760), sf(int(28 * u), 500)
    chip_f = sf(int(22 * u), 590)
    stats = [f"{s.album_count:,} albums", f"{s.artist_count:,} artists"]
    stat_rows = chip_rows(stats, chip_f, u, inner - 2 * cpad)
    genre_rows = chip_rows([f"{g}  {p:.0%}" for g, p in s.genres], chip_f, u, inner - 2 * cpad)
    chips_h = lambda rs: len(rs) * 50 * u + max(0, len(rs) - 1) * 12 * u
    header_h = cpad + (34 * u if s.user else 0) + 74 * u + 42 * u + 26 * u + chips_h(stat_rows)
    if genre_rows:
        header_h += 12 * u + chips_h(genre_rows)
    header_h = int(header_h + cpad)

    section_f = sf(int(38 * u), 720)
    section_h = int(70 * u)
    av = int(tile * 0.8)
    n_art = len(s.artists) if "artists" in sections else 0
    show_albums = "albums" in sections
    art_rows = (n_art + cols - 1) // cols
    art_row_h = int(av + 18 * u + 34 * u)
    artists_h = (section_h + art_rows * art_row_h + (art_rows - 1) * gap) if n_art else 0
    grid_h = (section_h + rows * tile + (rows - 1) * gap) if show_albums else 0
    body = [h for h in (artists_h, grid_h) if h]
    H = int(pad + header_h + gap * 2 + sum(body) + gap * 2 * (len(body) - 1) + pad)

    canvas = background((W, H), s.album_covers, theme)

    # Cabecalho
    y = pad
    glass(canvas, (pad, y), rounded_mask(inner, header_h, 36 * u), theme, u, blur=30)
    x = pad + cpad
    cy = y + cpad
    if s.user:
        draw_text(canvas, (x, cy), f"@{s.user.lstrip('@')}  ·  Apple Music", user_f, theme.secondary)
        cy += 34 * u
    draw_text(canvas, (x - 3 * u, cy), fit(s.title, title_f, inner - 2 * cpad), title_f, theme.label)
    cy += 74 * u
    draw_text(canvas, (x, cy + 4 * u), s.period, period_f, theme.secondary)
    cy += 42 * u + 26 * u
    cy = draw_chips(canvas, stat_rows, x, cy, chip_f, theme, u)
    if genre_rows:
        draw_chips(canvas, genre_rows, x, cy + 12 * u, chip_f, theme, u)
    y += header_h + gap * 2

    # Artistas
    if n_art:
        draw_text(canvas, (pad, y + section_h - 22 * u), "Top Artists", section_f, theme.label, "ls")
        y += section_h
        name_f = sf(int(23 * u), 620)
        for i, (a, p) in enumerate(zip(s.artists, s.artist_images)):
            r, c = divmod(i, cols)
            cx = pad + c * (tile + gap) + tile / 2
            ty = y + r * (art_row_h + gap)
            img = None
            if p is not None:
                try:
                    with Image.open(p) as im:
                        img = ImageOps.fit(ImageOps.exif_transpose(im).convert("RGB"), (av, av), Image.LANCZOS)
                except Exception:
                    img = None
            img = img or monogram(a.name, av)
            m = circle_mask(av)
            box = (int(cx - av / 2), int(ty))
            drop_shadow(canvas, box, m, 16 * u, theme.shadow, 8 * u)
            canvas.paste(img, box, m)
            spec = Image.new("RGBA", (av, av), (255, 255, 255, 255))
            spec.putalpha(rim(m, 1.6 * u, theme))
            canvas.alpha_composite(spec, box)
            ny = ty + av + 18 * u
            draw_text(canvas, (cx, ny), fit(a.name, name_f, tile), name_f, theme.label, "ma")
        y += art_rows * art_row_h + (art_rows - 1) * gap + gap * 2

    # Albuns
    if not show_albums:
        return canvas.convert("RGB")
    draw_text(canvas, (pad, y + section_h - 22 * u), "Top Albums", section_f, theme.label, "ls")
    y += section_h
    radius = 0.055 * tile
    mask = rounded_mask(tile, tile, radius)
    for i in range(cols * rows):
        r, c = divmod(i, cols)
        box = (pad + c * (tile + gap), y + r * (tile + gap))
        if i < len(s.albums):
            t_img = album_tile(s.albums[i], s.album_covers[i], i + 1, tile, theme, u, labels)
            drop_shadow(canvas, box, mask, 16 * u, theme.shadow, 8 * u)
            canvas.paste(t_img, box, mask)
            spec = Image.new("RGBA", (tile, tile), (255, 255, 255, 255))
            spec.putalpha(rim(mask, 1.4 * u, theme).point(lambda v: v // 2))
            canvas.alpha_composite(spec, box)
        else:
            # Celula sem album: placeholder de vidro vazio.
            glass(canvas, box, mask, theme, u, blur=20, shadow=False)
    return canvas.convert("RGB")
