"""Opt-in, two-session native trial. The second prompt contains no study answers or IDs."""
import argparse
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from ecosystem.core import Error, encode, require
from integrations.codex import answer, trial


def run(cmd, home):
    p = subprocess.run(cmd, cwd=home, env={**os.environ, "POS_HOME": str(home)},
                       capture_output=True, timeout=210, stdin=subprocess.DEVNULL)
    if p.returncode:
        detail = (p.stderr + p.stdout).lower()
        if b"sign in again" in detail or re.search(rb"\b401\s+unauthorized\b", detail):
            raise Error("native authentication failed", 5)
        raise Error(f"{Path(cmd[0]).name} exited {p.returncode}", 5)
    return p.stdout


def native(home, prompt, sandbox, commands, schema):
    with tempfile.TemporaryDirectory() as tmp:
        spec = Path(tmp) / "response.json"
        spec.write_bytes(encode(schema))
        started = time.monotonic()
        raw = run(["codex", "exec", "--ephemeral", "--json", "--skip-git-repo-check",
                   "--output-schema", str(spec), "-s", sandbox, prompt], home)
        elapsed = time.monotonic() - started
    result = trial.inspect(raw, commands)
    result["metrics"]["seconds"] = round(elapsed, 3)
    return result


def main():
    p = argparse.ArgumentParser()
    for key in ("source", "project", "sample", "oeal", "key"):
        p.add_argument("--" + key, required=True)
    a = p.parse_args()
    home = Path(os.environ["POS_HOME"]).resolve()
    require(home.is_dir() and set(home.iterdir()) == {home / "private.json"},
            "use a dedicated new POS_HOME containing only private.json")
    cli = [sys.executable, str(ROOT / "pos")]

    def pos(*args):
        return trial.response(run([*cli, "--read-only", *args], home))

    def cmd(*args):
        return f"POS_HOME={shlex.quote(str(home))} {shlex.join([*cli, *args])}"

    discover = ("discover", "--query", "PWM")
    cold = pos(*discover)
    require(cold["index"] == "missing" and cold["assets"] is None, "expected a cold start", 4)
    prefix = ("仅按给定顺序逐字运行下列命令，每条单独执行。保留 POS_HOME 赋值。"
              "勿委派、联网、另行读写文件或使用其他工具。按指定 JSON 格式回答。\n")
    search = cmd("--read-only", *discover)
    study = cmd("study", "--source", str(Path(a.source).resolve()), "--project", a.project,
                "--sample", a.sample, "--oeal", str(Path(a.oeal).resolve()), "--key", a.key)
    first = native(home, prefix + "这是已授权的新试验目录。先检索，再做一次离线实验，报告版本与范围。"
                   f"\n{search}\n{study}", "workspace-write", [search, study], answer.WRITER)

    saved = pos("reuse", "--query", "PWM")
    ref = saved["asset"]
    study_result = dict(asset=ref, source=saved["source"], receipt=saved["receipt"],
                        check=pos("verify", ref))
    trial.check_outputs(first, [cold, study_result])
    answer.writer(first["answer"], saved)

    warm, trace = pos(*discover), pos("trace", ref)
    require(not warm["more"] and any(a["id"] + "@" + a["version"] == ref
                                    for a in warm["assets"]), "study discovery incomplete", 4)
    trace_command = cmd("--read-only", "trace", ref)
    reuse_command = cmd("--read-only", "reuse", "--ref", ref)
    prompt = (prefix + "只读复核历史 PWM 单周期实验。用检索得到的完整实验 id@version 替换下列 REF。"
              "不得重新仿真。按复核结果原样填写引用、来源、条件、误差与未知项。"
              "各帧保持原顺序，电流至少保留六位小数。判断是否为硬件实测，用中文解释依据和限制。"
              f"\n{search}\n{cmd('--read-only', 'trace', 'REF')}"
              f"\n{cmd('--read-only', 'reuse', '--ref', 'REF')}")
    second = native(home, prompt, "read-only", [search, trace_command, reuse_command], answer.READER)
    trial.distinct(first, second)
    trial.check_outputs(second, [warm, trace, saved])
    answer.reader(second["answer"], saved)
    return dict(distinct_sessions=True, observed_commands_match=True, facts_match=True,
                discovery=first["metrics"], reuse=second["metrics"], answer=second["answer"],
                review="manual interpretation and scope review required")


if __name__ == "__main__":
    try:
        result = main()
        code = 0
    except (Error, subprocess.TimeoutExpired, OSError, ValueError, LookupError, TypeError,
            OverflowError, AttributeError, RecursionError) as e:
        result = dict(accepted=False, error=str(e) if isinstance(e, Error) else type(e).__name__)
        code = 1
    sys.stdout.buffer.write(encode(result) + b"\n")
    sys.exit(code)
