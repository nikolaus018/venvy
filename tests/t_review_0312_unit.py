"""Findings of docs/review-2026-12-03.md checked without a server: a restore
whose database step fails puts every folder back, a restore cut off between
two renames is recovered at startup, the disk limit's "stop" holds, URL
monitors don't hold each other (or the heartbeat) up and don't follow
redirects to metadata addresses, TCP forwards pass a half-close on, and
switching Caddy off gives Caddy its own configuration back.
usage: t_review_0312_unit.py <repo>"""
import asyncio, os, shutil, socket, sys, tempfile, time
from pathlib import Path

repo = sys.argv[1]
WORK = Path(tempfile.mkdtemp(prefix="venvy-0312-"))
os.chdir(WORK)                                   # Venvy keeps its data in the working directory
os.environ["VENVY_CADDYFILE"] = str(WORK / "caddy" / "Caddyfile")
sys.path.insert(0, repo)
fails = []


def check(n, c, x=""):
    print(("  ok   " if c else "  FAIL ") + n, x if not c else "")
    if not c:
        fails.append(n)


from venvy.db import create_db_and_tables, engine  # noqa: E402
create_db_and_tables()
from sqlmodel import Session  # noqa: E402
from venvy import backup, monitor  # noqa: E402
from venvy.appspec import STATE_DIR  # noqa: E402
from venvy.config import APPS_BASE_DIR, DATA_DIR  # noqa: E402
from venvy.models import App  # noqa: E402
from venvy.volumes import VOLUMES_DIR  # noqa: E402


