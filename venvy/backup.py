"""Full backups and in-place restore.

A backup is one tar.gz holding a consistent data.db snapshot, the encryption
key and all of apps/. Restoring rolls the live server back to one of them and
re-executes the process.

Both can take minutes, so each reports what it is doing as it goes — see
"Operation status" below. That status lives on the server, not in the browser
tab that started it.
"""
import asyncio
import contextlib
import datetime
import json
import logging
import os
import re
import secrets
import shutil
import sqlite3
import stat
import sys
import tarfile
import threading
from pathlib import Path
from typing import Callable, Dict, Optional

from fastapi import HTTPException
from sqlmodel import Session, select

from venvy.audit import audit_log
from venvy.config import APPS_BASE_DIR, BACKUP_DIR, DATA_DIR, DB_FILE, _VENVY_KEY_FILE, utc_now
from venvy.db import engine
from venvy.models import App, SystemSetting, User
from venvy.process import set_restore_in_progress, stop_app_process_logic
from venvy.safefs import foreign_hardlink, is_safe_path
from venvy.terminal import terminal_manager
from venvy.uploads import _UPLOAD_ID_RE, _purge_stale_parts


# ---------------------------------------------------------------------------
# Operation status
# ---------------------------------------------------------------------------
# One backup or restore runs at a time, and what it is doing right now is kept
# here rather than in the job that started it: a job id lives in one browser
# tab, so closing that tab used to leave nobody able to tell whether the backup
# was still running. Any admin, in any browser, reads the same status from
# GET /api/system/backup/status.
#
# It is also written to BACKUP_DIR on every step change, because a restore
# ends by re-executing the process — the restarted server needs to be able to
# say "the restore finished" (or that something was cut short by a restart).
_OP_FILE = BACKUP_DIR / ".operation.json"


_OP_STEPS = {
    "backup": (
        ("measure", "Measuring apps and database"),
        ("database", "Snapshotting the database"),
        ("archive", "Archiving app files"),
        ("finish", "Saving the backup"),
    ),
    "restore": (
        ("safety", "Backing up the current state first"),
        ("unpack", "Unpacking and checking the backup"),
        ("stop", "Stopping running apps"),
        ("replace", "Replacing apps, database and key"),
        ("restart", "Restarting Venvy"),
    ),
}


_op: Optional[dict] = None


_op_lock = threading.Lock()


def _fmt_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


def _persist_operation() -> None:
    """Write the current operation to disk. Caller holds _op_lock."""
    try:
        BACKUP_DIR.mkdir(mode=0o700, exist_ok=True)
        tmp = _OP_FILE.with_name(_OP_FILE.name + ".tmp")
        tmp.write_text(json.dumps(_op))
        tmp.chmod(0o600)
        os.replace(tmp, _OP_FILE)
    except OSError as e:
        logging.warning(f"Could not save backup/restore status: {e}")


def _begin_operation(kind: str, username: str, filename: Optional[str] = None) -> None:
    """Claim the single backup/restore slot, or answer 409 if it is taken."""
    global _op
    with _op_lock:
        if _op and _op["status"] == "running":
            what = "A restore" if _op["kind"] == "restore" else "A backup"
            raise HTTPException(409, f"{what} is already running — wait for it to finish.")
        _op = {
            "id": secrets.token_hex(8),
            "kind": kind,
            "status": "running",
            "step": 0,
            "detail": "",
            "percent": None,
            "started_at": utc_now().isoformat(),
            "finished_at": None,
            "started_by": username,
            "filename": filename,
            "size_bytes": None,
            "error": None,
        }
        _persist_operation()


def _op_step(key: str, detail: str = "", percent: Optional[int] = None) -> None:
    """Report progress: which step is running, a line about it, and how far
    along it is (None when that can't be known). Safe from worker threads."""
    with _op_lock:
        if not _op or _op["status"] != "running":
            return
        index = [k for k, _ in _OP_STEPS[_op["kind"]]].index(key)
        changed = index != _op["step"]
        _op.update(step=index, detail=detail, percent=percent)
        if changed:
            _persist_operation()


def _finish_operation(error: Optional[str] = None, **fields) -> None:
    with _op_lock:
        if not _op or _op["status"] != "running":
            return
        _op.update(fields)
        _op.update(status="error" if error else "done", error=error,
                   finished_at=utc_now().isoformat())
        if not error:
            _op.update(detail="", percent=None)
        _persist_operation()


def operation_status() -> Optional[dict]:
    """The running backup/restore, or the last one that ran; None if there
    has never been one. Steps come along as labels so the UI only renders."""
    with _op_lock:
        if not _op:
            return None
        op = dict(_op)
    op["steps"] = [label for _, label in _OP_STEPS[op["kind"]]]
    start = datetime.datetime.fromisoformat(op["started_at"])
    end = datetime.datetime.fromisoformat(op["finished_at"]) if op["finished_at"] else utc_now()
    op["elapsed_sec"] = max(0, int((end - start).total_seconds()))
    return op


