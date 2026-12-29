"""JSON document loader."""

import json
from pathlib import Path
from typing import Any


class JsonLoader:
    resource_type = "json"

    def load(self, source: Path, metadata: dict[str, Any] | None = None) -> Any:
        metadata = metadata or {}
        encoding = metadata.get("encoding", "utf-8")
        if not isinstance(encoding, str) or not encoding:
            raise ValueError("JSON encoding must be a non-empty string")
        with source.open("r", encoding=encoding) as stream:
            return json.load(stream)
