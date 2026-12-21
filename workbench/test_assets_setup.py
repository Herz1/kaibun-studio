from __future__ import annotations

import json
import os
import sys
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import assets_setup  # noqa: E402
import core  # noqa: E402


def _make_fake_source(base: Path) -> dict[str, Path]:
    studio = base / "legacy-studio"
    lib = studio / "library"
    (lib / "backgrounds").mkdir(parents=True)
    (lib / "backgrounds" / "bg-office.jpg").write_bytes(b"fake-jpg")
    (lib / "backgrounds.json").write_text(
        json.dumps([{"id": "bg-office", "name": "事务所", "url": "/media/library/backgrounds/bg-office.jpg"}]),
        encoding="utf-8",
    )
    (lib / "spine" / "stand" / "1001").mkdir(parents=True)
    (lib / "spine" / "stand" / "1001" / "data.json").write_text("{}", encoding="utf-8")
    (lib / "spine" / "stand" / "1001" / "data.atlas").write_text("tex.png\n", encoding="utf-8")
    (lib / "spine" / "stand" / "1001" / "tex.png").write_bytes(b"fake-png")
    (lib / "sounds").mkdir(parents=True)
    (lib / "sounds" / "bgm01.mp3").write_bytes(b"fake-mp3")
    (lib / "sounds.json").write_text(
        json.dumps([{"id": "bgm01", "kind": "bgm", "url": "/media/library/sounds/bgm01.mp3"}]),
        encoding="utf-8",
    )
    ev = studio / "work" / "vendor" / "eventviewer"
    ev.mkdir(parents=True)
    (ev / "main.html").write_text("<html></html>", encoding="utf-8")

    eidolon = base / "fake-eidolon"
    (eidolon / "frontend/public/vendor/spine-3.6").mkdir(parents=True)
    (eidolon / "frontend/public/vendor/spine-3.6/spine-webgl.js").write_text("// spine", encoding="utf-8")
    (eidolon / "characters").mkdir(parents=True)
    (eidolon / "characters/characters.toml").write_text("characters = []\n", encoding="utf-8")
    return {"studio": studio, "library": lib, "eventviewer": ev, "eidolon": eidolon}


class AssetsSetupTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)
        self.wb = self.base / "workbench"
        self.wb.mkdir()
        (self.wb / "config.json").write_text((ROOT / "config.json").read_text("utf-8"), encoding="utf-8")
        (self.wb / "config.local.example.json").write_text(
            (ROOT / "config.local.example.json").read_text("utf-8"), encoding="utf-8"
        )
        (self.wb / "voices.local.example.json").write_text(
            (ROOT / "voices.local.example.json").read_text("utf-8"), encoding="utf-8"
        )
        self.src = _make_fake_source(self.base)

    def test_init_creates_skeleton_and_templates(self):
        result = assets_setup.init_workspace(self.wb, with_templates=True)
        self.assertTrue((self.wb / "library" / "backgrounds").is_dir())
        self.assertTrue((self.wb / "library" / "shared" / "inbox").is_dir())
        self.assertIn("config.local.json", result["createdFiles"])
        self.assertIn("voices.local.json", result["createdFiles"])
        # 二次执行幂等，不覆盖已有文件
        again = assets_setup.init_workspace(self.wb, with_templates=True)
        self.assertEqual(again["createdDirs"], [])
        self.assertEqual(again["createdFiles"], [])

    def test_bundled_defaults_are_local_and_non_destructive(self):
        import shutil
        shutil.copytree(ROOT.parent / "assets", self.base / "assets")
        lib = self.wb / "library"
        assets_setup.init_workspace(self.wb)
        entries = json.loads((lib / "silhouettes.json").read_text("utf-8"))
        self.assertEqual(set(entries), {"producer", "president", "nurse"})
        for entry in entries.values():
            self.assertTrue((lib / entry["url"].removeprefix("/media/library/")).is_file())
        self.assertEqual(len(list((lib / "acting-presets").glob("*.json"))), 5)
        target = lib / "acting-presets/mano.json"
        target.write_text("{}")
        self.assertEqual(assets_setup.init_workspace(self.wb)["createdFiles"], [])
        self.assertEqual(target.read_text(), "{}")

    def test_resolve_source_accepts_root_studio_and_library(self):
        repo_root = self.base / "repo-wrapper"
        (repo_root / "studio" / "library" / "backgrounds").mkdir(parents=True)
        resolved_root = assets_setup.resolve_source_paths(repo_root)
        self.assertEqual(resolved_root["library"], (repo_root / "studio" / "library").resolve())

        resolved_studio = assets_setup.resolve_source_paths(self.src["studio"])
        self.assertEqual(resolved_studio["library"], self.src["library"].resolve())
        self.assertEqual(resolved_studio["eventviewer"], self.src["eventviewer"].resolve())

        resolved_lib = assets_setup.resolve_source_paths(self.src["library"])
        self.assertEqual(resolved_lib["library"], self.src["library"].resolve())
        self.assertEqual(resolved_lib["eventviewer"], self.src["eventviewer"].resolve())

    def test_link_replaces_empty_dir_passes_contained_and_unlink_keeps_source(self):
        # 模拟 core.py 启动后创建的空 library/ 目录
        (self.wb / "library").mkdir()

        dry = assets_setup.link_assets(self.src["studio"], root=self.wb, eidolon=self.src["eidolon"], dry_run=True)
        self.assertEqual(dry["actions"][0]["action"], "dry-run:replace-empty-dir")
        self.assertFalse(assets_setup.is_link_or_junction(self.wb / "library"))

        res = assets_setup.link_assets(self.src["studio"], root=self.wb, eidolon=self.src["eidolon"])
        self.assertEqual(res["actions"][0]["action"], "replace-empty-dir")
        self.assertTrue(assets_setup.is_link_or_junction(self.wb / "library"))
        self.assertTrue(assets_setup.is_link_or_junction(self.wb / "work" / "vendor" / "eventviewer"))

        # 关键回归：core.contained() 必须允许访问软链/目录联接内的文件
        resolved_bg = core.contained(self.wb / "library", "backgrounds/bg-office.jpg")
        self.assertTrue(resolved_bg.is_file())
        resolved_ev = core.contained(self.wb / "work" / "vendor" / "eventviewer", "main.html")
        self.assertTrue(resolved_ev.is_file())

        report = assets_setup.inspect_assets(self.wb)
        self.assertEqual(report["library"]["mode"], "linked")
        self.assertEqual(report["library"]["backgroundFiles"], 1)
        self.assertEqual(report["library"]["spineLocalReady"], 1)
        self.assertEqual(report["library"]["soundFiles"], 1)
        self.assertTrue(report["eidolon"]["spineRuntimeReady"])
        self.assertTrue(report["eventviewer"]["ready"])
        self.assertTrue(report["readyForStage"])

        # 再次 link 同一路径应幂等 unchanged
        again = assets_setup.link_assets(self.src["studio"], root=self.wb)
        self.assertEqual(again["actions"][0]["action"], "unchanged")

        # 解除联接后，源目录文件必须 100% 完好无损
        unlinked = assets_setup.unlink_assets(self.wb)
        self.assertEqual(unlinked["results"][0]["action"], "unlinked")
        self.assertFalse((self.wb / "library").exists())
        self.assertTrue((self.src["library"] / "backgrounds" / "bg-office.jpg").is_file())
        self.assertTrue((self.src["eventviewer"] / "main.html").is_file())

    def test_link_refuses_non_empty_real_directory(self):
        real_lib = self.wb / "library"
        real_lib.mkdir()
        (real_lib / "keep.txt").write_text("user-data", encoding="utf-8")
        with self.assertRaises(FileExistsError):
            assets_setup.link_assets(self.src["studio"], root=self.wb, force=True)
        self.assertTrue((real_lib / "keep.txt").is_file())

    def test_cli_status_and_fetch_dry_run(self):
        buf = StringIO()
        with redirect_stdout(buf):
            code = assets_setup.main(["status", "--json"], root=self.wb)
        self.assertEqual(code, 0)
        parsed = json.loads(buf.getvalue())
        self.assertEqual(parsed["library"]["mode"], "missing")

        buf2 = StringIO()
        with redirect_stdout(buf2):
            code2 = assets_setup.main(["fetch", "--all-basic", "--dry-run"], root=self.wb)
        self.assertEqual(code2, 0)
        plan = json.loads(buf2.getvalue())
        self.assertTrue(plan["dryRun"])
        self.assertEqual([s["kind"] for s in plan["steps"]], ["backgrounds", "outfits", "sounds", "opentracks"])


if __name__ == "__main__":
    unittest.main()
