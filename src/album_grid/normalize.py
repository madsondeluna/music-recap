"""Normalizacao de nomes de artista e album, usada so para agregacao."""

from __future__ import annotations

import re
import unicodedata

# Palavras que marcam uma edicao alternativa do mesmo album. "Version"
# fica de fora: "(Live Version)" e "(Acoustic Version)" sao outros discos. Um sufixo
# entre parenteses/colchetes ou depois de " - " que contenha uma delas e
# removido da chave de agregacao (o nome exibido continua o original).
_EDITION_WORDS = (
    r"deluxe|remaster(?:ed)?|expanded|anniversary|edition|bonus\s+tracks?|"
    r"special|super\s+deluxe|collector'?s|reissue|mono|stereo|"
    r"\d{4}\s+mix|live\s+edition|de\s+luxo|edi[cç][aã]o\s+especial|remasterizado"
)
_BRACKET_SUFFIX = re.compile(
    rf"\s*[\(\[][^\)\]]*\b(?:{_EDITION_WORDS})\b[^\)\]]*[\)\]]\s*$", re.IGNORECASE
)
_DASH_SUFFIX = re.compile(
    rf"\s+[-:]\s+[^-:]*\b(?:{_EDITION_WORDS})\b[^-:]*$", re.IGNORECASE
)
_WS = re.compile(r"\s+")


def _base(text: str) -> str:
    # NFKC unifica variantes de largura e ligaduras; aspas tipograficas
    # viram retas para que "Don't" e "Don’t" caiam na mesma chave.
    text = unicodedata.normalize("NFKC", text or "")
    text = text.replace("’", "'").replace("‘", "'")
    text = text.replace("“", '"').replace("”", '"')
    return _WS.sub(" ", text).strip()


def normalize_artist(artist: str) -> str:
    return _base(artist).casefold()


def strip_edition(album: str) -> str:
    """Remove sufixos de edicao mantendo a caixa original."""
    text = _base(album)
    # Remove sufixos repetidamente: "X (Deluxe) [Remastered]" vira "X".
    while True:
        stripped = _BRACKET_SUFFIX.sub("", text)
        stripped = _DASH_SUFFIX.sub("", stripped).strip()
        if stripped == text or not stripped:
            break
        text = stripped
    return text


def normalize_album(album: str) -> str:
    return strip_edition(album).casefold()


def album_key(artist: str, album: str) -> tuple[str, str]:
    return normalize_artist(artist), normalize_album(album)
