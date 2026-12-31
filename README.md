# ByteSearch-Index

Builds the [ByteSearch](https://github.com/GTNewHorizons/ByteSearch) index of the GT New Horizons pack and publishes it as
the latest release of this repository. The `linkage-check` job of the shared "Build and test" workflow
(GTNH-Actions-Workflows) downloads it to check that a pull request doesn't break other mods at runtime.

The published index is always **the latest successful daily build plus every mod release made since then** (the
*overrides*).

## Files

| File | Purpose |
| --- | --- |
| `.github/workflows/rebuild-index.yml` | The workflow that builds and publishes the index. |
| `make-metadata.py` | Writes the ByteSearch metadata file (mod names, versions, source links) of a daily from `daily.json` and DreamAssemblerXXL's `catalog/`, and applies overrides to one. |
| `index_state.py` | The workflow's planning steps: input checks, which overrides to apply, the jar of a release, `gtnh-index.json` and the release notes. |
| `gtnh_rules.py` | Rules copied from DreamAssemblerXXL (see [Copied rules](#copied-rules)). |
| `bytesearch-gtnh.json` | ByteSearch config: Forge's reflection helpers (`ReflectionHelper`, `ObfuscationReflectionHelper`). Published with each index and used by the PR checks. |
| `platform/` | Gradle project that builds the platform classes (Minecraft + Forge, see below). |
| `tests/` | Tests of the Python scripts: `python -m unittest discover -s tests`. |

The scripts need Python 3.10 or later and nothing else.

A change to `bytesearch-gtnh.json` reaches the PR checks with the next full build (the next daily, or a `daily` run
started by hand). `release` runs keep the config of the index they update, since its `reflectionApis` must match the
facts stored in that index.

## Releases

Each run that builds an index creates a new release tagged `index-<run number>-<run attempt>`, marked latest, with:

| Asset | Content |
| --- | --- |
| `gtnh.bsindex` | The index. |
| `gtnh-index.json` | ByteSearch's info JSON (`index-info --json`: `toolVersion`, `sha256`, `label`, `version`, ...) plus `daily` (tag, run number, run id and URL, DreamAssemblerXXL commit) and `trigger` (what started the run). |
| `gtnh.metadata.json` | The metadata of the indexed mods. Overrides have `attributes.override` = `"true"`. |
| `bytesearch-gtnh.json` | The config the index was built with. |

The latest release is also the **state** the next run starts from: no other storage is used. Older releases are deleted,
keeping the newest 5, so PR checks still downloading one don't break. A release is never re-created under the same tag.

To check a mod locally against the latest index:
```
gh release download -R GTNewHorizons/ByteSearch-Index -p 'gtnh.bsindex' -p 'bytesearch-gtnh.json'
java -jar bytesearch.jar check-linkage --index gtnh.bsindex --config bytesearch-gtnh.json --new build/libs/MyMod-1.2.3.jar
```

## Workflow

`rebuild-index.yml` is started with `workflow_dispatch` and runs one at a time (`concurrency: bytesearch-index`, every
queued run kept). It has two modes.

### `daily`: full build

Started by DreamAssemblerXXL's `daily-modpack-build.yml` at the end of its `upload` job, so only dailies that passed their
tests are indexed. Inputs: `daily_tag` (the `GTNH-Daily-Builds` release), `daily_run_number`, `daily_run_id` and
`daxxl_sha` (the commit the daily pushed, with its `daily.json` and `catalog/`).

1. Downloads the pinned ByteSearch jar (checking its SHA-256) and the state.
2. Builds or restores the platform classes.
3. Downloads the daily's Java 17-26 Prism zip and manifest zip, extracts the mods folder and lwjgl3ify's libraries (see
   [Libraries of lwjgl3ify](#libraries-of-lwjgl3ify)), and downloads DreamAssemblerXXL's `catalog/` at `daxxl_sha`.
4. `make-metadata.py --side CLIENT_JAVA9` (only the mods of that pack variant), then `bytesearch index`.
5. Carries over the overrides of the state that are still newer than the daily's version of their mod (releases made while
   the daily was built and tested), the same way as in `release` mode.
6. Publishes.

A daily older than the one of the state (queued runs can run in any order) isn't published.

### `release`: incremental build

Started by the shared `release-tags.yml` of GTNH-Actions-Workflows after a mod's GitHub release was created. Inputs:
`repository` (`GTNewHorizons/<mod>`) and `tag`.

1. Looks the release up with the GitHub API; the run fails if it doesn't exist. The mod name is the repository name.
2. Ends without publishing if the mod isn't in the indexed pack, the tag ends in `-pre`, or the tag isn't newer than the
   indexed version (the daily's or an earlier override). So the result doesn't depend on the order runs execute in, and a
   failed run can simply be re-run.
3. Downloads the mod jar of the release, adds it to the state's metadata as an override (`make-metadata.py --from ...
   --override <mod>=<tag>:<file>`), and replaces the mod in the state's index with `bytesearch update-index`.
4. Publishes.

A `release` run needs a state, so the first run must be a `daily` run. If the state was written by another ByteSearch
version than the pinned one, `update-index` would refuse it, so that run does a full build of the state's daily instead,
with the state's overrides and the new release.

To add a release that wasn't picked up (a failed `release-tags.yml`, a tag made outside it), run the workflow by hand in
`release` mode with its repository and tag.

### Settings

| Setting | Kind | Purpose |
| --- | --- | --- |
| `BYTESEARCH_VERSION` | repository variable | The ByteSearch release used, e.g. `0.4`. |
| `BYTESEARCH_SHA256` | repository variable | SHA-256 of `bytesearch-<version>-all.jar`. Update both together. |

The workflow needs no other credentials: GTNH-Daily-Builds, DreamAssemblerXXL and the mod repositories are public. Inputs
are only read through `env:` and checked against strict patterns before use, since anyone holding a dispatch token can
send them.

What the triggers need:
- **DreamAssemblerXXL**: its GitHub App (`DAILY_RELEASES_APP_CLIENT_ID` / `DAILY_RELEASES_APP_PRIVATE_KEY`) installed on
  this repository with **Actions: write**.
- **Mod releases**: the organization secret `BYTESEARCH_INDEX_DISPATCH_TOKEN`, a GitHub App token or fine-grained token
  with **Actions: write on ByteSearch-Index only**. It can start or cancel runs here and nothing else. Without it, the
  trigger step of `release-tags.yml` does nothing.

### Run time

A run takes about 30 s on average on GitHub-hosted runners.

## Platform classes

Release jars reference Minecraft with MCP class names and SRG member names (`func_12345_a`), and they call methods that Forge adds
to Minecraft classes (`Block.isLadder`, …). The platform therefore has to be Minecraft 1.7.10 **with Forge's patches applied, in SRG
names**. No published jar has that:

- the Forge universal jar contains its changes to Minecraft classes only as binary patches against Mojang's obfuscated (notch)
  classes, applied at load time, and its own classes also reference Minecraft by notch names;
- RetroFuturaGradle's `srg_merged_minecraft.jar` is SRG-named but unpatched, and `recompiled_minecraft-1.7.10.jar` is patched but
  MCP-named and recompiled from decompiled source.

`platform/build.gradle.kts` rebuilds what Forge does at runtime with RetroFuturaGradle (RFG) tasks:

1. `binaryPatchClientJar` / `binaryPatchServerJar`: apply the universal jar's `binpatch/client` and `binpatch/server` patches to
   Mojang's `client.jar` / `server.jar` (checksums are verified), and add every class of the universal jar.
2. `installBinaryPatchedVersion`: merge both sides (MCP's merge config).
3. `srgifyBinpatchedJar`: remap notch to SRG names and apply Forge's own access transformers (`fml_at.cfg`, `forge_at.cfg`), as Forge
   does at runtime.
4. `platformJars` (defined in `build.gradle.kts`): copies the result (`minecraft-1.7.10-forge-10.13.4.1614-srg.jar`) and Minecraft's
   and Forge's libraries (guava, netty, lwjgl 2, launchwrapper, …) into `build/platform/`.

Steps 1-3 need RFG `2.0.10` or later; earlier versions have broken versions of these tasks.

The workflow keeps the result in the Actions cache, keyed on a hash of `platform/`, so it is only rebuilt when that project
changes. Minecraft classes are never published.

To build the platform locally (Java 25 or later, RFG needs it): `gradle -p platform platformJars` with Gradle 9.4.

### Libraries of lwjgl3ify

The Java 17-26 pack runs with more libraries than Minecraft and Forge ship. They change with the lwjgl3ify version, so they
are taken from the daily's Prism zip in every full build and aren't part of the cached platform:

- `libraries/lwjgl3ify-<version>-forgePatches.jar`: RetroFuturaBootstrap (replaces launchwrapper), ASM 9, newer gson and Apache
  Commons, JAXB, Nashorn, ...
- the lwjgl 3 jars listed in `patches/org.lwjgl3.json`, downloaded from the URLs in that file (checksums are verified).

ByteSearch uses the first definition of a class, so the order is `forgePatches`, the platform classes, then lwjgl 3.

## Copied rules

These must behave exactly like DreamAssemblerXXL. If they change there, change them here too.

| Rule | Here | DreamAssemblerXXL |
| --- | --- | --- |
| Mods of a pack variant | `gtnh_rules.PACK_SIDES` | `daxxl.defs.Side.valid_mod_sides` |
| File names of mod jars in the pack | `gtnh_rules.sanitize_filename` | `daxxl.assembler.downloader.sanitize` |
| Which mods come from GitHub | `gtnh_rules.is_github` | `GTNHModInfo.is_github` in `daxxl/models/mod_info.py` |
| Version order | `gtnh_rules.legacy_version_key` | `LegacyVersion` (`packaging_legacy`) |
| The mod jar of a release | `gtnh_rules.main_asset` | `get_asset` in `daxxl/models/gtnh_version.py` |

## Limitations

- Only mods already in the daily get newer versions. A mod added to the pack after the daily, or a file the pack takes from
  a release in another way (such as `forgePatches` jars), only changes at the next daily.
- A release whose `release-tags.yml` failed before the trigger step, or a tag made outside that workflow, is missing until
  the next daily, unless the workflow is started by hand for it.
- Access transformers of mods aren't applied to the platform, so a mod that relies on its own access transformer to reach a
  private Minecraft member shows up as `ILLEGAL_ACCESS` in a whole-pack check (`--all`). PR checks compare the PR jar
  against the base version, so such findings are only reported when the PR adds new ones.
- lwjgl 2 and lwjgl 3 share class names (`org.lwjgl.opengl.GL11`, ...). The platform has both, but shared classes resolve to
  lwjgl 2, which most mods are compiled against. References to lwjgl 3-only members of those classes (mainly in lwjgl3ify
  and Angelica) show up as missing in a whole-pack check (`--all`).
