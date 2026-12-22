"""Writes a ByteSearch metadata file for a GTNH pack manifest, or applies newer mod releases to one (see README.md)."""

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

from gtnh_rules import PACK_SIDES, sanitize_filename

OVERRIDE_SUFFIX = re.compile(r" \+ \d+ newer releases?$")


def build_metadata(manifest: dict[str, Any], assets: dict[str, Any], run_number: str | None,
                   pack_side: str | None) -> dict[str, Any]:
    mods_by_name = {mod["name"]: mod for mod in assets["mods"]}
    included_sides = PACK_SIDES[pack_side] if pack_side else None
    artifacts: list[dict[str, Any]] = []
    missing: list[dict[str, str]] = []

    for section in ("github_mods", "external_mods"):
        for name, entry in sorted(manifest[section].items()):
            version_tag = entry["version"]
            side = entry.get("side", "BOTH")
            if included_sides is not None and side not in included_sides:
                continue
            mod = mods_by_name.get(name)
            if mod is None:
                missing.append({"name": name, "version": version_tag, "reason": "not in gtnh-assets.json"})
                continue
            version = next((v for v in mod.get("versions", []) if v.get("version_tag") == version_tag), None)
            if version is None:
                missing.append({"name": name, "version": version_tag, "reason": "version not in gtnh-assets.json"})
                continue
            filename = version.get("filename")
            if not filename:
                missing.append({"name": name, "version": version_tag, "reason": "version has no file"})
                continue

            artifact: dict[str, Any] = {
                "file": sanitize_filename(filename),
                "name": name,
                "version": version_tag,
                "attributes": {"side": side, "source": mod.get("source") or "github"},
            }
            repo_url = mod.get("repo_url")
            # External mod versions are CurseForge/other versions, not git tags of repo_url.
            if section == "github_mods" and repo_url and not mod.get("private", False):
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
    parser.add_argument("--assets", type=Path, help="gtnh-assets.json")
    parser.add_argument("--from", dest="source", type=Path,
                        help="an existing metadata file to apply --override to, instead of --manifest/--assets")
    parser.add_argument("--out", type=Path, required=True, help="metadata file to write")
    parser.add_argument("--run-number", help="workflow run number, added to the label")
    parser.add_argument("--side", choices=sorted(PACK_SIDES), help="only list the mods the pack variant of this side contains")
    parser.add_argument("--override", action="append", default=[], type=parse_override, metavar="MOD=TAG:FILE",
                        help="replace a mod's entry with a newer release; repeatable")
    args = parser.parse_args()

    if args.source:
        if args.manifest or args.assets or args.side or args.run_number:
            parser.error("--from excludes --manifest, --assets, --side and --run-number")
        metadata = json.loads(args.source.read_text(encoding="utf-8"))
    else:
        if not (args.manifest and args.assets):
            parser.error("--manifest and --assets are required without --from")
        manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
        assets = json.loads(args.assets.read_text(encoding="utf-8"))
        metadata = build_metadata(manifest, assets, args.run_number, args.side)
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
