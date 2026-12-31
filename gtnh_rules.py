"""DreamAssemblerXXL's rules that the index builds must follow exactly (see README.md, "Copied rules").

If DreamAssemblerXXL changes one of them, change it here too.
"""

import re
from collections.abc import Iterator
from typing import Any

# daxxl.defs.Side.valid_mod_sides
PACK_SIDES = {
    "CLIENT": {"BOTH", "CLIENT"},
    "CLIENT_JAVA9": {"BOTH", "CLIENT", "BOTH_JAVA9", "CLIENT_JAVA9"},
    "SERVER": {"BOTH", "SERVER"},
    "SERVER_JAVA9": {"BOTH", "SERVER", "BOTH_JAVA9", "SERVER_JAVA9"},
}

# daxxl.assembler.downloader.sanitize: the assembler stores jars under the asset name with these characters replaced.
_FORBIDDEN_FILENAME_CHARS = re.compile(r'[<>:"\/|\?\*]')

# packaging's LegacyVersion (packaging < 22, or packaging_legacy), which DreamAssemblerXXL uses to order versions.
_LEGACY_COMPONENT = re.compile(r"(\d+ | [a-z]+ | \.| -)", re.VERBOSE)
_LEGACY_REPLACEMENTS = {"pre": "c", "preview": "c", "-": "final-", "rc": "c", "dev": "@"}

# daxxl.models.gtnh_version.get_asset, for mods
_SKIPPED_JAR_SUFFIXES = ("dev.jar", "dev-preshadow.jar", "predowngrade.jar", "deobf.jar", "lib.jar", "src.jar",
                         "sources.jar", "api.jar", "api2.jar", "javadoc.jar", "processor.jar", "forgePatches.jar")


def sanitize_filename(name: str) -> str:
    return _FORBIDDEN_FILENAME_CHARS.sub("_", name)


def is_github(mod: dict[str, Any]) -> bool:
    """daxxl.models.mod_info.GTNHModInfo.is_github, for a catalog entry"""
    section = mod.get("legacy_section")
    if section is not None:
        return section == "github_mods"
    return mod.get("auto_update") is not None


def _legacy_parts(version: str) -> Iterator[str]:
    for part in _LEGACY_COMPONENT.split(version):
        part = _LEGACY_REPLACEMENTS.get(part, part)
        if not part or part == ".":
            continue
        if part[:1] in "0123456789":
            yield part.zfill(8)
        else:
            yield "*" + part
    yield "*final"


def legacy_version_key(version: str) -> tuple[int, tuple[str, ...]]:
    parts: list[str] = []
    for part in _legacy_parts(version.lower()):
        if part.startswith("*"):
            if part < "*final":
                while parts and parts[-1] == "*final-":
                    parts.pop()
            while parts and parts[-1] == "00000000":
                parts.pop()
        parts.append(part)
    return -1, tuple(parts)


def is_newer(tag: str, version: str) -> bool:
    return legacy_version_key(tag) > legacy_version_key(version)


def main_asset(release: dict[str, Any]) -> dict[str, Any] | None:
    """The release asset the pack uses for a mod. Like get_asset, refuses to choose between several."""
    is_dev = release["tag_name"].endswith("-dev")
    found = []
    for asset in release.get("assets", []):
        name = asset["name"]
        if is_dev:
            # A dev release has two "-dev" suffixes, so the first one is removed.
            name = name.replace("-dev", "", 1)
        if not name.endswith(".jar") or name.endswith(_SKIPPED_JAR_SUFFIXES):
            continue
        found.append(asset)
    if len(found) > 1:
        raise ValueError(f"release {release['tag_name']} has several mod jars: {', '.join(a['name'] for a in found)}")
    return found[0] if found else None
