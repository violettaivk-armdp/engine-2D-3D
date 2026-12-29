"""Raw binary file loader."""

from pathlib import Path
from typing import Any


class BinaryLoader:
    resource_type = "binary"

    def load(self, source: Path, metadata: dict[str, Any] | None = None) -> bytes:
        return source.read_bytes()
