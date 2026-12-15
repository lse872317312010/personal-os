"""Read fixed B1 summaries, or opt in to real runs from the pinned OEAL checkout."""
import math
import os
import sys
from itertools import pairwise, product
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ecosystem import archive, oeal as model
from ecosystem.cli import Parser, respond
from ecosystem.core import decode, require
from ecosystem.tests import b1_margins
from integrations import oeal_b1 as history

RATES = (50., 2000.)
GOAL = "606ca202c8744859ea566fc9182eabd842154fa9b4be89e00532c7fdb24c2934"


def main():
    parser = Parser(description=__doc__)
    parser.add_argument("study", choices=("review", "cross", "full", *b1_margins.BATCHES))
    parser.add_argument("output", nargs="?", type=Path, help="new directory for runs only")
    args = parser.parse_args()
    if args.study == "review":
        require(args.output is None, "review takes no output directory")
        return b1_margins.review(GOAL, model.REV)
    require(args.output is not None, "new runs require an output directory")
    root = Path.cwd()
    target = args.output.resolve()
    require(not args.output.is_symlink() and root not in target.parents and
            Path(__file__).resolve().parents[2] not in target.parents,
            "choose an external output directory")
    rev = archive.head(root, 10)
    require(rev == model.REV and not archive.git(root, 10, "status", "--porcelain"),
            "expected clean pinned OEAL checkout")
    import oeal
    from oeal.agent_tools import create_experiment_tools
    from oeal.ir import document_hash

    require(Path(oeal.__file__).resolve() == root / "src/oeal/__init__.py", "wrong OEAL runtime")
    goal = decode((root / history.GOAL).read_bytes())
    require(document_hash(goal) == GOAL, "wrong protected goal")
    records = {}
    if args.study == "cross":
        prior = history.study(root)
        require(prior["goal_sha256"] == GOAL, "wrong archive goal")
        for case in prior["cases"]:
            proposal = case["proposal"]
            key = (proposal["bandwidth_per_s"], proposal["tracking_rate_per_s"])
            records[key] = dict(case, source=prior["source_commit"], origin="archive")
        require(set(records) == {(x, x) for x in RATES}, "unexpected historical pair")

    # Native OEAL reads GITHUB_SHA for provenance. This is a standalone process.
    os.environ["GITHUB_SHA"] = rev
    target.mkdir(mode=0o700)
    tools = create_experiment_tools(goal, target / "ledger")
    batch = b1_margins.BATCHES.get(args.study)
    pairs = list(product(batch, (2000.,)) if batch else product(RATES, repeat=2))
    for bw, tracking in pairs:
        if (bw, tracking) in records:
            continue
        proposal = dict(bandwidth_per_s=bw, tracking_rate_per_s=tracking)
        spec = tools.propose_change(proposal)
        raw = tools.run_experiment(spec)
        verdict = tools.verify_change(spec, raw)
        require(raw["source_commit"] == rev and verdict["result_sha256"] == document_hash(raw)
                and raw["experiment_sha256"] == verdict["experiment_sha256"] == document_hash(spec)
                and verdict["evidence_level"] == "model_simulated", "OEAL evidence mismatch")
        rows = raw["samples"]
        records[bw, tracking] = dict(verdict, proposal=proposal, samples_sha256=document_hash(rows),
                                     run_record=document_hash(dict(experiment=spec, result=raw)),
                                     verification_record=document_hash(verdict),
                                     points=len(rows), source=rev, origin="new",
                                     iq_at_6ms_a=rows[120][2], estimated_s=math.log(50) / bw)

    # These comparisons only summarize decisions. Never reissue verification for an archive.
    order = list(pairwise(range(len(pairs)))) if batch else [(0, 1), (2, 3), (0, 2), (1, 3)]
    rows = [records[key] for key in pairs]
    comparison = [dict(left=i, right=j, **tools.compare_results(rows[i], rows[j]),
                       same_samples=rows[i]["samples_sha256"] == rows[j]["samples_sha256"])
                  for i, j in order]
    return dict(goal_sha256=GOAL, study=args.study, cases=rows, comparisons=comparison,
                scope="simulation", evidence_level="model_simulated")


if __name__ == "__main__":
    sys.exit(respond(main))
