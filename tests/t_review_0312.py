"""Findings of docs/review-2026-12-03.md that need a running server: user
management, duplicating an app, host jobs, settings validation, what viewers
see, saving settings of an app with a domain, and an atomic deploy whose build
fails. usage: t_review_0312.py <repo>"""
import io, socket, sys, tarfile, time

from harness import admin, free_port, login_as, make_app, server

repo = sys.argv[1]
PORT = 55061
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


with server(repo, PORT) as (base, data, srv):
    cl = admin(base)

    # ── users: role, password and two-factor of another user ──
    r = cl.req("POST", "/api/users", json={"username": "olga", "password": "operator123", "role": "operator"})
    check("user created", r.status_code == 200, r.text)
    olga_id = next(u["id"] for u in cl.req("GET", "/api/users").json() if u["username"] == "olga")
    me_id = next(u["id"] for u in cl.req("GET", "/api/users").json() if u["username"] == "admin")
    olga = login_as(base, "olga", "operator123")
    check("the user list says whether 2FA is on", "totp_enabled" in cl.req("GET", "/api/users").json()[0])
    r = cl.req("PUT", f"/api/users/{olga_id}", json={"role": "viewer"})
    check("an admin changes a user's role", r.status_code == 200, r.text)
    check("…which signs that user out", olga.req("GET", "/api/apps").status_code == 401)
    olga = login_as(base, "olga", "operator123")
    check("…and the new role applies", olga.req("POST", "/api/apps/upload", data={"name": "x"}).status_code == 403)
    r = cl.req("PUT", f"/api/users/{olga_id}", json={"password": "brandnew456"})
    check("an admin sets a new password", r.status_code == 200, r.text)
    check("…the old session is gone", olga.req("GET", "/api/apps").status_code == 401)
    check("…the old password no longer works",
          cl.c.post("/api/auth/login", json={"username": "olga", "password": "operator123"},
                    headers={"x-csrf-token": cl.c.cookies.get("csrf_token") or ""}).status_code == 401)
    olga = login_as(base, "olga", "brandnew456")
    check("…the new one does", olga.req("GET", "/api/apps").status_code == 200)
    check("a weak password is refused", cl.req("PUT", f"/api/users/{olga_id}", json={"password": "short"}).status_code == 400)
    check("an unknown role is refused", cl.req("PUT", f"/api/users/{olga_id}", json={"role": "root"}).status_code == 400)
    check("your own account is not changed here", cl.req("PUT", f"/api/users/{me_id}", json={"role": "viewer"}).status_code == 400)
    check("an unknown user is 404", cl.req("PUT", "/api/users/9999", json={"role": "viewer"}).status_code == 404)
    check("a viewer can't change users", olga.req("PUT", f"/api/users/{me_id}", json={"role": "viewer"}).status_code == 403)
    cl.req("PUT", f"/api/users/{olga_id}", json={"role": "operator"})
    olga = login_as(base, "olga", "brandnew456")

    # ── what a viewer sees of an app's commands ──
    app_id = make_app(cl, name="Commands", start_command="python main.py --token s3cr3t-in-the-command",
                      release_command="echo migrate", health_type="command", health_command="true")
    r = cl.req("POST", "/api/users", json={"username": "vic", "password": "viewer1234", "role": "viewer"})
    vic = login_as(base, "vic", "viewer1234")
    seen = next(a for a in vic.req("GET", "/api/apps").json() if a["id"] == app_id)
    check("a viewer sees no start, release or health command",
          not seen["start_command"] and not seen["release_command"] and not seen["health_command"], str(seen)[:300])
    mine = next(a for a in cl.req("GET", "/api/apps").json() if a["id"] == app_id)
    check("an admin does", mine["start_command"].endswith("s3cr3t-in-the-command"))

    # ── duplicating an app copies every setting, and its workers ──
    r = cl.req("PUT", f"/api/apps/{app_id}", json={
        "stop_signal": "SIGINT", "stop_timeout": 17, "sandbox": False, "egress_policy": "deny", "pids_limit": 222,
        "health_start_period": 9, "access_log": False, "environment": "staging", "install_command": "echo install"})
    check("settings saved", r.status_code == 200, r.text)
    r = cl.req("POST", f"/api/apps/{app_id}/processes", json={"name": "worker", "command": "python main.py"})
    check("worker added", r.status_code == 200, r.text)
    r = cl.req("POST", f"/api/apps/{app_id}/duplicate", json={"name": "Commands copy"})
    copy_id = r.json().get("app_id")
    cl.job(r, timeout=240)
    copy = next(a for a in cl.req("GET", "/api/apps").json() if a["id"] == copy_id)
    fields = ("start_command", "release_command", "install_command", "health_type", "health_command", "stop_signal",
              "stop_timeout", "sandbox", "egress_policy", "pids_limit", "health_start_period", "access_log", "environment")
    orig = next(a for a in cl.req("GET", "/api/apps").json() if a["id"] == app_id)
    differ = {k: (orig.get(k), copy.get(k)) for k in fields if orig.get(k) != copy.get(k)}
    check("the copy has every setting of the original", not differ, str(differ))
    check("…but not its port, domain or push hook",
          copy["port"] is None and copy["domain"] is None and not copy["auto_deploy"] and not copy["start_on_boot"])
    workers = [p for p in cl.req("GET", f"/api/apps/{copy_id}/processes").json() if p["process_kind"] == "worker"]
    check("…and its worker", [w["process_name"] for w in workers] == ["worker"], str(workers))
    r = cl.req("PUT", f"/api/apps/{copy_id}", json={"runtime": "compose"})
    check("an admin makes a compose app", r.status_code == 200, r.text)
    r = olga.req("POST", f"/api/apps/{copy_id}/duplicate", json={})
    check("an operator can't duplicate a compose app (it runs as root)", r.status_code == 403, r.text)
    r = cl.req("POST", f"/api/apps/{workers[0]['id']}/duplicate", json={})
    check("a worker is not duplicated on its own", r.status_code == 400, r.text)

    # ── host jobs: a bad body is a 4xx, not a 500 ──
    check("a host job without a command is refused as such",
          cl.req("POST", "/api/system/jobs", json={"name": "x", "schedule": "* * * * *"}).status_code == 422)
    r = cl.req("POST", "/api/system/jobs", json={"name": "Tick", "schedule": "0 3 * * *", "command": "true"})
    check("a host job is made", r.status_code == 200, r.text)
    jid = r.json()["id"]
    r = cl.req("PUT", f"/api/system/jobs/{jid}", json={"name": "Tock", "schedule": "0 4 * * *", "command": "true"})
    check("…changed", r.status_code == 200 and r.json()["name"] == "Tock", r.text)
    audit = cl.req("GET", "/api/audit?action=host_job").json()["entries"]
    check("…and both are in the audit trail", {"host_job_create", "host_job_update"} <= {e["action"] for e in audit},
          str([e["action"] for e in audit]))

    # ── settings: checked before saved, and their keys are not open to the generic API ──
    r = cl.req("PUT", "/api/system/telemetry", json={"otlp_url": "http://collector.example:4318",
                                                      "heartbeat_url": "http://169.254.169.254/latest"})
    check("a metadata address is refused with 400 (it was a 500)", r.status_code == 400, f"{r.status_code} {r.text}")
    check("…and nothing of that request was saved", cl.req("GET", "/api/system/telemetry").json()["otlp_url"] == "")
    r = cl.req("PUT", "/api/system/secrets", json={"vault_addr": "https://vault.example", "sops_age_key": "not-a-key"})
    check("a bad age key refuses the whole request", r.status_code == 400)
    check("…the Vault address of it was not saved", cl.req("GET", "/api/system/secrets").json()["vault_addr"] == "")
    for key in ("vault", "otlp", "heartbeat", "edge_ngrok", "log_targets", "status_page"):
        r = cl.req("PUT", f"/api/system/settings/{key}", json={"value": "{}"})
        if r.status_code != 400:
            check(f"settings key {key} is reserved", False, str(r.status_code))
            break
    else:
        check("the platform's settings keys are reserved in the generic settings API", True)

    # ── an app with a domain: saving other settings doesn't re-check its port ──
    port = free_port()
    dom_app = make_app(cl, name="Domained", manual_ports=[port])
    r = cl.req("PUT", f"/api/apps/{dom_app}", json={"domain": "domained.example.com"})
    check("domain set", r.status_code == 200, r.text)
    squatter = socket.socket()
    squatter.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    squatter.bind(("127.0.0.1", port))
    squatter.listen()
    try:
        r = cl.req("PUT", f"/api/apps/{dom_app}", json={"restart_policy": "always", "domain": "domained.example.com",
                                                        "manual_ports": [port]})
        check("saving an unrelated setting works while something else holds the port", r.status_code == 200, r.text)
        r = cl.req("PUT", f"/api/apps/{dom_app}", json={"domain": "other.example.com"})
        check("…changing the domain is still checked", r.status_code == 409, r.text)
    finally:
        squatter.close()

    # ── atomic deploy: a failing build puts venvy.toml's settings back ──
    art = make_app(cl, name="Atomic", start_command=f"{sys.executable} main.py", deploy_strategy="atomic")
    before = next(a for a in cl.req("GET", "/api/apps").json() if a["id"] == art)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, text in (("main.py", "print('new')\n"),
                           ("venvy.toml", 'start = "python new.py"\nbuild = "false"\n[processes]\nqueue = "python q.py"\n')):
            ti = tarfile.TarInfo(name)
            ti.size = len(text.encode())
            tf.addfile(ti, io.BytesIO(text.encode()))
    r = cl.req("POST", f"/api/apps/{art}/deploy/artifact", files={"file": ("a.tar.gz", buf.getvalue(), "application/gzip")})
    check("artifact accepted", r.status_code == 200, r.text)
    st = wait_deploy(cl, art)
    after = next(a for a in cl.req("GET", "/api/apps").json() if a["id"] == art)
    procs = cl.req("GET", f"/api/apps/{art}/processes").json()
    check("the deploy failed on the build", st["status"] == "failed", st["status"])
    check("…and the app keeps its own start command", after["start_command"] == before["start_command"],
          f"{before['start_command']!r} -> {after['start_command']!r}")
    check("…and gets no worker from the code that was never switched to", procs == [], str(procs))

print("FAILED: " + ", ".join(fails) if fails else "ALL OK")
sys.exit(1 if fails else 0)
