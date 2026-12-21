"""云端 TTS 契约测试。仅使用 CPU、临时文件和 mock。"""
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from io import StringIO
import ast
import base64
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Barrier, Lock
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, patch
import wave
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cloud_tts
import cloud_tts_mix as mix
import cloud_tts_qa
from threading import Event
from queue import Queue
import cloud_tts_backends as backends
import cloud_tts_quota as quota
import cloud_tts_worker as worker
import colab_slot_exec as slot
import kaggle_fast_upload as uploader

TEST_TMP = quota.WORK / "tmp"


def task(lid, role="mano", takes=1, chunks=1):
    return {"id": lid, "character": role, "voice": role, "adapter": None, "text": "こんにちは。",
            "chunks": ["こんにちは。"] * chunks, "takes": takes, "seed": 2026, "steps": 40,
            "caption": "", "cfgCaption": 1.8, "cfgSpeaker": 3.0, "durationScale": None,
            "refs": [], "no_ref": True}


def spec(*tasks):
    return {"version": 1, "project": "fake", "job_id": "job1", "shard_id": "s01", "tasks": list(tasks)}


def mock_sdk_types():
    return {"kagglesdk.blobs.types.blob_api_service": SimpleNamespace(
                ApiBlobType=SimpleNamespace(DATASET=1), ApiStartBlobUploadRequest=SimpleNamespace),
            "kagglesdk.datasets.types.dataset_api_service": SimpleNamespace(
                ApiGetDatasetMetadataRequest=SimpleNamespace, ApiCreateDatasetRequest=SimpleNamespace,
                ApiCreateDatasetVersionRequest=SimpleNamespace,
                ApiCreateDatasetVersionRequestBody=SimpleNamespace, ApiDatasetNewFile=SimpleNamespace)}