def load_operation_state() -> None:
    """Called once at startup. Picks up the status the previous process left
    behind and settles it: a restore that got as far as "Restarting Venvy" has
    finished (this process is the restart); anything else still marked running
    was cut short. Also clears temp files nothing can be using any more."""
    global _op
    try:
        loaded = json.loads(_OP_FILE.read_text())
        if loaded.get("kind") not in _OP_STEPS or not isinstance(loaded.get("step"), int):
            raise ValueError("unrecognised status file")
    except FileNotFoundError:
        loaded = None
    except (OSError, ValueError) as e:
        logging.warning(f"Ignoring unreadable backup/restore status: {e}")
        loaded = None
    with _op_lock:
        _op = loaded
        if _op and _op.get("status") == "running":
            restarting = [k for k, _ in _OP_STEPS["restore"]].index("restart")
            if _op["kind"] == "restore" and _op["step"] == restarting:
                _op.update(status="done", detail="", percent=None)
            else:
                _op.update(status="error", error="Venvy stopped or restarted while this was running, so it did not finish.")
            _op["finished_at"] = utc_now().isoformat()
            _persist_operation()
    if BACKUP_DIR.is_dir():
        for pattern in (".tmp-*", ".restore-staging-*"):
            for leftover in BACKUP_DIR.glob(pattern):
                if leftover.is_dir():
                    shutil.rmtree(leftover, ignore_errors=True)
                else:
                    with contextlib.suppress(OSError):
                        leftover.unlink()
        _purge_stale_backup_uploads()
    # The previous apps/, app-state/ or volumes/ of a restore that was cut off
    # (see _swap). When the folder they were moved away from is there again,
    # the restored one is in place and the copy only takes up space. When it
    # is not (cut off between the two renames), the copy is all there is:
    # it goes back.
    from venvy.appspec import STATE_DIR
    from venvy.volumes import VOLUMES_DIR
    live_of = {"apps": APPS_BASE_DIR, "app-state": STATE_DIR, "volumes": VOLUMES_DIR}
    leftovers = [(lo, APPS_BASE_DIR) for lo in DATA_DIR.glob(_REPLACED_APPS_PREFIX + "*")]
    for lo in DATA_DIR.glob(_REPLACED_PREFIX + "*"):
        sub = lo.name[len(_REPLACED_PREFIX):].rsplit("-", 1)[0]
        if sub in live_of:
            leftovers.append((lo, live_of[sub]))
    for leftover, live in leftovers:
        if not leftover.is_dir() or leftover.is_symlink():
            continue
        if live.exists() or live.is_symlink():
            shutil.rmtree(leftover, ignore_errors=True)
        else:
            logging.warning(f"A restore was cut off: putting {leftover.name} back as {live.name}/.")
            with contextlib.suppress(OSError):
                os.rename(leftover, live)


# Where a restore moves the folders it replaces (`.replaced-<apps|app-state|volumes>-<hex>`).
_REPLACED_PREFIX = ".replaced-"
# The name older versions gave the replaced apps/ (cleaned up the same way).
_REPLACED_APPS_PREFIX = ".apps-replaced-"


class _ExactSizeReader:
    """Reads exactly *size* bytes from a file for tarfile.addfile(), padding
    with zeros if the file turns out shorter. A member's size is fixed in its
    header before its data is written; a file that an app truncates in that
    moment would otherwise abort the whole backup with "unexpected end of
    data" — after the header has already gone into the archive."""

    def __init__(self, fileobj, size: int):
        self._f = fileobj
        self._left = size

    def read(self, n: int = -1) -> bytes:
        if n is None or n < 0 or n > self._left:
            n = self._left
        data = self._f.read(n) if n else b""
        if len(data) < n:
            data += b"\0" * (n - len(data))
        self._left -= n
        return data


def _add_tree_to_tar(tar: tarfile.TarFile, path: str, arcname: str, track: Callable) -> int:
    """tar.add(path, arcname, filter=track) for a directory that is in use
    while it is being archived. Apps keep running during a backup, so files
    disappear between being listed and being opened (temp files, caches,
    journals) and change size while they are read. tar.add() gives up on the
    first of those — which made a backup of a busy server a matter of luck.
    Here such an entry is skipped (or, if it shrank, padded) and the backup
    carries on. Symlinks are stored as links, never followed. Returns how
    many entries had to be skipped.

    The tree belongs to the apps, which can rearrange it while root reads
    it. By path, a folder swapped for a link to /etc between being listed
    and being read had root copy what's there into the backup, and a
    restore then handed it to the app. So, as in safefs, every entry is
    reached from its folder's open descriptor, never by its path."""
    parent, name = os.path.split(os.path.normpath(path))
    try:
        parent_fd = os.open(parent or ".", os.O_RDONLY | os.O_DIRECTORY | _O_CLOEXEC)
    except OSError:
        return 1
    try:
        return _add_entry_to_tar(tar, parent_fd, name, arcname, track)
    finally:
        os.close(parent_fd)


_O_CLOEXEC = getattr(os, "O_CLOEXEC", 0)


# Set while a full backup runs: archive path -> (consistent SQLite copy, uid
# that must own it). The copies are made by the app's own user (see
# _sqlite_copies); the live file and its -wal/-shm are left out.
_overrides: Dict[str, tuple] = {}
_SKIP_ARC = re.compile(r"app-state/\d+/(cache|staging|restore|secrets|\.backup-sqlite)(/.*)?")


def _add_override(tar: tarfile.TarFile, arcname: str, track: Callable) -> int:
    path, uid = _overrides[arcname]
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | _O_CLOEXEC)
    except OSError:
        return 1
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or (uid is not None and st.st_uid != uid):
            return 1
        info = tar.gettarinfo(arcname=arcname, fileobj=f)
        info = track(info)
        tar.addfile(info, _ExactSizeReader(f, info.size))
    return 0


