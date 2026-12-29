"""Configuration values with explicit schema validation."""

from dataclasses import dataclass, field
from collections.abc import Callable, Mapping
from typing import Any
from .errors import ConfigurationError


@dataclass(frozen=True, slots=True)
class ConfigField:
    expected_type: type | tuple[type, ...]
    required: bool = True
    default: Any = None
    validator: Callable[[Any], bool] | None = None


@dataclass(frozen=True)
class Configuration:
    values: Mapping[str, Any]
    schema: Mapping[str, ConfigField] = field(default_factory=dict)

    def validate(self) -> None:
        unknown = set(self.values) - set(self.schema) if self.schema else set()
        if unknown:
            raise ConfigurationError(f"Unknown configuration keys: {sorted(unknown)}")
        for name, spec in self.schema.items():
            if name not in self.values:
                if spec.required:
                    raise ConfigurationError(f"Missing configuration key: {name}")
                continue
            value = self.values[name]
            if not isinstance(value, spec.expected_type):
                raise ConfigurationError(f"{name} must be {spec.expected_type}, got {type(value).__name__}")
            if spec.validator is not None and not spec.validator(value):
                raise ConfigurationError(f"Invalid value for configuration key: {name}")

    def get(self, name: str, default: Any = None) -> Any:
        if name in self.values:
            return self.values[name]
        spec = self.schema.get(name)
        return spec.default if spec is not None and not spec.required else default

    def require(self, name: str) -> Any:
        if name not in self.values:
            spec = self.schema.get(name)
            if spec is not None and not spec.required:
                return spec.default
            raise ConfigurationError(f"Missing configuration key: {name}")
        return self.values[name]
