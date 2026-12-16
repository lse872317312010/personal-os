"""One trusted local directory. Each slot can be published only once."""
import errno
import os
import re
import stat
import tempfile
from pathlib import Path

from .core import Error, digest, require

_JOB = r"pwm-[0-9a-f]{32}"
_ENTRY = re.compile(rf"({_JOB})\.(.*)\.json", re.DOTALL)
_LIMIT = 4096


def _check_job(job):
    require(isinstance(job, str) and re.fullmatch(_JOB, job), "invalid portable job")


def _reparse(info):
    return getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT


# Windows rename refuses existing names. Moving the file also avoids having to
# delete a temporary hard link while a reader holds the newly published file.
# POSIX rename can replace an existing destination, so use link there instead.
_publish = os.rename if os.name == "nt" else os.link


def _sync_directory(root):
    if os.name == "posix":
        fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        except OSError as exc:
            if exc.errno not in (errno.EINVAL, errno.ENOTSUP):
                raise
        finally:
            os.close(fd)


class Directory:
    def __init__(self, root: Path):
        self.root = root.absolute()
        self._identity = self._check_root()

    def _check_root(self):
        try:
            info = self.root.lstat()
        except FileNotFoundError as exc:
            raise Error("missing portable directory", 3) from exc
        require(stat.S_ISDIR(info.st_mode) and not _reparse(info), "invalid portable directory", 4)
        if os.name == "posix":
            require(info.st_uid == os.getuid() and not info.st_mode & 0o077,
                    "require owner-only portable directory (0700)", 4)
        return info

    def _slots(self, target=None):
        require(os.path.samestat(self._identity, self._check_root()), "portable directory changed", 4)
        seen = {}
        for name in os.listdir(self.root):
            match = _ENTRY.fullmatch(name)
            if not match or target is not None and match[1] != target:
                continue
            job, slot = match.groups()
            indices = seen.setdefault(job, set())
            require(re.fullmatch("[0-9]", slot) and slot not in indices, "invalid portable slot", 4)
            indices.add(slot)

        # A concurrent append may be visible before its predecessor in the listing.
        # Probe the whole prefix directly after observing its highest slot.
        result = {}
        for job, indices in seen.items():
            paths = result[job] = []
            identities = set()
            for index in range(int(max(indices)) + 1):
                path = self.root / f"{job}.{index}.json"
                try:
                    info = path.lstat()
                except FileNotFoundError as exc:
                    raise Error("missing portable slot", 4) from exc
                identity = info.st_dev, info.st_ino
                require(stat.S_ISREG(info.st_mode) and not _reparse(info) and 0 < info.st_size <= _LIMIT
                        and identity not in identities, "invalid portable record", 4)
                identities.add(identity)
                paths.append(path)
        return result

    def ids(self) -> list[str]:
        return sorted(self._slots())

    def read(self, job) -> list[bytes]:
        _check_job(job)
        return self._records(job)

    def _records(self, job):
        records = []
        for path in self._slots(job).get(job, []):
            with path.open("rb") as source:
                raw = source.read(_LIMIT + 1)
            require(0 < len(raw) <= _LIMIT, "invalid portable record size", 4)
            records.append(raw)
        return records

    def append(self, job, index, raw, *, expected=()) -> None:
        _check_job(job)
        require(type(index) is int and 0 <= index <= 9, "invalid portable index")
        require(isinstance(raw, bytes) and 0 < len(raw) <= _LIMIT, "invalid portable record")
        # A delayed append can target a different history at the very same slot.
        # All published entries are immutable. Exclusive creation below arbitrates
        # other writers that passed this check against the same prefix.
        # Reopen the destination. A client-facing read may have been cached.
        rows = self._records(job)
        require(len(rows) == index and expected == tuple(digest(row) for row in rows),
                "portable history changed", 4)
        target = self.root / f"{job}.{index}.json"
        temp = tempfile.NamedTemporaryFile(dir=self.root, prefix=".pending-", delete=False)
        try:
            with temp:
                temp.write(raw)
                temp.flush()
                os.fsync(temp.fileno())
            try:
                _publish(temp.name, target)
            except FileExistsError as exc:
                raise Error("portable slot already claimed", 4) from exc
        finally:
            Path(temp.name).unlink(missing_ok=True)
        _sync_directory(self.root)
