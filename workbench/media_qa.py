"""导出成片的只读 FFmpeg 解码信号质检（黑屏 / 静音 / 冻帧 / 响度 / 时长）。"""
from __future__ import annotations

import json
import math
import os
import re
import subprocess
import time
from pathlib import Path

import core

# 质检阈值常量（统一对外导出，供报告与单测引用）
BLACK_MIN_SECONDS = 1.0
BLACK_PIX_TH = 0.10
BLACK_EDGE_MARGIN_SECONDS = 1.5

SILENCE_NOISE_DB = -50.0
SILENCE_MIN_SECONDS = 3.0

FREEZE_NOISE = 0.003
FREEZE_MIN_SECONDS = 4.0
# ADV 成片里，无立绘的旁白/背景镜头静止 4–10 秒是正常演出；只有长时间不动才像渲染卡死。
# 短于该阈值的冻帧只记录在 freezeSegments 里供人看，不判为不通过。
FREEZE_FAIL_SECONDS = 15.0

LOUDNESS_MIN_LUFS = -28.0
LOUDNESS_MAX_LUFS = -8.0
TRUE_PEAK_MAX_DBTP = 0.0

DURATION_TOLERANCE_SECONDS = 1.0

_NUMBER = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
_BLACK_START_RE = re.compile(rf"\bblack_start:\s*({_NUMBER})")
_BLACK_END_RE = re.compile(rf"\bblack_end:\s*({_NUMBER})")
_SILENCE_START_RE = re.compile(rf"\bsilence_start:\s*({_NUMBER})")
_SILENCE_END_RE = re.compile(rf"\bsilence_end:\s*({_NUMBER})")
_FREEZE_START_RE = re.compile(rf"(?:lavfi\.freezedetect\.)?freeze_start:\s*({_NUMBER})")
_FREEZE_END_RE = re.compile(rf"(?:lavfi\.freezedetect\.)?freeze_end:\s*({_NUMBER})")
_SUMMARY_I_RE = re.compile(rf"^\s*I:[ \t]+({_NUMBER})[ \t]+LUFS\b")
_SUMMARY_PEAK_RE = re.compile(rf"^\s*Peak:[ \t]+({_NUMBER}|-inf)[ \t]+dBFS\b", re.I)
_SUMMARY_LRA_RE = re.compile(rf"^\s*LRA:[ \t]+({_NUMBER})[ \t]+LU\b")


def thresholds():
    return {
        "blackMinSeconds": BLACK_MIN_SECONDS,
        "blackPixTh": BLACK_PIX_TH,
        "blackEdgeMarginSeconds": BLACK_EDGE_MARGIN_SECONDS,
        "silenceNoiseDb": SILENCE_NOISE_DB,
        "silenceMinSeconds": SILENCE_MIN_SECONDS,
        "freezeNoise": FREEZE_NOISE,
        "freezeMinSeconds": FREEZE_MIN_SECONDS,
        "freezeFailSeconds": FREEZE_FAIL_SECONDS,
        "loudnessMinLufs": LOUDNESS_MIN_LUFS,
        "loudnessMaxLufs": LOUDNESS_MAX_LUFS,
        "truePeakMaxDbtp": TRUE_PEAK_MAX_DBTP,
        "durationToleranceSeconds": DURATION_TOLERANCE_SECONDS,
    }


def sidecar_path(media_path):
    """成片旁路 QA JSON 文件路径，位于同目录 <stem>.media-qa.json。"""
    target = Path(media_path)
    return target.with_name(target.stem + ".media-qa.json")


def _creationflags():
    return subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