# ── 1. a restore whose database step fails leaves every folder as it was ──
def put(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


FILES = {"apps": APPS_BASE_DIR / "1" / "a" / "f.txt", "state": STATE_DIR / "1" / "data" / "f.txt",
         "volumes": VOLUMES_DIR / "v" / "f.txt"}
for p in FILES.values():
    put(p, "in-the-backup")
archive = backup._create_full_backup_archive()
for p in FILES.values():
    put(p, "live")


class Who:
    username = "test"


real_sqlite = backup.sqlite3


class FailingLoad:
    """sqlite3, except that opening the backup's database (read-only, by URI) fails."""
    def __getattr__(self, name):
        return getattr(real_sqlite, name)

    def connect(self, *a, **kw):
        if kw.get("uri"):
            raise real_sqlite.OperationalError("simulated failure loading the database")
        return real_sqlite.connect(*a, **kw)


backup.sqlite3 = FailingLoad()
try:
    asyncio.run(backup._run_restore(Who(), archive))
    err = ""
except Exception as exc:
    err = str(exc)
finally:
    backup.sqlite3 = real_sqlite
check("restore: the simulated database failure stops it", "simulated failure" in err, err)
check("restore: the apps' files are as they were", FILES["apps"].read_text() == "live")
check("restore: the apps' data is as it was (it used to be the backup's, the live one deleted)",
      FILES["state"].read_text() == "live", FILES["state"].read_text())
check("restore: the volumes are as they were", FILES["volumes"].read_text() == "live")
check("restore: nothing is left aside", not list(DATA_DIR.glob(".replaced-*")) and not list(DATA_DIR.glob(".apps-replaced-*")))

backup._self_restart = lambda: None              # a real restore re-executes the process
asyncio.run(backup._run_restore(Who(), archive))
check("restore: a working one puts all three back",
      all(p.read_text() == "in-the-backup" for p in FILES.values()), [p.read_text() for p in FILES.values()])
check("restore: …and leaves nothing aside", not list(DATA_DIR.glob(".replaced-*")))

# ── 2. a restore cut off between the two renames is recovered at startup ──
os.rename(STATE_DIR, DATA_DIR / ".replaced-app-state-dead")
backup.load_operation_state()
check("startup: the moved-aside app data goes back when there is none", FILES["state"].is_file()
      and not (DATA_DIR / ".replaced-app-state-dead").exists())
(DATA_DIR / ".replaced-volumes-beef").mkdir()
backup.load_operation_state()
check("startup: a leftover next to the real folder is removed", not (DATA_DIR / ".replaced-volumes-beef").exists()
      and FILES["volumes"].is_file())

# ── 3. the disk limit's "stop" holds while the app is over it ──
app_dir = APPS_BASE_DIR / "1" / "disk"
app_dir.mkdir(parents=True)
(app_dir / "big").write_bytes(b"x" * (2 * 1024 * 1024))
with Session(engine) as s:
    row = App(user_id=1, name="Disky", slug="disky", app_dir=str(app_dir), venv_path=str(app_dir / "venv"),
              entrypoint="main.py", status="running", disk_limit_mb=1, disk_limit_action="stop")
    s.add(row)
    s.commit()
    s.refresh(row)
    s.expunge(row)
stopped = []
monitor._stop_for_disk = stopped.append
monitor._disk_cache[row.id] = (time.monotonic(), 2 * 1024 * 1024)
monitor.evaluate_alerts({}, 0.0, {row.id: row})
check("disk: over the limit, it is stopped", stopped == [row.id], str(stopped))
monitor.evaluate_alerts({}, 0.0, {row.id: row})
check("disk: started again while still over, it is stopped again", stopped == [row.id, row.id], str(stopped))
(app_dir / "big").unlink()
monitor.evaluate_alerts({}, 0.0, {row.id: row})
check("disk: not when it is under the limit again (measured afresh)", stopped == [row.id, row.id], str(stopped))

# ── 4. URL monitors: side by side, and redirects are checked ──
from aiohttp import web  # noqa: E402
from venvy import telemetry  # noqa: E402
from venvy.models import UrlMonitor  # noqa: E402


async def monitors():
    async def slow(request):
        await asyncio.sleep(3)
        return web.Response(text="late")

    async def to_metadata(request):
        raise web.HTTPFound("http://169.254.169.254/latest/meta-data/")

    async def to_ok(request):
        raise web.HTTPFound("/ok")

    async def ok(request):
        return web.Response(text="fine")

    wapp = web.Application()
    wapp.router.add_get("/slow", slow)
    wapp.router.add_get("/meta", to_metadata)
    wapp.router.add_get("/hop", to_ok)
    wapp.router.add_get("/ok", ok)
    runner = web.AppRunner(wapp)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    with Session(engine) as s:
        ids = {}
        for name in ("slow", "meta", "hop"):
            m = UrlMonitor(name=name, target=f"http://127.0.0.1:{port}/{name}", interval=60, timeout=10)
            s.add(m)
            s.commit()
            s.refresh(m)
            ids[name] = m.id
    import aiohttp
    async with aiohttp.ClientSession() as http:
        t0 = time.monotonic()
        await telemetry.run_monitors(http)
        took = time.monotonic() - t0
        check("monitors: a slow check doesn't hold up the loop", took < 1.0, f"{took:.2f} s")
        await asyncio.gather(*telemetry._mon_tasks)
    with Session(engine) as s:
        got = {n: s.get(UrlMonitor, i) for n, i in ids.items()}
    check("monitors: the slow one is recorded once done", got["slow"].last_ok is True, str(got["slow"]))
    check("monitors: a redirect is followed", got["hop"].last_ok is True, got["hop"].last_error)
    check("monitors: …but not to a cloud metadata address",
          got["meta"].last_ok is False and "metadata" in (got["meta"].last_error or ""), got["meta"].last_error)
    await runner.cleanup()

asyncio.run(monitors())

# ── 5. TCP forwards pass a half-close on ──
from venvy import forwards  # noqa: E402
from venvy.models import PortForward  # noqa: E402


async def half_close():
    async def upstream(r, w):
        data = await r.read()                        # until the client's EOF
        w.write(f"got {len(data)} bytes".encode())
        await w.drain()
        w.close()

    up = await asyncio.start_server(upstream, "127.0.0.1", 0)
    up_port = up.sockets[0].getsockname()[1]
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        listen = s.getsockname()[1]
    srv = await forwards._start_tcp(PortForward(id=1, listen_host="127.0.0.1", listen_port=listen, target_port=up_port))
    r, w = await asyncio.open_connection("127.0.0.1", listen)
    w.write(b"x" * 5000)
    await w.drain()
    w.write_eof()
    reply = await asyncio.wait_for(r.read(), 5)
    check("forward: the answer comes back after the client half-closes", reply == b"got 5000 bytes", reply)
    w.close()
    srv.close()
    up.close()

asyncio.run(half_close())

# ── 6. Caddy switched off gets its own configuration back ──
from venvy import edge  # noqa: E402
cf = edge.CADDYFILE
cf.parent.mkdir(parents=True)
(cf.parent / "Caddyfile.before-venvy").write_text("example.org {\n\trespond hi\n}\n")
cf.write_text(edge.caddyfile_text({"enabled": True}))
check("caddy: Venvy's file is recognised and released", edge._release_caddyfile())
check("caddy: the earlier configuration is back", "respond hi" in cf.read_text(), cf.read_text())
check("caddy: a configuration that isn't Venvy's is left alone", not edge._release_caddyfile()
      and "respond hi" in cf.read_text())

os.chdir("/")
shutil.rmtree(WORK, ignore_errors=True)
print("FAILED: " + ", ".join(fails) if fails else "ALL OK")
sys.exit(1 if fails else 0)
