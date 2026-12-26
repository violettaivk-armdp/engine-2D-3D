"""Small authored vector font, not a texture atlas or a native font dependency.

ASCII uppercase, digits and punctuation. Lowercase maps to uppercase; unsupported
characters use a visible question mark. Applications can supply another glyph map
at renderer construction. Units: glyph body 3x5, advance 4, line advance 7.
"""

from __future__ import annotations

GLYPHS = {
    "A": "010/101/111/101/101",
    "B": "110/101/110/101/110",
    "C": "011/100/100/100/011",
    "D": "110/101/101/101/110",
    "E": "111/100/110/100/111",
    "F": "111/100/110/100/100",
    "G": "011/100/101/101/011",
    "H": "101/101/111/101/101",
    "I": "111/010/010/010/111",
    "J": "001/001/001/101/010",
    "K": "101/101/110/101/101",
    "L": "100/100/100/100/111",
    "M": "101/111/111/101/101",
    "N": "101/111/111/111/101",
    "O": "010/101/101/101/010",
    "P": "110/101/110/100/100",
    "Q": "010/101/101/111/011",
    "R": "110/101/110/101/101",
    "S": "011/100/010/001/110",
    "T": "111/010/010/010/010",
    "U": "101/101/101/101/111",
    "V": "101/101/101/101/010",
    "W": "101/101/111/111/101",
    "X": "101/101/010/101/101",
    "Y": "101/101/010/010/010",
    "Z": "111/001/010/100/111",
    "0": "111/101/101/101/111",
    "1": "010/110/010/010/111",
    "2": "110/001/010/100/111",
    "3": "110/001/010/001/110",
    "4": "101/101/111/001/001",
    "5": "111/100/110/001/110",
    "6": "011/100/111/101/111",
    "7": "111/001/010/010/010",
    "8": "111/101/111/101/111",
    "9": "111/101/111/001/110",
    "/": "001/001/010/100/100",
    "-": "000/000/111/000/000",
    ":": "000/010/000/010/000",
    ".": "000/000/000/000/010",
    "?": "110/001/010/000/010",
    "!": "010/010/010/000/010",
}


def measure_text(text: str, size: float = 2) -> tuple[float, float]:
    lines = text.split("\n")
    return max((max(0, len(line) * 4 - 1) * size for line in lines), default=0), (
        len(lines) * 7 - 2
    ) * size


def fit_text(text: str, size: float, width: float) -> str:
    if size <= 0 or width <= 0:
        return ""
    count = max(0, int((width / size + 1) // 4))
    if len(text) <= count:
        return text
    if count < 3:
        return "." * count
    return text[: count - 3] + "..."
