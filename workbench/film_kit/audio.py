"""Local takes only. No synthesis, QA requests or modification of source WAVs."""
from pathlib import Path
import hashlib
import io
import sys

import numpy as np
import soundfile as sf

import audio_tools
import breathing_rhythm as br
import core
import fish_segments
import music

import breath

AUDIO = core.WORK / "audio"
WORDS = core.WORK / "fish-v10" / "words"


def trimmed(samples, rate, text="", words=()):
    left, right = fish_segments.sound_bounds(samples, rate, words, text)
    a, b = round(left * rate), round(right * rate)
    clip = samples[a:b]
    if len(clip) < .1 * rate or not np.isfinite(clip).all() or np.max(np.abs(clip)) < 1e-6:
        raise ValueError("无有效录音 " + text)
    return breath.attenuate(clip, rate, breath.detect(clip, rate), db=10), a / rate


def legacy_clip(y, rate):
    hop = max(1, int(rate * .01))
    n = len(y) // hop
    if not n:
        return y, 0
    db = 20 * np.log10(np.sqrt(np.mean(y[:n*hop].reshape(n, hop)**2, 1)) + 1e-9)
    indices = np.flatnonzero(db > db.max() - 36)
    start = max(0, indices[0]*hop-int(.03*rate))
    return y[start:(indices[-1]+1)*hop+int(.05*rate)], start/rate


def legacy_gap(seg):
    sentence = seg.get("endsSentence", seg["text"].endswith(tuple("。！？!?")))
    return seg.get("gapAfter", .46 if sentence else .29)


def mono(path):
    data, sr = sf.read(path, dtype="float32", always_2d=True)
    return data.mean(axis=1), sr


def join(parts, paths):
    pieces, offsets, cursor = [], [], 0
    for i, (part, path) in enumerate(zip(parts, paths)):
        y, rate = mono(path)
        if not i:
            sr = rate
        if rate != sr:
            import librosa
            y = librosa.resample(y, orig_sr=rate, target_sr=sr)
        clip, cut = legacy_clip(y, sr)
        offsets.append((cursor/sr, cut, len(clip)/sr))
        pieces.append(clip)
        cursor += len(clip)
        if i+1 < len(parts):
            gap = int(sr*legacy_gap(part))
            pieces.append(np.zeros(gap, dtype="float32"))
            cursor += gap
    return np.concatenate(pieces), sr, offsets


def retime(words, offset, cut, duration, total, lead=0):
    result = []
    for word in words:
        a, b = [min(total, max(0, offset + min(duration, max(0, word[k]-cut)) - lead))
                for k in ("start", "end")]
        if b > a:
            result.append(dict(word, start=round(a, 4), end=round(b, 4)))
    return result


def summary(audits, prepared=False):
    if not prepared and len(audits) == 1:
        return {k: audits[0].get(k, v) for k, v in
                dict(passed=True, similarity=1., transcript="", issues=[]).items()}
    sims = [a["similarity"] for a in audits if a.get("similarity") is not None]
    return dict(passed=all(a.get("passed") for a in audits) if prepared else True,
                similarity=min(sims) if prepared else round(sum(sims)/len(sims), 3) if sims else 1.,
                transcript=("" if prepared else " ").join(a["transcript"] for a in audits if a.get("transcript")),
                issues=[i for a in audits for i in a.get("issues", [])] if prepared else [])


def publish(y, rate, dry):
    buf = io.BytesIO()
    sf.write(buf, y, rate, format="WAV", subtype="PCM_24")
    payload = buf.getvalue()
    path = AUDIO / ("film-kit-" + hashlib.sha256(payload).hexdigest()[:32] + ".wav")
    if path.exists():
        if path.read_bytes() != payload:
            raise FileExistsError(path)
    elif not dry:
        with path.open("xb") as f:
            f.write(payload)
    return path


def playback(line, path, dry):
    url = core.media_url("audio", path.name)
    line.update(audio=url, audioFingerprint=path.stem)
    if not dry:
        level = music.normalize(url, "voice")
        if level.get("silent"):
            raise ValueError(f"{line['id']} 静音 {path}")
        line.update(audioPlayback=level["previewUrl"], audioInputLufs=level["inputLufs"],
                    audioTargetLufs=level["targetSourceLufs"],
                    envelope=audio_tools.envelope(core.asset_path(level["previewUrl"])))


def attach(line, role, path, seconds, words, audit, prepared, dry):
    npc = role != line["speaker"]
    provider = ("fish" if prepared else "fish-akari") if npc else "irodori-lora"
    model = "irodori-v4-large" + ("" if prepared else "-t4") + "+lora-1203"
    if npc:
        model = "s2.1-pro-free" if prepared else "fish-s2.1-pro-free-akari"
    line.update(audioDuration=seconds, audioProvider=provider, audioModel=model,
                voiceProvider="fish" if npc else "irodori", audioVoiceCharacter=role,
                wordTimes=words, duration=round(seconds+line["postGap"], 3), audit=audit)
    playback(line, path, dry)


