"""Findings of docs/review-2026-12-07.md checked without a server: saving an
app's settings holds no write lock on the database while its port is checked.
usage: t_review_0712_unit.py <repo>"""
import asyncio, os, sqlite3, sys, tempfile
from pathlib import Path

repo = sys.argv[1]
WORK = Path(tempfile.mkdtemp(prefix="venvy-0712-"))
os.chdir(WORK)                                   # Venvy keeps its data in the working directory
sys.path.insert(0, repo)
fails = []


def check(n, c, x=""):
    print(("  ok   " if c else "  FAIL ") + n, x if not c else "")
    if not c:
        fails.append(n)


from venvy.db import create_db_and_tables, engine  # noqa: E402
create_db_and_tables()
from sqlmodel import Session  # noqa: E402
from starlette.requests import Request  # noqa: E402
from venvy import ports  # noqa: E402
from venvy.api import apps as apps_api  # noqa: E402
from venvy.models import App, User  # noqa: E402

with Session(engine) as s:
    other = App(user_id=1, name="Other", slug="other", runtime="python", app_dir=str(WORK / "o"), venv_path=str(WORK / "o/venv"),
                entrypoint="main.py", status="stopped")
    app = App(user_id=1, name="Web", slug="web", runtime="python", app_dir=str(WORK / "w"), venv_path=str(WORK / "w/venv"),
              entrypoint="main.py", status="stopped", port=18080, manual_ports="[18080]")
    s.add(other); s.add(app); s.commit()
    app_id, other_id = app.id, other.id

db_file = engine.url.database
seen = {}


def holder(port, app=None):
    # Another writer, while the port is being checked: it must not have to wait.
    con = sqlite3.connect(db_file, timeout=0)
    try:
        con.execute("UPDATE app SET name = 'Other renamed' WHERE id = ?", (other_id,))
        con.commit()
        seen["write"] = "ok"
    except sqlite3.OperationalError as exc:
        seen["write"] = str(exc)
    finally:
        con.close()
    return "self"


ports.holder = holder
req = Request({"type": "http", "method": "PUT", "path": f"/api/apps/{app_id}", "headers": [(b"host", b"127.0.0.1:54783")],
               "server": ("127.0.0.1", 54783), "scheme": "http", "query_string": b""})
admin = User(id=1, username="admin", role="admin", password_hash="x")
with Session(engine) as s:
    body = apps_api.AppUpdateReq(name="Web 2", restart_policy="always", domain="web.example.test")
    out = asyncio.run(apps_api.update_app(app_id, body, req, session=s, user=admin, _rl=None))
check("the port of a new domain is checked", "write" in seen, str(seen))
check("…without holding the database's write lock meanwhile", seen.get("write") == "ok", str(seen))
check("…and the save went through", out["name"] == "Web 2" and out["domain"] == "web.example.test" and out["restart_policy"] == "always", str(out)[:300])
with Session(engine) as s:
    check("the other writer's change is kept too", s.get(App, other_id).name == "Other renamed")

print("FAILED" if fails else "ALL OK", fails)
sys.exit(1 if fails else 0)
