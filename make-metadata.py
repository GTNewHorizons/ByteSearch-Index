"""Writes a ByteSearch metadata file for a GTNH pack manifest, or applies newer mod releases to one (see README.md)."""

import argparse
import json
import re
import sys
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from gtnh_rules import PACK_SIDES, is_github, sanitize_filename

# Of DreamAssemblerXXL's manifests and catalog
SCHEMA_VERSION = 2

OVERRIDE_SUFFIX = re.compile(r" \+ \d+ newer releases?$")


def check_schema(document: dict[str, Any], location: Path) -> None:
    version = document.get("schema_version")
    if version != SCHEMA_VERSION:
        raise ValueError(f"{location}: unsupported schema {version!r}, expected {SCHEMA_VERSION}")


def load_manifest(path: Path) -> dict[str, Any]:
    manifest = json.loads(path.read_text(encoding="utf-8"))
    check_schema(manifest, path)
    return manifest


def load_catalog(directory: Path, mod_ids: Iterable[str]) -> dict[str, dict[str, Any]]:
    """The catalog entries of the given mods, by id. Ids that aren't in the catalog are left out."""
    format_path = directory / "format.json"
    check_schema(json.loads(format_path.read_text(encoding="utf-8")), format_path)
    catalog = {}
    for mod_id in mod_ids:
        mod_path = directory / "mods" / f"{mod_id}.json"
        if not mod_path.is_file():
            continue
        mod = json.loads(mod_path.read_text(encoding="utf-8"))
        state = json.loads((directory / "state" / f"{mod_id}.json").read_text(encoding="utf-8"))
        # Split as bytes: str.splitlines() would also split on characters like U+2028 inside the changelogs.
        lines = (directory / "versions" / f"{mod_id}.jsonl").read_bytes().splitlines()
        catalog[mod_id] = {**mod, **state, "versions": [json.loads(line) for line in lines]}
    return catalog


def build_metadata(manifest: dict[str, Any], catalog: dict[str, dict[str, Any]], run_number: str | None,
                   pack_side: str | None) -> dict[str, Any]:
    included_sides = PACK_SIDES[pack_side] if pack_side else None
    artifacts: list[dict[str, Any]] = []
    missing: list[dict[str, str]] = []

    for mod_id, entry in sorted(manifest["mods"].items()):
        version_tag = entry["version_tag"]
        side = entry["side"]
        if included_sides is not None and side not in included_sides:
            continue
        mod = catalog.get(mod_id)
        if mod is None:
            missing.append({"name": mod_id, "version": version_tag, "reason": "not in the catalog"})
            continue
        name = mod["name"]
        version = next((v for v in mod["versions"] if v["version_tag"] == version_tag), None)
        if version is None:
            missing.append({"name": name, "version": version_tag, "reason": "version not in the catalog"})
            continue
        filename = version.get("filename")
        if not filename:
            missing.append({"name": name, "version": version_tag, "reason": "version has no file"})
            continue

        artifact: dict[str, Any] = {
            "file": sanitize_filename(filename),
            "name": name,
            "version": version_tag,
            "attributes": {"side": side, "source": version["origin"].get("type", "github")},
        }
        repo_url = mod.get("repo_url")
        # External mod versions are CurseForge/other versions, not git tags of repo_url.
        if is_github(mod) and repo_url and not mod.get("private", False):
            artifact["sourceUrlTemplate"] = f"{repo_url.rstrip('/')}/blob/{version_tag}/src/main/java/{{path}}#L{{line}}"
        artifacts.append(artifact)

    label = f"GTNH {manifest['version']}"
    if run_number:
        label += f" #{run_number}"
    return {"label": label, "version": manifest["config"], "artifacts": artifacts, "missing": missing}


def parse_override(value: str) -> tuple[str, str, str]:
    mod, sep, rest = value.partition("=")
    tag, sep2, file = rest.partition(":")
    if not (sep and sep2 and mod and tag and file):
        raise argparse.ArgumentTypeError(f"expected <mod>=<tag>:<file>, got {value!r}")
    return mod, tag, file


def apply_overrides(metadata: dict[str, Any], overrides: list[tuple[str, str, str]]) -> dict[str, Any]:
    artifacts = {artifact["name"]: artifact for artifact in metadata["artifacts"]}
    for mod, tag, file in overrides:
        artifact = artifacts.get(mod)
        if artifact is None:
            raise ValueError(f"override for {mod}, which isn't in the metadata")
        old_version = artifact.get("version")
        artifact["file"] = sanitize_filename(file)
        artifact["version"] = tag
        template = artifact.get("sourceUrlTemplate")
        if template and old_version:
            artifact["sourceUrlTemplate"] = template.replace(f"/blob/{old_version}/", f"/blob/{tag}/")
        artifact["attributes"] = {**artifact.get("attributes", {}), "override": "true"}

    count = sum(1 for a in metadata["artifacts"] if a.get("attributes", {}).get("override") == "true")
    label = OVERRIDE_SUFFIX.sub("", metadata.get("label") or "")
    if count:
        label += f" + {count} newer release{'' if count == 1 else 's'}"
    metadata["label"] = label
    return metadata


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, help="pack manifest, e.g. releases/manifests/daily.json")
    parser.add_argument("--catalog", type=Path, help="DreamAssemblerXXL's catalog directory")
    parser.add_argument("--from", dest="source", type=Path,
                        help="an existing metadata file to apply --override to, instead of --manifest/--catalog")
    parser.add_argument("--out", type=Path, required=True, help="metadata file to write")
    parser.add_argument("--run-number", help="workflow run number, added to the label")
    parser.add_argument("--side", choices=sorted(PACK_SIDES), help="only list the mods the pack variant of this side contains")
    parser.add_argument("--override", action="append", default=[], type=parse_override, metavar="MOD=TAG:FILE",
                        help="replace a mod's entry with a newer release; repeatable")
    args = parser.parse_args()

    if args.source:
        if args.manifest or args.catalog or args.side or args.run_number:
            parser.error("--from excludes --manifest, --catalog, --side and --run-number")
        metadata = json.loads(args.source.read_text(encoding="utf-8"))
    else:
        if not (args.manifest and args.catalog):
            parser.error("--manifest and --catalog are required without --from")
        try:
            manifest = load_manifest(args.manifest)
            catalog = load_catalog(args.catalog, manifest["mods"])
        except ValueError as e:
            sys.exit(f"error: {e}")
        metadata = build_metadata(manifest, catalog, args.run_number, args.side)
    try:
        apply_overrides(metadata, args.override)
    except ValueError as e:
        sys.exit(f"error: {e}")

    args.out.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    print(f"{args.out}: {metadata['label']}, {len(metadata['artifacts'])} artifacts, {len(metadata['missing'])} missing")
    for entry in metadata["missing"]:
        print(f"  missing {entry['name']} {entry['version']}: {entry['reason']}")
    for mod, tag, _ in args.override:
        print(f"  override {mod} {tag}")


if __name__ == "__main__":
    main()
