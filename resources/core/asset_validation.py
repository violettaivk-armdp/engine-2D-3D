"""Manifest and on-disk asset validation."""

from dataclasses import dataclass, field

from .asset_manifest import AssetManifest
from .asset_resolver import AssetResolver


@dataclass(frozen=True, slots=True)
class ValidationIssue:
    code: str
    message: str
    resource_id: str | None = None


@dataclass(slots=True)
class ValidationReport:
    issues: list[ValidationIssue] = field(default_factory=list)

    @property
    def is_valid(self) -> bool:
        return not self.issues

    def add(self, code: str, message: str, resource_id: str | None = None) -> None:
        self.issues.append(ValidationIssue(code, message, resource_id))


class AssetValidator:
    def validate(self, manifest: AssetManifest, resolver: AssetResolver,
                 *, check_files: bool = True) -> ValidationReport:
        report = ValidationReport()
        try:
            manifest.validate_unique()
        except ValueError as exc:
            report.add("duplicate_id", str(exc))

        known = {entry.resource_id for entry in manifest.assets}
        for entry in manifest.assets:
            for dependency in entry.dependencies:
                if dependency not in known:
                    report.add("missing_dependency",
                               f"Unknown dependency: {dependency}", str(entry.resource_id))
            try:
                path = resolver.resolve(entry)
                if check_files and not path.is_file():
                    report.add("missing_source", f"Asset file does not exist: {path}",
                               str(entry.resource_id))
            except (ValueError, OSError) as exc:
                report.add("invalid_source", str(exc), str(entry.resource_id))
        return report
