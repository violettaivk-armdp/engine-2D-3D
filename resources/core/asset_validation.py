"""Manifest, dependency graph and on-disk asset validation."""

from dataclasses import dataclass, field

from .asset_manifest import AssetManifest
from .asset_resolver import AssetResolver


@dataclass(frozen=True, slots=True)
class ValidationIssue:
    code: str
    message: str
    asset_id: str | None = None


@dataclass(slots=True)
class ValidationReport:
    issues: list[ValidationIssue] = field(default_factory=list)

    @property
    def is_valid(self) -> bool:
        return not self.issues

    def add(self, code: str, message: str, asset_id: str | None = None) -> None:
        self.issues.append(ValidationIssue(code, message, asset_id))


class AssetValidator:
    def validate(self, manifest: AssetManifest, resolver: AssetResolver,
                 *, check_files: bool = True,
                 supported_types: set[str] | None = None) -> ValidationReport:
        report = ValidationReport()
        try:
            manifest.validate_unique()
        except ValueError as exc:
            report.add("duplicate_id", str(exc))

        known = {entry.asset_id for entry in manifest.assets}
        graph = {entry.asset_id: entry.dependencies for entry in manifest.assets}
        for entry in manifest.assets:
            for dependency in entry.dependencies:
                if dependency not in known:
                    report.add("missing_dependency",
                               f"Unknown dependency: {dependency}", str(entry.asset_id))
            if supported_types is not None and entry.resource_type not in supported_types:
                report.add("unsupported_type",
                           f"Unsupported resource type: {entry.resource_type}",
                           str(entry.asset_id))
            try:
                path = resolver.resolve(entry)
                if check_files and not path.is_file():
                    report.add("missing_source", f"Asset file does not exist: {path}",
                               str(entry.asset_id))
            except (ValueError, OSError) as exc:
                report.add("invalid_source", str(exc), str(entry.asset_id))

        visiting: set = set()
        visited: set = set()

        def visit(asset_id, trail):
            if asset_id in visiting:
                cycle = " -> ".join(str(item) for item in (*trail, asset_id))
                report.add("dependency_cycle", f"Dependency cycle: {cycle}",
                           str(asset_id))
                return
            if asset_id in visited:
                return
            visiting.add(asset_id)
            for dependency in graph.get(asset_id, ()):
                if dependency in known:
                    visit(dependency, (*trail, asset_id))
            visiting.remove(asset_id)
            visited.add(asset_id)

        for asset_id in graph:
            visit(asset_id, ())
        return report
