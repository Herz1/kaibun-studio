# -*- coding: utf-8 -*-
"""Lore relationship, directed naming, spoiler and continuity regression tests."""
import json
import unittest
from kbs.lore.guard import DATA,database,check_scene,scene_context

class TestLore(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db=database()
    def check(self,phase="cometik",lines=None,claims=None,parts=None,**extras):
        x={"scene_id":"case","phase":phase,"dialogue":lines or [],
           "assertions":claims or [],"participants":parts or []}
        x.update(extras)
        return check_scene(x,self.db)
    def codes(self,r):
        return {x["code"] for x in r["issues"]}
    def test_whole_source_coverage(self):
        d=self.db
        self.assertEqual(len(d["roles"]),32)
        core=database(use_private=False)
        self.assertEqual(len(core["calls"]),141)
        self.assertEqual(core["source_scope"],"curated_public")
        if d["source_scope"]=="complete_private":
            self.assertEqual(len(d["calls"]),747)
        else:
            self.assertEqual(len(d["calls"]),len(core["calls"]))
        self.assertTrue(set(core["calls"]).issubset(d["calls"]))
        meta=json.loads((DATA/"callname_source_index.json").read_text(encoding="utf8"))
        self.assertEqual(meta["documented_directed_pairs"]+meta["undocumented_directed_pairs"],930)
    def test_twin_name_directions(self):
        lines=[{"speaker":"amana","target":"tenka","address_term":"甜花ちゃん","text":"甜花ちゃん！"},
               {"speaker":"tenka","target":"amana","address_term":"なーちゃん","text":"なーちゃん"}]
        r=self.check(lines=lines)
        self.assertEqual(r["status"],"PASS",r["issues"])
    def test_twin_reversal_blocks(self):
        r=self.check(claims=[{"subject":"amana","predicate":"older_twin_sister_of","object":"tenka"}])
        self.assertEqual(r["status"],"BLOCKED")
        self.assertIn("CANON_CONTRADICTION",self.codes(r))
    def test_noctchill_not_first_met_283(self):
        r=self.check(claims=[{"subject":"toru","predicate":"first_met_at_283","object":"madoka"}])
        self.assertEqual(r["status"],"BLOCKED")
    def test_winter_fuyu_public_private(self):
        r=self.check(lines=[{"speaker":"fuyuko","target":"asahi","address_term":"あんた",
                             "persona_mode":"unmasked","audience":["fans"],"text":"あんた"}])
        self.assertIn("FUYUKO_PUBLIC_UNMASKED",self.codes(r))
        self.assertNotIn("ADDRESS_UNATTESTED",self.codes(r))
    def test_staff_siblings_family_and_work(self):
        a=self.check(lines=[{"speaker":"nichika","target":"hazuki","address_term":"お姉ちゃん",
                             "context":"family","text":"お姉ちゃん！"}])
        b=self.check(lines=[{"speaker":"nichika","target":"hazuki","address_term":"七草さん",
                             "context":"work","text":"七草さん"}])
        c=self.check(lines=[{"speaker":"nichika","target":"hazuki","address_term":"七草さん",
                             "context":"family","text":"七草さん"}])
        self.assertNotIn("ADDRESS_UNATTESTED",self.codes(a))
        self.assertNotIn("WORK_FORM_OUTSIDE_WORK",self.codes(b))
        self.assertIn("WORK_FORM_OUTSIDE_WORK",self.codes(c))
    def test_toru_madoka_not_symmetric(self):
        a=self.db["calls"][("toru","madoka")]["forms"]
        b=self.db["calls"][("madoka","toru")]["forms"]
        self.assertEqual(a,["樋口","円香"])
        self.assertEqual(b,["浅倉","透"])
    def test_hinana_toru_semantics(self):
        self.assertIn("透先輩",self.db["calls"][("hinana","toru")]["forms"])
    def test_unknown_pairs_not_invented(self):
        r=self.check(lines=[{"speaker":"president","target":"fuyuko",
                             "text":"...","address_term":"黛"}])
        self.assertIn("CALLNAME_NOT_DOCUMENTED",self.codes(r))
        self.assertNotIn("CANON_CONTRADICTION",self.codes(r))
    def test_ruka_283_early_fails(self):
        r=self.check(phase="luca_rival",lines=[{"speaker":"luca","agency":"283",
                      "joined_283":True,"text":"私は283プロ所属"}])
        self.assertIn("LUCA_283_TOO_EARLY",self.codes(r))
    def test_cometik_early_fails(self):
        r=self.check(phase="luca_joined_283",
                     lines=[{"speaker":"luca","unit":"cometik","text":"私たちはCoMETIK"}])
        self.assertIn("COMETIK_PRE_DEBUT",self.codes(r))
    def test_fact_timeline_assertion(self):
        r=self.check(phase="luca_rival",claims=[{"subject":"luca",
                      "predicate":"unit_member_alongside","object":"hana"}])
        self.assertIn("CANON_FACT_PREMATURE",self.codes(r))
    def test_producer_not_tenjo(self):
        r=self.check(claims=[{"subject":"producer","predicate":"same_person_as",
                     "object":"president"}])
        self.assertIn("CANON_CONTRADICTION",self.codes(r))
    def test_ruka_father_unproven(self):
        r=self.check(claims=[{"subject":"president","predicate":"father_of","object":"luca"}])
        self.assertIn("CANON_CONTRADICTION",self.codes(r))
    def test_ruka_mother_is_confirmed(self):
        r=self.check(writer_spoiler_tier=2,claims=[{"subject":"luca",
                     "predicate":"daughter_of","object":"nami"}])
        self.assertEqual(r["status"],"PASS",r["issues"])
    def test_spoiler_prevent_reveal(self):
        s={"phase":"luca_rival","participants":["luca","president","nami","mikoto"],
           "writer_spoiler_tier":1,"dialogue":[]}
        d=scene_context(s,self.db)
        assert not any(f["predicate"]=="daughter_of" for f in d["canon_facts"])
        luca=next(x for x in d["profiles"] if x["id"]=="luca")
        self.assertNotIn("mother_id",luca["additional_canon"])
        president=next(x for x in d["profiles"] if x["id"]=="president")
        self.assertNotIn("八雲",president["profile_summary_zh"])
        s["writer_spoiler_tier"]=2
        visible=scene_context(s,self.db)
        self.assertTrue(any(f["predicate"]=="daughter_of" for f in visible["canon_facts"]))
    def test_creative_au_flag(self):
        r=self.check(claims=[{"subject":"amana","predicate":"older_twin_sister_of",
                   "object":"tenka","au_override":True}],alternate_universe_overrides=["older_twin_sister_of"])
        self.assertEqual(r["checks"]["errors"],0)
        self.assertIn("CANON_CONTRADICTION",self.codes(r))