class FarmTest(unittest.TestCase):
    def setUp(self):
        TEST_TMP.mkdir(parents=True, exist_ok=True)
        self.directory = tempfile.TemporaryDirectory(prefix="cloud-tts-test-", dir=TEST_TMP)
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.now = datetime(2026, 12, 11, 12, tzinfo=timezone.utc)
        self.config = self.root / "accounts.fixture.json"
        self.secret = "secret-user@example.com"
        self.key = "secret-test-api-key"
        quota.atomic_json(self.config, {"accounts": [
            {"id": aid, "email": self.secret, "oauth_token": self.key,
             "colab": {"enabled": True, "config_path": str(self.root / aid / "sessions.json")},
             "kaggle": {"enabled": True, "config_dir": str(self.root / aid), "key": self.key}}
            for aid in quota.ACCOUNT_IDS]})
        self.accounts = quota.load_accounts(self.config)
        self.ready = {a.id: {"kaggle_key_ready": True, "colab_auth_ready": True} for a in self.accounts}
        self.ledger = self.root / "ledger.json"

    def row(self, backend, start, end, gpu_minutes, aid="g1"):
        return {"job_id": "history", "account_id": aid, "backend": backend,
                "started_at": start.isoformat(), "ended_at": end.isoformat(), "gpu_minutes": gpu_minutes,
                "lines_done": 1, "takes_done": 1, "avg_sec_per_take": 0, "status": "complete"}

    def result(self, directory, request, *, complete=True, max_takes=None):
        directory.mkdir(parents=True, exist_ok=True)
        quota.atomic_json(directory / "spec.json", request)
        take_records = {}
        candidates = list(worker.expected_outputs(request).items())
        for (lid, take), name in candidates[:max_takes]:
            with wave.open(str(directory / name), "wb") as output:
                output.setparams((1, 2, 48000, 0, "NONE", ""))
                output.writeframes(b"\x01\x00" * 4800)
            take_records[lid, take] = {"line_id": lid, "take": take, "filename": name,
                "sha256": worker.sha256_file(directory / name), "duration_sec": .1, "elapsed_sec": .2,
                "spec_sha256": worker.spec_hash(request)}
        worker.pack_result(directory, request, take_records, self.now.isoformat(), 12, completed=complete)
        return take_records

    def mix_fixture(self, n=8, batch=2, margin=0):
        tasks = [dict(task(str(i), "mano" if i % 2 else "luca"), scene=i//3+1) for i in range(n)]
        plan = mix.mix_plan(tasks, self.accounts, quota.empty_ledger(), self.ready, batch=batch, margin=margin)
        plan.update(project="fake", job_id="job1", quant="auto", dry_run=False)
        for i, shard in enumerate(plan["shards"], 1):
            shard["shard_id"] = f"s0{i}"
        return plan, tasks

    def test_mix_local_first_g1_reverse_and_split(self):
        plan, tasks = self.mix_fixture(12)
        self.assertEqual([s["account_id"] for s in plan["shards"]], [None, "g1", "g1"])
        self.assertEqual(cloud_tts.parser_for_cli().parse_args(["run","--project","x"]).backend, "mix")
        self.assertEqual(mix.duration("40m"), 2400)
        request = cloud_tts.task_spec(plan, plan["shards"][1], tasks)
        self.assertEqual(request["tasks"], tasks[::-1])
        units = worker.scheduled_units(request["tasks"], {}, 4, True)
        self.assertEqual(units[0]["items"][0][0]["id"], "11")
        race = mix.Dispatch(plan, tasks, set())
        self.assertEqual(race.next_local(0), ("0", 1))
        self.assertEqual([x["id"] for x in race.next_batch(0)], ["11", "10"])
        race.done.update([("0",1), ("1",1)])
        race.local = ("2", 1)
        race.kaggle_start = 3
        race.split()
        self.assertEqual(race.share, {"9","7","5","3"})
        race.done.update([("11",1),("10",1)])
        race.batch.clear()
        self.assertEqual([x["id"] for x in race.next_batch(4)], ["9","7"])
        race.local = None
        race.done.add(("2",1))
        self.assertEqual(race.next_local(4), ("4",1))
        race.local = None
        self.assertIsNone(race.next_local(80))
        self.assertTrue(race.meeting)

    def test_mix_kaggle_timeout_and_first_inference(self):
        plan, tasks = self.mix_fixture()
        request = cloud_tts.task_spec(plan, plan["shards"][1], tasks)
        now = [0]
        ctl = mix.Candidate("kaggle", 2400, Queue(), clock=lambda: now[0])
        calls = []
        def fake(_account, args, **kw):
            calls.append(args)
            if args[1] == "status":
                now[0] = 2400
                return 'g1/x has status "QUEUED"'
            return ""
        with patch.object(backends, "kaggle", side_effect=fake), self.assertRaises(quota.CloudError):
            backends.run_kaggle_shard(self.accounts[0], request, self.root / "s02", work=self.root,
                                      identity=("g1", ""), stats=backends.Stats(control=ctl))
        self.assertEqual(ctl.receipt()["wait_seconds"], 2400)
        self.assertEqual(ctl.reason, "排队超时")
        self.assertTrue(ctl.released)
        self.assertEqual(calls[-1][:2], ["kernels", "delete"])
        self.assertRegex(calls[-1][2], r"^g1/sc-tts-[a-f0-9]{18}-1$")
        ctl = mix.Candidate("kaggle", 2400, Queue(), clock=lambda: now[0])
        states = iter(['has status "RUNNING"', "loading", 'has status "RUNNING"',
                       "SC_INFERENCE_START\nSC_PROGRESS gpu=0 done=2/4", 'has status "COMPLETE"'])
        observed = []
        with patch.object(backends, "kaggle", side_effect=lambda *a,**k: next(states)), \
                patch.object(ctl, "pause", side_effect=lambda _: observed.append(ctl.start)):
            backends.poll_kernel(self.accounts[0], "g1/x", on_running=lambda: None, control=ctl)
        self.assertEqual(observed, [None,2400])
        self.assertEqual(ctl.counts, {"0":2})

    def test_mix_colab_deadline_releases_and_redacts(self):
        now = [0]
        ctl = mix.Candidate("colab", 2400, Queue(), clock=lambda: now[0])
        commands = []
        def fake(a, command, *args, **kw):
            commands.append(command)
            if command == "new":
                now[0] = 2400
                ctl.check()
        directory = self.root / "colab"
        with patch.object(backends,"colab",side_effect=fake), self.assertRaises(quota.CloudError):
            backends.run_colab_shard(self.accounts[0], dict(spec(task("a")), mix=True), directory,
                                     work=self.root, stats=backends.Stats(control=ctl))
        self.assertEqual(commands, ["stop","new","stop"])
        self.assertTrue(ctl.released)
        self.assertEqual(ctl.receipt()["wait_seconds"], 2400)
        row = quota.read_json(directory/"colab-stage.json")
        self.assertEqual((row["stage"],row["status"]), ("allocation","cancelled"))
        self.assertEqual(set(row), {"account","stage","status","at"})

    def test_mix_same_qa_and_gate(self):
        from speech_review import lora_audit
        import speech_qa_server as server
        import speech_qa_checks as checks
        self.assertIs(server.check_audio, checks.check_audio)
        self.assertIs(server.whisper_model, checks.whisper_model)
        qa = dict(passed=False, similarity=.85, transcript="はい", transcriptGate={"reasons":["short"]},
                  unexpectedVocalizations=[{"type":"trailing-hum"}])
        check = Mock(return_value=qa)
        row = dict(filename="a.wav", line_id="a")
        jobs = {"a":dict(task("a"), expected="はい。")}
        [(name, result)] = cloud_tts_qa.evaluate(jobs,[row],self.root,None,check)
        self.assertEqual(name, "a.wav")
        self.assertEqual(result, dict(lora_audit(qa,"local"),qaHost="kaggle"))
        self.assertEqual(check.call_args.args[1], dict(text="はい。",expectedReading="こんにちは。",numberKana=True))
        check.side_effect = RuntimeError()
        self.assertEqual(list(cloud_tts_qa.evaluate(jobs,[row],self.root,None,check)),[])
        self.assertFalse(mix.qa_allowed(True,4*1024**3-1))
        self.assertTrue(mix.qa_allowed(True,4*1024**3))
        self.assertTrue(mix.qa_allowed(False,0))

    def run_fixture(self, plan, tasks, local, remote, audit):
        job = self.root/"job"
        with patch.object(mix, "local_take", side_effect=local), \
                patch.object(mix, "local_audit", side_effect=audit), \
                patch.object(mix, "qa_allowed", side_effect=lambda busy: not busy), \
                patch.object(backends,"credential_readiness",return_value=self.ready["g1"]), \
                patch.object(cloud_tts,"run_one",side_effect=remote), redirect_stdout(StringIO()):
            status = mix.run_mix(plan,tasks,job,{"g1":self.accounts[0]}, {},{},self.root,None,False,root=self.root)
        return status, quota.read_json(job/"mix-summary.json"), quota.read_json(self.root/"work/fish-v10/fake-lora.json")

    @staticmethod
    def mock_wav(path):
        path.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(path),"wb") as wav:
            wav.setparams((1,2,48000,0,"NONE",""))
            wav.writeframes(b"\\x02\\x00"*4800)
        return path

    def test_mix_delivery_overlap_and_cpu_queue(self):
        plan, tasks = self.mix_fixture(4, margin=3)
        began, ready, release = Event(), Event(), Event()
        checked, made = [], []
        def local(t, take, refs, path):
            made.append(t["id"])
            began.set()
            if not release.wait(10):
                raise RuntimeError()
            return self.mock_wav(path)
        def remote(account, plan, shard, request, directory, *a, control, **kw):
            if shard["backend"] == "colab":
                raise RuntimeError()
            if not began.wait(10):
                raise RuntimeError()
            control.started()
            self.result(directory,request)
            rows = backends.verify_archive(directory/"out_shard.zip",request,directory/"verified")
            for row in rows["records"]:
                if row["line_id"] != "2":
                    row["audit"] = dict(qaHost="kaggle", passed=True, similarity=1., issues=[], transcript="ok")
            release.set()
            if not ready.wait(10):
                raise RuntimeError()
            return rows
        def audit(t, name):
            checked.append(t["id"])
            ready.set()
            return dict(qaHost="local",passed=True)
        status, summary, table = self.run_fixture(plan,tasks,local,remote,audit)
        self.assertEqual(status,0)
        self.assertEqual(made,["0"])
        self.assertEqual(checked,["0","2"])
        self.assertEqual(summary["duplicate_lines"],1)
        self.assertEqual(summary["cloud_qa"],3)
        self.assertEqual(summary["fallback"],1)
        self.assertEqual(table["0"]["audit"]["qaHost"],"local")
        self.assertTrue(table["0"]["file"].endswith("-t1.wav"))
        self.assertTrue(table["0"]["mixTakes"][1]["file"].endswith("-t2.wav"))
        store = mix.Arrivals(self.root,plan,tasks,False)
        self.assertEqual(len(store.done),4)
        self.assertFalse(store.pending)

    def test_mix_colab_two_batches_then_failure_recovers(self):
        plan, tasks = self.mix_fixture(9)
        release, began = Event(), Event()
        made, batches, checked = [], [], []
        def local(t,take,refs,path):
            began.set()
            if not release.wait(10):
                raise RuntimeError()
            made.append(t["id"])
            return self.mock_wav(path)
        def remote(account, plan, shard, request, directory, *a, control, **kw):
            if shard["backend"] == "kaggle":
                raise RuntimeError()
            try:
                began.wait(10)
                for n in range(3):
                    batch = control.request_batch()
                    control.started()
                    batches.append([t["id"] for t in batch["tasks"]])
                    if n == 2:
                        raise RuntimeError()
                    dest = directory/batch["shard_id"]
                    self.result(dest,batch)
                    result = backends.verify_archive(dest/"out_shard.zip",batch,dest/"verified")
                    control.deliver(dest/"verified",result)
                    table = quota.read_json(self.root/"work/fish-v10/fake-lora.json")
                    if table[batches[n][0]]["audit"]["passed"] is not None:
                        raise RuntimeError()
            finally:
                release.set()
        def audit(t,name):
            checked.append((len(made),t["id"]))
            return dict(qaHost="local",passed=True)
        status, summary, table = self.run_fixture(plan,tasks,local,remote,audit)
        self.assertEqual(status,0)
        self.assertEqual(batches,[["8","7"],["6","5"],["4","3"]])
        self.assertEqual(made,["0","1","2","3","4"])
        self.assertEqual(len(table),9)
        self.assertEqual(len(checked),9)
        self.assertTrue(all(n==5 for n,_ in checked))
        self.assertEqual(summary["candidates"]["colab"]["received"],4)

    def test_mix_interactive_vm_and_archive_roundtrip(self):
        plan, tasks = self.mix_fixture(5)
        target = self.root / "batches"
        request = cloud_tts.task_spec(plan, plan["shards"][2], tasks)
        claims = [dict(request, tasks=request["tasks"][i:i+2], shard_id=f"b{i}") for i in (0,2)]
        ctl = mix.Candidate("colab",2400,Queue())
        ctl.request_batch = Mock(side_effect=[*claims,None])
        ctl.deliver = Mock()
        stats = backends.Stats(control=ctl)
        seen, prepared = [], []
        def cli(account,op,*args,**opts):
            seen.append(op)
            code = opts.get("stdin","")
            if code:
                compile(code, "remote.py", "exec")
            if "colab_prepare" in code:
                prepared.append(code)
            if "sc_result =" in code:
                ctl.started()
            return {"SC_OK"}
        def receive(account,source,dest,remote):
            folder = dest.parent.parent
            batch = quota.read_json(folder/"spec.json")
            self.result(dest.parent,batch)
        with patch.object(backends,"colab",side_effect=cli), \
                patch.object(backends,"download_colab_archive",side_effect=receive):
            result = backends.run_colab_shard(self.accounts[0],request,target,
                work=self.root,stats=stats)
        self.assertEqual(len(result["records"]),4)
        self.assertEqual(len(prepared),1)
        self.assertEqual(seen.count("new"),1)
        self.assertNotIn("drivemount", seen)
        self.assertEqual(seen[-1],"stop")
        self.assertEqual(ctl.deliver.call_count,2)
        self.assertTrue(ctl.released)

    def test_mix_offline_end_to_end_both_expire(self):
        plan,tasks = self.mix_fixture(5)
        barrier = Barrier(3,timeout=15)
        clock = [0.]
        calls = []
        def local(t,take,refs,path):
            calls.append(t["id"])
            if len(calls)==1:
                barrier.wait()
                clock[0] = 2400
            return self.mock_wav(path)
        def fake_kaggle(a,args,**kw):
            if args[1] == "status":
                barrier.wait()
                clock[0] = 2400
                return 'has status "QUEUED"'
            return ""
        def fake_colab(a,command,*args,**kw):
            if command == "new":
                barrier.wait()
                clock[0] = 2400
                backends._colab_control.get().check()
        with patch.object(mix,"local_take",side_effect=local), \
                patch.object(mix,"local_audit",return_value={"passed":True,"qaHost":"local"}), \
                patch.object(mix,"qa_allowed",side_effect=lambda busy:not busy), \
                patch.object(backends,"credential_readiness",return_value=self.ready["g1"]), \
                patch.object(backends,"kaggle_identity",return_value=("g1","")), \
                patch.object(backends,"cache_receipt",side_effect=lambda w,b,a,pack=None:
                    {"identity":worker.spec_hash(backends.pack_slug("g1",pack))} if pack else {}), \
                patch.object(backends,"kaggle",side_effect=fake_kaggle), \
                patch.object(backends,"colab",side_effect=fake_colab), redirect_stdout(StringIO()) as output:
            rc = mix.run_mix(plan,tasks,self.root/"job",{"g1":self.accounts[0]}, {},{},self.root,None,False,
                             root=self.root,clock=lambda:clock[0])
        self.assertEqual(rc,0,output.getvalue())
        self.assertEqual(calls,["0","1","2","3","4"])
        self.assertIn("预计合成",output.getvalue())
        rows = quota.read_ledger(self.ledger)["runs"]
        self.assertEqual(sorted(r["status"] for r in rows),["cancelled","cancelled"])
        summary = quota.read_json(self.root/"job/mix-summary.json")
        for lane in summary["candidates"].values():
            self.assertTrue(lane["release_confirmed"])
            self.assertEqual(lane["wait_seconds"],2400)
            self.assertEqual(lane["reason"],"排队超时")

    def test_rolling_windows_and_reserve(self):
        data = quota.empty_ledger()
        day = timedelta(days=1)
        hour = timedelta(hours=1)
        data["runs"] += [
            self.row("kaggle", self.now - 7 * day - hour, self.now - 7 * day + hour, 120),
            self.row("kaggle", self.now - 8 * day, self.now - 8 * day + hour, 999),
            self.row("colab", self.now - day - hour, self.now - day + hour, 120),
            self.row("colab", self.now - day - 2 * hour, self.now - day - hour, 60),
        ]
        account = self.accounts[0]
        usage = quota.account_quota(account, data, self.ready["g1"], self.now)
        self.assertEqual(usage["kaggle"]["used_hours"], 1)
        self.assertEqual(usage["kaggle"]["available_hours"], 26)
        self.assertEqual(usage["colab"]["available_minutes"], 120)
        blocked = replace(account, kaggle=replace(account.kaggle, weekly_gpu_budget_hours=4))
        with patch.object(quota, "utcnow", return_value=self.now):
            plan = quota.plan_shards([task("l01", takes=40)], [blocked], data, self.ready, backend="kaggle")
            self.assertEqual(plan["shards"], [])
            fallback = quota.plan_shards([task("l01", takes=40)], [blocked], data, self.ready)
            self.assertEqual(fallback["shards"][0]["backend"], "colab")

    def test_cooldown_reservation_and_completion(self):
        a = self.accounts[0]
        quota.mark_cooldown(a.id, 12, path=self.ledger, now=self.now)
        shard = {"backend": "colab", "shard_id": "s01", "estimate": {"gpu_minutes": 15}}
        with self.assertRaises(quota.CloudError):
            quota.reserve_run(self.ledger, a, shard, "job1", now=self.now)
        quota.mark_cooldown(a.id, 0, path=self.ledger, now=self.now)
        row = quota.reserve_run(self.ledger, a, shard, "job1", now=self.now)
        with self.assertRaises(quota.CloudError):
            quota.reserve_run(self.ledger, a, shard, "job2", now=self.now)
        self.assertEqual(quota.reserve_run(self.ledger, a, shard, "job1", now=self.now), row)
        quota.finish_run(self.ledger, row, status="complete", gpu_minutes=7, records=[{"line_id": "l1"}],
                         synthesis_units=2, synthesis_seconds=8, ended_at=self.now + timedelta(minutes=7))
        self.assertEqual(quota.historical_rate(quota.read_ledger(self.ledger), "colab"), 4)

    def test_role_shards_balance_and_cached_upload(self):
        tasks = [task(f"l{i}", "mano" if i < 12 else "luca", takes=3) for i in range(24)]
        plan = quota.plan_shards(tasks, self.accounts, quota.empty_ledger(), self.ready, parallel=2,
                                 uploads={"mano": 324, "luca": 324},
                                 cache={("kaggle", "g1"): {"mano": 0, "luca": 0}})
        self.assertEqual(len(plan["shards"]), 2)
        self.assertEqual({tuple(s["characters"]) for s in plan["shards"]}, {("mano",), ("luca",)})
        self.assertEqual({s["estimate"]["takes"] for s in plan["shards"]}, {36})
        self.assertEqual(plan["shards"][0]["estimate"]["transfer_seconds"], 0)
        self.assertEqual(quota.plan_shards([tasks[0]], self.accounts, quota.empty_ledger(), self.ready)
                         ["shards"][0]["backend"], "local")

    def test_colab_keyring_isolation(self):
        fake_package = ModuleType("colab_cli")
        auth = fake_package.auth = ModuleType("colab_cli.auth")
        auth.KEYRING_SERVICE_NAME = "google-colab-cli"
        auth.KEYRING_USERNAME = "oauth_token"
        auth.LEGACY_TOKEN_PATH = "unscoped"
        accesses = []
        auth._get_token_from_keyring = lambda: accesses.append(
            (auth.KEYRING_SERVICE_NAME, auth.KEYRING_USERNAME)) or "fake"
        for aid in quota.ACCOUNT_IDS:
            with patch.dict(sys.modules, {"colab_cli": fake_package, "colab_cli.auth": auth}), \
                    patch.dict(os.environ, {"SC_COLAB_KEYRING_SLOT": f"oauth_token_{aid}"}), \
                    patch.object(sys, "argv", ["colab_slot_exec.py", "_sc_keyring_ready"]):
                self.assertEqual(slot.main(), 0)
        self.assertEqual(accesses, [("google-colab-cli", f"oauth_token_{aid}") for aid in quota.ACCOUNT_IDS])
        self.assertEqual(auth.LEGACY_TOKEN_PATH, "")

    def test_kaggle_child_env_and_username_fallback(self):
        stdout = "- username: fakeuser\n"
        completed = subprocess.CompletedProcess([], 0, stdout, self.secret + " " + self.key)
        with patch.dict(os.environ, {"KAGGLE_KEY": self.key, "KAGGLE_API_TOKEN": self.key,
                                     "KAGGLE_USERNAME": self.secret}), \
                patch.object(backends, "run_command", return_value=completed) as run:
            for account in self.accounts:
                self.assertEqual(backends.kaggle_identity(account), ("fakeuser", "fakeuser/sc-irodori-lora-bf16"))
                args, kwargs = run.call_args
                self.assertEqual(args[0][0], backends.KAGGLE_EXE)
                self.assertEqual(kwargs["env"]["KAGGLE_CONFIG_DIR"], str(account.kaggle.config_dir))
                for name in ("KAGGLE_KEY", "KAGGLE_API_TOKEN", "KAGGLE_USERNAME"):
                    self.assertNotIn(name, kwargs["env"])

    def test_kaggle_dry_run_embeds_spec_and_metadata(self):
        request = spec(task("a", "producer-nlow"), task("b", "luca"), task("c", "madoka"))
        account = self.accounts[0]
        receipt = backends.cache_receipt(self.root, "kaggle-base", account)
        quota.atomic_json(backends.cache_path(self.root, "kaggle-base", account.id),
                          {"host": receipt["host"], "slug": worker.BASE_SLUG})
        with patch.object(backends, "run_command") as run:
            backends.run_kaggle_shard(account, request, self.root / "shard", work=self.root, dry_run=True,
                                      packs=quota.task_packs(request["tasks"]))
            run.assert_not_called()
        m = quota.read_json(self.root / "shard/kernel-metadata.json")
        self.assertEqual(m["dataset_sources"], [f"g1/sc-irodori-lora-p{i}" for i in (1, 2, 3)])
        self.assertEqual(m["kernel_sources"], ["g1/sc-irodori-base-v4"])
        self.assertEqual(m["machine_shape"], "NvidiaTeslaT4")
        self.assertEqual(m["kernel_type"], "script")
        self.assertTrue(m["is_private"] and m["enable_gpu"] and m["enable_internet"])
        entry = (self.root / "shard/kernel.py").read_text(encoding="utf-8")
        node = next(n for n in ast.walk(ast.parse(entry)) if isinstance(n, ast.Call)
                    and isinstance(n.func, ast.Name) and n.func.id == "kaggle_main")
        decoded = json.loads(zlib.decompress(base64.b64decode(node.args[0].value)))
        self.assertEqual(decoded, request)

    def test_fixed_packs_and_unknown(self):
        expected = ("mano hiori meguru hazuki amai producer-nlow", "luca hana haruki fuyuko asahi",
                    "toru madoka koito hinana mei", "kogane mamimi sakuya yuika kiriko",
                    "kaho chiyoko juri rinze natsuha", "amana tenka chiyuki nichika mikoto")
        roles = [role for group in quota.LORA_PACKS.values() for role in group]
        self.assertEqual(len(roles), len(set(roles)))
        self.assertEqual(len(roles), 31)
        for i, group in enumerate(expected, 1):
            self.assertEqual(quota.LORA_PACKS[f"p{i}"], tuple(group.split()))
            for role in group.split():
                self.assertEqual(quota.lora_pack(role), f"p{i}")
        self.assertEqual(quota.lora_pack("new-voice"), "p7")
        self.assertEqual(quota.task_packs([dict(task("a", "new-voice"), adapter="new-voice-lora")]), ["p7"])

    def test_base_cli_dry_run_and_persist_only_after_completion(self):
        account = self.accounts[0]
        expected_slug = "fakeuser/sc-irodori-base-v4"
        cmd = ["--accounts-file", str(self.config), "--work-dir", str(self.root),
               "build-kaggle-base", "--account", "g1"]
        base_dir = self.root / "base-kernel/g1"
        receipt = backends.cache_path(self.root, "kaggle-base", "g1")
        with redirect_stdout(StringIO()), patch.object(backends, "kaggle") as cli:
            self.assertEqual(cloud_tts.main(cmd + ["--dry-run"]), 0)
        cli.assert_not_called()
        meta = quota.read_json(base_dir / "kernel-metadata.json")
        self.assertEqual(meta["id"], "g1/sc-irodori-base-v4")
        self.assertEqual(meta["kernel_type"], "script")
        self.assertIs(meta["enable_gpu"], False)
        self.assertIs(meta["is_private"], True)
        self.assertIs(meta["enable_internet"], True)
        self.assertFalse(receipt.exists())
        source = (base_dir / "build_base.py").read_text(encoding="utf-8")
        compile(source, "build_base.py", "exec")
        for repo in worker.BASE_FILES:
            self.assertIn(repo, source)

        def complete(_account, slug, **kwargs):
            self.assertEqual(slug, expected_slug)
            self.assertFalse(receipt.exists())
            return "COMPLETE"

        with patch.object(backends, "kaggle_identity", return_value=("fakeuser", "fakeuser/legacy")), \
                patch.object(backends, "kaggle") as cli, patch.object(backends, "poll_kernel", side_effect=complete):
            backends.build_kaggle_base(account, work=self.root)
            backends.build_kaggle_base(account, work=self.root)
        cli.assert_called_once_with(account, ["kernels", "push", "-p", base_dir], timeout=180)
        self.assertTrue(backends.base_ready(self.root, account, "fakeuser"))
        self.assertFalse(backends.base_ready(self.root, account, "different"))

    def test_plan_selects_only_required_packs_and_base(self):
        account = self.accounts[0]
        receipt = backends.cache_receipt(self.root, "kaggle-base", account)
        quota.atomic_json(backends.cache_path(self.root, "kaggle-base", account.id),
                          {"host": receipt["host"], "slug": worker.BASE_SLUG})
        fake_captions = self.root / "captions.json"
        quota.atomic_json(fake_captions, {})
        request = [task("a", "producer-nlow"), task("b", "luca"), task("c", "madoka")]
        cmd = ["--accounts-file", str(self.config), "--work-dir", str(self.root), "plan",
               "--project", "fake", "--captions", str(fake_captions), "--backend", "kaggle", "--accounts", "g1"]
        with redirect_stdout(StringIO()), patch.object(backends, "run_command") as cli, \
                patch.object(backends, "credential_readiness", return_value=self.ready["g1"]), \
                patch.object(cloud_tts, "voice_catalog"), patch.object(cloud_tts, "build_tasks", return_value=(request, {}, {})):
            self.assertEqual(cloud_tts.main(cmd), 0)
        cli.assert_not_called()
        shard, = quota.read_json(self.root / "plan.json")["shards"]
        self.assertEqual(shard["lora_packs"], ["p1", "p2", "p3"])
        self.assertEqual(shard["dataset_sources"], [f"g1/sc-irodori-lora-p{i}" for i in (1, 2, 3)])
        self.assertEqual(shard["kernel_sources"], ["g1/sc-irodori-base-v4"])
        self.assertEqual(shard["estimate"]["startup_seconds"], 30)

    def test_sync_reuses_match_and_keeps_receipts_per_pack(self):
        account = self.accounts[0]
        identity = ("fakeuser", "fakeuser/legacy")
        published = self.root / "publish.json"
        with patch.object(backends, "dataset_directory", return_value={"refs": []}) as stage, \
                patch.object(backends, "publish_dataset", return_value=published) as publish:
            options = {"work": self.root, "identity": identity}
            first = backends.sync_kaggle_loras(account, {}, {}, pack="p1", **options)
            repeat = backends.sync_kaggle_loras(account, {}, {}, pack="p1", **options)
            second = backends.sync_kaggle_loras(account, {}, {}, pack="p2", dtype="bf16", **options)
        self.assertEqual(first, repeat)
        self.assertEqual(stage.call_count, 2)
        self.assertEqual([call.args[2] for call in publish.call_args_list],
                         ["fakeuser/sc-irodori-lora-p1", "fakeuser/sc-irodori-lora-p2"])
        self.assertEqual([first["dtype"], second["dtype"]], ["int8", "bf16"])
        self.assertEqual(backends.cache_receipt(self.root, "kaggle", account, "p1"), first)
        self.assertEqual(backends.cache_receipt(self.root, "kaggle", account, "p2"), second)

    def test_worker_uses_offline_wheels_from_base(self):
        base = self.root / "base"
        wheels = base / "wheels"
        wheels.mkdir(parents=True)
        wheel = wheels / "irodori_tts-1.0.0-py3-none-any.whl"
        wheel.touch()
        quota.atomic_json(base / worker.BASE_MANIFEST, {"version": 1, "wheels": [wheel.name]})
        with patch.object(worker.subprocess, "run", return_value=SimpleNamespace(returncode=0)) as run:
            worker.bootstrap(self.root, base)
        run.assert_called_once()
        args, = run.call_args.args
        self.assertIn("--no-index", args)
        self.assertEqual(args[args.index("--find-links") + 1], str(wheels))
        self.assertIn(str(wheel), args)

    def test_dataset_stages_bf16_adapter_and_hashes(self):
        import torch
        from safetensors import safe_open
        from safetensors.torch import save_file

        source = self.root / "luca" / "lora"
        source.mkdir(parents=True)
        a = "base_model.model.blocks.0.mlp.lora_A.weight"
        b = "base_model.model.blocks.0.mlp.lora_B.weight"
        save_file({a: torch.ones((2, 3), device="cpu"), b: torch.ones((3, 2), device="cpu")},
                  str(source / "adapter_model.safetensors"))
        quota.atomic_json(source / "adapter_config.json", {"r": 2, "lora_alpha": 4})
        adapters = {"luca-lora": source}
        directory = self.root / "dataset"
        manifest = backends.dataset_directory(directory, "fakeuser/private-loras", adapters, {},
            cache_dir=self.root / "bf16", fingerprints=backends.adapter_fingerprints(adapters))
        model = directory / "adapter-luca-lora.safetensors"
        with safe_open(str(model), framework="pt", device="cpu") as converted:
            self.assertEqual(converted.get_tensor(a).dtype, torch.bfloat16)
            self.assertEqual(converted.get_tensor(b).dtype, torch.bfloat16)
        self.assertEqual(manifest["files"][model.name], worker.sha256_file(model))
        self.assertTrue(quota.read_json(directory / "dataset-metadata.json")["isPrivate"])

    def test_int8_staging_uses_half_size_and_worker_dequantizes(self):
        import torch
        from safetensors import safe_open
        from safetensors.torch import save_file

        source = self.root / "mano" / "lora"
        source.mkdir(parents=True)
        a = "base_model.model.projection.lora_A.weight"
        b = "base_model.model.projection.lora_B.weight"
        d = "base_model.model.duration_predictor.weight"
        bias = "base_model.model.duration_predictor.bias"
        generator = torch.Generator(device="cpu").manual_seed(12)
        original = {key: torch.randn(shape, generator=generator, device="cpu").to(torch.bfloat16)
                    for key, shape in ((a, (64, 512)), (b, (512, 64)), (d, (2, 128, 512)), (bias, (256,)))}
        model = source / "adapter_model.safetensors"
        save_file(original, str(model))
        quota.atomic_json(source / "adapter_config.json", {"r": 64, "lora_alpha": 64})
        adapters = {"mano-lora": source}
        directory, cache = self.root / "staging", self.root / "int8"
        backends.dataset_directory(directory, "fakeuser/pack", adapters, {}, cache_dir=cache, dtype="int8",
                                  pack="p1", fingerprints=backends.adapter_fingerprints(adapters))
        compressed = directory / "adapter-mano-lora.safetensors"
        self.assertLess(compressed.stat().st_size / model.stat().st_size, .52)
        self.assertTrue((cache / "mano/lora.safetensors").is_file())
        with safe_open(str(compressed), framework="pt", device="cpu") as f:
            self.assertEqual(f.metadata()["sc_lora_format"], worker.LORA_INT8)
            for key in (a, b, d):
                self.assertEqual(f.get_tensor(key).dtype, torch.int8)
                self.assertEqual(f.get_tensor(key + worker.SCALE_SUFFIX).dtype, torch.float16)
                expected = original[key].float()
                actual = worker.adapter_tensor(f, key, device="cpu", dtype=torch.float32)
                self.assertLess(((expected - actual).norm() / expected.norm()).item(), .01)
            self.assertTrue(torch.equal(original[bias], f.get_tensor(bias)))
            self.assertNotIn(bias + worker.SCALE_SUFFIX, f.keys())

    def test_fast_upload_four_workers_resumes_and_retries_from_gcs_offset(self):
        staging = self.root / "staging"
        staging.mkdir()
        state = self.root / "upload-state.json"
        chunk = 8 * uploader.MIB
        (staging / "a").write_bytes(b"a" * (chunk + 3))
        for name in "bcde":
            (staging / name).write_bytes(name.encode())
        quota.atomic_json(staging / "dataset-metadata.json", {"isPrivate": True})
        reused = "cached-upload-ticket-e"
        quota.atomic_json(state, {"identity": worker.spec_hash("fakeuser/pack"), "files": {
            "e": {"size": 1, "sha256": worker.sha256_file(staging / "e"), "token": reused,
                  "created": uploader.time.time()}}})
        barrier, lock = Barrier(4, timeout=5), Lock()
        seen, ranges = set(), []

        def start(request):
            self.assertEqual(request.type, 1)
            with lock:
                seen.add(request.name)
            barrier.wait()
            return SimpleNamespace(create_url=f"https://mock/{request.name}", token=f"ticket-{request.name}")

        def put(url, *, data, headers, timeout, allow_redirects):
            self.assertFalse(allow_redirects)
            self.assertEqual(int(headers["Content-Length"]), len(data))
            response = uploader.requests.Response()
            response.status_code = 200
            response.raw = Mock()
            if url.endswith("/a"):
                content_range = headers["Content-Range"]
                ranges.append(content_range)
                if len(ranges) == 1:
                    raise uploader.requests.Timeout("synthetic signed URL should stay private")
                if len(ranges) == 2:
                    response.status_code = 308
                    response.headers["Range"] = f"bytes=0-{chunk - 1}"
            return response

        with patch.dict(sys.modules, mock_sdk_types()), patch.object(uploader.time, "sleep"), \
                patch.object(uploader.requests, "Session") as session, redirect_stdout(StringIO()) as output:
            session.return_value.__enter__.return_value.put.side_effect = put
            factory = MagicMock()
            client = factory.return_value.__enter__.return_value
            client.blobs.blob_api_client.start_blob_upload.side_effect = start
            create = client.datasets.dataset_api_client.create_dataset
            create.return_value = SimpleNamespace(status="ok", error=None)
            uploader.upload(staging, "fakeuser/pack", "create", "note", state, client_factory=factory)
            uploader.upload(staging, "fakeuser/pack", "create", "note", state, client_factory=factory)
        self.assertEqual(seen, set("abcd"))
        self.assertEqual(ranges, [f"bytes 0-{chunk-1}/{chunk+3}", f"bytes */{chunk+3}",
                                  f"bytes {chunk}-{chunk+2}/{chunk+3}"])
        create.assert_called_once()
        request = create.call_args.args[0]
        self.assertTrue(request.is_private)
        self.assertEqual([f.token for f in request.files], ["ticket-a", "ticket-b", "ticket-c", "ticket-d", reused])
        self.assertIn("files 5/5", output.getvalue())
        self.assertNotIn(reused, output.getvalue())
        self.assertNotIn("token", state.read_text(encoding="utf-8"))

    def test_fast_upload_checkpoints_completed_files_and_replaces_expired_token(self):
        staging = self.root / "staging"
        staging.mkdir()
        state = self.root / "upload-state.json"
        for name in "ab":
            (staging / name).write_bytes(name.encode())
        factory = MagicMock()
        client = factory.return_value.__enter__.return_value
        opened = []

        def start(request):
            opened.append(request.name)
            return SimpleNamespace(create_url=f"https://mock/{request.name}", token=f"ticket-{len(opened)}")

        def put(url, **kwargs):
            response = uploader.requests.Response()
            response.status_code = 403 if url.endswith("/b") and opened.count("b") == 1 else 201
            response.raw = Mock()
            return response

        client.blobs.blob_api_client.start_blob_upload.side_effect = start
        client.datasets.dataset_api_client.get_dataset_metadata.return_value = SimpleNamespace(
            error_message="", info=SimpleNamespace(is_private=True))
        create = client.datasets.dataset_api_client.create_dataset_version
        create.side_effect = [SimpleNamespace(status="error", error="Expired upload token ticket-1"),
                              SimpleNamespace(status="ok", error=None)]
        with patch.dict(sys.modules, mock_sdk_types()), patch.object(uploader.requests, "Session") as session, \
                redirect_stdout(StringIO()):
            session.return_value.__enter__.return_value.put.side_effect = put
            with self.assertRaises(uploader.UploadError):
                uploader.upload(staging, "fakeuser/pack", "version", "note", state, workers=1, client_factory=factory)
            self.assertEqual(set(quota.read_json(state)["files"]), {"a"})
            uploader.upload(staging, "fakeuser/pack", "version", "note", state, workers=1, client_factory=factory)
        self.assertEqual(opened, ["a", "b", "b", "a"])
        self.assertEqual([f.token for f in create.call_args.args[0].body.files], ["ticket-4", "ticket-3"])
        self.assertEqual(create.call_args.args[0].body.version_notes, "note")

    def test_fast_upload_cli_redacts_sdk_error(self):
        captured = StringIO()
        with patch.object(uploader.logging, "disable"), \
                patch.object(uploader, "upload", side_effect=RuntimeError(self.secret + " " + self.key)), \
                redirect_stderr(captured):
            self.assertEqual(uploader.main(["--dir", str(self.root), "--state", str(self.root / "state.json"),
                                            "--slug", "fakeuser/pack", "--mode", "create"]), 1)
        self.assertNotIn(self.secret, captured.getvalue())
        self.assertNotIn(self.key, captured.getvalue())

    def test_colab_always_stops_after_allocation_failure(self):
        requested = []
        def colab(_account, command, *args, **kwargs):
            requested.append(command)
            if command == "drivemount":
                raise backends.CommandError("g1", "colab", command)
            return set()
        with patch.object(backends, "colab", side_effect=colab):
            with self.assertRaises(quota.CloudError):
                backends.run_colab_shard(self.accounts[0], spec(task("a")), self.root / "s01", work=self.root, drive=True)
        self.assertEqual(requested, ["stop", "new", "drivemount", "stop"])

    def direct_cli(self, backend, *options, data=None, clock=lambda: 0):
        source = self.root / "input.json"
        quota.atomic_json(source, {})
        argv = ["--accounts-file", str(self.config), "--work-dir", str(self.root), "run",
                "--project", "fake", "--script", str(source), "--backend", backend,
                "--accounts", "g1", "--queue-timeout", "2m", "--force", *options]
        capture = StringIO()
        with (redirect_stdout(capture), redirect_stderr(capture),
              patch.object(cloud_tts, "voice_catalog"),
              patch.object(cloud_tts, "build_tasks", return_value=data or ([task("a", "extra")], {}, {})),
              patch.object(backends, "credential_readiness", return_value=self.ready["g1"]),
              patch.object(backends, "kaggle_identity", return_value=("g1", "")),
              patch.object(cloud_tts, "Candidate", side_effect=lambda n, t: mix.Candidate(n, t, clock=clock)),
              patch.object(cloud_tts, "import_results", return_value=(0, 0))):
            status = cloud_tts.main(argv)
        return status, capture.getvalue()

    def test_colab_vm_only_selected_assets(self):
        import zipfile
        adapters = {"a1": self.root / "a1", "unused": self.root / "unused"}
        refs = {}
        for name in ("selected", "unused"):
            path = self.root / (name + ".wav")
            path.write_bytes(name.encode())
            cloud_tts.add_ref(path, refs, {})
        ref = next(iter(refs))
        row = dict(task("a"), adapter="a1", adapter_version=worker.spec_hash([1]), refs=[ref], no_ref=False)
        packed, scripts, commands = [], [], []
        def adapter(source, target, cache, dtype):
            self.assertEqual((source, dtype), (adapters["a1"], "int8"))
            target.with_suffix(".safetensors").write_bytes(b"int8")
            target.with_suffix(".json").write_bytes(b"{}")
        def archive(account, path, remote):
            with zipfile.ZipFile(path) as z:
                packed.extend(z.namelist())
        def cli(account, op, *args, **kwargs):
            commands.append(op)
            self.assertNotIn("extras", kwargs)
            code = kwargs.get("stdin", "")
            compile(code, "vm.py", "exec")
            scripts.append(code)
            return {"SC_OK"}
        def receive(account, source, dest, remote):
            self.assertRegex(source, r"^/content/sc-out/[a-f0-9]{24}/out_shard.zip$")
            self.result(dest.parent, quota.read_json(dest.parent.parent / "spec.json"))
        with (patch.dict(os.environ, SC_COLAB_DRIVE_CONSENT="unused"),
              patch.object(backends, "int8_upload_mb", return_value=65),
              patch.object(backends, "adapter_fingerprints", side_effect=lambda a: {k: [1] for k in a}),
              patch.object(backends, "cache_receipt", return_value={"adapters": {"a1": [1]}, "refs": [ref]}),
              patch.object(backends, "materialize_adapter", side_effect=adapter),
              patch.object(backends, "upload_colab_archive", side_effect=archive),
              patch.object(backends, "download_colab_archive", side_effect=receive),
              patch.object(backends, "colab", side_effect=cli)):
            self.assertNotIn("SC_COLAB_DRIVE_CONSENT", backends.colab_env(self.accounts[0]))
            status, out = self.direct_cli("colab", data=([row], adapters, refs))
        self.assertEqual(status, 0, out)
        self.assertIn("65.0 MB", out)
        self.assertNotIn("drivemount", commands)
        self.assertEqual(commands[-1], "stop")
        self.assertNotIn("/content/drive", "".join(scripts))
        self.assertIn("/content/sc-cache/lora-int8", "".join(scripts))
        self.assertCountEqual(packed, [ref, "adapters/a1/adapter_model.safetensors", "adapters/a1/adapter_config.json"])
        self.assertFalse(backends.cache_path(self.root, "colab", "g1").exists())

    def test_colab_drive_opt_in_and_consent_timeout(self):
        with (patch.object(backends, "run_command", return_value=subprocess.CompletedProcess([], 0, "", "")),
              patch.object(backends, "stream_colab", return_value=(1, ["SC_DRIVE_CONSENT_TIMEOUT"])) as stream,
              patch.object(backends, "mark_cooldown") as cooldown):
            status, out = self.direct_cli("colab", "--colab-drive")
        self.assertEqual(status, 1, out)
        self.assertIn("drive-consent-timeout", out)
        self.assertIn("drivemount", stream.call_args.args[1])
        self.assertIn("SC_COLAB_DRIVE_CONSENT", stream.call_args.kwargs["extras"])
        cooldown.assert_not_called()
        stage = quota.read_json(next(self.root.glob("jobs/*/*/colab-stage.json")))
        self.assertEqual(stage["status"], "drive-consent-timeout")

    def test_colab_allocation_only_cooldown(self):
        for op, text, expected in (("new", "SC_ALLOCATION_LIMITED", "allocation-limited"),
                                   ("new", "429", "failed"), ("exec", "SC_ALLOCATION_LIMITED", "failed"),
                                   ("exec", "cache-part-1429", "failed")):
            with (self.subTest(op=op, text=text),
                  patch.object(backends, "run_command", return_value=subprocess.CompletedProcess([], 1, "", text)),
                  self.assertRaises(backends.CommandError) as caught):
                backends.colab(self.accounts[0], op)
            self.assertEqual(caught.exception.kind, expected)
        def reject(account, op, *args, **kw):
            if op == "new":
                raise backends.CommandError("g1", "colab", op, "allocation-limited")
        with patch.object(backends, "colab", side_effect=reject), patch.object(backends, "mark_cooldown") as mark:
            status, out = self.direct_cli("colab")
        self.assertEqual(status, 1, out)
        self.assertIn("allocation-limited", out)
        mark.assert_called_once_with("g1", self.accounts[0].colab.cooldown_hours, path=self.ledger)

    def test_cache_failure_after_allocation_never_marks_cooldown(self):
        def cli(account, op, *args, **kwargs):
            if "SC_MISSING" in kwargs.get("stdin", ""):
                raise backends.CommandError("g1", "colab", "exec")
            return {"SC_OK"}
        control = mix.Candidate("colab", 60, Queue())
        with (patch.object(backends, "colab", side_effect=cli),
              patch.object(backends, "mark_cooldown") as cooldown,
              self.assertRaises(backends.CommandError) as caught):
            backends.run_colab_shard(self.accounts[0], dict(spec(task("a")), mix=True), self.root / "cache-fail",
                                     work=self.root, stats=backends.Stats(control=control), drive=True)
        self.assertEqual(caught.exception.reason, "cache-failed")
        self.assertTrue(control.released)
        cooldown.assert_not_called()

    def test_direct_colab_first_inference_ends_queue_deadline(self):
        now = [0]
        def cli(account, op, *args, **kw):
            if "SC_INFERENCE_START" in kw.get("stdin", ""):
                backends._colab_control.get().started()
                now[0] = 600
            return {"SC_OK"}
        def receive(account, source, dest, remote):
            self.result(dest.parent, quota.read_json(dest.parent.parent / "spec.json"))
        with (patch.object(backends, "colab", side_effect=cli),
              patch.object(backends, "download_colab_archive", side_effect=receive)):
            status, out = self.direct_cli("colab", clock=lambda: now[0])
        self.assertEqual(now[0], 600)
        self.assertEqual(status, 0, out)
        self.assertEqual(quota.read_ledger(self.ledger)["runs"][0]["status"], "complete")

    def test_direct_colab_timeout_stops_vm(self):
        now = [0]
        def cli(account, op, *args, **kwargs):
            if op == "new":
                now[0] = 120
        with patch.object(backends, "colab", side_effect=cli) as commands:
            status, out = self.direct_cli("colab", clock=lambda: now[0])
        self.assertEqual(status, 1, out)
        self.assertIn("排队超时", out)
        self.assertEqual([c.args[1] for c in commands.call_args_list], ["stop", "new", "stop"])
        ledger = quota.read_ledger(self.ledger)
        self.assertEqual(ledger["cooldowns"], {})
        self.assertEqual(ledger["runs"][0]["status"], "cancelled")

    def test_direct_kaggle_timeout_withdraws_own_kernel(self):
        now, calls = [0], []
        def cli(account, args, **kw):
            calls.append(args)
            if args[1] == "status":
                now[0] = 120
                return 'has status "QUEUED"'
            return ""
        with patch.object(backends, "kaggle", side_effect=cli):
            status, out = self.direct_cli("kaggle", clock=lambda: now[0])
        self.assertEqual(status, 1, out)
        self.assertIn("排队超时 (queue-timeout) · 已撤回", out)
        row, = quota.read_ledger(self.ledger)["runs"]
        self.assertEqual((row["status"], row["gpu_minutes"]), ("cancelled", 0))
        self.assertNotIn("reserved_until", row)
        slug = "g1/sc-tts-" + worker.spec_hash([row["job_id"], row["shard_id"]])[:18] + "-1"
        self.assertEqual([args[1] for args in calls], ["push", "status", "delete"])
        self.assertEqual(calls[-1], ["kernels", "delete", slug, "--yes"])
        folder = Path(calls[0][3])
        self.assertIn("MIX_EXPIRES = ", (folder / "kernel.py").read_text(encoding="utf8"))
        self.assertEqual(quota.read_json(folder / "kaggle-run.json")["reason"], "queue-timeout")

    def test_kaggle_timeout_does_not_delete_unrelated_kernel(self):
        now = [0]
        def cli(account, args, **kw):
            if args[1] == "status":
                now[0] = 120
                return 'has status "QUEUED"'
            return ""
        with (patch.object(backends, "kaggle", side_effect=cli) as commands,
              patch.object(backends, "write_kernel", return_value=("g1/unrelated", "T4"))):
            status, out = self.direct_cli("kaggle", clock=lambda: now[0])
        self.assertEqual(status, 1, out)
        self.assertIn("释放未确认", out)
        self.assertEqual([c.args[1][1] for c in commands.call_args_list], ["push", "status"])

    def test_colab_archive_transfers_in_order(self):
        account = self.accounts[0]
        original = self.root / "batch.zip"
        original.write_bytes(b"0123456789abcdef")
        uploaded = {}

        def colab(_account, command, *args, **kwargs):
            if command == "upload":
                uploaded[args[1]] = Path(args[0]).read_bytes()
            if command == "download":
                part = int(args[0].split("part")[-1])
                Path(args[1]).write_bytes(uploaded[f"content/test/batch.zip.part{part}"])
            return {"SC_PARTS 3", "SC_OK"}

        with patch.object(backends, "COLAB_PART_BYTES", 6), patch.object(backends, "colab", side_effect=colab):
            backends.upload_colab_archive(account, original, "/content/test/batch.zip")
            copy = self.root / "copy.zip"
            backends.download_colab_archive(account, "/content/test/batch.zip", copy, "/content/test")
        self.assertEqual(list(map(len, uploaded.values())), [6, 6, 4])
        self.assertEqual(copy.read_bytes(), original.read_bytes())

    def test_kaggle_push_poll_pull_and_checksum(self):
        request = spec(task("a"))
        account = replace(self.accounts[0], kaggle=replace(self.accounts[0].kaggle, username="fakeuser"))
        commands = []
        def fake_kaggle(_account, args, **kwargs):
            commands.append(tuple(args[:2]))
            if tuple(args[:2]) == ("kernels", "status"):
                return 'fakeuser/kernel has status "KernelWorkerStatus.COMPLETE"'
            if tuple(args[:2]) == ("kernels", "output"):
                self.result(Path(args[4]), request)
            return ""
        stats = backends.Stats()
        with patch.object(backends, "kaggle", side_effect=fake_kaggle):
            manifest = backends.run_kaggle_shard(account, request, self.root / "s01", work=self.root, stats=stats)
        self.assertTrue(manifest["completed"])
        self.assertEqual(commands, [("kernels", "push"), ("kernels", "status"), ("kernels", "output")])
        self.assertAlmostEqual(stats.gpu_minutes, .2)

    def test_kaggle_resume_attaches_previous_partial(self):
        request = spec(task("a", takes=2))
        account = replace(self.accounts[0], kaggle=replace(self.accounts[0].kaggle, username="fakeuser"))
        directory = self.root / "s01"
        pushes = []

        def fake_kaggle(_account, args, **kwargs):
            if tuple(args[:2]) == ("kernels", "push"):
                pushes.append(quota.read_json(Path(args[3]) / "kernel-metadata.json"))
            if tuple(args[:2]) == ("kernels", "status"):
                return 'fakeuser/kernel has status "COMPLETE"'
            if tuple(args[:2]) == ("kernels", "output"):
                final = len(pushes) == 2
                self.result(Path(args[4]), request, complete=final, max_takes=None if final else 1)
            return ""

        with patch.object(backends, "kaggle", side_effect=fake_kaggle):
            with self.assertRaises(backends.CommandError):
                backends.run_kaggle_shard(account, request, directory, work=self.root)
            self.assertEqual(quota.read_json(directory / "kaggle-run.json")["status"], "partial")
            result = backends.run_kaggle_shard(account, request, directory, work=self.root)
        self.assertEqual(len(result["records"]), 2)
        self.assertEqual(pushes[1]["kernel_sources"], [pushes[0]["id"]])
        self.assertNotEqual(pushes[1]["id"], pushes[0]["id"])

    def test_worker_cpu_and_one_role_dual_gpu(self):
        with redirect_stdout(StringIO()):
            worker.self_test()
        groups = worker.split_devices([task(f"l{i}") for i in range(10)], 2)
        self.assertEqual(list(map(len, groups)), [5, 5])

    def test_import_preserves_approved_and_rejects_corrupt_zip(self):
        request = spec(task("a", takes=2), task("b"))
        shard = self.root / "job1" / "s01"
        records = self.result(shard, request)
        result = cloud_tts.result_path(self.root, "fake")
        existing = {"file": "approved.wav", "text": "local", "audit": {"passed": True}}
        quota.atomic_json(result, {"b": existing})
        merged = cloud_tts.import_results(shard.parent, "fake", root=self.root)
        self.assertEqual(merged, (1, 1))
        written = quota.read_json(result)
        self.assertEqual(written["b"], existing)
        self.assertIsNone(written["a"]["audit"]["passed"])
        self.assertEqual(set(written["a"]["request"]), {"voice", "caption", "cfgCaption"})
        for take in (1, 2):
            file = self.root / "work/audio" / records["a", take]["filename"]
            self.assertEqual(worker.sha256_file(file), records["a", take]["sha256"])
        self.assertEqual(cloud_tts.import_results(shard.parent, "fake", root=self.root, force=True), (2, 0))
        archive = shard / "out_shard.zip"
        archive.write_bytes(archive.read_bytes() + b"corrupt")
        before = result.read_bytes()
        with self.assertRaises(quota.CloudError):
            cloud_tts.import_results(shard.parent, "fake", root=self.root, force=True)
        self.assertEqual(result.read_bytes(), before)

    def test_privacy_through_cli_and_artifacts(self):
        captured = StringIO()
        cmd = ["--accounts-file", str(self.config), "--work-dir", str(self.root)]
        fake_captions = self.root / "fake.json"
        quota.atomic_json(fake_captions, {})
        source = ["--project", "fake", "--captions", str(fake_captions)]
        bad = subprocess.CompletedProcess([], 1, self.secret, self.key)
        with redirect_stdout(captured), redirect_stderr(captured), \
                patch.object(backends, "run_command", return_value=bad), \
                patch.object(cloud_tts, "voice_catalog"), \
                patch.object(cloud_tts, "build_tasks", return_value=([task("a")], {}, {})):
            self.assertEqual(cloud_tts.main(cmd + ["quota"]), 0)
            self.assertEqual(cloud_tts.main(cmd + ["mark-cooldown", "--account", "g1", "--hours", "12"]), 0)
            self.assertEqual(cloud_tts.main(cmd + ["plan", *source]), 0)
            self.assertEqual(cloud_tts.main(cmd + ["run", *source, "--backend", "kaggle", "--dry-run"]), 0)
        material = captured.getvalue()
        for path in [self.ledger, self.root / "plan.json", *(self.root / "jobs").rglob("*.json"),
                     *(self.root / "jobs").rglob("*.py")]:
            material += path.read_text(encoding="utf-8")
        self.assertNotIn(self.secret, material)
        self.assertNotIn(self.key, material)

    def test_t4_utilization_balance_selective_quant_batch_and_report(self):
        import torch
        # 1) 3 角色各 2 句（原按角色分桶为 4 vs 2）应自动打平为 3 vs 3；单角色 2 句也走双卡
        mixed = [task("m1", role="mano"), task("m2", role="mano"),
                 task("l1", role="luca"), task("l2", role="luca"),
                 task("p1", role="p"), task("p2", role="p")]
        self.assertEqual(sorted(map(len, worker.split_devices(mixed, 2))), [3, 3])
        self.assertEqual(sorted(map(len, worker.split_devices([task("a1"), task("a2")], 2))), [1, 1])

        # 2) selective quantization：T4 auto 超预算时优先只量化 pretrained_text_backbone，保住 blocks 非量化
        class ToyModel(torch.nn.Module):
            def __init__(self):
                super().__init__()
                self.pretrained_text_backbone = torch.nn.Linear(1024, 1024, bias=False)
                self.blocks = torch.nn.Linear(1024, 1024, bias=False)
        toy = ToyModel()
        tensors = toy.state_dict()
        # 全 FP32 = 8 MiB；只量化 backbone 后 = 1 MiB + 4 MiB + 4 KiB ≈ 5.004 MiB
        quantized, est = worker.select_quantized_layers(toy, tensors, torch.float32, "auto", budget=6 * (1 << 20))
        self.assertEqual(quantized, {"pretrained_text_backbone.weight"})
        self.assertLessEqual(est, 6 * (1 << 20))

        # 3) NaN 守卫：首调抛异常或非有限值时自动切回 fp32 且后续保持正常
        class DummyDiT:
            def __init__(self):
                self.calls = 0
            def forward_with_encoded_conditions(self, x_t, context_kv_cache=None):
                self.calls += 1
                if self.calls == 1:
                    return torch.full_like(x_t, float("nan"))
                return x_t + 1.0
        dit = DummyDiT()
        guard = worker.install_dit_fp16_guard(dit, torch.device("cpu"))
        out = dit.forward_with_encoded_conditions(torch.zeros(2, 4, dtype=torch.float32))
        self.assertFalse(guard["enabled"])
        self.assertEqual(guard["fallbacks"], 1)
        self.assertTrue(torch.allclose(out, torch.ones(2, 4)))

        # 4) 多候选批处理：num_candidates=2 + decode_mode="batch"
        seen_reqs = []
        class FakeRuntime:
            def synthesize(self, req):
                seen_reqs.append(req)
                wavs = [torch.sin(torch.linspace(0, 10, 4800)) * 0.3 for _ in range(req["num_candidates"])]
                return SimpleNamespace(audio=wavs[0], audios=wavs, sample_rate=48000)
        wavs = worker.synthesize_batch(FakeRuntime(), lambda **kw: kw, task("b1", takes=2), [1, 2], [])
        self.assertEqual(len(wavs), 2)
        self.assertEqual(seen_reqs[0]["num_candidates"], 2)
        self.assertEqual(seen_reqs[0]["decode_mode"], "batch")

        # 5) 运行汇报卡含进度、GPU 显存/算力利用率与本周剩余额度，且零隐私泄漏
        buf = StringIO()
        plan = {"project": "demo", "shards": [{"shard_id": "s01", "account_id": "g1", "backend": "kaggle",
                                               "estimate": {"takes": 6}}]}
        manifests = {"s01": {"run_seconds": 180.0, "stage_nvme_seconds": 75.0,
                             "records": [{"line_id": f"l{i}", "take": 1} for i in range(6)],
                             "gpu_stats": [{"gpu": 0, "name": "Tesla T4", "mode": "selective-int8+torch.float32+dit-fp16tc",
                                            "peak_vram_gib": 11.4, "total_vram_gib": 14.56, "peak_vram_pct": 78.3,
                                            "avg_gpu_util_pct": 94.0, "max_gpu_util_pct": 100.0,
                                            "batch_max": 2, "takes_done": 3, "sec_per_take": 9.5}]}}
        accounts = quota.load_accounts(self.config)
        with redirect_stdout(buf):
            cloud_tts.show_run_report(plan, manifests, accounts, self.root, self.root)
        report = buf.getvalue()
        self.assertIn("进度：6/6 条（100.0%）", report)
        self.assertIn("峰值显存 11.40/14.56 GiB (78.3%)", report)
        self.assertIn("算力均/峰 94.0%/100.0%", report)
        self.assertIn("本周剩余", report)
        self.assertNotIn(self.secret, report)

    def test_cross_sentence_batch_bucketing_ref_cache_and_work_stealing(self):
        import queue as pyqueue
        import torch
        # 1) 同角色相近长度跨句打包为 4+1，超长句独立分桶避免短句空跑 padding，多块句独立走 multi_chunk
        t_short = [dict(task(f"s{i}", role="mano"), chunks=["おはようございます！"]) for i in range(5)]
        t_long = dict(task("s_long", role="mano"), chunks=["あ" * 40])
        t_multi = task("s_multi", role="mano", takes=2, chunks=2)
        units = worker.plan_work_units([*t_short, t_long, t_multi], done={}, max_batch=4)
        cross = [u for u in units if u["kind"] == "cross_sentence"]
        multi = [u for u in units if u["kind"] == "multi_chunk"]
        self.assertEqual(sorted(len(u["items"]) for u in cross), [1, 1, 4])
        self.assertEqual(len(multi), 1)
        self.assertEqual(multi[0]["takes"], [1, 2])

        # 2) 双卡工作窃取：GPU0 先清本队，空载后自动从 GPU1 窃取剩余单元
        q0, q1 = pyqueue.Queue(), pyqueue.Queue()
        q0.put({"id": "own"})
        q1.put({"id": "steal1"})
        q1.put({"id": "steal2"})
        pulled = []
        with redirect_stdout(StringIO()):
            while (u := worker._pop_next_unit(0, [], [q0, q1])) is not None:
                pulled.append(u["id"])
        self.assertEqual(pulled, ["own", "steal1", "steal2"])

        # 3) 跨句 batch 推理：3 句不同台词仅 1 次 sample_euler_rf_cfg + 参考音 latent 跨批缓存复用
        ref_calls = []
        sample_batches = []
        class FakeTok:
            def batch_encode(self, texts, max_length=256):
                ids = torch.ones((len(texts), 6), dtype=torch.long)
                mask = torch.ones((len(texts), 6), dtype=torch.bool)
                return ids, mask
        class FakeModel:
            def encode_conditions(self, **kw):
                b = kw["text_input_ids"].shape[0]
                z = torch.zeros((b, 6, 8))
                m = torch.ones((b, 6), dtype=torch.bool)
                return z, m, z, m, z, m
            def predict_duration_log_frames(self, **kw):
                b = kw["text_state"].shape[0]
                return torch.log1p(torch.tensor([10.0, 12.0, 14.0][:b]))
        class FakeCodec:
            sample_rate = 48000
            model = SimpleNamespace(hop_length=480)
            def decode_latent(self, z):
                b, t, _ = z.shape
                wave = torch.sin(torch.linspace(0, 20, t * 480)) * 0.25
                return wave.view(1, 1, -1).repeat(b, 1, 1)
        class FakeRuntime:
            model_device = torch.device("cpu")
            default_text_max_len = 256
            default_caption_max_len = 256
            model_cfg = SimpleNamespace(use_caption_condition=True, use_speaker_condition_resolved=True,
                                        use_duration_predictor=True, latent_patch_size=1, latent_dim=4,
                                        flow_parameterization="rf_velocity")
            tokenizer = FakeTok()
            caption_tokenizer = FakeTok()
            model = FakeModel()
            codec = FakeCodec()
            def _load_reference_latent(self, *, req, batch_size, messages):
                ref_calls.append(batch_size)
                return torch.zeros((batch_size, 4, 4)), torch.ones((batch_size, 4), dtype=torch.bool)

        def fake_sample(**kw):
            b = kw["text_input_ids"].shape[0]
            sample_batches.append(b)
            return torch.ones((b, kw["sequence_length"], 4)) * 0.2

        fake_upstream = SimpleNamespace(
            normalize_text=lambda s: s,
            resolve_cfg_scales=lambda **kw: (2.6, 1.8, 3.0, []),
            build_duration_features=lambda texts, **kw: torch.zeros((len(texts), 4)),
            sample_euler_rf_cfg=fake_sample,
            sample_euler_meanflow=fake_sample,
            unpatchify_latent=lambda z, **kw: z,
            find_flattening_point=lambda z, **kw: int(z.shape[0]),
        )
        items = [(dict(task(f"c{i}"), chunks=[f"テスト{i}"]), 1) for i in range(3)]
        ref_cache = {}
        with patch.dict(sys.modules, {"irodori_tts": SimpleNamespace(inference_runtime=fake_upstream),
                                      "irodori_tts.inference_runtime": fake_upstream}):
            out1 = worker.synthesize_cross_sentence_batch(FakeRuntime(), lambda **kw: kw, items, ["r1.wav"], ref_cache)
            out2 = worker.synthesize_cross_sentence_batch(FakeRuntime(), lambda **kw: kw, items[:2], ["r1.wav"], ref_cache)
        self.assertEqual(len(out1), 3)
        self.assertEqual(len(out2), 2)
        self.assertEqual(sample_batches, [3, 2])
        self.assertEqual(ref_calls, [1])  # 参考音只编码一次，第二批直接命中缓存


if __name__ == "__main__":
    unittest.main()

