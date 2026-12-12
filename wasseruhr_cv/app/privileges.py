"""Runs the service without root privileges (BSI IT-Grundschutz SYS.1.6.A17/A18).

The container starts as root, because the Home Assistant Supervisor and Docker
create the data folder for root. Before the service touches any data, start.py
hands the data folder over to an unprivileged user and then gives up root for
good:

- The user is the owner of the data folder if that is not root (e.g. a
  ./data folder created by the host user for Docker Compose). Otherwise it is
  the service user created in the Dockerfile (SERVICE_USER, UID 10001).
- Only owners change, never contents. Data of earlier versions (owned by root)
  stays where it is. Symbolic links are never followed, so a link cannot hand
  over files outside the data folder.
- If the hand-over fails (e.g. a network share that does not allow chown), the
  service keeps running as root as before, so nothing becomes unreadable.

Without root (e.g. `user:` in Docker Compose) or without the service user (a
development machine) nothing happens."""

from __future__ import annotations

import ctypes
import os
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

SERVICE_USER = "wasseruhr"
SUPERVISOR_FILES = frozenset({"options.json"})  # written by the Supervisor, read by start.py as root
PR_SET_NO_NEW_PRIVS = 38
UMASK = 0o027  # new files: rw for the service, r for its group, nothing for others


@dataclass(frozen=True)
class User:
    uid: int
    gid: int


def is_root() -> bool:
    return hasattr(os, "geteuid") and os.geteuid() == 0


def target_user(data_dir: Path) -> User | None:
    """User to run as, or None if there is nothing to do."""
    if not is_root():
        return None
    try:
        import pwd

        service = pwd.getpwnam(SERVICE_USER)
    except (ImportError, KeyError):
        return None  # no service user: development machine, stays as it was
    try:
        st = os.stat(data_dir)
    except FileNotFoundError:
        return User(service.pw_uid, service.pw_gid)
    if st.st_uid != 0:
        # Folder of a host user: keep its owner, so the host user can still read it.
        # Never the group root – it opens root-group files in the container.
        return User(st.st_uid, st.st_gid if st.st_gid != 0 else service.pw_gid)
    return User(service.pw_uid, service.pw_gid)


def _raise(error: OSError) -> None:
    raise error


def hand_over(directory: Path, user: User) -> int:
    """Gives the folder and everything in it to the user. Returns how many entries
    changed their owner. Raises OSError if one of them cannot be handed over."""
    directory.mkdir(parents=True, exist_ok=True)
    changed = 0

    def own(path: str) -> None:
        nonlocal changed
        st = os.lstat(path)
        if (st.st_uid, st.st_gid) != (user.uid, user.gid):
            os.chown(path, user.uid, user.gid, follow_symlinks=False)
            changed += 1

    own(str(directory))
    # os.walk does not descend into linked folders (followlinks=False)
    for root, folders, files in os.walk(directory, onerror=_raise):
        top = Path(root) == directory
        for name in (*folders, *files):
            if not (top and name in SUPERVISOR_FILES):
                own(os.path.join(root, name))
    return changed


def private_copy(files: dict[str, Path], user: User) -> dict[str, Path]:
    """Copies files into a new folder that only the user can read, in memory
    (/dev/shm) where available. For the HTTPS certificate under /ssl, whose key
    may be readable for root only. {name: source} -> {name: copy}."""
    shm = Path("/dev/shm")
    folder = Path(tempfile.mkdtemp(prefix="wasseruhr-tls-", dir=shm if shm.is_dir() else None))
    copies = {}
    for name, source in files.items():
        target = folder / name
        descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "wb") as out:
            out.write(source.read_bytes())
        os.chown(target, user.uid, user.gid)
        copies[name] = target
    os.chown(folder, user.uid, user.gid)
    return copies


def drop(user: User) -> None:
    """Gives up root for good: no supplementary groups, then group and user."""
    os.setgroups([])
    os.setgid(user.gid)
    os.setuid(user.uid)
    if os.getuid() == 0 or os.geteuid() == 0 or os.getgid() == 0 or os.getegid() == 0:
        raise RuntimeError("root privileges are still active")
    try:
        os.setuid(0)
    except PermissionError:
        pass
    else:
        raise RuntimeError("root privileges can be regained")
    os.umask(UMASK)
    no_new_privileges()


def no_new_privileges() -> None:
    """Kernel flag: no program started from here can gain privileges (setuid bits,
    file capabilities). Like Docker's no-new-privileges, also in the add-on."""
    if not sys.platform.startswith("linux"):
        return
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        libc.prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0)
    except (OSError, AttributeError):
        pass
