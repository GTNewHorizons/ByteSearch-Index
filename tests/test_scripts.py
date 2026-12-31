import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import index_state
from gtnh_rules import is_github, is_newer, legacy_version_key, main_asset, sanitize_filename

_spec = importlib.util.spec_from_file_location("make_metadata", Path(__file__).parent.parent / "make-metadata.py")
make_metadata = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(make_metadata)

MANIFEST = {
    "schema_version": 2,
    "version": "daily",
    "config": "2.10.0-nightly-2026-12-11",
    "mods": {
        "gtnhlib": {"version_tag": "0.6.39", "side": "BOTH"},
        "server-only": {"version_tag": "1.0", "side": "SERVER"},
        "lwjgl3ify": {"version_tag": "2.1", "side": "CLIENT_JAVA9"},
        "private-mod": {"version_tag": "1.0", "side": "BOTH"},
        "unknown": {"version_tag": "1.0", "side": "BOTH"},
        "baubles": {"version_tag": "1.0.1.10", "side": "BOTH"},
    },
}
CATALOG = {
    "gtnhlib": {"name": "GTNHLib", "legacy_section": "github_mods", "repo_url": "https://github.com/GTNewHorizons/GTNHLib",
                "versions": [{"version_tag": "0.6.39", "filename": "gtnhlib-0.6.39.jar", "origin": {"type": "github"}}]},
    "server-only": {"name": "ServerOnly", "legacy_section": "github_mods",
                    "versions": [{"version_tag": "1.0", "filename": "server.jar", "origin": {}}]},
    "lwjgl3ify": {"name": "Lwjgl3ify", "legacy_section": "github_mods",
                  "repo_url": "https://github.com/GTNewHorizons/lwjgl3ify",
                  "versions": [{"version_tag": "2.1", "filename": "lwjgl3ify-2.1.jar", "origin": {}}]},
    "private-mod": {"name": "PrivateMod", "legacy_section": "github_mods", "private": True,
                    "repo_url": "https://github.com/GTNewHorizons/PrivateMod",
                    "versions": [{"version_tag": "1.0", "filename": "private:1.0.jar", "origin": {}}]},
    "baubles": {"name": "Baubles", "legacy_section": "external_mods", "repo_url": "https://github.com/Azanor/Baubles",
                "versions": [{"version_tag": "1.0.1.10", "filename": "Baubles-1.0.1.10.jar",
                              "origin": {"type": "curseforge"}}]},
}


class RulesTest(unittest.TestCase):

    def test_versions_are_ordered_like_legacy_version(self):
        self.assertTrue(is_newer("5.09.55.99", "5.09.55.98"))
        self.assertTrue(is_newer("0.6.40", "0.6.9"))
        self.assertFalse(is_newer("0.6.40", "0.6.40"))
        self.assertEqual(legacy_version_key("1.0.0"), legacy_version_key("1.0"))
        self.assertTrue(is_newer("1.2.0", "1.2.0-dev"))
        self.assertTrue(is_newer("1.0", "1.0rc1"))
        self.assertTrue(is_newer("2.8.0", "2.8.0-pre"))
        self.assertTrue(is_newer("1.10", "1.9.9"))

    def test_main_asset_skips_secondary_jars(self):
        release = {"tag_name": "1.0", "assets": [
            {"id": 1, "name": "mod-1.0.jar"}, {"id": 2, "name": "mod-1.0-dev.jar"},
            {"id": 3, "name": "mod-1.0-sources.jar"}, {"id": 4, "name": "mod-1.0-api.jar"},
            {"id": 5, "name": "version.json"}, {"id": 6, "name": "mod-1.0-multimc.zip"},
            {"id": 7, "name": "mod-1.0-forgePatches.jar"}, {"id": 8, "name": "mod-1.0-dev-preshadow.jar"},
            {"id": 9, "name": "mod-1.0-predowngrade.jar"}, {"id": 10, "name": "mod-1.0-deobf.jar"},
            {"id": 11, "name": "mod-1.0-lib.jar"}, {"id": 12, "name": "mod-1.0-src.jar"}]}
        self.assertEqual(1, main_asset(release)["id"])
        self.assertIsNone(main_asset({"tag_name": "1.0", "assets": [{"id": 2, "name": "mod-1.0-dev.jar"}]}))

    def test_a_release_with_several_mod_jars_is_an_error(self):
        release = {"tag_name": "1.0", "assets": [{"id": 1, "name": "mod-1.0.jar"}, {"id": 2, "name": "other-1.0.jar"}]}
        with self.assertRaisesRegex(ValueError, "mod-1.0.jar, other-1.0.jar"):
            main_asset(release)

    def test_github_mods_are_recognized_like_the_assembler(self):
        tracking = {"type": "github", "repo": "GTNewHorizons/GTNHLib"}
        self.assertTrue(is_github({"legacy_section": "github_mods", "auto_update": None}))
        self.assertFalse(is_github({"legacy_section": "external_mods", "auto_update": tracking}))
        self.assertTrue(is_github({"auto_update": tracking}))
        self.assertFalse(is_github({"auto_update": None}))

    def test_main_asset_of_a_dev_tag_ignores_the_first_dev(self):
        release = {"tag_name": "1.0-dev", "assets": [
            {"id": 1, "name": "mod-1.0-dev.jar"}, {"id": 2, "name": "mod-1.0-dev-dev.jar"}]}
        self.assertEqual(1, main_asset(release)["id"])

    def test_file_names_are_sanitized_like_the_assembler(self):
        self.assertEqual("a_b_c.jar", sanitize_filename("a:b?c.jar"))