def _add_entry_to_tar(tar: tarfile.TarFile, dir_fd: int, name: str, arcname: str, track: Callable) -> int:
    """`_add_tree_to_tar` for the entry *name* of the open folder *dir_fd*."""
    if _SKIP_ARC.fullmatch(arcname):
        return 0
    if arcname in _overrides:
        return _add_override(tar, arcname, track)
    for sfx in ("-wal", "-shm", "-journal"):
        if arcname.endswith(sfx) and arcname[: -len(sfx)] in _overrides:
            return 0
    try:
        st = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
    except OSError:
        return 1
    try:
        if stat.S_ISREG(st.st_mode):
            # O_NOFOLLOW/O_NONBLOCK: it was a plain file a moment ago; if it has
            # been swapped for a link or a FIFO since, don't follow or hang.
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | _O_CLOEXEC, dir_fd=dir_fd)
            with os.fdopen(fd, "rb") as f:
                here = os.fstat(fd)
                if not stat.S_ISREG(here.st_mode) or foreign_hardlink(here, os.fstat(dir_fd)):
                    return 1
                info = tar.gettarinfo(arcname=arcname, fileobj=f)
                if info is None:
                    return 1
                info = track(info)
                if info.isreg():
                    tar.addfile(info, _ExactSizeReader(f, info.size))
                else:
                    tar.addfile(info)   # a hard link to a file already in the archive
            return 0
        if not stat.S_ISDIR(st.st_mode):
            link = os.readlink(name, dir_fd=dir_fd) if stat.S_ISLNK(st.st_mode) else ""
            info = _tarinfo(arcname, st, link)
            if info is None:
                return 1   # a socket: nothing to restore
            tar.addfile(track(info))
            return 0
        sub = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | _O_CLOEXEC, dir_fd=dir_fd)
    except OSError as e:
        logging.info(f"Backup: skipped {arcname} ({e.strerror or e})")
        return 1
    try:
        here = os.fstat(sub)
        if (here.st_dev, here.st_ino) != (st.st_dev, st.st_ino):
            return 1   # replaced since it was looked at
        tar.addfile(track(_tarinfo(arcname, here)))
        try:
            names = sorted(os.listdir(sub))
        except OSError as e:
            logging.info(f"Backup: could not list {arcname} ({e.strerror or e})")
            return 1
        return sum(_add_entry_to_tar(tar, sub, n, f"{arcname}/{n}", track) for n in names)
    finally:
        os.close(sub)


def _tarinfo(arcname: str, st: os.stat_result, linkname: str = "") -> Optional[tarfile.TarInfo]:
    """What tar.gettarinfo() makes of a folder, link, pipe or device, from a
    stat it has already made (gettarinfo would look the path up again)."""
    import grp
    import pwd
    info = tarfile.TarInfo(arcname)
    mode = st.st_mode
    if stat.S_ISDIR(mode):
        info.type = tarfile.DIRTYPE
    elif stat.S_ISLNK(mode):
        info.type, info.linkname = tarfile.SYMTYPE, linkname
    elif stat.S_ISFIFO(mode):
        info.type = tarfile.FIFOTYPE
    elif stat.S_ISCHR(mode) or stat.S_ISBLK(mode):
        info.type = tarfile.CHRTYPE if stat.S_ISCHR(mode) else tarfile.BLKTYPE
        info.devmajor, info.devminor = os.major(st.st_rdev), os.minor(st.st_rdev)
    else:
        return None
    info.mode = stat.S_IMODE(mode)
    info.uid, info.gid = st.st_uid, st.st_gid
    info.mtime = st.st_mtime
    with contextlib.suppress(KeyError):
        info.uname = pwd.getpwuid(st.st_uid).pw_name
    with contextlib.suppress(KeyError):
        info.gname = grp.getgrgid(st.st_gid).gr_name
    return info


def _app_dir_labels() -> Dict[str, str]:
    """Archive path of each app's directory -> the app's name, so progress
    can say which app is being archived instead of showing a raw path."""
    labels = {}
    with contextlib.suppress(Exception):
        with Session(engine) as session:
            for a in session.exec(select(App)).all():
                with contextlib.suppress(ValueError):
                    rel = Path(a.app_dir).resolve().relative_to(APPS_BASE_DIR.resolve())
                    labels["apps/" + rel.as_posix()] = a.name
    return labels


