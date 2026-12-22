"""Host-wide admission for BitBake, shared by the build launcher and preflight."""

import fcntl
import os
import pwd
from pathlib import Path


class HostBuildBusy(RuntimeError):
    pass


def host_lock_path():
    override = os.environ.get("IOTGW_AGENT_BUILD_HOST_LOCK")
    if override:
        return Path(override).expanduser().resolve()
    # One path from the account database, with no fallback: XDG_RUNTIME_DIR, /tmp
    # and $HOME differ between sessions, and two sessions that resolve different
    # files would both be admitted.
    home = Path(pwd.getpwuid(os.getuid()).pw_dir)
    return home / ".cache" / "iotgw-agent-build.lock"


def acquire_host_lock(path):
    """The open, locked file; it stays locked while any inherited copy is open."""
    Path(path).parent.mkdir(exist_ok=True)
    lock = open(path, "a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lock.close()
        raise HostBuildBusy(
            f"Another build holds the host lock {path}; one build at a time"
        ) from None
    except OSError:
        lock.close()
        raise
    return lock
