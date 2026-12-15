"""Shared read-only selection of a rechecked pulse study for local applications."""
from pathlib import Path

from ecosystem import handoff
from ecosystem.core import Registry, directory, require
from ecosystem.reuse import reuse


def add_source(parser):
    selector = parser.add_mutually_exclusive_group(required=True)
    selector.add_argument("--ref")
    selector.add_argument("--query")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--from-git", type=Path)
    source.add_argument("--from-github", action="store_true")
    parser.add_argument("--commit", help="pin the Git source revision")
    parser.add_argument("--receipt", help="pin the original simulation execution")


def read_basis(args):
    if args.from_github:
        from integrations.github.reuse import recover
        return recover(args.ref, args.query, args.commit, receipt_id=args.receipt)
    elif args.from_git is not None:
        return handoff.from_git(args.from_git, args.commit, args.ref, args.query, 30,
                                 receipt_id=args.receipt)
    else:
        require(args.commit is None, "--commit requires a Git source")
        reg = Registry(directory(True), readonly=True)
        try:
            return reuse(reg, ref=args.ref, query=args.query, receipt_id=args.receipt)
        finally:
            reg.db.close()


def link_original(reg, basis):
    """Keep the original dependency, or a candidate summary of a rechecked Git projection."""
    if basis["rechecked"] == "committed_projection":
        return reg._projection("pwm.snapshot", "personal-os", "evidence", "历史仿真只读摘要",
                               basis["commit"] + ":" + basis["file"],
                               "仅投影复核，来源未独立认证", [], basis)
    return basis["asset"]
