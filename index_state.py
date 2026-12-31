"""Planning steps of rebuild-index.yml (see README.md). Inputs come from the environment, never from the command line
of a workflow script, and are checked here before anything uses them.

The plan is a JSON file passed between the steps:
  publish    false when the run ends without publishing (reason says why)
  build      "full" (from a daily pack) or "incremental" (update-index on the state's index)
  daily      the daily the index is based on: tag, runNumber, runId, runUrl, daxxlSha
  overrides  newer mod releases to apply: [{"mod", "tag"}]
  trigger    what started the run
"""

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

from gtnh_rules import is_newer, main_asset, sanitize_filename

DAXXL_RUNS = "https://github.com/GTNewHorizons/DreamAssemblerXXL/actions/runs/"
DAILY_RELEASES = "https://github.com/GTNewHorizons/GTNH-Daily-Builds/releases/tag/"

INPUT_PATTERNS = {
    "daily": {
        "INPUT_DAILY_TAG": r"daily-\d{4}-\d{2}-\d{2}\+\d+",
        "INPUT_DAILY_RUN_NUMBER": r"\d{1,10}",
        "INPUT_DAILY_RUN_ID": r"\d{1,20}",
        "INPUT_DAXXL_SHA": r"[0-9a-f]{40}",
    },
    "release": {
        "INPUT_REPOSITORY": r"GTNewHorizons/[A-Za-z0-9_.-]{1,100}",
        "INPUT_TAG": r"[A-Za-z0-9_][A-Za-z0-9_.+-]{0,99}",
    },
}


def fail(message: str) -> None:
    sys.exit(f"error: {message}")


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def check_inputs(mode: str) -> None:
    if mode not in INPUT_PATTERNS:
        fail(f"unknown mode {mode!r}")
    for name, pattern in INPUT_PATTERNS[mode].items():
        value = os.environ.get(name, "")
        if not re.fullmatch(pattern, value):
            fail(f"{name.removeprefix('INPUT_').lower()} is {value!r}, expected {pattern}")
    if mode == "release" and os.environ["INPUT_REPOSITORY"].split("/")[1] in (".", ".."):
        fail("invalid repository")


def state_overrides(state: Path) -> list[dict[str, str]]:
    metadata = read_json(state / "gtnh.metadata.json")
    return [{"mod": a["name"], "tag": a["version"]} for a in metadata["artifacts"]
            if a.get("attributes", {}).get("override") == "true"]


def has_state(state: Path) -> bool:
    return (state / "gtnh-index.json").is_file()


def plan_daily(state: Path) -> dict[str, Any]:
    run_number = int(os.environ["INPUT_DAILY_RUN_NUMBER"])
    run_id = os.environ["INPUT_DAILY_RUN_ID"]
    plan: dict[str, Any] = {
        "publish": True,
        "build": "full",
        "daily": {"tag": os.environ["INPUT_DAILY_TAG"], "runNumber": run_number, "runId": int(run_id),
                  "runUrl": DAXXL_RUNS + run_id, "daxxlSha": os.environ["INPUT_DAXXL_SHA"]},
        "overrides": [],
        "trigger": {"mode": "daily", "tag": os.environ["INPUT_DAILY_TAG"]},
    }
    if has_state(state):
        current = read_json(state / "gtnh-index.json").get("daily", {})
        # Queued runs can execute in any order: an older daily must not replace a newer one.
        if current.get("runNumber", 0) > run_number:
            plan["publish"] = False
            plan["reason"] = f"the current index is already based on the newer daily #{current['runNumber']}"
            return plan
        plan["overrides"] = state_overrides(state)
    return plan


def plan_release(state: Path, release: Path, bytesearch_version: str) -> dict[str, Any]:
    repository = os.environ["INPUT_REPOSITORY"]
    tag = os.environ["INPUT_TAG"]
    mod = repository.split("/")[1]
    if not has_state(state):
        fail("there is no index release yet: a daily run is needed first")
    if read_json(release).get("tag_name") != tag:
        fail(f"the release of {repository} is not for tag {tag}")
    info = read_json(state / "gtnh-index.json")
    plan: dict[str, Any] = {
        "publish": True,
        "build": "incremental",
        "daily": info["daily"],
        "overrides": [{"mod": mod, "tag": tag}],
        "trigger": {"mode": "release", "repository": repository, "tag": tag},
    }
    artifact = next((a for a in read_json(state / "gtnh.metadata.json")["artifacts"] if a["name"] == mod), None)
    if artifact is None:
        plan["publish"] = False
        plan["reason"] = f"{mod} isn't in the indexed pack"
    elif tag.endswith("-pre"):
        plan["publish"] = False
        plan["reason"] = f"{tag} is a pre-release"
    elif not is_newer(tag, artifact["version"]):
        plan["publish"] = False
        plan["reason"] = f"{tag} isn't newer than the indexed version {artifact['version']} of {mod}"
    elif info.get("toolVersion") != bytesearch_version:
        # update-index refuses an index written by another ByteSearch version: rebuild from the daily instead.
        plan["build"] = "full"
        plan["overrides"] = [o for o in state_overrides(state) if o["mod"] != mod] + plan["overrides"]
    return plan