class MakeMetadataTest(unittest.TestCase):

    def metadata(self):
        return make_metadata.build_metadata(MANIFEST, CATALOG, "1234", "CLIENT_JAVA9")

    def test_daily_metadata(self):
        metadata = self.metadata()
        self.assertEqual("GTNH daily #1234", metadata["label"])
        self.assertEqual("2.10.0-nightly-2026-12-11", metadata["version"])
        artifacts = {a["name"]: a for a in metadata["artifacts"]}
        self.assertEqual({"GTNHLib", "Lwjgl3ify", "PrivateMod", "Baubles"}, set(artifacts))
        self.assertEqual("https://github.com/GTNewHorizons/GTNHLib/blob/0.6.39/src/main/java/{path}#L{line}",
                         artifacts["GTNHLib"]["sourceUrlTemplate"])
        self.assertNotIn("sourceUrlTemplate", artifacts["PrivateMod"])
        self.assertNotIn("sourceUrlTemplate", artifacts["Baubles"])
        self.assertEqual("private_1.0.jar", artifacts["PrivateMod"]["file"])
        self.assertEqual({"side": "BOTH", "source": "curseforge"}, artifacts["Baubles"]["attributes"])
        self.assertEqual([{"name": "unknown", "version": "1.0", "reason": "not in the catalog"}],
                         metadata["missing"])

    def write_catalog(self, schema_version=2):
        directory = Path(tempfile.mkdtemp())
        for folder in ("mods", "state", "versions"):
            (directory / folder).mkdir()
        index_state.write_json(directory / "format.json", {"schema_version": schema_version})
        index_state.write_json(directory / "mods" / "gtnhlib.json", {"name": "GTNHLib"})
        index_state.write_json(directory / "state" / "gtnhlib.json", {"private": True})
        versions = [{"version_tag": "0.6.38", "changelog": "a\u2028b"}, {"version_tag": "0.6.39"}]
        (directory / "versions" / "gtnhlib.jsonl").write_text(
            "".join(json.dumps(v, ensure_ascii=False) + "\n" for v in versions), encoding="utf-8")
        return directory, versions

    def test_catalog_entries_are_merged_from_their_files(self):
        directory, versions = self.write_catalog()
        self.assertEqual({"gtnhlib": {"name": "GTNHLib", "private": True, "versions": versions}},
                         make_metadata.load_catalog(directory, ["gtnhlib", "unknown"]))

    def test_other_schemas_are_an_error(self):
        directory, _ = self.write_catalog(schema_version=3)
        with self.assertRaisesRegex(ValueError, "unsupported schema 3"):
            make_metadata.load_catalog(directory, ["gtnhlib"])
        manifest = directory / "daily.json"
        index_state.write_json(manifest, {"version": "daily", "github_mods": {}})
        with self.assertRaisesRegex(ValueError, "unsupported schema None"):
            make_metadata.load_manifest(manifest)

    def test_overrides_replace_entries_and_are_counted_in_the_label(self):
        metadata = make_metadata.apply_overrides(self.metadata(), [("GTNHLib", "0.6.40", "gtnhlib-0.6.40.jar")])
        gtnhlib = next(a for a in metadata["artifacts"] if a["name"] == "GTNHLib")
        self.assertEqual("gtnhlib-0.6.40.jar", gtnhlib["file"])
        self.assertEqual("0.6.40", gtnhlib["version"])
        self.assertIn("/blob/0.6.40/", gtnhlib["sourceUrlTemplate"])
        self.assertEqual({"side": "BOTH", "source": "github", "override": "true"}, gtnhlib["attributes"])
        self.assertEqual("GTNH daily #1234 + 1 newer release", metadata["label"])

        metadata = make_metadata.apply_overrides(metadata, [("Lwjgl3ify", "2.2", "lwjgl3ify-2.2.jar"),
                                                            ("GTNHLib", "0.6.41", "gtnhlib-0.6.41.jar")])
        self.assertEqual("GTNH daily #1234 + 2 newer releases", metadata["label"])
        self.assertEqual(metadata, make_metadata.apply_overrides(metadata, []))

    def test_override_of_an_unknown_mod_is_an_error(self):
        with self.assertRaises(ValueError):
            make_metadata.apply_overrides(self.metadata(), [("Nope", "1.0", "nope.jar")])

    def test_override_arguments(self):
        self.assertEqual(("GTNHLib", "0.6.40", "a:b.jar"), make_metadata.parse_override("GTNHLib=0.6.40:a:b.jar"))
        with self.assertRaises(Exception):
            make_metadata.parse_override("GTNHLib:0.6.40")


