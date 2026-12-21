import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from film_kit import manifest, audio, assemble, split, compare


class KitTest(unittest.TestCase):
    def test_diagnostic(self):
        with TemporaryDirectory() as folder:
            path = Path(folder)/"film.toml"
            (Path(folder)/"file").touch()
            path.write_text('id="ok"\nscript={format="kbs",path="file"}\n[longLines]\nmode="bad"\n',
                            encoding="utf8")
            with self.assertRaisesRegex(ValueError, r"film.toml:4: longLines.mode"):
                manifest.load(path)
            path.write_text('id="x"\nscript={format="kbs",path="file"}\n[[scenes]]\n'
                            'id="s"\nrange=[1,2]\nbackground="missing"\n', encoding="utf8")
            with self.assertRaisesRegex(ValueError, r":6: scenes\[0\].background"):
                manifest.load(path)

    def test_numbered(self):
        row, = manifest.parse_markdown("* **007**\n  **七草（认真·抬头）**： えっ。\n  > 啊。\n",
                                       "numbered", {"七草":"nichika"})
        self.assertEqual((7,"s01-l007","nichika","认真·抬头","えっ。","啊。"), tuple(row.values()))
        row, = manifest.parse_markdown("P（困惑）：本当？ || 真的？", "kbs", {"P":"producer"})
        self.assertEqual((row["speaker"],row["translation"]), ("producer","真的？"))

    def test_cut_decay(self):
        rate = 24000
        t = np.arange(rate*2)/rate
        wave = np.sin(2*np.pi*440*t)*np.where(t < .2, 0, np.exp(-np.maximum(0,t-.8)*6))
        clip, start = audio.trimmed(wave, rate)
        end = start+len(clip)/rate
        self.assertTrue(.14 < start < .20)
        self.assertGreater(end, .8+np.log(10**1.5)/6+.11)
        self.assertLess(end, 1.55)

    def test_alignment(self):
        self.assertEqual(split.japanese("283だ。 ……はい！", ["つばさだ。","、はい！"]),
                         ["283だ。"," ……はい！"])
        self.assertEqual(split.chinese(["ああ。","いい。"],"甲。乙。"), (["甲。","乙。"],False))
        self.assertEqual(split.chinese(["ああ。","いい。"],"甲，乙。"), (["甲，","乙。"],True))
        self.assertEqual(split.chinese(["あ。","い。"],"甲乙丙丁"), (["甲乙","丙丁"],True))

    def test_split_cues(self):
        parts = ["え。","あ、","ね……","え！？","お。"]
        row = dict(id="l", speaker="a", audioVoiceCharacter="a", text="".join(parts),
                   translation="一，二，三，四，五。", preGap=1.9, postGap=2.1, activeCast=[{"character":"a"}],
                   cg=dict(url="cg", z0=1.,z1=1.05,fadeIn=.4,fadeOut=.5), review=True,
                   actingCues=[{"at":2.4,"intent":"waiting"},{"at":1.6,"intent":"bad"}])
        s = dict(lines=[row], soundCues=[dict(lineId="l")],
                 musicCues=[dict(lineId="l",anchor="speech-end")])
        def segment(line, role, part, old, start):
            line.update(audioDuration=1.,duration=1.+line["postGap"],audit={"passed":True})
            return start
        rec = SimpleNamespace(parts={"l":[dict(text=x) for x in parts]},segment=segment,
                              offsets={"l":[0,2,4,6,8]})
        report = dict(manual=[], splits=[], dropped=[], qa=[])
        seams = split.expand(dict(scenes=[s]),rec,manifest.GAPS,report)
        self.assertEqual(list(seams.values()), [.92,.56,.62,1.16])
        a,b,c,d,e = s["lines"]
        self.assertEqual((a["id"],e["id"]), ("l-a","l-e"))
        self.assertEqual((a["preGap"],b["preGap"],e["postGap"]), (1.9,0,2.1))
        self.assertEqual((s["soundCues"][0]["lineId"],s["musicCues"][0]["lineId"]), ("l-a","l-e"))
        self.assertEqual(b["captionCues"][0]["text"], b["translation"])
        self.assertEqual(b["actingCues"],[{"intent":"waiting","cue":0}])
        self.assertNotIn("review",a)
        self.assertNotIn("fadeIn",b["cg"])
        self.assertNotIn("fadeOut",a["cg"])
        self.assertEqual(a["cg"]["z1"], b["cg"]["z0"])
        self.assertEqual(len(report["dropped"]),1)
        self.assertEqual(len(report["manual"]),1)

    def test_protected(self):
        with TemporaryDirectory() as folder, patch.object(assemble.core,"PROJECTS",Path(folder)):
            target = Path(folder)/"test.json"
            target.write_text('{"id":"test"}')
            for replace in (False,True):
                with self.assertRaises(FileExistsError):
                    assemble.write_project(dict(id="test"),dict(gates={"breathing":0}),replace)
            self.assertEqual(target.read_text(),'{"id":"test"}')
            target.write_text(json.dumps(dict(id="test",film_kit=dict(generator="film_kit",id="test"))))
            self.assertEqual(assemble.guard("test",True),target)
            with self.assertRaises(ValueError):
                assemble.guard("../test")

    def test_layout(self):
        cast = assemble.layout(["producer","a","b","c"],{"a":"stand/1"},{},False)
        self.assertEqual([x["x"] for x in cast],[.138,.38,.62,.862])
        self.assertTrue(cast[-1]["silhouette"])
        self.assertEqual(cast[0]["outfit"],"stand/1")

    def test_join(self):
        y = np.ones(1000, dtype="float32")
        with patch.object(audio,"mono",return_value=(y,1000)):
            data, _, offsets = audio.join([dict(text=x) for x in ["甲。","乙、","丙。"]],[1,2,3])
        self.assertEqual(len(data),3750)
        self.assertEqual(offsets[-1][0],2.75)

    def test_comparison(self):
        a = {"envelope":[1], "audioPlayback":"cache","audio":"a","wordTimes":[{"end":1}]}
        b = {"audio":"b","wordTimes":[{"end":2}]}
        self.assertEqual([k for k,_,_ in compare.differences(a,b)],[("audio",),("wordTimes",0,"end")])

    def test_public_starter(self):
        import shutil
        import assets_setup
        import core
        from kbs.sb.markup import parse

        repo = core.ROOT.parent
        starter = repo / "templates/film-kit-starter"
        m = manifest.load(starter / "film.toml")
        rows = manifest.parse_script(m)
        captions = core.read_json(starter / "captions.example.json")
        sb = parse((starter / "script.kbs.txt").read_text("utf8"))
        self.assertEqual([len(scene["beats"]) for scene in sb["scenes"]], [8, 4])
        self.assertEqual(set(captions), {k for k, row in rows.items() if row["text"] != "……"})
        self.assertTrue(all(18 <= len(c["caption"]) <= 34 and c["cfgCaption"] <= 2 for c in captions.values()))
        with TemporaryDirectory() as folder:
            root = Path(folder) / "workbench"
            library = root / "library"
            shutil.copytree(repo / "assets", root.parent / "assets")
            shutil.copytree(core.ROOT / "web/assets/ui", root / "web/assets/ui")
            assets_setup.init_workspace(root)
            with patch.object(core, "LIBRARY", library), patch.dict(core.MOUNTS, library=library), \
                    patch.object(audio, "AUDIO", root):
                project, report = assemble.build(m, dry=True, storyboard=True)
                self.assertEqual(report["gates"]["timing"], "estimated")
                with self.assertRaises(ValueError):
                    assemble.write_project(project, report)
                with self.assertRaisesRegex(ValueError, "缺录音"):
                    assemble.build(m, dry=True)
                rate = 24000
                audio.sf.write(root / "demo.wav", .15*np.sin(np.arange(rate*3)*440*2*np.pi/rate), rate)
                m["audio"]["files"] = dict.fromkeys(captions, "demo.wav")
                project, report = assemble.build(m, dry=True)
                self.assertEqual(report["gates"]["breathing"], 0)
                self.assertNotIn("timing", report["gates"])
                self.assertEqual(project["scenes"][-1]["edSequence"]["duration"], 18)
                self.assertEqual([e["mode"] for s in project["scenes"] for e in s.get("itemEvents", [])],
                                 ["focus", "split", "cinematic_cg"])
                self.assertEqual(project["scenes"][3]["lines"][2]["cg"]["z1"],
                                 project["scenes"][3]["lines"][3]["cg"]["z0"])
                m["items"][1]["castX"] = .6
                with self.assertRaisesRegex(ValueError, "ITEM_CAST"):
                    assemble.build(m, dry=True)