def _probe_media(target: Path) -> dict:
    ffprobe = core.resolve_ffprobe()
    proc = subprocess.run(
        [
            ffprobe, "-v", "error",
            "-show_entries",
            "format=duration,size:stream=index,codec_type,codec_name,width,height,avg_frame_rate,sample_rate,channels",
            "-of", "json", str(target),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        creationflags=_creationflags(),
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()[-400:]
        raise RuntimeError(f"ffprobe 解析失败（rc={proc.returncode}）：{detail}")
    data = json.loads(proc.stdout or "{}")
    fmt = data.get("format") or {}
    streams = data.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    raw_dur = fmt.get("duration")
    duration = float(raw_dur) if raw_dur not in (None, "", "N/A") else 0.0
    if not math.isfinite(duration) or duration < 0:
        duration = 0.0
    return {
        "duration": duration,
        "hasVideo": video is not None,
        "hasAudio": audio is not None,
        "video": {
            "codec": video.get("codec_name"),
            "width": video.get("width"),
            "height": video.get("height"),
            "avgFrameRate": video.get("avg_frame_rate"),
        } if video else None,
        "audio": {
            "codec": audio.get("codec_name"),
            "sampleRate": int(audio["sample_rate"]) if str(audio.get("sample_rate", "")).isdigit() else None,
            "channels": audio.get("channels"),
        } if audio else None,
    }


def _clamp_time(value: float, duration: float | None) -> float:
    clamped = max(0.0, value)
    if duration is not None and duration > 0:
        clamped = min(clamped, duration)
    return clamped


def _make_segment(start: float, end: float) -> dict:
    s = round(start, 3)
    e = round(end, 3)
    return {"start": s, "end": e, "duration": round(max(0.0, end - start), 3)}


def _parse_filter_stream(lines, duration: float | None) -> dict:
    """流式解析一次 ffmpeg 解码输出中的黑屏、静音、冻帧与 EBU R128 汇总。"""
    black_raw = []
    silence_raw = []
    freeze_raw = []
    black_open = None
    silence_open = None
    freeze_open = None

    in_ebur_summary = False
    ebur_section = None
    integrated_lufs = None
    loudness_range_lu = None
    true_peak_dbtp = None

    for raw_line in lines:
        line = raw_line.rstrip("\r\n")
        if "blackdetect" in line or "black_start:" in line or "black_end:" in line:
            ms = _BLACK_START_RE.search(line)
            me = _BLACK_END_RE.search(line)
            if ms and me:
                s = _clamp_time(float(ms.group(1)), duration)
                e = _clamp_time(float(me.group(1)), duration)
                if e > s:
                    black_raw.append((s, e))
                black_open = None
            elif ms:
                black_open = _clamp_time(float(ms.group(1)), duration)
            elif me and black_open is not None:
                e = _clamp_time(float(me.group(1)), duration)
                if e > black_open:
                    black_raw.append((black_open, e))
                black_open = None

        if "silencedetect" in line or "silence_start:" in line or "silence_end:" in line:
            ms = _SILENCE_START_RE.search(line)
            me = _SILENCE_END_RE.search(line)
            if ms:
                silence_open = _clamp_time(float(ms.group(1)), duration)
            if me and silence_open is not None:
                e = _clamp_time(float(me.group(1)), duration)
                if e > silence_open:
                    silence_raw.append((silence_open, e))
                silence_open = None

        if "freezedetect" in line or "freeze_start:" in line or "freeze_end:" in line:
            ms = _FREEZE_START_RE.search(line)
            me = _FREEZE_END_RE.search(line)
            if ms:
                freeze_open = _clamp_time(float(ms.group(1)), duration)
            if me and freeze_open is not None:
                e = _clamp_time(float(me.group(1)), duration)
                if e > freeze_open:
                    freeze_raw.append((freeze_open, e))
                freeze_open = None

        if "Parsed_ebur128" in line and "Summary:" in line:
            in_ebur_summary = True
            ebur_section = None
            continue
        if in_ebur_summary:
            stripped = line.strip()
            if stripped.startswith("["):
                in_ebur_summary = False
                ebur_section = None
            elif stripped.startswith("Integrated loudness:"):
                ebur_section = "integrated"
            elif stripped.startswith("Loudness range:"):
                ebur_section = "lra"
            elif stripped.startswith("True peak:"):
                ebur_section = "peak"
            elif ebur_section == "integrated":
                mi = _SUMMARY_I_RE.match(line)
                if mi:
                    val = float(mi.group(1))
                    if math.isfinite(val):
                        integrated_lufs = round(val, 2)
            elif ebur_section == "lra":
                ml = _SUMMARY_LRA_RE.match(line)
                if ml:
                    val = float(ml.group(1))
                    if math.isfinite(val):
                        loudness_range_lu = round(val, 2)
            elif ebur_section == "peak":
                mp = _SUMMARY_PEAK_RE.match(line)
                if mp:
                    token = mp.group(1).lower()
                    if token == "-inf":
                        true_peak_dbtp = None
                    else:
                        val = float(token)
                        if math.isfinite(val):
                            true_peak_dbtp = round(val, 2)

    if duration is not None and duration > 0:
        if black_open is not None and duration > black_open:
            black_raw.append((black_open, duration))
        if silence_open is not None and duration > silence_open:
            silence_raw.append((silence_open, duration))
        if freeze_open is not None and duration > freeze_open:
            freeze_raw.append((freeze_open, duration))

    return {
        "blackRaw": black_raw,
        "silenceRaw": silence_raw,
        "freezeRaw": freeze_raw,
        "integratedLufs": integrated_lufs,
        "loudnessRangeLu": loudness_range_lu,
        "truePeakDbtp": true_peak_dbtp,
    }


def _filter_black_segments(raw_segments, duration: float):
    """过滤片头/片尾 1.5s 安全区内的淡入淡出黑场，仅保留有效长度 >= 1.0s 的黑屏段。"""
    reported = []
    ignored = []
    margin = BLACK_EDGE_MARGIN_SECONDS
    inner_start = margin
    inner_end = max(inner_start, duration - margin)
    for s, e in raw_segments:
        if e - s < BLACK_MIN_SECONDS - 1e-6:
            continue
        # 完全落在片头或片尾边缘安全区内，属于正常淡入/淡出
        if e <= margin + 1e-6 or s >= duration - margin - 1e-6:
            ignored.append(_make_segment(s, e))
            continue
        # 跨越边缘时，仅当去除片头/片尾 1.5s 边缘后仍 >= 1.0s 才计入告警
        clipped_s = max(s, inner_start)
        clipped_e = min(e, inner_end)
        if clipped_e - clipped_s >= BLACK_MIN_SECONDS - 1e-6:
            reported.append(_make_segment(s, e))
        else:
            ignored.append(_make_segment(s, e))
    return reported, ignored


def _run_decode_pass(ffmpeg_exe: str, target: Path, probe: dict, *, hwaccel: bool, quiet_ebur: bool):
    cmd = [ffmpeg_exe, "-hide_banner", "-nostats", "-v", "info"]
    if hwaccel and probe["hasVideo"]:
        cmd.extend(["-hwaccel", "auto"])
    cmd.extend(["-i", str(target)])
    if probe["hasVideo"]:
        vf = (
            f"blackdetect=d={BLACK_MIN_SECONDS}:pix_th={BLACK_PIX_TH},"
            f"freezedetect=n={FREEZE_NOISE}:d={FREEZE_MIN_SECONDS}"
        )
        cmd.extend(["-vf", vf])
    else:
        cmd.append("-vn")
    if probe["hasAudio"]:
        ebur = "ebur128=peak=true:framelog=quiet" if quiet_ebur else "ebur128=peak=true"
        af = f"silencedetect=n={SILENCE_NOISE_DB:g}dB:d={SILENCE_MIN_SECONDS},{ebur}"
        cmd.extend(["-af", af])
    else:
        cmd.append("-an")
    cmd.extend(["-f", "null", "-"])

    tail = []
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=_creationflags(),
    )
    assert proc.stderr is not None

    def _iter_stderr():
        for line in proc.stderr:
            if len(tail) >= 40:
                tail.pop(0)
            tail.append(line.rstrip("\r\n"))
            yield line

    parsed = _parse_filter_stream(_iter_stderr(), probe["duration"])
    returncode = proc.wait()
    proc.stderr.close()
    return returncode, parsed, "\n".join(tail[-12:])


def verify_media(path, expected_seconds=None) -> dict:
    """对本地成片执行单次 FFmpeg 解码信号质检，返回结构化报告（不删除源文件）。"""
    started = time.perf_counter()
    target = Path(path)
    base = {
        "file": str(target),
        "passed": False,
        "duration": None,
        "expectedSeconds": float(expected_seconds) if expected_seconds is not None else None,
        "durationDiff": None,
        "blackSegments": [],
        "ignoredEdgeBlackSegments": [],
        "silenceSegments": [],
        "freezeSegments": [],
        "integratedLufs": None,
        "loudnessRangeLu": None,
        "truePeakDbtp": None,
        "decoder": None,
        "ffmpeg": None,
        "streams": None,
        "thresholds": thresholds(),
        "issues": [],
        "error": None,
        "elapsedSeconds": 0.0,
    }

    if not target.is_file():
        base["error"] = "file-missing"
        base["issues"].append({"code": "file-missing", "message": f"媒体文件不存在：{target}"})
        base["elapsedSeconds"] = round(time.perf_counter() - started, 3)
        return base

    file_size = target.stat().st_size
    if file_size <= 0:
        base["error"] = "file-empty"
        base["issues"].append({"code": "file-empty", "message": "媒体文件为空（0 字节）"})
        base["elapsedSeconds"] = round(time.perf_counter() - started, 3)
        return base

    try:
        ff_info = core.resolve_ffmpeg_info()
        base["ffmpeg"] = {
            "path": ff_info["path"],
            "source": ff_info["source"],
            "version": ff_info["version"],
            "h264_nvenc": ff_info["h264_nvenc"],
        }
    except Exception as exc:
        base["error"] = str(exc)
        base["issues"].append({"code": "ffmpeg-unavailable", "message": str(exc)})
        base["elapsedSeconds"] = round(time.perf_counter() - started, 3)
        return base

    try:
        probe = _probe_media(target)
    except Exception as exc:
        base["error"] = str(exc)
        base["issues"].append({"code": "probe-failed", "message": str(exc)})
        base["elapsedSeconds"] = round(time.perf_counter() - started, 3)
        return base

    duration = probe["duration"]
    base["duration"] = round(duration, 3)
    base["streams"] = {"video": probe["video"], "audio": probe["audio"]}

    issues = base["issues"]
    if not probe["hasVideo"]:
        issues.append({"code": "missing-video-stream", "message": "缺少视频流"})
    if not probe["hasAudio"]:
        issues.append({"code": "missing-audio-stream", "message": "缺少音频流"})
    if duration <= 0:
        issues.append({"code": "invalid-duration", "message": f"视频时长无效：{duration}"})

    attempts = [
        ("hwaccel:auto", True, True),
        ("software", False, True),
        ("software-legacy-ebur128", False, False),
    ]
    if not probe["hasVideo"]:
        attempts = [("software", False, True), ("software-legacy-ebur128", False, False)]

    parsed = None
    last_tail = ""
    used_decoder = None
    for label, use_hw, use_quiet in attempts:
        rc, candidate, tail = _run_decode_pass(
            ff_info["path"], target, probe, hwaccel=use_hw, quiet_ebur=use_quiet
        )
        if rc == 0:
            parsed = candidate
            used_decoder = label
            break
        last_tail = tail

    if parsed is None:
        base["error"] = f"ffmpeg 解码失败：{last_tail}"
        issues.append({"code": "decode-failed", "message": base["error"]})
        base["elapsedSeconds"] = round(time.perf_counter() - started, 3)
        return base

    base["decoder"] = used_decoder

    black_reported, black_ignored = _filter_black_segments(parsed["blackRaw"], duration)
    silence_reported = [
        _make_segment(s, e) for s, e in parsed["silenceRaw"] if e - s >= SILENCE_MIN_SECONDS - 1e-6
    ]
    freeze_reported = [
        _make_segment(s, e) for s, e in parsed["freezeRaw"] if e - s >= FREEZE_MIN_SECONDS - 1e-6
    ]

    base["blackSegments"] = black_reported
    base["ignoredEdgeBlackSegments"] = black_ignored
    base["silenceSegments"] = silence_reported
    base["freezeSegments"] = freeze_reported
    base["integratedLufs"] = parsed["integratedLufs"]
    base["loudnessRangeLu"] = parsed["loudnessRangeLu"]
    base["truePeakDbtp"] = parsed["truePeakDbtp"]

    if expected_seconds is not None:
        diff = round(duration - float(expected_seconds), 3)
        base["durationDiff"] = diff
        if abs(diff) > DURATION_TOLERANCE_SECONDS:
            issues.append({
                "code": "duration-mismatch",
                "message": f"时长偏差 {diff:+.2f}s 超过阈值 ±{DURATION_TOLERANCE_SECONDS:g}s（实测 {duration:.2f}s，期望 {float(expected_seconds):.2f}s）",
            })

    for seg in black_reported:
        issues.append({
            "code": "black-frame",
            "start": seg["start"],
            "end": seg["end"],
            "duration": seg["duration"],
            "message": f"黑屏 {seg['start']:.2f}s–{seg['end']:.2f}s（{seg['duration']:.2f}s）",
        })

    for seg in silence_reported:
        issues.append({
            "code": "long-silence",
            "start": seg["start"],
            "end": seg["end"],
            "duration": seg["duration"],
            "message": f"超长静音 {seg['start']:.2f}s–{seg['end']:.2f}s（{seg['duration']:.2f}s）",
        })

    for seg in freeze_reported:
        if seg["duration"] < FREEZE_FAIL_SECONDS:
            continue
        issues.append({
            "code": "frozen-frame",
            "start": seg["start"],
            "end": seg["end"],
            "duration": seg["duration"],
            "message": f"画面冻帧 {seg['start']:.2f}s–{seg['end']:.2f}s（{seg['duration']:.2f}s）",
        })

    if probe["hasAudio"]:
        lufs = parsed["integratedLufs"]
        peak = parsed["truePeakDbtp"]
        if lufs is None:
            issues.append({"code": "loudness-missing", "message": "未测得有效整体响度（可能全片静音）"})
        elif lufs < LOUDNESS_MIN_LUFS:
            issues.append({
                "code": "loudness-too-low",
                "message": f"整体响度过低 {lufs:.2f} LUFS（下限 {LOUDNESS_MIN_LUFS:g} LUFS）",
            })
        elif lufs > LOUDNESS_MAX_LUFS:
            issues.append({
                "code": "loudness-too-high",
                "message": f"整体响度过高 {lufs:.2f} LUFS（上限 {LOUDNESS_MAX_LUFS:g} LUFS）",
            })
        if peak is not None and peak > TRUE_PEAK_MAX_DBTP:
            issues.append({
                "code": "true-peak-clip",
                "message": f"音频真峰值削波 {peak:+.2f} dBTP（上限 {TRUE_PEAK_MAX_DBTP:g} dBTP）",
            })

    base["passed"] = len(issues) == 0
    base["elapsedSeconds"] = round(time.perf_counter() - started, 3)
    return base


def format_report(result: dict) -> str:
    """格式化单条媒体质检报告，供 CLI 与 delivery.md 复用。"""
    status = "通过" if result.get("passed") else "未通过"
    lines = [
        f"成片质检：{status} | {result.get('file')}",
        (
            f"时长：{result.get('duration')}s"
            + (f"（期望 {result['expectedSeconds']}s，偏差 {result['durationDiff']:+.3f}s）"
               if result.get("durationDiff") is not None else "")
            + f" | 响度：{result.get('integratedLufs')} LUFS"
            + f" | 真峰值：{result.get('truePeakDbtp')} dBTP"
            + f" | 解码：{result.get('decoder') or '-'}"
            + f" | 耗时：{result.get('elapsedSeconds')}s"
        ),
        (
            f"检出段数：黑屏 {len(result.get('blackSegments') or [])}（边缘忽略 {len(result.get('ignoredEdgeBlackSegments') or [])}）"
            f" · 静音 {len(result.get('silenceSegments') or [])}"
            f" · 冻帧 {len(result.get('freezeSegments') or [])}"
        ),
    ]
    for issue in result.get("issues") or []:
        lines.append(f"  - [{issue.get('code')}] {issue.get('message')}")
    return "\n".join(lines)
