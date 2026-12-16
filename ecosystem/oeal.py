"""Run the reviewed OEAL model in an isolated import path, with no checkout writes."""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from .archive import blob
from .core import decode, digest, encode, require

REV = "0fa22bb490a06822de37bea952bf38402dd369fd"
FILES = {
    "src/oeal/__init__.py": "c919376461f083fe3128151bba96e468fd115a842f08b2740a824dcb54d148ed",
    "src/oeal/models/__init__.py": "e2b59295bde93e12b922876d581058f3fa578d72234d1a7ee72aa74938fbe57d",
    "src/oeal/models/pmsm.py": "494ca5dd0bfeb062340ed3f2d67f814ad6afdd3f65e3fa44fcf35eb05e0e404f",
    "examples/pmsm_step.json": "915e44c181db2f2bd5fd1196f909056d0b55a5b65f45441521259b1dd41e2f08",
}


def run(root, evidence, timeout, *, placement=False):
    with tempfile.TemporaryDirectory() as tmp:
        for name, sha in FILES.items():
            data = blob(root, REV, name, timeout)
            require(digest(data) == sha, "unreviewed model file", 4)
            dest = Path(tmp) / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT") if k in os.environ}
        env["OPENBLAS_NUM_THREADS"] = "1"
        # A relative PATH entry can leave sys.executable relative to the caller.
        # Keep the virtual environment's symlink when changing directory.
        python = str(Path(sys.executable).absolute())
        command = [python, "-I", "-B", str(Path(__file__).with_name("simulate.py").resolve())]
        if placement:
            command.append("--placement")
        process = subprocess.run(command,
                                 input=encode(evidence["frames"]), capture_output=True,
                                 timeout=timeout, check=True, cwd=tmp, env=env)
        return decode(process.stdout)
