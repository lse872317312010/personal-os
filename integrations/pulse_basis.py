"""Shared read-only selection of a rechecked pulse study for local applications."""
import sys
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
    source.add_argument("--from-stdin", metavar="SHA256",
                        help="check one supplied file with --ref, read only")
    parser.add_argument("--input-timeout", type=int, help="seconds for --from-stdin pipes (default 10)")
    parser.add_argument("--commit", help="pin the Git source revision")
    parser.add_argument("--receipt", help="pin the original simulation execution")


def read_basis(args):
    if args.from_stdin is not None:
        require(args.ref is not None and args.commit is None and args.key is None,
                "--from-stdin needs --ref and excludes --commit and --key")
        return handoff.from_stream(sys.stdin.buffer, args.ref, args.from_stdin,
                                   receipt_id=args.receipt,
                                   timeout=10 if args.input_timeout is None else args.input_timeout)
    require(args.input_timeout is None, "--input-timeout requires --from-stdin")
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
    require(basis["rechecked"] == "stored_projection", "supplied files are read-only")
    return basis["asset"]
