"""Run the two native plans and host verification in one isolated interpreter."""
import json
import sys
from pathlib import Path


def main():
    # Caller creates a fresh working directory with only the two pinned modules and metric.
    sys.path.insert(0, str(Path.cwd()))
    from pipeline import plan, verify

    host, bench, evidence = json.load(sys.stdin.buffer)
    decisions = [plan(host), plan(bench), verify(host, evidence, Path.cwd())]
    json.dump(decisions, sys.stdout, allow_nan=False)


if __name__ == "__main__":
    main()