def _create_full_backup_archive(
    protect: Optional[Path] = None,
    report: Callable[..., None] = lambda key, detail="", percent=None: None,
    scheduled: bool = False,
) -> Path:
    """Build a complete disaster-recovery backup — a consistent data.db
    snapshot (via SQLite's VACUUM INTO, safe on a live WAL-mode database),
    the .venvy_key encryption key, and the entire apps/ directory (code,
    venvs, logs) — bundled into one tar.gz in BACKUP_DIR. This is the only
    format the UI creates going forward: one file covers everything needed
    to restore Venvy, so backing up (and restoring) never requires touching
    the server's filesystem directly.

    Raises HTTPException on failure. Returns the path to the finished
    archive on success. Blocking (tars the whole apps/ dir) — callers on
    the event loop should run this via asyncio.to_thread; sync route
    handlers already run off the event loop via Starlette's threadpool.

    *report(step, detail, percent)* is told what is happening as it happens.
    *scheduled*: the backup schedule's, so not counted against _BACKUP_KEEP.
    """
    from venvy.appspec import STATE_DIR
    from venvy.volumes import VOLUMES_DIR
    BACKUP_DIR.mkdir(mode=0o700, exist_ok=True)
    report("measure")
    # Rough space check: gzip typically halves this; refuse clearly instead
    # of filling the disk halfway through. Everything that goes in counts —
    # the apps' data and the volumes too, not only apps/ (they also drive
    # the progress shown while archiving).
    apps_bytes = 0
    for top in (APPS_BASE_DIR, STATE_DIR, VOLUMES_DIR):
        for root, dirs, files in os.walk(top):
            if top == STATE_DIR:
                rel = os.path.relpath(root, top)
                # What _SKIP_ARC leaves out of the archive (caches, staging …).
                dirs[:] = [d for d in dirs if not _SKIP_ARC.fullmatch(f"app-state/{rel}/{d}".replace("/./", "/"))]
            for n in files:
                with contextlib.suppress(OSError):
                    apps_bytes += os.lstat(os.path.join(root, n)).st_size
    raw = apps_bytes + (DB_FILE.stat().st_size if DB_FILE.exists() else 0)
    free = shutil.disk_usage(BACKUP_DIR).free
    if raw // 2 + 256 * 1024 * 1024 > free:
        raise HTTPException(507, f"Not enough free disk space for a backup (≈{raw // 2 // (1024 * 1024)} MB needed, {free // (1024 * 1024)} MB free).")
    timestamp = utc_now().strftime("%Y%m%d-%H%M%S")
    dest = BACKUP_DIR / f"full-{timestamp}.tar.gz"

    # Same "write under a name only this request knows, then hard-link into
    # place" trick the old DB-only backup used — a concurrent request that
    # loses the race on this second-resolution timestamp can only ever
    # delete its OWN temp files, never a different request's completed one.
    suffix = secrets.token_hex(4)
    tmp_db = BACKUP_DIR / f".tmp-{timestamp}-{suffix}.db"
    tmp_archive = BACKUP_DIR / f".tmp-{timestamp}-{suffix}.tar.gz"

    labels = _app_dir_labels()
    archived = 0
    current = ("", "")   # (archive path of the app being added, its name)
    last = None

    def _track(info: tarfile.TarInfo) -> tarfile.TarInfo:
        nonlocal archived, current, last
        if info.isreg():
            archived += info.size
        if info.name != current[0] and not info.name.startswith(current[0] + "/"):
            current = next(((p, n) for p, n in labels.items()
                            if info.name == p or info.name.startswith(p + "/")), current)
        percent = min(99, archived * 100 // apps_bytes) if apps_bytes else None
        if (percent, current[1]) != last:   # not once per file: that is a lock per file
            last = (percent, current[1])
            sizes = f"{_fmt_size(archived)} of {_fmt_size(apps_bytes)}"
            report("archive", f"{current[1]} — {sizes}" if current[1] else sizes, percent)
        return info

    try:
        report("database")
        conn = sqlite3.connect(str(DB_FILE), timeout=60)
        try:
            conn.execute("VACUUM INTO ?", (str(tmp_db),))
        finally:
            conn.close()

        report("archive", "Consistent copies of app databases", 0 if apps_bytes else None)
        _overrides.clear()
        _overrides.update(_sqlite_copies())
        report("archive", "", 0 if apps_bytes else None)
        with tarfile.open(tmp_archive, "w:gz") as tar:
            tar.add(tmp_db, arcname="data.db")
            if _VENVY_KEY_FILE.exists():
                tar.add(_VENVY_KEY_FILE, arcname=_VENVY_KEY_FILE.name)
            skipped = 0
            if APPS_BASE_DIR.exists():
                skipped += _add_tree_to_tar(tar, str(APPS_BASE_DIR), "apps", _track)
            if STATE_DIR.exists():
                skipped += _add_tree_to_tar(tar, str(STATE_DIR), "app-state", _track)
            if VOLUMES_DIR.exists():
                skipped += _add_tree_to_tar(tar, str(VOLUMES_DIR), "volumes", _track)
            if skipped:
                logging.warning(f"Backup: {skipped} file(s) disappeared or could not be read while "
                                "the apps were being archived and are not in this backup.")
    except Exception as e:
        logging.error(f"Full backup failed: {e}")
        tmp_archive.unlink(missing_ok=True)
        raise HTTPException(500, f"Backup failed: {e}")
    finally:
        tmp_db.unlink(missing_ok=True)
        _overrides.clear()
        _drop_sqlite_copies()

    report("finish")
    dest_final = None
    for i in range(60):
        ts = (utc_now() if i == 0 else utc_now() + datetime.timedelta(seconds=i)).strftime("%Y%m%d-%H%M%S")
        cand = dest if i == 0 else (BACKUP_DIR / f"full-{ts}.tar.gz")
        try:
            os.link(str(tmp_archive), str(cand))
            dest_final = cand
            break
        except FileExistsError:
            continue
    tmp_archive.unlink(missing_ok=True)
    if dest_final is None:
        raise HTTPException(409, "Could not find a free filename for this backup — try again.")
    dest = dest_final
    dest.chmod(0o600)

    # Retention: keep the newest _BACKUP_KEEP full backups. Not counting the
    # scheduled ones (this one included, when it is one): the schedule keeps
    # as many of its own as it is set to, which used to be cut down to
    # _BACKUP_KEEP here whatever it said.
    exempt = _scheduled_backup_names() | ({dest.name} if scheduled else set())
    fulls_with_mtime = []
    for f in BACKUP_DIR.glob("full-*.tar.gz"):
        if f.name in exempt:
            continue
        with contextlib.suppress(OSError):
            fulls_with_mtime.append((f.stat().st_mtime, f))
    fulls_with_mtime.sort(key=lambda x: x[0], reverse=True)
    for _, old in fulls_with_mtime[_BACKUP_KEEP:]:
        if protect is not None and old.name == protect.name:
            continue  # e.g. the backup a restore is about to read
        with contextlib.suppress(OSError):
            old.unlink()
            logging.info(f"Pruned old backup {old.name}")
    return dest


_BACKUP_KEEP = max(1, int(os.getenv("VENVY_BACKUP_KEEP", "10")))


def _sqlite_copies() -> Dict[str, tuple]:
    """For every app: consistent copies of the SQLite databases in its folder and
    data folder, made by the app's user. Returns archive path -> (copy, uid)."""
    import json as _json
    import subprocess
    from venvy import appspec
    from venvy.isolation import _app_ids, _as_app_user, _app_tool_env, _isolation_active, _resolve_system_bin
    out: Dict[str, tuple] = {}
    py = _resolve_system_bin("python3") if _isolation_active() else sys.executable
    helper = Path(__file__).parent / "runtime_assets" / "app_archive.py"
    with Session(engine) as session:
        apps = [a for a in session.exec(select(App)).all() if not a.parent_app_id]
    for a in apps:
        ids = _app_ids(a)
        snap = appspec.state_root(a) / ".backup-sqlite"
        for src, arc_root in ((Path(a.app_dir), None), (appspec.data_dir(a), "data")):
            if not src.is_dir():
                continue
            try:
                arc_base = ("apps/" + src.resolve().relative_to(APPS_BASE_DIR.resolve()).as_posix()) if arc_root is None \
                    else f"app-state/{appspec.owner_id(a)}/data"
            except ValueError:
                continue
            dest = snap / ("files" if arc_root is None else "data")
            try:
                if not snap.exists():
                    snap.mkdir(mode=0o700)
                    if ids:
                        os.chown(snap, ids[0], ids[1])
                r = subprocess.run(_as_app_user(a, [py, "-I", str(helper), "sqlite", str(src), str(dest)]),
                                   capture_output=True, timeout=1800, env=_app_tool_env(a), cwd="/")
                if r.returncode != 0:
                    continue
                for rel in _json.loads(r.stdout.decode() or "[]"):
                    out[f"{arc_base}/{rel}"] = (str(dest / rel), ids[0] if ids else None)
            except Exception as exc:
                logging.info(f"Backup: no consistent database copies for '{a.name}': {exc}")
    return out


def _drop_sqlite_copies() -> None:
    from venvy.appspec import STATE_DIR
    if STATE_DIR.is_dir():
        for d in STATE_DIR.glob("*/.backup-sqlite"):
            shutil.rmtree(d, ignore_errors=True)


# System setting holding the files the backup schedule made (a JSON list).
SCHEDULED_NAMES_KEY = "backup_scheduled_names"


def _scheduled_backup_names() -> set:
    """Names of the full backups the schedule made and still keeps; only
    well-formed backup names, whatever the setting holds."""
    try:
        with Session(engine) as s:
            row = s.get(SystemSetting, SCHEDULED_NAMES_KEY)
        names = json.loads(row.value) if row and row.value else []
    except Exception:
        return set()
    return {n for n in names if isinstance(n, str) and _FULL_BACKUP_FILENAME_RE.match(n)} \
        if isinstance(names, list) else set()


# (pattern, type label) — "database" is a legacy DB-only snapshot from an
# older Venvy version (download/delete only, not restorable from the UI);
# "full" is the current format, listed so upgrading never orphans old backups.
_BACKUP_TYPES = (
    ("data-*.db", "database"),
    ("full-*.tar.gz", "full"),
)


_BACKUP_FILENAME_RE = re.compile(r"\A(?:data-\d{8}-\d{6}\.db|full-\d{8}-\d{6}\.tar\.gz)\Z")


_FULL_BACKUP_FILENAME_RE = re.compile(r"\Afull-\d{8}-\d{6}\.tar\.gz\Z")


def _resolve_backup_path(filename: str) -> Path:
    """Validate a backup filename against the fixed naming schemes used by
    _create_full_backup_archive() (current) and the retired DB-only
    create_backup() (legacy), resolve it inside BACKUP_DIR, and confirm the
    resolved path is actually still inside BACKUP_DIR (matches the
    is_safe_path pattern used for app file access elsewhere in this file) —
    rejects anything that isn't an exact, contained match."""
    if not _BACKUP_FILENAME_RE.match(filename):
        raise HTTPException(400, "Invalid backup filename.")
    path = BACKUP_DIR / filename
    if not is_safe_path(BACKUP_DIR, path) or not path.is_file():
        raise HTTPException(404, "Backup not found.")
    return path


# ---------------------------------------------------------------------------
# Uploaded backups
# ---------------------------------------------------------------------------
# Backups belong off the server, so restoring usually starts with a file that
# is not here any more. It arrives in chunks (same protocol as file uploads),
# is checked, and then joins the list like any backup made on this server.
def _backup_upload_part(user_id: int, upload_id: str) -> Path:
    if not _UPLOAD_ID_RE.fullmatch(upload_id):
        raise HTTPException(400, "Invalid upload_id.")
    return BACKUP_DIR / f".upload-{user_id}-{upload_id}.part"


def _purge_stale_backup_uploads() -> None:
    # Also drops the parts' disk reservations (venvy.uploads), which would
    # otherwise outlive the files and refuse later uploads with 507.
    _purge_stale_parts(BACKUP_DIR, ".upload-*.part")


_BACKUP_MAX_MEMBERS = 500_000


def _adopt_uploaded_backup(part: Path, original_name: str) -> Path:
    """Check that a finished upload is a Venvy backup and move it into the
    backup list. Blocking. Removes the part and raises 400 if it is not one."""
    import posixpath
    try:
        found = False
        with tarfile.open(part, "r:gz") as tar:
            # Venvy writes data.db first, so this normally reads one header.
            for idx, m in enumerate(tar):
                if idx >= _BACKUP_MAX_MEMBERS:
                    raise HTTPException(400, "Backup archive has too many entries.")
                norm = posixpath.normpath(m.name).lstrip("/")
                if m.isreg() and norm == "data.db":
                    found = True
                    break
    except HTTPException:
        part.unlink(missing_ok=True)
        raise
    except (tarfile.TarError, OSError, EOFError):
        part.unlink(missing_ok=True)
        raise HTTPException(400, "That file is not a Venvy backup — expected the .tar.gz a backup download gives you.")
    if not found:
        part.unlink(missing_ok=True)
        raise HTTPException(400, "That archive has no data.db in it, so it is not a Venvy backup.")

    # Keep the name it was downloaded under (it says when the backup was
    # taken) unless that is taken or it was renamed to something else.
    stamp = utc_now()
    candidates = [original_name] if _FULL_BACKUP_FILENAME_RE.match(original_name) else []
    candidates += [f"full-{(stamp + datetime.timedelta(seconds=i)).strftime('%Y%m%d-%H%M%S')}.tar.gz" for i in range(60)]
    part.chmod(0o600)
    for name in candidates:
        try:
            os.link(str(part), str(BACKUP_DIR / name))
        except FileExistsError:
            continue
        part.unlink(missing_ok=True)
        return BACKUP_DIR / name
    part.unlink(missing_ok=True)
    raise HTTPException(409, "Could not find a free name for the uploaded backup — try again.")


def _restore_tar_filter(member, dest_path):
    """tarfile's "data" filter, except for symlinks inside apps/: every venv
    links bin/python3 to the system interpreter (and other names to that link),
    which "data" rejects as pointing outside the archive — so restoring any
    Python app used to fail. Symlinks outside apps/ are never allowed, and
    archive uid/gid are stripped so root never lchowns to arbitrary owners."""
    if member.issym():
        filtered = tarfile.tar_filter(member, dest_path)
        if filtered is not None:
            filtered = filtered.replace(uid=0, gid=0, uname="", gname="")
        return filtered
    if not (member.isreg() or member.isdir() or member.islnk()):
        # FIFOs, sockets, devices. "data" doesn't skip these, it aborts the
        # whole extraction — so one named pipe in one app's directory made
        # every backup taken since unrestorable. Nothing in them to restore.
        logging.warning(f"Restore: skipping special file {member.name}")
        return None
    return tarfile.data_filter(member, dest_path)


def _self_restart():
    """Replace this process's image with a fresh invocation of itself
    (same PID, same argv/cwd/env) so every piece of in-memory state — the
    DB engine's connections, the encryption key cache, active-process
    tracking, background tasks — reinitializes cleanly against whatever is
    now on disk. Used after a restore, where swapping data.db/apps/the key
    out from under a live process is otherwise fragile."""
    logging.warning("Restarting Venvy to complete the restore...")
    # A frozen build is its own executable: argv[0] is already the binary, and
    # prepending it again would hand the path to argparse as a stray argument,
    # so the restarted process exited instead of coming back up.
    argv = sys.argv if getattr(sys, "frozen", False) else [sys.executable] + sys.argv
    os.execv(sys.executable, argv)


async def _backup_job(admin: User, scheduled: bool = False) -> dict:
    """The body of POST /system/backup, after _begin_operation("backup").
    *scheduled*: made by the backup schedule, which prunes its own."""
    try:
        from venvy import services
        _op_step("measure", "Services are writing their dumps")
        await services.dump_all()
        dest = await asyncio.to_thread(_create_full_backup_archive, None, _op_step, scheduled)
        size = dest.stat().st_size
    except BaseException as e:
        _finish_operation(error=_error_text(e))
        raise
    audit_log(admin.username, "system_full_backup", f"path={dest}")
    _finish_operation(filename=dest.name, size_bytes=size)
    return {"ok": True, "path": str(dest), "size_bytes": size}


def _error_text(e: BaseException) -> str:
    if isinstance(e, HTTPException):
        return e.detail if isinstance(e.detail, str) else str(e.detail)
    return str(e) or e.__class__.__name__


async def _restore_job(admin: User, archive_path: Path) -> dict:
    """The body of a restore, after _begin_operation("restore")."""
    try:
        return await _run_restore(admin, archive_path)
    except BaseException as e:
        # Failed: this process carries on, so normal service resumes. On
        # success the flag stays set until _self_restart() replaces us.
        set_restore_in_progress(False)
        _finish_operation(error=_error_text(e))
        raise


async def _run_restore(admin: User, archive_path: Path) -> dict:

    # Safety net: back up the CURRENT state before touching anything, so a
    # restore that turns out to be a mistake can itself be undone. If this
    # fails, abort here — nothing has been touched yet.
    backup_labels = dict(_OP_STEPS["backup"])

    def _safety_progress(key: str, detail: str = "", percent: Optional[int] = None) -> None:
        text = backup_labels[key]
        _op_step("safety", f"{text}: {detail}" if detail else text, percent)

    _op_step("safety")
    try:
        pre_restore = await asyncio.to_thread(_create_full_backup_archive, archive_path, _safety_progress)
    except HTTPException as e:
        raise HTTPException(500, f"Could not create a safety backup before restoring — aborted, nothing was touched: {e.detail}")
    audit_log(admin.username, "system_restore_safety_backup", f"path={pre_restore}")

    staging = BACKUP_DIR / f".restore-staging-{secrets.token_hex(4)}"
    staging.mkdir()

    def _extract():
        _op_step("unpack", "Reading the archive")
        with tarfile.open(archive_path, "r:gz") as tar:
            # Reject anything that would land outside `staging` (a crafted
            # or corrupted archive with "../" entries) before extracting a
            # single byte. tarfile's own filter="data" (PEP 706) covers this
            # on 3.12+, but this file supports older interpreters too, so
            # check explicitly regardless of Python version.
            import posixpath

            def _norm_tar_name(raw: str) -> str:
                # A backslash is an ordinary filename character on Linux.
                n = posixpath.normpath(raw).lstrip("/")
                return "" if n == "." else n

            total = 0
            members = tar.getmembers()
            if len(members) > _BACKUP_MAX_MEMBERS:
                raise ValueError("Backup archive contains too many entries.")
            links = {_norm_tar_name(m.name) for m in members if m.issym() or m.islnk()}
            links.discard("")
            seen_paths = set()
            for member in members:
                norm = _norm_tar_name(member.name)
                if not norm or norm == ".." or norm.startswith("../") or member.name.startswith("/"):
                    if member.name not in (".", "./"):
                        raise ValueError(f"Backup archive contains an unsafe path: {member.name}")
                    continue
                # Only Venvy's own top-level entries are allowed — rejects
                # SQLite sidecars (data.db-wal, data.db-shm, data.db-journal)
                # that sqlite3.connect() would open/follow as root.
                top = norm.split("/", 1)[0]
                if top not in ("data.db", _VENVY_KEY_FILE.name, "apps", "app-state", "volumes"):
                    raise ValueError(f"Backup archive contains an unexpected top-level entry: {member.name}")
                if norm in ("data.db", _VENVY_KEY_FILE.name) and not member.isreg():
                    raise ValueError(f"Backup archive entry must be a regular file: {member.name}")
                if member.issym() and not norm.startswith(("apps/", "app-state/", "volumes/")):
                    raise ValueError(f"Backup archive contains a symlink outside apps/: {member.name}")
                # Reject duplicate paths (e.g. symlink apps/x followed by regular file apps/x).
                if norm in seen_paths:
                    raise ValueError(f"Backup archive contains a duplicate entry: {member.name}")
                seen_paths.add(norm)
                target = (staging / member.name).resolve()
                if not is_safe_path(staging, target):
                    raise ValueError(f"Backup archive contains an unsafe path: {member.name}")
                # Nothing may be written *through* or *over* a link stored in the archive.
                parts = norm.split("/") if norm else []
                if any("/".join(parts[:i]) in links for i in range(1, len(parts))):
                    raise ValueError(f"Backup archive contains a path through a link: {member.name}")
                if not member.issym() and not member.islnk() and norm in links:
                    raise ValueError(f"Backup archive contains a path colliding with a link: {member.name}")
                if member.islnk():
                    lnk_norm = _norm_tar_name(member.linkname)
                    if (not lnk_norm or lnk_norm == ".." or lnk_norm.startswith("../")
                            or member.linkname.startswith("/") or lnk_norm in links
                            or not is_safe_path(staging, (staging / member.linkname).resolve())):
                        raise ValueError(f"Backup archive contains an unsafe hard link: {member.name}")
                total += member.size if member.isreg() else 0
            free = shutil.disk_usage(BACKUP_DIR).free
            if total + 256 * 1024 * 1024 > free:
                raise ValueError(
                    f"Not enough free disk space to unpack this backup "
                    f"(≈{total // (1024 * 1024)} MB needed, {free // (1024 * 1024)} MB free)."
                )
            unpacked = 0
            last = None

            def _tracking_filter_progress(member):
                nonlocal unpacked, last
                unpacked += member.size if member.isreg() else 0
                percent = min(99, unpacked * 100 // total) if total else None
                if percent != last:
                    last = percent
                    _op_step("unpack", f"{_fmt_size(unpacked)} of {_fmt_size(total)}", percent)

            def _tracking_filter(member, dest_path):
                _tracking_filter_progress(member)
                return _restore_tar_filter(member, dest_path)

            _op_step("unpack", f"0 B of {_fmt_size(total)}", 0 if total else None)
            if hasattr(tarfile, "data_filter"):
                tar.extractall(staging, filter=_tracking_filter)
            else:
                # An interpreter from before extraction filters existed
                # (they were added in 3.12 and back-ported to 3.10.12 and
                # 3.11.4). The checks above stand in for the filter; special
                # files are left out, and nothing keeps set-uid bits.
                safe = []
                for member in members:
                    if not (member.isreg() or member.isdir() or member.issym() or member.islnk()):
                        logging.warning(f"Restore: skipping special file {member.name}")
                        continue
                    member.mode &= 0o755 if member.isdir() else 0o777
                    member.uid = 0
                    member.gid = 0
                    member.uname = ""
                    member.gname = ""
                    safe.append(member)
                for member in safe:
                    _tracking_filter_progress(member)
                    tar.extract(member, staging)

    def _swap():
        from venvy.appspec import STATE_DIR
        from venvy.volumes import VOLUMES_DIR
        # Every folder that is replaced (the apps' data, the volumes, the apps)
        # is moved aside, not deleted, until the database and the key are in
        # as well: if one of those steps fails, all of them go back, and the
        # server is as it was. (The apps' data and the volumes used to be
        # replaced, and the old ones deleted, before the database was loaded:
        # a failure there left the backup's data under the current database,
        # with the current data gone.) Renames on one filesystem, so there is
        # no moment without the folder.
        moved = []      # [live folder, where the old one went (or None), new one put in place]
        try:
            for sub, live, label in (("app-state", STATE_DIR, "app data"), ("volumes", VOLUMES_DIR, "volumes"),
                                     ("apps", APPS_BASE_DIR, "app files")):
                src = staging / sub
                if src.is_symlink():
                    raise ValueError(f"Backup archive contains a symlink at {sub}/.")
                if not src.is_dir():
                    continue
                _op_step("replace", f"Putting the backup's {label} in place")
                old = None
                if live.exists() or live.is_symlink():
                    old = DATA_DIR / f"{_REPLACED_PREFIX}{sub}-{secrets.token_hex(4)}"
                    os.rename(live, old)
                entry = [live, old, False]
                moved.append(entry)
                entry[2] = True      # from here on, whatever is at `live` is the backup's
                try:
                    os.rename(src, live)
                except OSError:
                    # backups/ is on another filesystem than the data: copy.
                    shutil.move(str(src), str(live))
            _load_database_and_key()
        except BaseException:
            for live, old, placed in reversed(moved):
                if placed:
                    shutil.rmtree(live, ignore_errors=True)
                if old is not None:
                    with contextlib.suppress(OSError):
                        os.rename(old, live)
            raise
        _op_step("replace", "Removing the previous app files")
        for _live, old, _placed in moved:
            if old is not None:
                shutil.rmtree(old, ignore_errors=True)

    def _load_database_and_key():
        # The database is loaded *into* the live file through SQLite's backup
        # API, not swapped underneath it. Requests keep arriving during a
        # restore (the UI polls this very job), and replacing data.db while
        # deleting its -wal/-shm by hand left two windows in which a
        # connection could pair the new database with the old one's WAL —
        # which SQLite would then replay onto it. The backup API takes the
        # proper locks and goes through the WAL like any other write.
        _op_step("replace", "Loading the backup's database")
        # Copy the verified data.db into a clean isolated directory with zero
        # sidecar files (-wal/-shm/-journal) and open it read-only immutable so
        # sqlite3.connect() as root can never follow a sidecar symlink.
        db_iso_dir = staging / ".db-isolated"
        db_iso_dir.mkdir(mode=0o700, exist_ok=True)
        iso_db = db_iso_dir / "data.db"
        raw_db_fd = os.open(staging / "data.db", os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | _O_CLOEXEC)
        try:
            st = os.fstat(raw_db_fd)
            if not stat.S_ISREG(st.st_mode):
                raise ValueError("Restored data.db is not a regular file.")
            with os.fdopen(raw_db_fd, "rb") as src_f, open(iso_db, "wb") as dst_f:
                shutil.copyfileobj(src_f, dst_f, 1024 * 1024)
        except BaseException:
            with contextlib.suppress(OSError):
                os.close(raw_db_fd)
            raise

        # The key is the last thing to change, and by then changing it is a
        # rename within one directory: a new database under the old key (or
        # the other way round) could not decrypt a single stored secret.
        restored_key = staging / _VENVY_KEY_FILE.name
        key_tmp = _VENVY_KEY_FILE.with_name(_VENVY_KEY_FILE.name + ".restoring")
        have_key = restored_key.is_file() and not restored_key.is_symlink()
        db_overwritten = False
        try:
            if have_key:
                fd = os.open(key_tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "wb") as f:
                    f.write(restored_key.read_bytes())
                    f.flush()
                    os.fsync(f.fileno())
            engine.dispose()
            src = sqlite3.connect(f"file:{iso_db}?mode=ro&immutable=1", uri=True)
            try:
                dst = sqlite3.connect(str(DB_FILE), timeout=60)
                try:
                    src.backup(dst)
                    db_overwritten = True
                finally:
                    dst.close()
            finally:
                src.close()
            engine.dispose()
            if have_key:
                os.replace(key_tmp, _VENVY_KEY_FILE)
        except BaseException:
            if db_overwritten and have_key:
                # Best-effort: roll back data.db from the safety backup so
                # data.db is not left paired with the old .venvy_key.
                logging.error("Key replacement failed after DB restore; attempting DB rollback from safety backup.")
                with contextlib.suppress(Exception):
                    with tarfile.open(pre_restore, "r:gz") as safe_tar:
                        m = safe_tar.getmember("data.db")
                        rb_db = db_iso_dir / "rollback.db"
                        with safe_tar.extractfile(m) as rf, open(rb_db, "wb") as wf:
                            shutil.copyfileobj(rf, wf, 1024 * 1024)
                        rb_src = sqlite3.connect(f"file:{rb_db}?mode=ro&immutable=1", uri=True)
                        try:
                            rb_dst = sqlite3.connect(str(DB_FILE), timeout=60)
                            try:
                                rb_src.backup(rb_dst)
                            finally:
                                rb_dst.close()
                        finally:
                            rb_src.close()
                        engine.dispose()
            raise
        finally:
            key_tmp.unlink(missing_ok=True)

    try:
        # Unpack and check the archive first: if it is unusable, nothing has
        # been stopped or changed yet.
        try:
            await asyncio.to_thread(_extract)
        except ValueError as e:
            raise HTTPException(400, str(e))
        except (tarfile.TarError, OSError, EOFError) as e:
            raise HTTPException(400, f"Backup archive could not be read — restore aborted, nothing was changed: {e}")
        if (staging / "data.db").is_symlink() or not (staging / "data.db").is_file():
            raise HTTPException(400, "Backup archive is missing data.db — restore aborted, nothing was changed.")

        # Stop every running app before touching apps/ or data.db out from under them.
        _op_step("stop")
        with Session(engine) as session:
            apps = session.exec(select(App)).all()
            for i, a in enumerate(apps, 1):
                _op_step("stop", f"{a.name} ({i} of {len(apps)})", (i - 1) * 100 // len(apps))
                try:
                    await stop_app_process_logic(a.id, session, manual=True)
                except Exception as e:
                    logging.warning(f"Failed to stop app {a.id} before restore: {e}")
        # Shells opened from the UI are working in the directories that are
        # about to be replaced, and would outlive the restart as orphans.
        await terminal_manager.close_for_app(None)

        await asyncio.to_thread(_swap)
    finally:
        await asyncio.to_thread(shutil.rmtree, staging, True)

    audit_log(admin.username, "system_restore_completed", f"path={archive_path}")

    # Venvy's in-memory state is now stale relative to what's on disk —
    # restart so everything reinitializes cleanly. Delay briefly so this
    # response actually reaches the client before the process image swaps.
    # Give the client a few polls to see "done" before the process swaps.
    # The status stays "running" on this last step; the restarted process
    # marks it finished (load_operation_state), since only it can know.
    _op_step("restart", "Starting again on the restored data")
    asyncio.get_running_loop().call_later(3.0, _self_restart)
    return {"ok": True, "restarting": True}
