"""Best-effort, local measurements. Never enumerate processes or send signals."""
import os
import platform
import shutil
from pathlib import Path

from . import worker_lifetime

try:
    import psutil
except ImportError:
    psutil = None

MIB = 1024 * 1024


def process_birth():
    if psutil is not None:
        try:
            return psutil.Process().create_time()
        except (OSError, psutil.Error):
            pass
    return None


def process_sample(start, *, home=None):
    """Only inspect the worker recorded for this attempt. A PID can be recycled."""
    unknown = dict(present=None, rss_bytes=None)
    if not start:
        return unknown
    if psutil is None or start.get("process_birth") is None:
        if worker_lifetime.occupied(home, start) is True:
            return dict(present=True, rss_bytes=None)
        return unknown
    if "pid_scope" in start or (worker_lifetime.LINUX and home is not None):
        observed = worker_lifetime.scope()
        if not observed or observed != start.get("pid_scope"):
            # A PID hidden by a sandbox is not evidence of process exit.
            return dict(present=worker_lifetime.occupied(home, start), rss_bytes=None)
    sample = _sample_pid(start, unknown)
    if sample["present"] is not True and worker_lifetime.occupied(home, start) is True:
        # A hidden process or a change in the reported boot time must not
        # override positive lifetime evidence even in the same namespace.
        return dict(present=True, rss_bytes=None)
    return sample


def _sample_pid(start, unknown):
    try:
        worker = psutil.Process(start["pid"])
        if worker.create_time() != start["process_birth"] or worker.status() == psutil.STATUS_ZOMBIE:
            return dict(present=False, rss_bytes=None)
        try:
            rss = worker.memory_info().rss
        except psutil.AccessDenied:
            # Inability to read RSS does not erase a positive process match.
            rss = None
        if not worker.is_running():
            return dict(present=False, rss_bytes=None)
        return dict(present=True, rss_bytes=rss)
    except psutil.NoSuchProcess:
        return dict(present=False, rss_bytes=None)
    except (OSError, psutil.Error, ValueError):
        return unknown


def _reduce_limit(current, value):
    return value if current is None else min(current, value)


def cgroup_limits(root=Path("/sys/fs/cgroup"), membership=Path("/proc/self/cgroup")):
    """Take the strictest visible cgroup v2 CPU quota and memory headroom."""
    cpu = memory = None
    try:
        lines = membership.read_text().splitlines()
        path = Path(next(line[3:] for line in lines if line.startswith("0::/")))
    except (OSError, StopIteration, UnicodeError):
        return cpu, memory
    if ".." in path.parts:
        return cpu, memory
    directory = root
    for part in ("", *path.parts[1:]):
        directory = directory / part
        try:
            quota, period = (directory / "cpu.max").read_text().split()
            if quota != "max" and int(period) > 0 and int(quota) >= 0:
                cpu = _reduce_limit(cpu, int(quota) / int(period))
        except (OSError, ValueError, OverflowError):
            pass
        try:
            limit = (directory / "memory.max").read_text().strip()
            if limit != "max":
                used = int((directory / "memory.current").read_text())
                memory = _reduce_limit(memory, max(0, int(limit) - used))
        except (OSError, ValueError):
            pass
    return cpu, memory


def observe(home):
    cpu = os.cpu_count()
    free_disk = available = charged = plugged = None
    try:
        free_disk = shutil.disk_usage(home).free
    except OSError:
        pass
    if psutil is not None:
        try:
            cpu = len(psutil.Process().cpu_affinity())
        except (AttributeError, NotImplementedError, OSError, psutil.Error):
            pass
        try:
            available = psutil.virtual_memory().available
        except (OSError, psutil.Error, NotImplementedError):
            pass
        try:
            battery = psutil.sensors_battery()
            if battery:
                charged, plugged = battery.percent, battery.power_plugged
        except (OSError, psutil.Error, AttributeError, NotImplementedError):
            pass
    quota, headroom = cgroup_limits() if platform.system() == "Linux" else (None, None)
    if quota is not None:
        cpu = _reduce_limit(cpu, quota)
    if available is not None and headroom is not None:
        available = min(available, headroom)
    return dict(cpu_capacity=cpu, memory_available_bytes=available, cgroup_headroom_bytes=headroom,
                disk_free_bytes=free_disk, battery_pct=charged, ac_power=plugged,
                gpu_available=None, temperature_c=None, user_active=None, model_quota=None)
