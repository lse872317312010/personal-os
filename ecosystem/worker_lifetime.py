"""Linux CLI lifetime across PID namespaces sharing one local index."""
import errno
import os
import secrets
import stat
import sys

from .core import require

LINUX = sys.platform == "linux"
# A byte past EOF needs no storage, but filesystems still bound the seek.
OFFSET_BITS = 31
_command_pid = None
_held = None


def enter_cli():
    """Only the dedicated one-command process can promise this lifetime."""
    global _command_pid
    _command_pid = os.getpid()


def scope():
    if not LINUX:
        return None
    try:
        if os.readlink("/proc/self") != str(os.getpid()):
            return None
        return [os.stat("/proc/self/ns/pid").st_ino, os.stat("/proc").st_dev]
    except OSError:
        return None


def _identity(info):
    if (stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size == 0
            and info.st_uid == os.getuid() and not info.st_mode & 0o077):
        # Unlink followed by creation can recycle an inode. Metadata changes
        # also invalidate the marker rather than inferring release.
        return [info.st_dev, info.st_ino, info.st_ctime_ns]
    return None


def record(home):
    """Acquire before committing work.start. Keep the raw fd until process exit."""
    global _held
    if not LINUX:
        return {}
    info = dict(pid_scope=scope())
    if _command_pid != os.getpid():
        return info
    require(_held is None, "worker already bound to an attempt", 4)
    path = home / "worker.lock"
    try:
        # Never open an alias of the SQLite index, even temporarily.
        require(_identity(path.lstat()), "invalid worker lock", 4)
    except FileNotFoundError:
        pass
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        identity = _identity(os.fstat(fd))
        require(identity and identity == _identity(path.lstat()), "invalid worker lock", 4)
        offset = secrets.randbits(OFFSET_BITS)
        os.lseek(fd, offset, os.SEEK_SET)
        os.lockf(fd, os.F_TLOCK, 1)
    except BaseException:
        os.close(fd)
        raise
    # Python opens descriptors non-inheritable. This lock outlives the DB
    # transaction, registry.close and any blocked final stdout pipe write.
    _held = os.getpid(), fd, identity, offset
    return dict(info, worker_lock=dict(file=identity, offset=offset))


def occupied(home, start):
    """Non-mutating F_TEST. Missing or different files give no exit evidence."""
    marker = start.get("worker_lock")
    if not (LINUX and home is not None and isinstance(marker, dict)):
        return None
    offset = marker.get("offset")
    if type(offset) is not int or not 0 <= offset < 2**OFFSET_BITS:
        return None
    fd = None
    try:
        path = home / "worker.lock"
        identity = _identity(path.lstat())
        if not identity or marker.get("file") != identity:
            return None
        # POSIX byte locks are process-wide. Closing ANY descriptor on the
        # same inode would release our own lock. F_TEST also ignores our own.
        if _held and _held[0] == os.getpid():
            if _held[2] != identity:
                return None
            if _held[3] == offset:
                return True
            current = _held[1]
        else:
            fd = current = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        if _identity(os.fstat(current)) != identity:
            return None
        os.lseek(current, offset, os.SEEK_SET)
        try:
            os.lockf(current, os.F_TEST, 1)
        except OSError as exc:
            return True if exc.errno in (errno.EACCES, errno.EAGAIN) else None
        return False if _identity(path.lstat()) == identity else None
    except (OSError, OverflowError):
        return None
    finally:
        if fd is not None:
            os.close(fd)
