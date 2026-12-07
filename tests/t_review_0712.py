"""Findings of docs/review-2026-12-07.md that need a running server: an app
made straight from a Git repository (POST /apps/upload with git_url), and its
first deploy. usage: t_review_0712.py <repo>"""
import subprocess, sys, tempfile, time

import httpx
from pathlib import Path

from harness import admin, login_as, server

repo = sys.argv[1]
PORT = 55071
fails = []


def check(name, cond, extra=""):
    print(("  ok   " if cond else "  FAIL ") + name, extra if not cond else "")
    if not cond:
        fails.append(name)


def wait_deploy(cl, app_id, timeout=120):
    end = time.time() + timeout
    while time.time() < end:
        st = cl.req("GET", f"/api/apps/{app_id}/deploy").json()["state"]
        if not st.get("running") and st.get("status"):
            return st
        time.sleep(0.5)
    raise TimeoutError("deploy")


src = Path(tempfile.mkdtemp(prefix="venvy-git-"))
(src / "main.py").write_text(
    "import os\nfrom http.server import BaseHTTPRequestHandler, HTTPServer\n"
    "class H(BaseHTTPRequestHandler):\n"
    "    def do_GET(self):\n        self.send_response(200); self.end_headers(); self.wfile.write(b'FROM-GIT')\n"
    "HTTPServer(('127.0.0.1', int(os.environ['PORT'])), H).serve_forever()\n")
git = ["git", "-c", "user.email=t@example.com", "-c", "user.name=t", "-c", "init.defaultBranch=main"]
subprocess.run(git + ["init", "-q"], cwd=src, check=True)
subprocess.run(git + ["add", "-A"], cwd=src, check=True)
subprocess.run(git + ["commit", "-qm", "first"], cwd=src, check=True)

with server(repo, PORT, env={"VENVY_ALLOW_LOCAL_GIT": "1", "VENVY_HEALTH_WAIT_SEC": "20"}) as (base, data, srv):
    cl = admin(base)
    n_before = len(cl.req("GET", "/api/apps").json())

    # A refused repository address, branch or token makes no app at all.
    for fields, why in [({"git_url": "ftp://example.com/x.git"}, "address"),
                        ({"git_url": "https://example.com/x.git", "git_branch": "a..b"}, "branch"),
                        ({"git_url": "git@example.com:x.git", "git_token": "tok"}, "token for ssh"),
                        ({"git_url": "https://example.com/x.git", "runtime": "auto"}, "auto runtime")]:
        r = cl.req("POST", "/api/apps/upload", data={"name": "Bad", "runtime": "python", "entrypoint": "main.py", **fields})
        check(f"create with a refused {why}: 400", r.status_code == 400, f"{r.status_code} {r.text[:200]}")
    check("…and nothing was created", len(cl.req("GET", "/api/apps").json()) == n_before)

    # From a repository: the app knows it at once, and the first deploy fetches and starts it.
    r = cl.req("POST", "/api/apps/upload", data={"name": "From Git", "runtime": "python", "entrypoint": "main.py",
                                                 "git_url": str(src), "git_branch": "main"})
    app_id = r.json()["app_id"]
    made = cl.job(r)
    check("the new app has the repository", made.get("git_configured") is True and made.get("status") == "stopped", str(made)[:300])
    dep = cl.req("GET", f"/api/apps/{app_id}/deploy").json()
    check("…shown under Deploy → Source", dep["git"]["url"] == str(src) and dep["git"]["branch"] == "main", str(dep["git"])[:300])
    r = cl.req("POST", f"/api/apps/{app_id}/deploy", json={"start": True})
    check("first deploy starts", r.status_code == 200, r.text)
    st = wait_deploy(cl, app_id)
    check("first deploy ok", st.get("status") == "ok", str(st)[-600:])
    running = cl.wait_status(app_id, "running", 30)
    port = cl.status(app_id).get("port")
    body = ""
    for _ in range(40):
        try:
            body = httpx.get(f"http://127.0.0.1:{port}/", timeout=2).text
            break
        except Exception:
            time.sleep(0.5)
    check("the app runs the repository's code", running and body == "FROM-GIT", f"{running} {port} {body!r}")
    audit = cl.req("GET", "/api/audit", params={"limit": 50}).json()
    rows = audit.get("entries", audit) if isinstance(audit, dict) else audit
    check("Activity says where it came from", any("From Git" in str(e) and "from " in str(e) for e in rows), str(rows)[:400])

    # A token is stored encrypted and never handed back.
    r = cl.req("POST", "/api/apps/upload", data={"name": "Private", "runtime": "python", "entrypoint": "main.py",
                                                 "git_url": "https://example.com/me/private.git", "git_token": "ghp_secretvalue123"})
    pid = r.json()["app_id"]
    cl.job(r)
    g = cl.req("GET", f"/api/apps/{pid}/deploy").json()["git"]
    check("a token given at creation is kept, not shown", g.get("has_token") is True and "ghp_secretvalue123" not in str(g), str(g)[:300])
    check("…nor in the app list", "ghp_secretvalue123" not in cl.req("GET", "/api/apps").text)

    # A viewer can't make one.
    cl.req("POST", "/api/users", json={"username": "vicky", "password": "viewer12345", "role": "viewer"})
    v = login_as(base, "vicky", "viewer12345")
    r = v.req("POST", "/api/apps/upload", data={"name": "Nope", "runtime": "python", "git_url": str(src)})
    check("a viewer can't create an app from a repository", r.status_code == 403, f"{r.status_code}")

print("FAILED" if fails else "ALL OK", fails)
sys.exit(1 if fails else 0)
