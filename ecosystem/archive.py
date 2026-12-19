"""Explicit local Git blob reads only. No URLs, remote fallbacks or publisher."""
import os
import re
import subprocess
from pathlib import PurePosixPath

from .core import decode, digest, require


def git_call(root, *args):
    return dict(args=["git", "--no-replace-objects", "-c", "protocol.allow=never", "-C",
                      str(root), *args],
                env={**os.environ, "GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": ""})


def git(root, timeout, *args):
    return subprocess.run(**git_call(root, *args), check=True, timeout=timeout, capture_output=True).stdout


def head(root, timeout):
    rev = git(root, timeout, "rev-parse", "--verify", "HEAD").decode().strip()
    require(re.fullmatch("[a-f0-9]{40,64}", rev), "invalid revision")
    return rev


def blob(root, revision, path, timeout):
    require(isinstance(path, str) and re.fullmatch(r"[a-zA-Z0-9_./-]+", path) and
            not path.startswith("/") and ".." not in PurePosixPath(path).parts, "nonlocal file", 4)
    target = f"{revision}:{path}"
    size = int(git(root, timeout, "cat-file", "-s", target))
    require(0 < size <= 16_000_000, "evidence size outside limits")
    return git(root, timeout, "cat-file", "blob", target)


def extract(root, revision, sample, timeout):
    index = "data/evidence.jsonl"
    raw = blob(root, revision, index, timeout)
    frames = []
    ids = set()
    for line, text in enumerate(raw.splitlines(), 1):
        row = decode(text)
        require(isinstance(row, dict) and isinstance(row.get("id"), str) and
                row["id"] not in ids, "ambiguous evidence id")
        ids.add(row["id"])
        if row.get("sample_id") != sample or row.get("kind") != "frame":
            continue
        t = row["start_s"]
        require(type(t) is int and type(row["end_s"]) is int and 0 <= t == row["end_s"] and
                row["status"] == "verified_local", "need verified point frames")
        # Reuse only the previous row's validated paths under a full object ID.
        # A 40-digit ID can be an abbreviation in a SHA-256 repository.
        prev = frames[-1] if frames else None
        reuse = (prev and prev["line"] == line - 1 and prev["ocr"] == row["artifact"] and
                 prev["media"] == row.get("source") and isinstance(revision, str) and
                 re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", revision) and
                 git(root, timeout, "rev-parse", "--verify", revision).strip() == revision.encode())
        if not reuse:
            report = blob(root, revision, row["artifact"], timeout).decode()
            media = digest(blob(root, revision, row["source"], timeout))
        require(f"{media}  {row['source']}" in report.splitlines(), "media hash mismatch", 4)
        match = re.findall(rf"^Video time {t}s,[^\n]*\nPWM duty cycle\s*\n"
                           r"HIGH\s*(\d+)ms / Period\s*(\d+)ms / Duty (\d+)%\s*$",
                           report, re.MULTILINE)
        require(len(match) == 1, "missing or ambiguous OCR")
        high, period, duty = map(int, match[0])
        require(0 < high < period <= 100 and high * 100 == period * duty, "invalid timing")
        claim = row["claim"]
        require(type(claim) is str and
                re.findall(r"第\s*(\d+)\s*秒", claim) == [str(t)] and
                re.findall(r"周期\s*(\d+)\s*ms", claim) == [str(period)] and
                re.findall(r"高电平\s*(\d+)\s*ms", claim) == [str(high)] and
                re.findall(r"占空比\s*(\d+)\s*%", claim) == [str(duty)],
                "frame and OCR disagree", 4)
        frames.append(dict(id=row["id"], line=line, at_s=t, high_ms=high, period_ms=period,
                           duty_pct=duty, media=row["source"], media_sha256=media,
                           ocr=row["artifact"],
                           ocr_sha256=prev["ocr_sha256"] if reuse else digest(report.encode())))
    require(len(frames) == 2 and frames[0]["at_s"] != frames[1]["at_s"] and
            frames[0]["media_sha256"] == frames[1]["media_sha256"] and
            frames[0]["period_ms"] == frames[1]["period_ms"] and
            frames[0]["duty_pct"] != frames[1]["duty_pct"], "need paired frames")
    return dict(revision=revision, sample=sample, index=index, index_sha256=digest(raw),
                frames=sorted(frames, key=lambda f: f["at_s"]))
