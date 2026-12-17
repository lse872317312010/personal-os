"""Optional, offline catalog load test. No credentials, GitHub access or output files.

Run from the repository root with python3 -B -S -m ecosystem.tests.scale_owner
--rows 100000. The fixture is constructed in memory; only the final append is
measured as a write. Transport limits are tested separately in test_owner_store.
"""
import argparse
import os
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch

from ecosystem import cli, portable
from ecosystem.core import digest, encode, require
from ecosystem.tests.test_owner_vault import Memory, SITE, sample
from ecosystem.tests.test_owner_view import current
from integrations.codex import owner_view
from integrations.github import catalog_pages, finding, owner_session, vault


class Offline(Memory):
    def __init__(self):
        super().__init__()
        self.reads = []

    def read(self, commit, path):
        self.reads.append(path)
        return super().read(commit, path)


def _card(n, sources):
    # Six in each group of eight refer to the same original. Some cards
    # also cite other receipts. No new experiment is implied.
    block, slot = divmod(n - 1, 8)
    others = 0 if slot < 3 else slot - (2 if slot < 6 else 5)
    parents = sources[:int(slot < 6)] + [sources[1 + (block + slot + j) % 7] for j in range(others)]
    return finding.capture(dict(title=f"合成样本 {n:08d}", kind=("method", "question")[n % 2],
                                statement="按回执核对仿真", conditions="固定公开波形",
                                limits="仅合成测试", next="核对时刻", evidence=parents))


def run(total):
    require(513 <= total <= 190_000, "use 513 to 190000 rows")
    store = Offline()
    writer = vault.Vault(store, initialize=True, site=SITE)
    sources = list(writer.rows)
    for i in range(1, 8):
        sources.append(writer.stage("pwm.pulse", sample(f"sim-{i:064x}")))
    cards = total - len(sources)
    for n in range(1, cards + 1):
        last = writer.stage("finding", _card(n, sources))
    manifest, fixture = writer.changes()
    store.history[0].update(fixture)
    commit = store.head()
    del fixture, writer
    require(manifest["total"] == total and manifest["schema"] == catalog_pages.SCHEMA, "invalid fixture")
    store.reads.clear()
    with tempfile.TemporaryDirectory() as tmp:
        missing = Path(tmp) / "fresh-workspace"

        def query(*args):
            with patch.object(owner_session, "Store", return_value=store), \
                    patch.dict(os.environ, POS_HOME=str(missing)), \
                    patch.object(sys, "argv", ["pos", "--read-only", "vault", *args]):
                return cli.execute()

        start = time.monotonic()
        hit = query("recall", "--query", f"找《合成样本 {cards:08d}》这张卡片", "--check-matches")
        elapsed = time.monotonic() - start
        reads = sum(p.startswith(("records/", "experiments/")) for p in store.reads)
        require(hit["state"] == "rechecked" and hit["selected"] == last and not hit["reexecuted"]
                and len(hit["supporting"]) + 1 == reads and hit["commit"] == commit, "wrong candidate")
        store.reads.clear()
        tail = query("recall", "--query", "研究卡片", "--check-matches", "--commit", commit,
                     "--offset", str(cards - 1))
        require(tail["match_total"] == cards and len(tail["matches"]) == 1 and not tail["more"]
                and tail["state"] == "multiple" and not tail["checked"] and tail["selected"] is None
                and not any(p.startswith(("records/", "experiments/")) for p in store.reads), "unsafe selection")
        store.reads.clear()
        original = query("recall", "--ref", portable.ASSET)
        require(original["selected"] == sources[0] and original["result"]["receipt"] == portable.ORIGINAL
                and original["result"]["asset"] == portable.ASSET and not original["reexecuted"]
                and not any(p.startswith("records/pwm.pulse/") for p in store.reads), "wrong Site original")
        linked = query("list", "--evidence", sources[0], "--limit", "8")
        require(linked["entry_total"] == original["finding_total"] >= cards * 0.7 and len(linked["entries"]) == 8
                and linked["more"] and not missing.exists() and not store.writes, "incomplete search")
    reader = vault.Vault(store)
    result = owner_view.prepare(reader, commit, current())
    require(result["catalog_sha256"] == hit["catalog_sha256"] and result["total"] == total
            and digest(vault.serialize(manifest)) == result["catalog_sha256"], "wrong navigation")
    added = reader.stage("finding", _card(cards + 1, sources))
    _, files = reader.changes()
    require(len(files) == 4 and sum(p.startswith("catalog/pages/") for p in files) == 1, "excessive changes")
    require(reader.publish()["added"] == [added] and store.writes == 1, "append failed")
    del reader
    check = f"找《合成样本 {cards+1:08d}》这张卡片"
    require(vault.Vault(store).recall(query=check)["selected"] == added
            and vault.Vault(store, commit=commit).recall(query=check)["state"] == "no_match", "lost version")
    return dict(offline=True, rows=total, pages=len(manifest["pages"]),
                page_bytes=sum(p["size"] for p in manifest["pages"]), cold_lookup_ms=round(1000*elapsed),
                record_reads=reads, reply_bytes=len(encode(hit)), related=linked["entry_total"],
                snapshot_bytes=result["snapshot_bytes"], append_files=len(files), history_checked=True,
                site_reference_checked=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, default=10000)
    print(encode(run(parser.parse_args().rows)).decode())