def carry_overrides(plan: dict[str, Any], base_metadata: Path) -> dict[str, Any]:
    """Keeps the overrides that are still newer than the mod's version in a freshly built base."""
    versions = {a["name"]: a["version"] for a in read_json(base_metadata)["artifacts"]}
    kept = []
    for override in plan["overrides"]:
        base_version = versions.get(override["mod"])
        if base_version is None:
            print(f"dropped {override['mod']} {override['tag']}: not in the daily")
        elif not is_newer(override["tag"], base_version):
            print(f"dropped {override['mod']} {override['tag']}: the daily has {base_version}")
        else:
            print(f"carried over {override['mod']} {override['tag']} (the daily has {base_version})")
            kept.append(override)
    plan["overrides"] = kept
    return plan


def pick_asset(release: Path) -> None:
    data = read_json(release)
    try:
        asset = main_asset(data)
    except ValueError as e:
        fail(str(e))
    if asset is None:
        fail(f"release {data.get('tag_name')} has no mod jar")
    print(f"{asset['id']}\t{sanitize_filename(asset['name'])}")


def index_json(info: Path, plan: dict[str, Any]) -> dict[str, Any]:
    return {**read_json(info), "daily": plan["daily"], "trigger": plan["trigger"]}


def release_notes(plan: dict[str, Any], metadata: Path) -> str:
    daily = plan["daily"]
    lines = [
        f"ByteSearch index of GTNH daily [{daily['tag']}]({DAILY_RELEASES}{daily['tag'].replace('+', '%2B')}) "
        f"([daily build #{daily['runNumber']}]({daily['runUrl']})).",
        "",
    ]
    overrides = [a for a in read_json(metadata)["artifacts"] if a.get("attributes", {}).get("override") == "true"]
    if overrides:
        lines.append("Newer mod releases:")
        lines += [f"- {a['name']} {a['version']}" for a in sorted(overrides, key=lambda a: a["name"].lower())]
    else:
        lines.append("No newer mod releases.")
    trigger = plan["trigger"]
    lines += ["", f"Built for {trigger['repository']} {trigger['tag']}." if trigger["mode"] == "release"
              else "Built for the daily."]
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("check-inputs", help="check the workflow inputs of the mode (INPUT_* variables)")
    command.add_argument("mode")
    command = commands.add_parser("plan-daily", help="plan a daily run")
    command.add_argument("--state", type=Path, required=True)
    command.add_argument("--out", type=Path, required=True)
    command = commands.add_parser("plan-release", help="plan a release run")
    command.add_argument("--state", type=Path, required=True)
    command.add_argument("--release", type=Path, required=True, help="the release as returned by the GitHub API")
    command.add_argument("--bytesearch-version", required=True)
    command.add_argument("--out", type=Path, required=True)
    command = commands.add_parser("carry-overrides", help="drop the overrides a new daily already has")
    command.add_argument("--plan", type=Path, required=True)
    command.add_argument("--base-metadata", type=Path, required=True)
    command = commands.add_parser("pick-asset", help="print the id and file name (as the pack stores it) of a release's mod jar")
    command.add_argument("release", type=Path)
    command = commands.add_parser("index-json", help="write gtnh-index.json: the info JSON plus the state")
    command.add_argument("--info", type=Path, required=True)
    command.add_argument("--plan", type=Path, required=True)
    command.add_argument("--out", type=Path, required=True)
    command = commands.add_parser("notes", help="print the release notes")
    command.add_argument("--plan", type=Path, required=True)
    command.add_argument("--metadata", type=Path, required=True)
    args = parser.parse_args()

    if args.command == "check-inputs":
        check_inputs(args.mode)
    elif args.command == "plan-daily":
        write_json(args.out, plan_daily(args.state))
    elif args.command == "plan-release":
        write_json(args.out, plan_release(args.state, args.release, args.bytesearch_version))
    elif args.command == "carry-overrides":
        write_json(args.plan, carry_overrides(read_json(args.plan), args.base_metadata))
    elif args.command == "pick-asset":
        pick_asset(args.release)
    elif args.command == "index-json":
        write_json(args.out, index_json(args.info, read_json(args.plan)))
    elif args.command == "notes":
        print(release_notes(read_json(args.plan), args.metadata), end="")


if __name__ == "__main__":
    main()
