"""Opt-in native trial. First session runs the study. Second sees only the question."""
import argparse
import json
import os
import shlex
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def run(cmd, home):
    p = subprocess.run(cmd, cwd=home, env={**os.environ, "POS_HOME": str(home)},
                       capture_output=True, timeout=210, stdin=subprocess.DEVNULL, text=True)
    if p.returncode:
        detail = (p.stderr + p.stdout).lower()
        if "401" in detail or "sign in again" in detail:
            raise RuntimeError("native authentication failed")
        raise RuntimeError(f"{Path(cmd[0]).name} exited {p.returncode}")
    return p.stdout


def native(home, prompt, sandbox, commands):
    started = time.monotonic()
    raw = run(["codex", "exec", "--ephemeral", "--json", "--skip-git-repo-check",
               "-s", sandbox, prompt], home)
    events = [json.loads(line) for line in raw.splitlines() if line]
    thread = next(e["thread_id"] for e in events if e["type"] == "thread.started")
    items = [e["item"] for e in events if e["type"] == "item.completed"]
    calls = [i for i in items if i["type"] == "command_execution" and i.get("exit_code") == 0]
    cursor = iter(calls)
    for cmd in commands:
        if not any("pos" in i["command"] and cmd in i["command"] for i in cursor):
            raise RuntimeError("missing successful ordered CLI calls")
    answer = [i["text"] for i in items if i["type"] == "agent_message"][-1]
    usage = next(e.get("usage") for e in events if e["type"] == "turn.completed")
    return thread, answer, dict(seconds=round(time.monotonic() - started, 3), usage=usage,
                                calls=len(calls))


def main():
    p = argparse.ArgumentParser()
    for key in ("source", "project", "sample", "oeal", "key"):
        p.add_argument("--" + key, required=True)
    a = p.parse_args()
    home = Path(os.environ["POS_HOME"]).resolve()
    if not home.is_dir() or set(home.iterdir()) != {home / "private.json"}:
        raise RuntimeError("use a dedicated new POS_HOME containing only private.json")
    cli = [sys.executable, str(ROOT / "pos")]

    def pos(*args):
        return json.loads(run([*cli, *args], home))["data"]

    if pos("assets", "--query", "PWM"):
        raise RuntimeError("expected a cold start")
    study = shlex.join([*cli, "study", "--source", str(Path(a.source).resolve()),
                        "--project", a.project, "--sample", a.sample,
                        "--oeal", str(Path(a.oeal).resolve()), "--key", a.key])
    prefix = (f"仅调用 POS_HOME={shlex.quote(str(home))} {shlex.join(cli)}。"
              "每条命令单独运行，保留 POS_HOME 赋值。勿委派、联网、直接读写文件或查看其他来源。")
    first, discovery, a1 = native(home, prefix + "先查 capabilities，再查 assets --query PWM。"
                                  "若无历史结果，做一次离线实验，执行以下命令并报告完整实验引用和范围。"
                                  f"\nPOS_HOME={shlex.quote(str(home))} {study}",
                                  "workspace-write", ["capabilities", "assets", "study"])
    assets = pos("--read-only", "assets", "--query", "pwm.pulse")
    if len(assets) != 1:
        raise RuntimeError("expected one study result")
    ref = assets[0]["id"] + "@" + assets[0]["version"]
    if ref not in discovery:
        raise RuntimeError("first session did not report the stored version")
    check = pos("--read-only", "verify", ref)
    second, answer, a2 = native(home, prefix + "使用 --read-only 依次查 assets、trace 和 verify，"
                              "找历史 PWM 单周期实验，不重新仿真。报告完整实验与证据引用、各帧时刻、"
                              "周期、占空比、周期末 d 轴电流（小数点后六位），说明是否属于真机实测。",
                              "read-only", ["assets", "trace", "verify"])
    required = [ref, assets[0]["dependencies"][0], "仿真"]
    for case in check["cases"]:
        required += [f"{case['final_id_a']:.6f}", str(case["duty_pct"]) + "%"]
    if first == second or not all(s in answer for s in required):
        raise RuntimeError("fresh-session evidence incomplete")
    print(json.dumps(dict(distinct_sessions=True, discovery=a1, reuse=a2, answer=answer,
                          review="manual scope and units review required"), ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, subprocess.TimeoutExpired, OSError, ValueError, LookupError, StopIteration) as e:
        print(json.dumps({"accepted": False, "error": str(e) if isinstance(e, RuntimeError)
                          else type(e).__name__}))
        sys.exit(1)
