"""One approved pulse projection. No upload, shell execution, or local trust import."""
import os
import re
import stat
from pathlib import PurePosixPath

from . import archive, oeal
from .core import content_version, decode, digest, encode, require
from .reuse import check_origin, origin, select, summary
from .verification import FRAME_CONDITIONS, PULSE_CONDITIONS, check_result, inspect_pulse

FOLDER = "experiments/pwm.pulse"
FORMAT = "pos.pulse-handoff/1"
ID = r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}"
HEX = r"[0-9a-f]{64}"
MAX_HANDOFF_BYTES = 2_000_000


def _keys(value, names):
    require(type(value) is dict and set(value) == set(names.split()), "unexpected fields", 4)


def _text(pattern, value):
    require(type(value) is str and re.fullmatch(pattern, value), "unexpected identifier", 4)


def _check_projection(project, evidence):
    _text(ID, project)
    _keys(evidence, "revision sample index index_sha256 frames")
    _text(r"[0-9a-f]{40}|[0-9a-f]{64}", evidence["revision"])
    _text(ID, evidence["sample"])
    _text(HEX, evidence["index_sha256"])
    require(evidence["index"] == "data/evidence.jsonl" and
            type(evidence["frames"]) is list and len(evidence["frames"]) == 2,
            "unexpected archive layout", 4)
    for f in evidence["frames"]:
        _keys(f, "id line at_s high_ms period_ms duty_pct media media_sha256 ocr ocr_sha256")
        _text(ID, f["id"])
        require(type(f["line"]) is int and f["line"] > 0, "invalid evidence line", 4)
        for key in ("ocr", "media"):
            _text(r"[a-zA-Z0-9_./-]{1,256}", f[key])
            path = PurePosixPath(f[key])
            require(not path.is_absolute() and path.parts and ".." not in path.parts and
                    str(path) == f[key], "invalid locator", 4)
            _text(HEX, f[key + "_sha256"])
    require(evidence["frames"][0]["line"] != evidence["frames"][1]["line"],
            "duplicate evidence line", 4)


def inspect_record(doc, ref):
    """Reconstruct the exact two local versions and independently evaluate every sample."""
    _keys(doc, "schema audience project evidence model step_s python numpy traces check receipt")
    require(doc["schema"] == FORMAT and doc["audience"] == "owner-private",
            "wrong handoff version or audience", 4)
    project, evidence = doc["project"], doc["evidence"]
    _check_projection(project, evidence)
    for key in ("python", "numpy"):
        _text(r"[0-9][0-9a-zA-Z.+-]{0,31}", doc[key])
    cases = []
    require(type(doc["traces"]) is list and len(doc["traces"]) == 2, "incomplete traces", 4)
    for frame, pairs in zip(evidence["frames"], doc["traces"], strict=True):
        require(type(pairs) is list and 1 < len(pairs) <= 10001 and
                all(type(pair) is list and len(pair) == 2 for pair in pairs), "bad trajectory", 4)
        cases.append(dict(frame=frame["id"], trace=[[*pair, 0.0, 0.0, 0.0, 0.0] for pair in pairs]))
    output = dict(model=doc["model"], step_s=doc["step_s"], numpy=doc["numpy"],
                  python=doc["python"], cases=cases)
    result = dict(output=output, check=doc["check"], files=oeal.FILES, revision=oeal.REV)
    check = check_result(evidence, result)
    parent = "pwm.frames@" + content_version(
        project, evidence["revision"] + ":" + evidence["index"], FRAME_CONDITIONS,
        [], digest(encode(evidence)))
    expected = "pwm.pulse@" + content_version(
        "open-engineering-agent-lab", oeal.REV + ":examples/pmsm_step.json", PULSE_CONDITIONS,
        [parent], digest(encode(result)))
    require(ref == expected, "study reference does not match contents", 4)
    check_origin(doc["receipt"], parent, ref)
    return summary(evidence, check, doc["receipt"])


def prepare(reg, ref, *, receipt_id=None):
    """No private catalog, command history, credentials, unrelated assets, or raw media."""
    asset, source, evidence, _ = inspect_pulse(reg, ref)
    project = reg.projects.get(source["project"])
    require(project and project["level"] in ("L2", "L3") and
            project["version"] == evidence["revision"], "source project not current", 4)
    receipt = origin(reg, ref, asset["dependencies"][0], receipt_id=receipt_id)
    result = reg.payload(ref)
    output = result["output"]
    # The other four columns are exactly 0.0 in this experiment. Round-trip the
    # version before emitting anything, so lossy compression cannot pass.
    doc = dict(schema=FORMAT, audience="owner-private", project=source["project"],
               evidence=evidence, model=output["model"], step_s=output["step_s"],
               python=output["python"], numpy=output["numpy"],
               traces=[[row[:2] for row in case["trace"]] for case in output["cases"]],
               check=result["check"], receipt=receipt)
    inspect_record(doc, ref)
    return doc


