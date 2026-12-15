"""Create a local-only project overlay from named, authorized Git checkouts."""
import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ecosystem.archive import head
from ecosystem.core import Error, catalog, directory, require, validate


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("--archive", type=Path, required=True,
                        help="offline frame project, directory basename is project ID")
    parser.add_argument("other", type=Path, nargs="*", help="other private projects for L1")
    args = parser.parse_args()
    home = directory()
    projects, _, _ = catalog(home)
    local = []
    for path in [args.archive, *args.other]:
        path = path.resolve()
        require(path.name not in projects, "duplicate project", 4)
        revision = head(path, 10)
        doc = dict(schema="pos.project/1", id=path.name, version=revision,
                   role="本地归档，仅按次核对" if not local else "本地项目，待审查",
                   category="local", entry=path.as_uri(), authority=path.as_uri(),
                   repository=None, level="L1" if local else "L2", dependencies=[])
        validate("project", doc)
        projects[path.name] = doc
        local.append(doc)
    with (home / "private.json").open("x", encoding="utf-8") as out:
        json.dump(local, out, ensure_ascii=False, indent=2)
    print(f"Registered {len(local)} local projects")


if __name__ == "__main__":
    try:
        main()
    except FileExistsError:
        sys.exit("Overlay already exists. Use a separate POS_HOME or review the existing file.")
    except Error as error:
        sys.exit(str(error))
