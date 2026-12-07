"""Browser pass over the UI (Playwright + installed Chrome): every view and
tab is opened, the main flows are exercised, and any uncaught script error
fails the run. usage: t_ui.py <repo>"""
import subprocess, sys, tempfile
from pathlib import Path
from playwright.sync_api import sync_playwright
from harness import admin, make_app, server

repo = sys.argv[1]
fails = []
def check(name, cond, extra=""):
    print(("  ok   " if cond else "  FAIL ") + name, extra if not cond else "")
    if not cond: fails.append(name)

src = Path(tempfile.mkdtemp(prefix="venvy-ui-git-"))
(src / "main.py").write_text("import time\nprint('GIT-APP-UP', flush=True)\nwhile True: time.sleep(1)\n")
_git = ["git", "-c", "user.email=t@example.com", "-c", "user.name=t", "-c", "init.defaultBranch=main"]
for args in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "first"]):
    subprocess.run(_git + args, cwd=src, check=True)

with server(repo, 55010, env={"VENVY_ALLOW_LOCAL_GIT": "1"}) as (base, data, srv):
    cl = admin(base)
    a = make_app(cl, name="Alpha", code="import time\nprint('ALPHA-LOG-LINE', flush=True)\nwhile True: time.sleep(0.5)\n")
    b = make_app(cl, name="Beta", code="print('beta')\n")
    cl.req("POST", f"/api/apps/{a}/control?action=start"); cl.wait_status(a, "running")
    with sync_playwright() as p:
        br = p.chromium.launch(channel="chrome", headless=True)
        pg = br.new_page(viewport={"width": 1400, "height": 900})
        errors = []
        pg.on("pageerror", lambda e: errors.append(str(e)))
        # "Failed to load resource" lines are covered by the response check below.
        pg.on("console", lambda m: errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
        failed = []
        pg.on("response", lambda r: failed.append(f"{r.status} {r.url}") if r.status >= 400 and base in r.url else None)
        pg.goto(base + "/"); pg.wait_for_timeout(1500)
        check("login screen shown", pg.is_visible("#auth-screen") and not pg.is_visible("#app-shell"))
        pg.fill("#username", "admin"); pg.fill("#password", "wrong-password-1"); pg.click("#login-submit-btn"); pg.wait_for_timeout(800)
        check("bad login shows a toast", pg.locator("#toast-container .toast").count() >= 1 and pg.is_visible("#auth-screen"))
        failed.clear()
        pg.fill("#password", "hunter2hunter2"); pg.click("#login-submit-btn"); pg.wait_for_timeout(2000)
        check("login", pg.is_visible("#app-shell") and pg.inner_text("#current-user") == "admin")
        check("app list rendered", pg.locator("#app-list .app-row").count() == 2)
        check("after sign-in, Home lists every app", pg.is_visible("#empty-state") and pg.locator("#home-grid .home-card").count() == 2
              and "2 applications" in pg.inner_text("#home-summary"), pg.inner_text("#home-summary"))
        check("Home offers Start for a stopped app and Restart for a running one",
              "Restart" in pg.inner_text(f"#home-grid .home-card[data-app-id='{a}']") and "Start" in pg.inner_text(f"#home-grid .home-card[data-app-id='{b}']"))
        check("styles applied", pg.evaluate("getComputedStyle(document.body).backgroundColor") not in ("rgba(0, 0, 0, 0)", "rgb(255, 255, 255)")
              and pg.evaluate("getComputedStyle(document.querySelector('.modal-overlay')).position") == "fixed")
        check("theme attribute set before boot", pg.evaluate("document.documentElement.getAttribute('data-theme')") in ("dark", "light"))
        check("pwa manifest + icons injected", pg.locator("link[rel=manifest]").count() == 1 and pg.locator("link[rel=apple-touch-icon]").count() == 1)

        pg.click(f"#app-list .app-row[data-app-id='{a}']"); pg.wait_for_timeout(1500)
        check("dashboard", pg.inner_text("#dash-title") == "Alpha" and "RUNNING" in pg.inner_text("#dash-status").upper())
        check("the header shows what applies: Restart and Stop, not Start", pg.is_visible("#btn-restart") and pg.is_visible("#btn-stop")
              and not pg.is_visible("#btn-start") and "Restart" in pg.inner_text("#btn-restart"))
        check("an app opens on its Overview", pg.is_visible("#tab-overview") and "status" in pg.inner_text("#ov-summary").lower()
              and "python" in pg.inner_text("#ov-summary").lower(), pg.inner_text("#ov-summary")[:200])
        check("the tab bar has one tab per question", [b.inner_text() for b in pg.locator("[role=tablist][aria-label='Application sections'] .tab-btn").all()]
              == ["Overview", "Code", "Deploy", "Network", "Config", "Health", "Data", "Logs", "Jobs"])
        pg.click("#tabbtn-code"); pg.wait_for_timeout(600)
        check("Code opens the terminal, with Files and Packages next to it", pg.is_visible("#tab-terminal") and pg.is_visible("#code-subnav")
              and pg.locator("#tabbtn-terminal[aria-selected=true]").count() == 1)
        pg.evaluate("focusTerminal()"); pg.wait_for_timeout(300)
        check("terminal badge shows the real mode", pg.inner_text("#term-isolation-text") == "SHARED USER", pg.inner_text("#term-isolation-text"))
        check("terminal connected", pg.evaluate("!!window.term && termSocket && termSocket.readyState === 1"))
        pg.keyboard.type("echo ui-$((20+3))\n"); pg.wait_for_timeout(1200)
        check("terminal echoes", "ui-23" in pg.evaluate("(() => { const b = window.term.buffer.active; let s = ''; for (let i = 0; i < b.length; i++) s += b.getLine(i).translateToString(true) + '\\n'; return s; })()"))

        pg.click("#tabbtn-files"); pg.wait_for_timeout(800)
        check("file tree", pg.locator("#file-tree .file-row[data-name='main.py']").count() == 1)
        pg.click("#file-tree .file-row[data-name='main.py']"); pg.wait_for_timeout(1000)
        check("editor opens file", "ALPHA-LOG-LINE" in pg.evaluate("aceEditor.getValue()") and pg.inner_text("#current-filename") == "main.py")
        pg.evaluate("aceEditor.setValue(aceEditor.getValue() + '# edited in ui\\n', -1)")
        check("dirty indicator", pg.is_visible("#editor-dirty-indicator"))
        pg.click("#editor-save-btn"); pg.wait_for_timeout(1000)
        got = cl.req("GET", f"/api/apps/{a}/files/download", params={"path": "main.py"}).text
        check("save writes the file", got.endswith("# edited in ui\n") and not pg.is_visible("#editor-dirty-indicator"))
        pg.evaluate("promptFileOp('create_file')"); pg.fill("#file-name-input", "notes.txt"); pg.click("#file-name-confirm-btn"); pg.wait_for_timeout(900)
        check("create file", pg.locator("#file-tree .file-row[data-name='notes.txt']").count() == 1)
        pg.set_input_files("input[type=file][data-on-change*='uploadFile']", {"name": "up.txt", "mimeType": "text/plain", "buffer": b"uploaded"}) if pg.locator("input[type=file][data-on-change*='uploadFile']").count() else pg.evaluate("0")
        pg.wait_for_timeout(1500)
        check("upload via file input", cl.req("GET", f"/api/apps/{a}/files/download", params={"path": "up.txt"}).text == "uploaded")

        pg.click("#tabbtn-logs"); pg.wait_for_timeout(1800)
        check("logs shown", "ALPHA-LOG-LINE" in pg.inner_text("#log-viewer"))
        pg.fill("#log-search", "ALPHA"); pg.wait_for_timeout(400)
        check("log filter highlights", pg.locator("#log-viewer mark").count() >= 1)
        pg.fill("#log-search", "")

        pg.evaluate("switchTab('packages')"); pg.wait_for_timeout(4000)
        check("packages listed", pg.locator("#pkg-list tr").count() >= 1 and "pip" in pg.inner_text("#pkg-list").lower())

        pg.click("#tabbtn-overview"); pg.wait_for_timeout(1500)
        check("settings populated", pg.inner_text("#dash-title") == "Alpha" and pg.input_value("#setting-entrypoint") == "main.py")
        check("no unsaved-changes bar while nothing changed", not pg.is_visible("#settings-save-bar"))
        pg.click("#tabbtn-health"); pg.wait_for_timeout(600)
        pg.select_option("#setting-policy", "always"); pg.wait_for_timeout(300)
        check("settings dirty", pg.evaluate("isSettingsDirty()"))
        check("unsaved settings show on the tab that has them, and only there", pg.locator("#tabbtn-health .settings-dirty-dot").count() == 1
              and pg.locator("#tabbtn-logs .settings-dirty-dot").count() == 0 and pg.locator("#tabbtn-network .settings-dirty-dot").count() == 0)
        check("the bar says where the changes are", pg.is_visible("#settings-save-bar") and "Health" in pg.inner_text("#save-bar-where"), pg.inner_text("#save-bar-where"))
        pg.click("#settings-discard-btn"); pg.wait_for_timeout(300)
        check("Discard puts the saved values back", not pg.evaluate("isSettingsDirty()") and pg.input_value("#setting-policy") != "always"
              and not pg.is_visible("#settings-save-bar"))
        pg.select_option("#setting-policy", "always"); pg.wait_for_timeout(300)
        pg.click("#tabbtn-config"); pg.wait_for_timeout(600)
        pg.click("text=Add variable"); pg.fill("#env-rows .env-key", "UI_VAR"); pg.fill("#env-rows .env-val", "1")
        check("env row marks settings dirty", pg.evaluate("isSettingsDirty()"))
        pg.fill("#env-rows .env-key", "bad name"); pg.click("#settings-save-btn"); pg.wait_for_timeout(500)
        check("invalid env name blocks the save", '"UI_VAR"' not in cl.status(a)["env_json"] and "not a valid name" in pg.inner_text("#env-error"))
        pg.fill("#env-rows .env-key", "UI_VAR"); pg.click("#settings-save-btn"); pg.wait_for_timeout(1500)
        st = cl.status(a)
        check("settings saved", st["restart_policy"] == "always" and '"UI_VAR"' in st["env_json"] and not pg.evaluate("isSettingsDirty()"))

        pg.click(f"#app-list .app-row[data-app-id='{b}']"); pg.wait_for_timeout(1500)
        check("switch app", pg.inner_text("#dash-title") == "Beta" and pg.inner_text("#current-filename") == "No file open")
        pg.click("#btn-start"); pg.wait_for_timeout(3500)
        check("start button works", cl.status(b)["last_start_time"] is not None)

        pg.click("#system-nav-btn"); pg.wait_for_timeout(2500)
        check("system view", pg.is_visible("#system-view") and "%" in pg.inner_text("#sys-cpu-val") and pg.locator("#sys-used-ports span").count() >= 1)
        check("with System open no app is highlighted", pg.locator("#app-list .app-row.active").count() == 0
              and pg.locator("#app-list .app-row[aria-current=true]").count() == 0)
        pg.evaluate("openBackupsModal()"); pg.wait_for_timeout(800)
        pg.evaluate("createBackup()"); pg.wait_for_timeout(6000)
        check("backup created from UI", len(cl.req("GET", "/api/system/backups").json()) == 1 and "full-" in pg.inner_text("#sys-backups-list"))
        check("backup outcome shown", "Backup finished" in pg.inner_text("#backup-op-panel") and not pg.is_disabled("#btn-create-backup"))
        pg.reload(); pg.wait_for_timeout(2500); pg.evaluate("openBackupsModal()"); pg.wait_for_timeout(1200)
        check("backup outcome still shown after a reload", "Backup finished" in pg.inner_text("#backup-op-panel"))
        pg.evaluate("dismissBackupOp()")
        check("outcome can be dismissed", not pg.is_visible("#backup-op-panel"))
        name = cl.req("GET", "/api/system/backups").json()[0]["filename"]
        blob = cl.req("GET", f"/api/system/backups/{name}/download").content
        cl.req("DELETE", f"/api/system/backups/{name}")
        pg.set_input_files("#backup-upload-input", {"name": name, "mimeType": "application/gzip", "buffer": blob}); pg.wait_for_timeout(3000)
        check("uploaded backup listed and offered for restore", name in pg.inner_text("#sys-backups-list")
              and pg.is_visible("#restore-backup-modal") and pg.inner_text("#restore-backup-filename") == name)
        pg.evaluate("closeModal('restore-backup-modal')")
        pg.evaluate("closeModal('backups-modal')")
        pg.evaluate("openUsersModal()"); pg.wait_for_timeout(800)
        check("users modal", "admin" in pg.inner_text("#users-list"))
        pg.evaluate("closeModal('users-modal')")

        pg.keyboard.press("Control+k"); pg.wait_for_timeout(400)
        check("command palette", pg.is_visible("#command-palette") and pg.locator("#palette-results .palette-item").count() > 5)
        pg.fill("#palette-input", "alph"); pg.keyboard.press("Enter"); pg.wait_for_timeout(1500)
        check("palette opens app", pg.inner_text("#dash-title") == "Alpha" and "#/app/" in pg.url)
        # the newer tabs and dialogs
        pg.evaluate("switchTab('deploy')"); pg.wait_for_timeout(800)
        check("deploy tab", pg.is_visible("#tab-deploy") and pg.is_visible("#dep-btn") and pg.locator("#tabbtn-deploy[aria-selected=true]").count() == 1)
        check("the build command is in one place only (Build and run)", pg.locator("#git-build").count() == 0 and pg.locator("#f-build_command").count() == 1)
        pg.fill("#f-build_command", "echo built > built.txt"); pg.wait_for_timeout(200)
        check("a field moved into Build and run marks the settings dirty", pg.evaluate("isSettingsDirty()"))
        pg.click("#settings-save-btn"); pg.wait_for_timeout(1200)
        check("build command saved from Deploy → Build and run", cl.req("GET", f"/api/apps/{a}/deploy").json()["git"]["build_command"] == "echo built > built.txt"
              and not pg.evaluate("isSettingsDirty()"))
        pg.click("#dep-btn"); pg.wait_for_timeout(14000)
        check("deploy runs from the UI and shows its log", "Finished: ok" in pg.inner_text("#dep-log") and "ok" in pg.inner_text("#dep-status-pill").lower(), pg.inner_text("#dep-log")[-300:])
        check("a snapshot was listed as a release", pg.locator("#rel-list .rel-rollback").count() >= 1)
        pg.evaluate("switchTab('jobs')"); pg.wait_for_timeout(600)
        pg.click("text=Add job"); pg.wait_for_timeout(500)
        pg.fill("#job-name", "UI job"); pg.fill("#job-command", "echo from-ui"); pg.click("#job-save"); pg.wait_for_timeout(900)
        check("job added from the UI", [j["name"] for j in cl.req("GET", f"/api/apps/{a}/jobs").json()] == ["UI job"] and "UI job" in pg.inner_text("#jobs-list"))
        pg.click("#jobs-list .job-run"); pg.wait_for_timeout(2500)
        check("job runs from the UI", "from-ui" in cl.req("GET", f"/api/apps/{a}/jobs").json()[0]["last_output"])
        pg.evaluate("switchTab('overview')"); pg.wait_for_timeout(900)
        check("usage chart on the Overview", pg.is_visible("#usage-cpu"))
        pg.evaluate("switchTab('deploy')"); pg.wait_for_timeout(900)
        check("the Python version sits in Build and run", pg.is_visible("#pyenv-card") and pg.locator("#f-runtime_version").count() == 0)
        pg.evaluate("switchTab('health')"); pg.wait_for_timeout(900)
        check("one Health card with all its fields", pg.is_visible("#setting-health-path") and pg.is_visible("#f-health_type")
              and pg.is_visible("#f-health_start_period") and pg.is_visible("#setting-health-interval"))
        check("disk limit and what happens over it, together", pg.is_visible("#setting-disk-limit") and pg.is_visible("#f-disk_limit_action"))
        pg.select_option("#f-health_type", "command"); pg.wait_for_timeout(200)
        check("the health check shows the fields of its type", pg.is_visible("#f-health_command") and not pg.is_visible("#setting-health-path"))
        pg.select_option("#f-health_type", "http"); pg.wait_for_timeout(200)
        pg.fill("#setting-health-path", "/health")
        pg.evaluate("switchTab('network')"); pg.wait_for_timeout(1200)
        check("Network lists hostnames, none yet", "No hostname yet" in pg.inner_text("#hostnames-list"))
        pg.select_option("#host-add-kind", "domain"); pg.wait_for_timeout(300)
        pg.fill("#setting-domain", "ui.example.test"); pg.wait_for_timeout(300)
        check("monitoring fields mark settings dirty", pg.evaluate("isSettingsDirty()"))
        pg.click("#settings-save-btn"); pg.wait_for_timeout(1500)
        pg.evaluate("switchTab('overview')"); pg.wait_for_timeout(300); pg.evaluate("switchTab('network')"); pg.wait_for_timeout(1200)
        check("the domain is the first row of Hostnames", "ui.example.test" in pg.inner_text("#hostnames-list") and "main domain" in pg.inner_text("#hostnames-list").lower(),
              pg.inner_text("#hostnames-list") + " | server: " + str(cl.status(a).get("domain")) + " | dirty: " + str(pg.evaluate("isSettingsDirty()")) + " | toast: " + pg.inner_text("#toast-container"))
        pg.click("#btn-app-menu"); pg.wait_for_timeout(200)
        check("the ⋯ menu has Rename, Duplicate and Delete", pg.is_visible("#app-menu") and all(w in pg.inner_text("#app-menu") for w in ("Rename", "Duplicate", "Delete")))
        # Visible is not enough: inside the header's scrolling row of buttons the menu was cut
        # off at the header's height, and opening it scrolled the buttons away.
        reachable = pg.evaluate("""() => [...document.querySelectorAll('#app-menu [role=menuitem]')].filter(b => !b.closest('.hidden')).every(b => {
            const r = b.getBoundingClientRect();
            const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
            return r.height > 0 && r.bottom <= innerHeight && hit && b.contains(hit);
        })""")
        check("every item of the ⋯ menu can be clicked, none cut off", reachable)
        check("opening the menu doesn't scroll the header's buttons away",
              pg.evaluate("document.getElementById('btn-app-menu').parentElement.parentElement.scrollLeft") == 0)
        pg.keyboard.press("Escape"); pg.wait_for_timeout(200)
        check("Escape closes it", not pg.is_visible("#app-menu"))
        pg.click("#btn-app-menu"); pg.wait_for_timeout(200); pg.click("#app-menu >> text=Rename"); pg.wait_for_timeout(300)
        check("Rename asks for the name, filled in", pg.is_visible("#confirm-modal-input") and pg.input_value("#confirm-modal-input") == "Alpha")
        pg.fill("#confirm-modal-input", "Alpha Two"); pg.keyboard.press("Enter"); pg.wait_for_timeout(1000)
        check("Rename saves the name alone", cl.status(a)["name"] == "Alpha Two" and pg.inner_text("#dash-title") == "Alpha Two"
              and "Alpha Two" in pg.inner_text("#app-list"))
        cl.req("PUT", f"/api/apps/{a}", json={"name": "Alpha"}); pg.wait_for_timeout(1500)
        pg.evaluate("switchTab('settings')"); pg.wait_for_timeout(300)
        check("an old link to Settings lands on the Overview", pg.is_visible("#tab-overview"))
        st = cl.status(a)
        check("health path and domain saved from Settings", st["healthcheck_path"] == "/health" and st["domain"] == "ui.example.test" and not pg.evaluate("isSettingsDirty()"))
        pg.evaluate("switchTab('logs')"); pg.wait_for_timeout(600)
        pg.click("#log-search-all-btn"); pg.fill("#lsp-q", "ALPHA-LOG"); pg.click("#lsp-go"); pg.wait_for_timeout(1500)
        check("search across all logs", "ALPHA-LOG-LINE" in pg.inner_text("#lsp-results"))
        pg.evaluate("openTokensModal()"); pg.wait_for_timeout(800)
        pg.fill("#tok-name", "ui-token"); pg.evaluate("createToken()"); pg.wait_for_timeout(900)
        check("API token made from the UI, shown once", pg.input_value("#tok-new").startswith("venvy_") and [t["name"] for t in cl.req("GET", "/api/tokens").json()] == ["ui-token"])
        pg.evaluate("closeModal('tokens-modal')")
        pg.evaluate("openSystemView(true)"); pg.wait_for_timeout(1800)
        check("system view has the operations cards", pg.is_visible("#sys-ops-cards") and pg.is_visible("#sys-history-card"))
        check("System is in sections", all(pg.locator(f"#sys-sec-{k}").count() == 1 for k in ("overview", "backups", "alerts", "network", "platform", "integrations", "access", "venvy")))
        check("Backups says plainly that no automatic backup runs", "No automatic backup runs" in pg.inner_text("#sys-protection"), pg.inner_text("#sys-protection")[:200])
        check("unused integrations are one line until opened", pg.locator("#sys-integrations-extra details.fold:not([open])").count() == 3)
        for fn, mid in [("openAuditModal()", "audit-modal"), ("openNotifyModal()", "notify-modal"), ("openScheduleModal()", "schedule-modal"), ("openSharedEnvModal()", "shared-env-modal")]:
            pg.evaluate(fn); pg.wait_for_timeout(900)
            check(f"{mid} opens with content", pg.is_visible(f"#{mid}") and len(pg.inner_text(f"#{mid}-body")) > 30)
            pg.evaluate(f"closeModal('{mid}')")
        pg.evaluate("openAuditModal()"); pg.wait_for_timeout(900)
        check("audit shows what this run did", "app_deploy" in pg.inner_text("#aud-rows") and "token_create" in pg.inner_text("#aud-rows"))
        pg.evaluate("closeModal('audit-modal')")
        pg.evaluate("closeSystemView()"); pg.wait_for_timeout(400)
        pg.keyboard.press("5"); pg.wait_for_timeout(300)
        pg.keyboard.press("Escape"); pg.evaluate("document.activeElement && document.activeElement.blur()")
        pg.keyboard.press("?"); pg.wait_for_timeout(400)
        check("shortcuts modal", pg.is_visible("#shortcuts-modal")); pg.keyboard.press("Escape")
        pg.evaluate("toggleTheme()"); t1 = pg.evaluate("document.documentElement.getAttribute('data-theme')")
        pg.evaluate("toggleTheme()"); t2 = pg.evaluate("document.documentElement.getAttribute('data-theme')")
        check("theme toggles", t1 != t2)
        pg.reload(); pg.wait_for_timeout(2500)
        check("deep link survives reload", pg.inner_text("#dash-title") == "Alpha")
        pg.click("#home-nav-btn"); pg.wait_for_timeout(800)
        check("All applications goes back to Home", pg.is_visible("#empty-state") and not pg.is_visible("#dashboard")
              and pg.locator("#app-list .app-row.active").count() == 0 and "#/app/" not in pg.url)
        pg.click("#home-new-btn"); pg.wait_for_timeout(400)
        check("New application starts with a Git repository", pg.is_visible("#create-git-url") and not pg.is_visible("#create-app-drop-area"))
        pg.fill("#create-git-url", str(src)); pg.wait_for_timeout(100)
        check("the repository names the app", pg.input_value("#create-app-name") == src.name, pg.input_value("#create-app-name"))
        pg.fill("#create-app-name", "Gamma"); pg.fill("#create-form input[name=entrypoint]", "main.py")
        pg.click("#create-form button[type=submit]"); pg.wait_for_timeout(15000)
        gamma = next((x for x in cl.req("GET", "/api/apps").json() if x["name"] == "Gamma"), None)
        check("an app made from a repository is deployed and started", gamma is not None and gamma["git_configured"]
              and gamma["status"] == "running" and gamma["last_deploy_status"] == "ok", str(gamma)[:300])
        check("…and kept running: restarted after a crash, started at boot", gamma is not None and gamma["restart_policy"] == "on-failure"
              and gamma["start_on_boot"] is True, str(gamma)[:300])
        check("…and its Deploy tab shows that deploy", pg.inner_text("#dash-title") == "Gamma" and pg.is_visible("#tab-deploy")
              and "Finished: ok" in pg.inner_text("#dep-log"), pg.inner_text("#dep-log")[-300:])
        check("service worker registered", pg.evaluate("navigator.serviceWorker.getRegistrations().then(r => r.length)") == 1)
        pg.evaluate("logout()"); pg.wait_for_timeout(2000)
        check("logout", pg.is_visible("#auth-screen"))
        failed = [f for f in failed if "/api/auth/login" not in f]
        check("no uncaught script errors", not errors, str(errors[:5]))
        check("no failed requests", not failed, str(failed[:5]))
        # The CSP refuses inline script, and data-on-* only calls allowlisted Venvy UI actions.
        errors.clear()
        pg.evaluate("""() => {
            window.__ran = [];
            const origClear = window.clearValue;
            window.clearValue = function clearValue(x) { window.__ran.push(x); };
            document.body.insertAdjacentHTML('beforeend',
                '<button id="t-inline" onclick="window.__ran.push(\\'inline\\')">i</button>' +
                '<button id="t-native" data-on-click="alert(\\'x\\')">n</button>' +
                '<button id="t-fetch" data-on-click="fetch(\\'/api/apps\\')">f</button>' +
                '<button id="t-prop" data-on-click="clearValue(this.ownerDocument.cookie)">p</button>' +
                '<input id="t-enter" data-on-enter="clearValue(\\'enter\\')" data-on-click="clearValue(this.id); clearValue(\\'\\\\x41\\')">');
        }""")
        pg.wait_for_timeout(100)
        pg.evaluate("""() => {      // the sign-in screen covers the page by now: no pointer clicks
            for (const id of ['t-inline', 't-native', 't-fetch', 't-prop', 't-enter']) document.getElementById(id).click();
            for (const key of ['a', 'Enter']) document.getElementById('t-enter').dispatchEvent(new KeyboardEvent('keydown', { key }));
        }""")
        pg.wait_for_timeout(300)
        check("injected inline handler does not run", "inline" not in pg.evaluate("window.__ran"))
        check("data-on-* runs allowlisted Venvy functions with parsed args", pg.evaluate("window.__ran") == ["t-enter", "A", "enter"], str(pg.evaluate("window.__ran")))
        check("data-on-* refuses browser built-ins and fetch", sum(1 for e in errors if "not one of Venvy's functions" in e) >= 2, str(errors[:5]))
        check("data-on-* refuses arbitrary property traversal", any("disallowed property path" in e for e in errors), str(errors[:5]))

        # A viewer: the settings fields, spread over several tabs since v5.1, are read-only.
        cl.req("POST", "/api/users", json={"username": "uiviewer", "password": "viewer12345", "role": "viewer"})
        vp = br.new_page(viewport={"width": 1400, "height": 900})
        vp.goto(base + "/"); vp.wait_for_timeout(1500)
        vp.fill("#username", "uiviewer"); vp.fill("#password", "viewer12345"); vp.click("#login-submit-btn"); vp.wait_for_timeout(2000)
        vp.click(f"#app-list .app-row[data-app-id='{a}']"); vp.wait_for_timeout(1500)
        check("viewer: settings fields in Network and Health are read-only",
              vp.is_disabled("#setting-port") and vp.is_disabled("#setting-health-path") and vp.is_disabled("#setting-policy"))
        check("viewer: the usage range still works", not vp.is_disabled("#usage-range"))
        vp.close()
        br.close()
print("FAILED" if fails else "ALL OK", fails); sys.exit(1 if fails else 0)
