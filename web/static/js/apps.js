// Applications: sidebar list and filter, network card, selecting an app, the dashboard, start/stop/restart.
// A classic script: it shares one global scope with the other files in this
// directory, in the order web/index.html loads them.
        // ── Apps ──────────────────────────────────────────────────────────────────
        let _cachedApps = [];
        let _appsEverLoaded = false;

        function renderAppListSkeleton() {
            const el = document.getElementById('app-list');
            if (!el || _appsEverLoaded) return;
            el.innerHTML = Array.from({ length: 4 }, (_, i) => `
                <div class="flex items-center gap-2.5 px-3 py-2.5" aria-hidden="true">
                    <div class="skeleton w-2 h-2 rounded-full shrink-0"></div>
                    <div class="skeleton h-3 rounded" style="width:${70 - i * 9}%"></div>
                </div>`).join('');
        }

        async function loadApps() {
            renderAppListSkeleton();
            try {
                const res = await fetch(`${API}/apps`);
                if (!res.ok) {
                    if (!_appsEverLoaded) renderAppListError('Could not load applications.');
                    return;
                }
                const apps = await res.json();
                _appsEverLoaded = true;
                _cachedApps = apps;
                _lastAppListHash = '';
                renderAppList(apps);
                _lastHomeHash = '';
                renderHome(apps);
                // Seed crash tracking so we don't alert on apps that were already
                // down before this session started.
                apps.forEach(a => { if (!(a.id in _lastKnownStatus)) _lastKnownStatus[a.id] = appStatus(a); });
                if (!_routeApplied) { _routeApplied = true; applyRoute(); }
            } catch (e) {
                if (!_appsEverLoaded) renderAppListError('Network error — is the server running?');
            }
        }

        function renderAppListError(msg) {
            const el = document.getElementById('app-list');
            if (!el) return;
            _lastAppListHash = '';
            el.innerHTML = `<div class="text-center py-8 px-4">
                <p class="text-xs font-medium mb-3" style="color:var(--red)">${escapeHtml(msg)}</p>
                <button data-on-click="loadApps()" class="btn-ghost text-xs px-3 py-1.5 rounded-lg font-medium">Retry</button>
            </div>`;
        }

        let _lastAppListHash = '';
        let _appFilter = '';
        // Highlights the matched substring so it's obvious why a row survived the filter.
        function _highlight(name, needle) {
            const safe = escapeHtml(name);
            if (!needle) return safe;
            const i = name.toLowerCase().indexOf(needle);
            if (i === -1) return safe;
            return escapeHtml(name.slice(0, i))
                + '<mark class="search-hit">' + escapeHtml(name.slice(i, i + needle.length)) + '</mark>'
                + escapeHtml(name.slice(i + needle.length));
        }

        function renderAppList(apps) {
            // Workers and replicas are shown in their app's Deploy tab (Processes), not as apps of their own.
            apps = apps.filter(a => !a.parent_app_id);
            document.getElementById('home-nav-btn')?.classList.toggle('active', activeAppId == null && !_isSystemViewActive());
            const needle = _appFilter.trim().toLowerCase();
            const shown = needle ? apps.filter(a => (a.name || '').toLowerCase().includes(needle)) : apps;

            // Everything the rows show: with System open no row is highlighted,
            // and a crash changes the dot, so both are part of it — without
            // them, opening System kept the last app highlighted.
            const hash = shown.map(a => `${a.id}:${a.name}:${a.status}:${a.crashed ? 1 : 0}`).join('|')
                + '|active:' + activeAppId + '|sys:' + _isSystemViewActive() + '|q:' + needle;
            if (hash === _lastAppListHash) return;
            _lastAppListHash = hash;

            // Counter reflects filtered/total so the filter's effect is legible.
            const countEl = document.getElementById('app-count');
            if (countEl) {
                countEl.textContent = needle ? `${shown.length}/${apps.length}` : String(apps.length);
                const crashed = apps.filter(a => statusMeta(appStatus(a)).crashed).length;
                countEl.title = crashed ? `${crashed} application(s) crashed` : '';
                countEl.style.color = crashed ? 'var(--red)' : '';
                countEl.style.borderColor = crashed ? 'rgba(var(--red-rgb),0.35)' : '';
            }

            // Search box only earns its space once there's something to search.
            const searchWrap = document.getElementById('app-search-wrap');
            if (searchWrap) searchWrap.classList.toggle('hidden', apps.length < 5 && !needle);

            const listEl = document.getElementById('app-list');

            if (!apps.length) {
                listEl.innerHTML = `<div class="text-center py-10 px-4">
                <div class="w-9 h-9 rounded-xl mx-auto flex items-center justify-center mb-3" style="background:var(--surface2);border:1px solid var(--border)">
                    <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24" stroke-width="2" style="color:var(--text3)"><path stroke-linecap="round" stroke-linejoin="round" d="M20 7l-8-4-8 4m16 0l-8 4m8-4v10l-8 4m0-10L4 7m8 4v10M4 7v10l8 4"/></svg>
                </div>
                <p class="text-xs font-medium" style="color:var(--text3)">No applications yet</p>
                <p class="text-xs mt-1" style="color:var(--text3);opacity:.7">Use <strong style="color:var(--text3)">New application</strong> to create one</p>
            </div>`;
                return;
            }

            if (!shown.length) {
                listEl.innerHTML = `<div class="text-center py-8 px-4">
                <p class="text-xs font-medium" style="color:var(--text3)">No match for &ldquo;${escapeHtml(_appFilter)}&rdquo;</p>
                <button data-on-click="clearAppSearch()" class="btn-ghost text-xs px-3 py-1.5 rounded-lg font-medium mt-3">Clear filter</button>
            </div>`;
                return;
            }

            listEl.innerHTML = shown.map(app => {
                // Not while System is open: that is what the sidebar has selected then.
                const isActive = app.id === activeAppId && !_isSystemViewActive();
                const m = statusMeta(appStatus(app));
                return `
                <button type="button" data-on-click="selectApp(${app.id})" data-app-id="${app.id}"
                     aria-current="${isActive ? 'true' : 'false'}"
                     title="${escapeHtml(app.name)} — ${m.label}"
                     class="nav-item app-row w-full text-left flex items-center justify-between gap-2.5 px-3 py-2.5 rounded-xl cursor-pointer transition active:scale-95 ${isActive ? 'active' : ''}"
                     style="color:${isActive ? 'var(--accent-light)' : 'var(--text2)'}">
                    <div class="flex items-center gap-2.5 min-w-0">
                        <span id="status-dot-${app.id}" class="w-2 h-2 rounded-full flex-shrink-0 nav-dot ${m.dotCls}" style="background:${m.dot}"></span>
                        <span class="truncate text-sm font-medium">${_highlight(app.name || '', needle)}</span>
                    </div>
                    ${m.crashed ? '<span class="text-[9px] font-black uppercase tracking-wider shrink-0" style="color:var(--red)">crashed</span>' : ''}
                </button>`;
            }).join('');
        }

        // ── Home: every application at a glance ─────────────────────────────────
        // Shown whenever no app is open (after sign-in, Venvy in the sidebar,
        // or the back button to #/). Re-painted by the poll while visible.
        function _isHomeVisible() {
            const el = document.getElementById('empty-state');
            return !!el && !el.classList.contains('hidden');
        }

        let _lastHomeHash = '';
        function renderHome(apps = _cachedApps) {
            if (!_isHomeVisible()) return;
            apps = (apps || []).filter(a => !a.parent_app_id);
            const grid = document.getElementById('home-grid');
            const welcome = document.getElementById('home-welcome');
            const summary = document.getElementById('home-summary');
            if (!grid || !welcome) return;
            const hash = apps.map(a => [a.id, a.name, a.status, a.crashed, a.port, a.domain, a.external_url, a.local_url,
                a.last_deploy_status, a.last_deploy_at, a.health?.status, Math.round(a.metrics?.cpu || 0),
                Math.round((a.metrics?.memory || 0) / 1048576)].join(':')).join('|') + '|' + (currentUser?.role || '') + '|' + RUNTIMES.length;
            if (hash === _lastHomeHash) return;
            _lastHomeHash = hash;

            welcome.classList.toggle('hidden', apps.length > 0 || !_appsEverLoaded);
            grid.classList.toggle('hidden', apps.length === 0);
            const viewer = currentUser?.role === 'viewer';
            document.getElementById('home-welcome-viewer')?.classList.toggle('hidden', !viewer);
            if (!apps.length) {
                grid.innerHTML = '';
                summary.textContent = _appsEverLoaded ? 'No applications yet.' : 'Loading…';
                return;
            }
            const count = (pred) => apps.filter(pred).length;
            const running = count(a => a.status === 'running');
            const crashed = count(a => statusMeta(appStatus(a)).crashed);
            const parts = [`${apps.length} application${apps.length === 1 ? '' : 's'}`, `${running} running`];
            if (crashed) parts.push(`${crashed} crashed`);
            summary.textContent = parts.join(' · ');

            const H = (x) => escapeHtml(x == null ? '' : String(x));
            grid.innerHTML = apps.map(app => {
                const st = appStatus(app);
                const m = statusMeta(st);
                const isRunning = app.status === 'running';
                const busy = ['starting', 'stopping', 'restarting', 'installing'].includes(app.status);
                const runtime = (typeof runtimeMeta === 'function' && runtimeMeta(app.runtime)?.label) || app.runtime || '';
                const url = _homeUrl(app);
                const where = url ? `<span class="mono truncate" style="color:var(--text2)">${H(url.replace(/^https?:\/\//, ''))}</span>`
                    : `<span style="color:var(--text3)">${isRunning ? 'no address yet' : 'not running'}</span>`;
                const usage = isRunning && app.metrics
                    ? `${(app.metrics.cpu ?? 0).toFixed(1)}% CPU · ${fmtBytes(app.metrics.memory || 0)}` : '';
                const health = isRunning && app.health?.status && app.health.status !== 'healthy'
                    ? `<span class="${_BADGE_BASE}status-error">${H(app.health.status)}</span>` : '';
                const deploy = app.last_deploy_status
                    ? `Deployed ${H(fmtAgo(app.last_deploy_at))}${app.last_deploy_status !== 'ok' ? ` · <span style="color:var(--red)">${H(app.last_deploy_status)}</span>` : ''}`
                    : '';
                const action = viewer || busy ? ''
                    : isRunning
                        ? `<button type="button" data-on-click="homeControl(${app.id}, 'restart')" class="btn-ghost px-2.5 py-1.5 rounded-lg text-xs font-semibold flex items-center gap-1.5" title="Restart ${H(app.name)}"><i data-feather="refresh-cw" class="w-3.5 h-3.5"></i> Restart</button>`
                        : `<button type="button" data-on-click="homeControl(${app.id}, 'start')" class="btn-ghost px-2.5 py-1.5 rounded-lg text-xs font-semibold flex items-center gap-1.5" style="color:var(--green)" title="Start ${H(app.name)}"><i data-feather="play" class="w-3.5 h-3.5"></i> Start</button>`;
                const open = url && isRunning
                    ? `<button type="button" data-on-click="homeOpen(${app.id})" class="btn-ghost px-2.5 py-1.5 rounded-lg text-xs font-semibold flex items-center gap-1.5" title="Open ${H(url)}">Open <i data-feather="external-link" class="w-3 h-3"></i></button>` : '';
                return `<div class="card home-card flex flex-col" data-app-id="${app.id}">
                    <button type="button" data-on-click="selectApp(${app.id})" class="text-left p-4 pb-3 flex-1 rounded-t-xl home-card-main flex flex-col justify-start" aria-label="Open ${H(app.name)} — ${H(m.label)}">
                        <div class="w-full flex items-center justify-between gap-2 mb-2">
                            <span class="font-semibold truncate" style="color:var(--text)">${H(app.name)}</span>
                            <span class="${_BADGE_BASE + m.cls} shrink-0">${H(m.label)}</span>
                        </div>
                        <div class="w-full text-xs space-y-1" style="color:var(--text3)">
                            <div class="flex items-center gap-1.5 min-w-0"><i data-feather="globe" class="w-3 h-3 shrink-0"></i>${where}</div>
                            <div class="flex items-center gap-2 flex-wrap"><span>${H(runtime)}</span>${usage ? `<span>· ${H(usage)}</span>` : ''}${health}</div>
                            ${deploy ? `<div>${deploy}</div>` : ''}
                        </div>
                    </button>
                    ${action || open ? `<div class="flex items-center gap-1.5 px-3 pb-3">${action}<span class="flex-1"></span>${open}</div>` : ''}
                </div>`;
            }).join('');
            if (window.feather) feather.replace();
        }

        // Where the app is reached, best first: its domain, its public URL, its port.
        function _homeUrl(app) {
            if (app.domain) return (/^https?:/.test(app.domain) ? '' : 'http://') + app.domain;
            return app.external_url || (app.status === 'running' ? app.local_url : '') || '';
        }

        function homeOpen(id) {
            const app = _cachedApps.find(a => a.id === id);
            if (!app) return;
            const url = _homeUrl(app);
            if (url) window.open(url, '_blank', 'noopener,noreferrer');
        }

        async function homeControl(id, action) {
            const app = _cachedApps.find(a => a.id === id);
            try {
                const res = await fetch(`${API}/apps/${id}/control?action=${encodeURIComponent(action)}`, { method: 'POST' });
                const body = await res.json().catch(() => ({}));
                if (!res.ok) throw new Error(body.detail || `HTTP ${res.status}`);
                showToast(`${action === 'start' ? 'Starting' : 'Restarting'} ${app?.name || 'the app'}…`, 'info', 2500);
            } catch (e) {
                showToast(`Could not ${action} ${app?.name || 'the app'}: ${e.message}`, 'error');
            }
        }

        // Back to the list of applications (Venvy in the sidebar, or #/).
        async function goHome() {
            if (activeAppId != null && (isSettingsDirty() || _editorDirty)) {
                const leave = await confirmDialog({
                    title: 'Discard unsaved changes?', sub: activeApp?.name || '',
                    body: 'You have changes that have not been saved. Leaving this application discards them.',
                    confirmLabel: 'Discard & leave', cancelLabel: 'Stay here', danger: true, icon: 'alert-triangle',
                });
                if (!leave) { syncHash(); return; }
            }
            if (_isSystemViewActive()) {
                document.getElementById('system-view').classList.add('hidden');
                document.getElementById('system-nav-btn').classList.remove('active');
            }
            if (activeAppId != null) deselectApp();
            else {
                document.getElementById('dashboard').classList.add('hidden');
                document.getElementById('empty-state').classList.remove('hidden');
                document.title = 'Venvy';
                syncHash();
                renderAppList(_cachedApps);
            }
            _lastHomeHash = '';
            renderHome();
            if (window.innerWidth < 768) closeSidebar();
        }

        // ── Sidebar filter ───────────────────────────────────────────────────────
        function onAppSearchInput() {
            const input = document.getElementById('app-search');
            _appFilter = input.value;
            document.getElementById('app-search-wrap').classList.toggle('has-value', !!_appFilter);
            _lastAppListHash = '';
            renderAppList(_cachedApps);
        }

        function clearAppSearch() {
            const input = document.getElementById('app-search');
            if (!input) return;
            input.value = '';
            _appFilter = '';
            document.getElementById('app-search-wrap').classList.remove('has-value');
            _lastAppListHash = '';
            renderAppList(_cachedApps);
            input.focus();
        }

        // Enter opens the only remaining match; Down arrow moves into the list.
        function onAppSearchKey(e) {
            if (e.key === 'Enter') {
                const rows = document.querySelectorAll('#app-list .app-row');
                if (rows.length >= 1) { e.preventDefault(); rows[0].click(); }
            } else if (e.key === 'ArrowDown') {
                const first = document.querySelector('#app-list .app-row');
                if (first) { e.preventDefault(); first.focus(); }
            }
        }

        // Up/Down roving focus through the application list.
        document.getElementById('app-list').addEventListener('keydown', (e) => {
            if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
            const rows = Array.from(document.querySelectorAll('#app-list .app-row'));
            const i = rows.indexOf(document.activeElement);
            if (i === -1) return;
            e.preventDefault();
            if (e.key === 'ArrowDown') {
                if (i < rows.length - 1) rows[i + 1].focus();
            } else {
                if (i > 0) rows[i - 1].focus();
                else document.getElementById('app-search')?.focus();
            }
        });

        // ── Network card ─────────────────────────────────────────────────────────
        // Preference: which URL the "Open App" button uses when both local + CF exist.
        // Stored per-app in the DB. We track a transient state for the "Save" dirty check.
        let _tempOpenUrlPref = null;

        function _getOpenUrlPref() {
            if (_tempOpenUrlPref) return _tempOpenUrlPref;
            return activeApp?.url_source_pref || 'local';
        }

        function setOpenUrlPref(pref) {
            _tempOpenUrlPref = pref;
            _renderOpenPrefButtons(pref);
            checkSettingsDirty();
            // Update Open App button tooltip immediately
            if (activeApp) _updateNetworkCard(activeApp);
        }

        function _renderOpenPrefButtons(pref) {
            const localBtn = document.getElementById('open-pref-local');
            const publicBtn = document.getElementById('open-pref-public');
            if (!localBtn || !publicBtn) return;
            const active = 'background:var(--accent);color:white';
            const inactive = 'color:var(--text3)';
            localBtn.style.cssText = pref === 'local' ? active : inactive;
            publicBtn.style.cssText = pref === 'public' ? active : inactive;
        }

        function _getEffectiveUrl(app) {
            if (!app) return null;
            const localUrl = app.local_url || null;
            const publicUrl = app.external_url || null;
            const pref = _getOpenUrlPref();
            if (pref === 'public' && publicUrl) return publicUrl;
            return localUrl || publicUrl;   // fall back gracefully
        }

        function _updateNetworkCard(app) {
            const localUrl = app.local_url || null;
            const publicUrl = app.external_url || null;
            const hasBoth = !!(localUrl && publicUrl);

            // Open App button — always enabled when we have ANY url
            const effectiveUrl = _getEffectiveUrl(app);
            const btnOpen = document.getElementById('btn-open');
            if (btnOpen) {
                btnOpen.disabled = !effectiveUrl;
                btnOpen.title = effectiveUrl
                    ? `Open: ${effectiveUrl}`
                    : (app.status === 'running' ? 'Detecting port…' : 'Start the app to detect its port');
            }

            // Open URL preference toggle — visible only when both URLs exist
            const prefRow = document.getElementById('open-url-pref-row');
            if (prefRow) {
                prefRow.classList.toggle('hidden', !hasBoth);
                if (hasBoth) _renderOpenPrefButtons(_getOpenUrlPref());
            }

            const card = document.getElementById('net-status-card');
            if (!card) return;

            if (localUrl) {
                // Always show local IP:port — clean, always useful, never confusing
                const portStr = app.port;
                const safeHref = /^https?:\/\//i.test(localUrl) ? localUrl : '#';
                card.style.cssText = `border-radius:var(--radius-md);padding:1rem;background:var(--green-dim);border:1px solid var(--green-border)`;
                card.innerHTML = `
                <div class="flex items-start justify-between gap-3">
                    <div class="min-w-0 flex-1">
                        <p class="text-[10px] font-bold uppercase tracking-wider mb-1 flex items-center gap-1.5" style="color:var(--green)">
                            <svg class="w-3.5 h-3.5 shrink-0" fill="none" stroke="var(--green)" viewBox="0 0 24 24" stroke-width="2"><rect x="2" y="3" width="20" height="14" rx="2"/><line x1="8" y1="21" x2="16" y2="21"/><line x1="12" y1="17" x2="12" y2="21"/></svg>
                            Local Network · port ${escapeHtml(portStr)}
                        </p>
                        <p class="text-sm mono font-semibold truncate select-all leading-snug" style="color:var(--green)">${escapeHtml(localUrl)}</p>
                    </div>
                    <div class="flex gap-1 shrink-0">
                        <button data-on-click="copyAccessUrl()" title="Copy local URL" class="p-1.5 rounded-lg transition active:scale-95" style="color:var(--text3)">
                            <i data-feather="copy" class="w-3.5 h-3.5"></i>
                        </button>
                        <a href="${escapeHtml(safeHref)}" target="_blank" rel="noopener noreferrer" title="Open local" class="p-1.5 rounded-lg transition active:scale-95 flex items-center" style="color:var(--text3)">
                            <i data-feather="external-link" class="w-3.5 h-3.5"></i>
                        </a>
                    </div>
                </div>`;
            } else {
                const detecting = app.status === 'running';
                card.style.cssText = `border-radius:var(--radius-md);padding:1rem;background:var(--surface2);border:1px solid var(--border)`;
                card.innerHTML = detecting
                    ? `<div class="flex items-center gap-3">
                       <svg class="w-4 h-4 animate-spin shrink-0" viewBox="0 0 24 24" fill="none" stroke="var(--accent)" stroke-width="2"><path d="M21 12a9 9 0 11-6.219-8.56"/></svg>
                       <div>
                           <p class="text-xs font-bold" style="color:var(--text)">Detecting port…</p>
                           <p class="text-xs mt-0.5" style="color:var(--text3)">Scanning for a listening TCP socket. Set manually below if needed.</p>
                       </div>
                   </div>`
                    : `<div class="flex items-center gap-3">
                       <i data-feather="wifi-off" class="w-4 h-4 shrink-0" style="color:var(--text3)"></i>
                       <div>
                           <p class="text-xs font-bold" style="color:var(--text2)">No local URL</p>
                           <p class="text-xs mt-0.5" style="color:var(--text3)">Start the app to auto-detect port, or set one manually below.</p>
                       </div>
                   </div>`;
            }
            _featherReplace();
        }

        // ── Select App ───────────────────────────────────────────────────────────
        function _formatAppPorts(app) {
            if (!app) return '';
            try {
                const parsed = JSON.parse(app.manual_ports || '[]');
                if (Array.isArray(parsed) && parsed.length > 0) return parsed.join(', ');
            } catch { }
            return app.port ? String(app.port) : '';
        }

        function _resetPerAppLogUi() {
            _logRaw = ''; _logRenderedKey = ''; _logFollow = true;
            const lv = document.getElementById('log-viewer');
            if (lv) lv.dataset.rawText = '';
            clearLogSearch();
            if (typeof resetLogSearchPanel === 'function') resetLogSearchPanel();
        }

        // Tracks in-flight port poll so switching apps cancels the old one cleanly
        let _portPollTimer = null;

        // True when the Settings form holds edits that have not been saved.
        function isSettingsDirty() {
            const dot = document.getElementById('save-status-dot');
            return !!dot && !dot.classList.contains('hidden');
        }

        async function selectApp(id, opts = {}) {
            if (typeof opts === 'string') opts = { tab: opts };   // selectApp(7, 'logs') from a button
            if (id === activeAppId && !opts.force) {
                // Re-selecting the already-active app should still leave System view,
                // since that's how the user navigates back from it. activeAppId is
                // truthy here, so this is exactly closeSystemView()'s own transition.
                if (_isSystemViewActive()) closeSystemView();
                if (opts.tab) switchTab(opts.tab);
                if (window.innerWidth < 768) closeSidebar();
                return;
            }

            // Switching apps overwrites the Settings form and closes the open
            // file — confirm before losing edits in either.
            if (activeAppId != null && id !== activeAppId && (isSettingsDirty() || _editorDirty)) {
                const where = (document.getElementById('save-bar-where')?.textContent || '').replace(/^Unsaved changes in /, '');
                const settings = where && where !== 'Unsaved changes' ? `the settings (${where})` : 'the settings';
                const what = isSettingsDirty() && _editorDirty ? `${settings} and in the open file`
                    : isSettingsDirty() ? settings : 'the open file';
                const leave = await confirmDialog({
                    title: 'Discard unsaved changes?',
                    sub: activeApp?.name || '',
                    body: `You have changes in ${what} that have not been saved. Switching to another application will discard them.`,
                    confirmLabel: 'Discard & switch',
                    cancelLabel: 'Stay here',
                    danger: true,
                    icon: 'alert-triangle',
                });
                if (!leave) return;
            }

            // Cancel any existing port poll from a previous app
            if (_portPollTimer) { clearInterval(_portPollTimer); _portPollTimer = null; }

            // Reset per-app log state so the previous app's output never bleeds through.
            _resetPerAppLogUi();


            activeAppId = id;
            if (logInterval) { clearInterval(logInterval); logInterval = null; }
            document.getElementById('system-view').classList.add('hidden');
            document.getElementById('system-nav-btn').classList.remove('active');
            if (window.innerWidth < 768) closeSidebar();

            // Try to set activeApp synchronously from cache before anything else
            // to ensure UI elements (like the terminal label) have the correct data immediately.
            const found = _cachedApps.find(a => a.id === id);
            if (found) activeApp = found;
            else if (activeApp && activeApp.id !== id) activeApp = null;

            // Show the dashboard immediately with whatever we already know from the
            // sidebar list — don't wait for the network before rendering anything.
            const knownApp = activeApp?.id === id ? activeApp : null;
            if (knownApp) {
                _renderDashboard(knownApp);
            } else {
                // First time: show skeleton title while fetch is in flight
                if (!_isSystemViewActive()) {
                    document.getElementById('empty-state').classList.add('hidden');
                    document.getElementById('dashboard').classList.remove('hidden');
                }
                document.getElementById('dash-title').innerText = '\u2026';
            }

            // Close system view when user explicitly selects an app
            if (_isSystemViewActive()) {
                document.getElementById('system-view').classList.add('hidden');
                document.getElementById('system-nav-btn').classList.remove('active');
                document.getElementById('empty-state').classList.add('hidden');
                document.getElementById('dashboard').classList.remove('hidden');
            }

            switchTab(opts.tab && (TABS.includes(opts.tab) || TAB_ALIASES[opts.tab] || opts.tab === 'code') ? opts.tab : defaultTab());
            // A viewer may not open a shell; connecting anyway only produced
            // a row of failed reconnects.
            if (tabAllowed('terminal')) initTerminal(id); else _termDestroy();
            syncHash();
            if (found) announce(`${found.name} selected, ${statusMeta(appStatus(found)).label}`);

            // Fetch authoritative data in background to ensure we are up to date
            try {
                const res = await fetch(`${API}/apps`);
                if (!res.ok) return;
                const apps = await res.json();
                _cachedApps = apps;
                if (activeAppId !== id) return;   // switched again while this was loading
                activeApp = apps.find(a => a.id === id);
                if (!activeApp) { deselectApp('That application no longer exists.'); return; }
                renderAppList(apps);
                _renderDashboard(activeApp);
            } catch (e) {
                // If we have cached data, don't show an error toast for a background update fail
                if (!activeApp) showToast('Network error loading app.', 'error');
            }

            // Port polling — only when running with no port detected yet
            // (activeApp is null here if the refresh above failed with nothing cached)
            if (activeApp && activeApp.status === 'running' && !activeApp.port) _pollForPort(id);
        }

        // Every 2 s for up to 2 minutes, until the app has a port (port
        // detection runs on the server once it has started): the network card
        // and the port field follow it.
        function _pollForPort(appId) {
            if (_portPollTimer) { clearInterval(_portPollTimer); _portPollTimer = null; }
            let polls = 0;
            const timer = setInterval(async () => {
                polls++;
                if (activeAppId !== appId || polls >= 60) { clearInterval(timer); if (_portPollTimer === timer) _portPollTimer = null; return; }
                try {
                    const r = await fetch(`${API}/apps`);
                    if (!r.ok) return;
                    const updated = (await r.json()).find(a => a.id === appId);
                    if (updated && activeAppId === appId) {
                        activeApp = updated;
                        _updateNetworkCard(activeApp);
                        const portInp = document.getElementById('setting-port');
                        if (portInp && document.activeElement !== portInp && !isSettingsDirty()) {
                            portInp.value = _formatAppPorts(activeApp);
                        }
                        if (activeApp.port) { clearInterval(timer); if (_portPollTimer === timer) _portPollTimer = null; }
                    }
                } catch (e) { }
            }, 2000);
            _portPollTimer = timer;
        }

        // Back to "no application selected": after deleting the open app, or
        // when it turns out to be gone (deleted elsewhere, or by a restore).
        function deselectApp(message) {
            if (_portPollTimer) { clearInterval(_portPollTimer); _portPollTimer = null; }
            if (window._controlPollTimer) { clearInterval(window._controlPollTimer); window._controlPollTimer = null; }
            if (logInterval) { clearInterval(logInterval); logInterval = null; }
            _termDestroy();
            _termAppId = null;
            activeAppId = null; activeApp = null;
            _resetEditor();
            currentBrowserPath = ''; fileClipboard = null;
            _resetPerAppLogUi();
            // Nothing left that could be unsaved.
            document.getElementById('save-status-dot')?.classList.add('hidden');
            document.querySelectorAll('.settings-dirty-dot').forEach(d => d.remove());
            ['delete-app-modal', 'remove-pkg-modal', 'file-name-modal', 'tunnel-conflict-modal'].forEach(closeModal);
            _lastAppListHash = '';
            document.getElementById('dashboard').classList.add('hidden');
            if (!_isSystemViewActive()) {
                document.getElementById('empty-state').classList.remove('hidden');
                document.title = 'Venvy';
            }
            syncHash();
            renderAppList(_cachedApps);
            _lastHomeHash = '';
            renderHome();
            if (message) showToast(message, 'warn', 6000);
        }

        // Renders all dashboard fields from an app object — called on select and on poll update.
        // Guard: if system-view is currently open we must NOT forcibly un-hide the dashboard.
        function _renderDashboard(app) {
            if (_isSystemViewActive()) return;
            document.getElementById('empty-state').classList.add('hidden');
            document.getElementById('dashboard').classList.remove('hidden');
            termSetIsolation(!!app.isolated);
            const titleEl = document.getElementById('dash-title');
            titleEl.innerText = app.name;
            titleEl.title = app.name;
            document.title = `${app.name} · Venvy`;
            applyStatusBadge(document.getElementById('dash-status'), appStatus(app));
            updateHealthPill(app);
            updateControlButtons(app);
            updateLogLiveIndicator();

            // ONLY update settings if they are not dirty (preserving user unsaved changes)
            // EXCEPT if we are switching to a completely different app.
            const isAppSwitch = (typeof _lastActiveAppId !== 'undefined' && _lastActiveAppId !== app.id);
            const isCurrentlyDirty = !isAppSwitch && document.getElementById('save-status-dot') && !document.getElementById('save-status-dot').classList.contains('hidden');

            if (!isCurrentlyDirty) {
                document.getElementById('setting-policy').value = app.restart_policy || 'never';
                document.getElementById('setting-boot').checked = app.start_on_boot;
                document.getElementById('setting-port').value = _formatAppPorts(app);
                envEditor.load(app);
                renderSettingsExtras(app);
                document.getElementById('setting-health-path').value = app.healthcheck_path || '';
                document.getElementById('setting-health-interval').value = app.health_interval ?? 30;
                document.getElementById('setting-health-failures').value = app.health_failures ?? 3;
                document.getElementById('setting-health-restart').checked = app.health_restart ?? true;
                document.getElementById('setting-domain').value = app.domain || '';
                document.getElementById('setting-disk-limit').value = app.disk_limit_mb ?? '';
                if (document.getElementById('setting-runtime')) {
                    document.getElementById('setting-runtime').value = app.runtime || 'python';
                }
                document.getElementById('setting-entrypoint').value = app.entrypoint || '';
                const boot = document.getElementById('setting-boot');
                if (app.start_on_boot) boot.checked = true; else boot.checked = false;
                const appMemLimit = app.memory_limit_mb ?? 0, appCpuLimit = app.cpu_limit_percent ?? 0;
                _setResourceLimitsToggle(appMemLimit > 0 || appCpuLimit > 0);
                if (appMemLimit > 0) _setSliderValue(document.getElementById('setting-memory-limit'), appMemLimit);
                if (appCpuLimit > 0) _setSliderValue(document.getElementById('setting-cpu-limit'), appCpuLimit);
                _updateResourceLimitLabels();
                const limitsWarnEl = document.getElementById('setting-limits-unenforced-warn');
                limitsWarnEl.classList.toggle('flex', !app.resource_limits_enforced);
                limitsWarnEl.classList.toggle('hidden', !!app.resource_limits_enforced);

                onRuntimeChange('settings');
                document.getElementById('setting-entrypoint').value = app.entrypoint || '';
                _tempOpenUrlPref = app.url_source_pref || 'local';
                _renderOpenPrefButtons(_tempOpenUrlPref);
            }

            _updateNetworkCard(app);
            if (currentTab === 'overview') renderOverview(app);

            _wireSettingsDirtyCheck();
            checkSettingsDirty();

            // ONLY clear path if we are switching to a COMPLETELY DIFFERENT app
            if (typeof _lastActiveAppId !== 'undefined' && _lastActiveAppId !== app.id) {
                currentBrowserPath = ""; fileClipboard = null; _resetEditor();
            }
            window._lastActiveAppId = app.id;
        }

        // Disable the controls that cannot apply right now, and say why on hover.
        let _controlsBusy = false;
        function updateControlButtons(app) {
            if (_controlsBusy) return;
            const st = app?.status;
            const up = st === 'running' || st === 'starting' || st === 'restarting';
            const busy = st === 'starting' || st === 'stopping' || st === 'restarting' || st === 'installing';
            const crashed = statusMeta(appStatus(app)).crashed;
            // Only what applies now: Start for a stopped app, Restart and Stop for a running one.
            const set = (id, shown, disabled, title) => {
                const b = document.getElementById(id);
                if (!b) return;
                b.classList.toggle('ctl-hidden', !shown);
                b.disabled = !!disabled;
                b.title = title;
            };
            set('btn-start', !up && st !== 'stopping', busy, crashed ? 'Start again after the crash' : busy ? 'Busy…' : 'Start');
            set('btn-restart', up, busy, busy ? 'Busy…' : 'Restart');
            set('btn-stop', up || st === 'stopping', st === 'stopping', st === 'stopping' ? 'Stopping…' : 'Stop');
        }

        // ── Control App ──────────────────────────────────────────────────────────
        async function controlApp(action) {
            const targetAppId = activeAppId;
            // A restart is done when the app has started again, not while it
            // still runs as before (a rolling restart never leaves "running").
            const startedBefore = activeApp?.last_start_time || null;
            const btn = document.getElementById(`btn-${action}`);
            const originalContent = btn ? btn.innerHTML : '';

            function _resetBtn() {
                _controlsBusy = false;
                if (!btn) return;
                btn.disabled = false;
                btn.innerHTML = originalContent;
                _featherReplace();
                // Re-apply state-based enablement so we don't light up an
                // action that can't actually run (e.g. Stop on a stopped app).
                updateControlButtons(activeApp);
            }

            if (btn) {
                _controlsBusy = true;
                btn.disabled = true;
                btn.innerHTML = `<i data-feather="loader" class="w-4 h-4 animate-spin"></i><span>${{ start: 'Starting…', stop: 'Stopping…', restart: 'Restarting…' }[action] || '…'}</span>`;
                _featherReplace();
            }
            announce(`${action} requested`);

            try {
                // The backend returns 202 immediately (fire-and-forget).
                // 5 s is plenty since the server responds before doing any real work.
                const controller = new AbortController();
                const tId = setTimeout(() => controller.abort(), 5000);
                let res;
                try {
                    res = await fetch(`${API}/apps/${targetAppId}/control?action=${action}`, {
                        method: 'POST', signal: controller.signal
                    });
                } finally {
                    clearTimeout(tId);
                }

                if (!res.ok) {
                    const e = await res.json().catch(() => ({ detail: 'Action failed' }));
                    showToast(e.detail || 'Action failed', 'error');
                    return;
                }
            } catch (e) {
                showToast(e.name === 'AbortError' ? 'Server not responding.' : 'Network error: ' + e.message, 'error');
                return;
            } finally {
                // Button unlocks the moment the HTTP response arrives — milliseconds after click.
                _resetBtn();
            }

            // ── Poll until state settles (running/stopped/error) ─────────────────
            // The actual work (kill tree, spawn process) happens server-side in a background
            // task. We just poll until we see the expected final state.
            const expectedFinal = action === 'stop' ? 'stopped' : 'running';
            let polls = 0;
            if (window._controlPollTimer) { clearInterval(window._controlPollTimer); window._controlPollTimer = null; }
            const pollTimer = setInterval(async () => {
                polls++;
                // Stop polling after 30 s regardless
                if (polls > 30 || activeAppId !== targetAppId) {
                    clearInterval(pollTimer);
                    if (window._controlPollTimer === pollTimer) window._controlPollTimer = null;
                    return;
                }
                try {
                    const r = await fetch(`${API}/apps`);
                    if (!r.ok) return;
                    const apps = await r.json();
                    _cachedApps = apps;
                    renderAppList(apps);
                    const updated = apps.find(a => a.id === targetAppId);
                    if (!updated || activeAppId !== targetAppId) {
                        clearInterval(pollTimer);
                        if (window._controlPollTimer === pollTimer) window._controlPollTimer = null;
                        return;
                    }
                    activeApp = updated;
                    _renderDashboard(activeApp);

                    const reached = updated.status === expectedFinal
                        && (action !== 'restart' || (updated.last_start_time || null) !== startedBefore);
                    const settled = reached || updated.status === 'error'
                        || (action !== 'stop' && appStatus(updated) === 'crashed');
                    if (settled) {
                        clearInterval(pollTimer);
                        if (window._controlPollTimer === pollTimer) window._controlPollTimer = null;
                        showToast(
                            updated.status === 'error' || appStatus(updated) === 'crashed' ? 'Action failed — check logs.' :
                                { start: 'Started ✓', stop: 'Stopped ✓', restart: 'Restarted ✓' }[action] || action,
                            updated.status === 'error' || appStatus(updated) === 'crashed' ? 'error' : 'success', 1500
                        );
                        // Also kick off port-detection poll on start/restart
                        if ((action === 'start' || action === 'restart') && updated.status === 'running' && !updated.port) {
                            _pollForPort(targetAppId);
                        }
                    }
                } catch (e) { }
            }, 1000);
            window._controlPollTimer = pollTimer;
        }

        function openExternal() {
            const url = _getEffectiveUrl(activeApp);
            if (!url) {
                showToast(activeApp?.status === 'running' ? 'Port not yet detected — try again.' : 'Start the app first, or set a port in Network → Port.', 'warn', 4000);
                return;
            }
            if (!/^https?:\/\//i.test(url)) return;
            window.open(url, '_blank', 'noopener,noreferrer');
        }

        async function copyAccessUrl() {
            const url = _getEffectiveUrl(activeApp);
            if (!url) { showToast('No URL available yet.', 'warn'); return; }
            try { await navigator.clipboard.writeText(url); }
            catch (e) { const ta = document.createElement('textarea'); ta.value = url; document.body.appendChild(ta); ta.select(); document.execCommand('copy'); document.body.removeChild(ta); }
            showToast('URL copied!', 'success', 1500);
        }