class IndexStateTest(unittest.TestCase):

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.state = self.dir / "state"
        self.state.mkdir()
        metadata = make_metadata.apply_overrides(make_metadata.build_metadata(MANIFEST, CATALOG, "1234", "CLIENT_JAVA9"),
                                                 [("Lwjgl3ify", "2.2", "lwjgl3ify-2.2.jar")])
        index_state.write_json(self.state / "gtnh.metadata.json", metadata)
        self.daily = {"tag": "daily-2026-12-22+1234", "runNumber": 1234, "runId": 99,
                      "runUrl": index_state.DAXXL_RUNS + "99", "daxxlSha": "a" * 40}
        index_state.write_json(self.state / "gtnh-index.json", {"toolVersion": "0.4", "daily": self.daily})

    def plan_release(self, repository, tag, version="0.4"):
        release = self.dir / "release.json"
        index_state.write_json(release, {"tag_name": tag})
        with mock.patch.dict(os.environ, {"INPUT_REPOSITORY": repository, "INPUT_TAG": tag}):
            return index_state.plan_release(self.state, release, version)

    def test_a_newer_release_is_an_incremental_build(self):
        plan = self.plan_release("GTNewHorizons/GTNHLib", "0.6.40")
        self.assertTrue(plan["publish"])
        self.assertEqual("incremental", plan["build"])
        self.assertEqual([{"mod": "GTNHLib", "tag": "0.6.40"}], plan["overrides"])
        self.assertEqual(self.daily, plan["daily"])
        self.assertEqual({"mode": "release", "repository": "GTNewHorizons/GTNHLib", "tag": "0.6.40"}, plan["trigger"])

    def test_releases_that_change_nothing_are_not_published(self):
        for repository, tag in (("GTNewHorizons/NotInPack", "1.0"), ("GTNewHorizons/GTNHLib", "0.6.40-pre"),
                                ("GTNewHorizons/GTNHLib", "0.6.39"), ("GTNewHorizons/Lwjgl3ify", "2.2")):
            plan = self.plan_release(repository, tag)
            self.assertFalse(plan["publish"], tag)
            self.assertTrue(plan["reason"])

    def test_after_a_bytesearch_upgrade_a_release_is_a_full_build(self):
        plan = self.plan_release("GTNewHorizons/GTNHLib", "0.6.40", version="0.5")
        self.assertEqual("full", plan["build"])
        self.assertEqual([{"mod": "Lwjgl3ify", "tag": "2.2"}, {"mod": "GTNHLib", "tag": "0.6.40"}],
                         plan["overrides"])

    def test_a_release_run_needs_a_state(self):
        (self.state / "gtnh-index.json").unlink()
        with self.assertRaises(SystemExit):
            self.plan_release("GTNewHorizons/GTNHLib", "0.6.40")

    def daily_env(self, run_number):
        return {"INPUT_DAILY_TAG": f"daily-2026-12-23+{run_number}", "INPUT_DAILY_RUN_NUMBER": str(run_number),
                "INPUT_DAILY_RUN_ID": "100", "INPUT_DAXXL_SHA": "b" * 40}

    def test_a_daily_carries_over_the_overrides_it_doesnt_have(self):
        with mock.patch.dict(os.environ, self.daily_env(1235)):
            plan = index_state.plan_daily(self.state)
        self.assertTrue(plan["publish"])
        self.assertEqual(1235, plan["daily"]["runNumber"])
        self.assertEqual([{"mod": "Lwjgl3ify", "tag": "2.2"}], plan["overrides"])

        base = self.dir / "base.metadata.json"
        index_state.write_json(base, {"artifacts": [{"name": "Lwjgl3ify", "version": "2.1"}]})
        self.assertEqual([{"mod": "Lwjgl3ify", "tag": "2.2"}], index_state.carry_overrides(plan, base)["overrides"])
        index_state.write_json(base, {"artifacts": [{"name": "Lwjgl3ify", "version": "2.2"}]})
        self.assertEqual([], index_state.carry_overrides(plan, base)["overrides"])

    def test_an_older_daily_doesnt_replace_a_newer_one(self):
        with mock.patch.dict(os.environ, self.daily_env(1233)):
            self.assertFalse(index_state.plan_daily(self.state)["publish"])

    def test_inputs_are_checked(self):
        with mock.patch.dict(os.environ, {"INPUT_REPOSITORY": "GTNewHorizons/GTNHLib", "INPUT_TAG": "0.6.40"}):
            index_state.check_inputs("release")
        for repository, tag in (("Other/GTNHLib", "0.6.40"), ("GTNewHorizons/GTNHLib", "-x"),
                                ("GTNewHorizons/GTNHLib", "1.0; rm -rf /"), ("GTNewHorizons/..", "1.0")):
            with mock.patch.dict(os.environ, {"INPUT_REPOSITORY": repository, "INPUT_TAG": tag}):
                with self.assertRaises(SystemExit, msg=f"{repository} {tag}"):
                    index_state.check_inputs("release")
        with mock.patch.dict(os.environ, {**self.daily_env(1), "INPUT_DAXXL_SHA": "main"}):
            with self.assertRaises(SystemExit):
                index_state.check_inputs("daily")

    def test_index_json_and_notes(self):
        info = self.dir / "info.json"
        index_state.write_json(info, {"formatVersion": 1, "toolVersion": "0.4"})
        plan = self.plan_release("GTNewHorizons/GTNHLib", "0.6.40")
        self.assertEqual({"formatVersion": 1, "toolVersion": "0.4", "daily": self.daily, "trigger": plan["trigger"]},
                         index_state.index_json(info, plan))
        notes = index_state.release_notes(plan, self.state / "gtnh.metadata.json")
        self.assertIn("daily-2026-12-22%2B1234", notes)
        self.assertIn("- Lwjgl3ify 2.2", notes)
        self.assertIn("Built for GTNewHorizons/GTNHLib 0.6.40.", notes)


if __name__ == "__main__":
    unittest.main()