def references(paths):
    return sorted("pwm.pulse@" + path.rsplit("/", 1)[1][:-5] for path in paths
                  if re.fullmatch(re.escape(FOLDER) + "/" + HEX + r"\.json", path))


def listing(paths, revision):
    return dict(schema="pos.study-index/1", commit=revision, refs=references(paths),
                verified=False)


def locate(paths, ref, query):
    require((ref is None) != (query is None), "choose a reference or search term")
    if ref is None:
        ref = select(references(paths), query)
    _text(r"pwm\.pulse@" + HEX, ref)
    path = f"{FOLDER}/{ref.split('@')[1]}.json"
    require(path in paths, "study not found at commit", 3)
    return ref, path


def _projection(raw, ref, receipt_id):
    require(len(raw) <= MAX_HANDOFF_BYTES, "oversized handoff", 4)
    record = decode(raw)
    _keys(record, "schema ok data")
    require(record["schema"] == "pos.cli/1" and record["ok"] is True, "invalid envelope", 4)
    info = inspect_record(record["data"], ref)
    require(receipt_id is None or info["receipt"] == receipt_id,
            "stored receipt differs from requested run", 4)
    return dict(info, sharing="owner-private", sha256=digest(raw), matches_catalog=None,
                origin_authenticated=False)


def read_record(raw, revision, ref, path, *, receipt_id=None):
    return dict(_projection(raw, ref, receipt_id), rechecked="committed_projection",
                commit=revision, file=path)


def read_input(stream, limit, timeout):
    """Read one binary input. A pipe needs EOF even after syntactically complete JSON."""
    if timeout is None:
        return stream.read(limit + 1)
    require(1 <= timeout <= 300, "input timeout must be 1..300 seconds")
    fd = stream.fileno()
    mode = os.fstat(fd).st_mode
    if not (stat.S_ISFIFO(mode) or stat.S_ISSOCK(mode)):
        return stream.read(limit + 1)
    import threading

    data = bytearray()
    finished = False

    def read_pipe():
        nonlocal finished
        # These one-shot CLIs have not buffered any stdin. A blocked buffered
        # reader can deadlock interpreter shutdown after a timeout.
        try:
            while len(data) <= limit:
                chunk = os.read(fd, min(65536, limit + 1 - len(data)))
                if not chunk:
                    break
                data.extend(chunk)
        except OSError:
            return
        finished = True

    reader = threading.Thread(target=read_pipe, daemon=True)
    reader.start()
    reader.join(timeout)
    require(not reader.is_alive(), "input pipe timed out", 5)
    require(finished, "input pipe unavailable", 5)
    return bytes(data)


def from_stream(stream, ref, pin, *, receipt_id=None, timeout=None):
    """Check one owner-supplied file against independent pins, with no Git claims."""
    _text(r"pwm\.pulse@" + HEX, ref)
    _text(HEX, pin)
    if receipt_id is not None:
        _text("sim-" + HEX, receipt_id)
    require(not stream.isatty(), "provide a file or a closed-ended pipe")
    raw = read_input(stream, MAX_HANDOFF_BYTES, timeout)
    require(0 < len(raw) <= MAX_HANDOFF_BYTES and digest(raw) == pin,
            "invalid handoff length or digest", 4)
    return dict(_projection(raw, ref, receipt_id), rechecked="supplied_projection",
                commit=None, file=None)


def from_git(root, commit, ref, query, timeout, *, list_only=False, receipt_id=None):
    """Read only committed Git blobs. A private checkout is supplied by the owner."""
    require(not list_only or receipt_id is None, "--list does not read receipts")
    revision = commit if commit is not None else archive.head(root, timeout)
    _text(r"[0-9a-f]{40}|[0-9a-f]{64}", revision)
    require(archive.git(root, timeout, "cat-file", "-t", revision).strip() == b"commit",
            "expected a commit", 4)
    files = archive.git(root, timeout, "ls-tree", "-z", revision, FOLDER + "/")
    paths = [row.split(b"\t", 1)[1].decode("ascii") for row in files.split(b"\0")
             if row.startswith((b"100644 blob ", b"100755 blob ")) and row.isascii()]
    if list_only:
        return listing(paths, revision)
    ref, path = locate(paths, ref, query)
    return read_record(archive.blob(root, revision, path, timeout), revision, ref, path,
                       receipt_id=receipt_id)