class Recordings:
    def __init__(self, manifest, dry):
        self.dry = dry
        self.root = manifest["_dir"]
        self.spec = manifest["audio"]
        self.prepared = self.spec.get("prepared")
        self.prefix = self.spec.get("mergedPrefix")
        self.parts = core.read_json(self.root/self.spec["segments"]) if "segments" in self.spec else {}
        if not isinstance(self.parts, dict):
            raise ValueError("audio.segments 必须是以原句 id 为键的拆段表")
        for lid, parts in self.parts.items():
            if not isinstance(parts, list) or not 1 <= len(parts) <= 26 or any(
                    not p.get("segId") or not p.get("text") for p in parts):
                raise ValueError(f"audio.segments.{lid} 需要 1–26 个含 segId 和 text 的片段")
        self.takes = {}
        self.facts = {}
        self.offsets = {}
        for source in self.spec.get("sources", []):
            for k, v in core.read_json(self.root/source["path"]).items():
                if source.get("override"):
                    self.takes.setdefault(k, {}).update(v)
                else:
                    self.takes[k] = v
        for lid, name in self.spec.get("files", {}).items():
            self.takes[lid] = dict(file=name)

    def take(self, key):
        if key not in self.takes:
            raise ValueError("缺录音 " + key)
        t = self.takes[key]
        path = AUDIO / Path(t["file"]).name
        audit = t.get("audit") or {}
        if audit.get("sha256") and hashlib.sha256(path.read_bytes()).hexdigest() != audit["sha256"]:
            raise ValueError(f"{key} 录音指纹不符")
        return path, audit

    def original(self, line, role, splitting=False):
        lid = line["id"]
        parts = self.parts.get(lid)
        keys = [p["segId"] for p in parts] if parts else [lid]
        paths, audits = zip(*(self.take(key) for key in keys))
        offsets = [(0, 0, sf.info(paths[0]).duration)]
        if parts:
            y, rate, offsets = join(parts, paths)
        lead = 0
        if self.prepared:
            base = self.root/self.prepared
            clean = base/f"{self.prefix}-{lid}-clean.wav"
            digest = hashlib.sha256(clean.read_bytes()).hexdigest()
            path = AUDIO/f"{self.prefix}-{digest[:20]}.wav"
            merged = base/f"{self.prefix}-{lid}-merged.wav" if parts else paths[0]
            lead = max(0, br.voice_bounds(merged, 36)["start"]-.08)
            seconds = sf.info(path).duration
            words = [w for a, spans in zip(audits, offsets)
                     for w in retime(a["wordTimes"], *spans, seconds, lead)]
        else:
            if parts:
                clean = AUDIO/f"{self.prefix}-merged-{lid}-clean.wav"
                if self.prefix and clean.is_file() and sf.info(clean).frames == len(y):
                    path = clean
                else:
                    path = publish(y, rate, self.dry or splitting)
            else:
                raw = paths[0]
                clean = raw.with_name(raw.stem+"-clean.wav")
                path = clean if self.prefix and clean.exists() else raw
            seconds = round(sf.info(path).duration if path.is_file() else len(y)/rate, 6)
            words = core.read_json(WORDS/(path.name+".json"), [])
            if not words:
                words = [w for a, spans in zip(audits, offsets)
                         for w in retime(a.get("wordTimes", []), *spans, seconds)]
        if parts:
            self.offsets[lid] = [(at-lead, cut, d) for at, cut, d in offsets]
        attach(line, role, path, seconds, words, summary(audits, bool(self.prepared)),
               self.prepared, self.dry or splitting)
        if self.prepared:
            line["audioFingerprint"] = digest
        self.facts[lid] = br.voice_bounds(path) if path.exists() else dict(wavDuration=seconds, start=0, end=seconds)

    def segment(self, line, role, part, old, offset):
        src, audit = self.take(part["segId"])
        samples, rate = mono(src)
        words = audit.get("wordTimes") or core.read_json(WORDS/(src.name+".json"), [])
        clip, trim = trimmed(samples, rate, part["text"], words)
        path = publish(clip, rate, self.dry)
        seconds = len(clip)/rate
        at, cut, length = offset
        if not words:
            words = [dict(w, start=w["start"]-at+cut, end=w["end"]-at+cut)
                     for w in old["wordTimes"] if at <= (w["start"]+w["end"])/2 < at+length]
        words = retime(words, 0, trim, seconds, seconds)
        attach(line, role, path, seconds, words, dict(passed=audit.get("passed"),
               similarity=audit.get("similarity"), transcript=audit.get("transcript", ""),
               issues=audit.get("issues") or []), self.prepared, self.dry)
        if path.exists():
            fact = br.voice_bounds(path)
        else:
            fact = br.voice_bounds(src)
            fact.update(wavDuration=seconds, start=max(0, fact["start"]-trim),
                        end=min(seconds, fact["end"]-trim))
        self.facts[line["id"]] = fact
        return at+trim-cut
