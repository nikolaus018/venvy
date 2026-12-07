// The app's settings form (spread over Overview, Deploy, Network, Config and Health): resource-limit sliders, save and dirty tracking, export as zip, delete app.
// A classic script: it shares one global scope with the other files in this
// directory, in the order web/index.html loads them.
        // ── Settings ──────────────────────────────────────────────────────────────
        // ── Resource-limit sliders ───────────────────────────────────────────────
        // The backend stores memory as MB and CPU as a systemd-style percent
        // (100 = one core) — both sliders keep that as their underlying value
        // (so saveSettings/checkSettingsDirty don't need to know about units),
        // and only the label above each slider is translated into GB/cores for
        // display. Bounds default to a generic small-VPS guess until the real
        // host capacity loads (fetched once at boot; 403s for non-admins, so
        // this degrades to the generic guess rather than failing loudly).
        let _hostCapacity = { memMB: null, cores: null };

        async function _loadHostCapacity() {
            if (currentUser?.role !== 'admin') return;   // admin-only endpoint: keep the generic bounds
            try {
                const res = await fetch(`${API}/system/metrics`);
                if (!res.ok) return; // non-admin (403) or psutil missing — keep the generic fallback bounds
                const data = await res.json();
                if (data.memory?.total) _hostCapacity.memMB = Math.min(1048576, Math.floor(data.memory.total / (1024 * 1024)));
                if (data.cpu?.cores) _hostCapacity.cores = Math.min(100, data.cpu.cores);
                _applyHostCapacityToSliders();
            } catch (e) { /* offline at boot — keep the generic fallback bounds */ }
        }

        function _applyHostCapacityToSliders() {
            const memEl = document.getElementById('setting-memory-limit');
            const cpuEl = document.getElementById('setting-cpu-limit');
            const memHint = document.getElementById('setting-memory-limit-hint');
            const cpuHint = document.getElementById('setting-cpu-limit-hint');
            if (memEl && _hostCapacity.memMB) {
                memEl.max = Math.max(_hostCapacity.memMB, parseInt(memEl.value, 10) || 0);
                if (memHint) memHint.textContent = ` (${(_hostCapacity.memMB / 1024).toFixed(1)} GB)`;
            }
            if (cpuEl && _hostCapacity.cores) {
                cpuEl.max = Math.max(_hostCapacity.cores * 100, parseInt(cpuEl.value, 10) || 0);
                if (cpuHint) cpuHint.textContent = ` (${_hostCapacity.cores} core${_hostCapacity.cores === 1 ? '' : 's'})`;
            }
            _updateResourceLimitLabels();
        }

        function _formatMemoryLimitLabel(mb) {
            if (mb <= 0) return 'Unlimited'; // shouldn't happen with the toggle off-loading "unlimited" — kept defensively
            if (mb >= 1024) return `${(mb % 1024 === 0 ? mb / 1024 : (mb / 1024).toFixed(1))} GB`;
            return `${mb} MB`;
        }

        function _formatCpuLimitLabel(percent) {
            if (percent <= 0) return 'Unlimited'; // same defensive note as above
            const cores = percent / 100;
            return `${cores % 1 === 0 ? cores.toFixed(0) : cores.toFixed(2)} core${cores === 1 ? '' : 's'}`;
        }

        function _updateResourceLimitLabels() {
            const memEl = document.getElementById('setting-memory-limit');
            const cpuEl = document.getElementById('setting-cpu-limit');
            const memLabel = document.getElementById('setting-memory-limit-label');
            const cpuLabel = document.getElementById('setting-cpu-limit-label');
            if (memEl && memLabel) memLabel.textContent = _formatMemoryLimitLabel(parseInt(memEl.value, 10) || 0);
            if (cpuEl && cpuLabel) cpuLabel.textContent = _formatCpuLimitLabel(parseInt(cpuEl.value, 10) || 0);
        }

        // Sets a slider's value, widening `max` first if the stored value
        // exceeds it — otherwise the browser silently clamps the displayed
        // (and later re-saved) value down to `max`, quietly shrinking a limit
        // the user actually set before host capacity was known.
        function _setSliderValue(el, value) {
            if (!el) return;
            const v = Number(value) || 0;
            if (v > parseInt(el.max, 10)) el.max = v;
            el.value = v;
        }

        // Whether the "Limit Resources" toggle is on. The sliders below it
        // only ever hold a real value (min 16 MB / 0.25 core) — "unlimited"
        // is this toggle's off state, not a slider position, so 0 is never
        // sent while it's on and always sent while it's off, regardless of
        // whatever the (hidden) sliders happen to be showing.
        function isResourceLimitsEnabled() {
            return document.getElementById('setting-limits-toggle')?.getAttribute('aria-checked') === 'true';
        }

        function _setResourceLimitsToggle(enabled) {
            const toggle = document.getElementById('setting-limits-toggle');
            const wrap = document.getElementById('resource-limit-sliders-wrap');
            if (!toggle || !wrap) return;
            toggle.setAttribute('aria-checked', String(enabled));
            toggle.classList.toggle('on', enabled);
            wrap.classList.toggle('hidden', !enabled);
        }

        function toggleResourceLimits() {
            const nowOn = !isResourceLimitsEnabled();
            _setResourceLimitsToggle(nowOn);
            if (nowOn) {
                // Switching on fresh (both sliders still sitting at 0 from a
                // toggled-off state) — jump to a sensible starting point
                // rather than leaving them below their own min.
                const memEl = document.getElementById('setting-memory-limit');
                const cpuEl = document.getElementById('setting-cpu-limit');
                if (!(parseInt(memEl.value, 10) > 0)) _setSliderValue(memEl, 512);
                if (!(parseInt(cpuEl.value, 10) > 0)) _setSliderValue(cpuEl, 50);
                _updateResourceLimitLabels();
            }
            checkSettingsDirty();
        }

        // Effective memory/cpu limit given the toggle — the single source of
        // truth saveSettings() and checkSettingsDirty() both read from.
        function _readResourceLimits() {
            if (!isResourceLimitsEnabled()) return { memoryLimit: 0, cpuLimit: 0 };
            return {
                memoryLimit: parseInt(document.getElementById('setting-memory-limit').value, 10) || 0,
                cpuLimit: parseInt(document.getElementById('setting-cpu-limit').value, 10) || 0,
            };
        }

        // ── Save indicator ───────────────────────────────────────────────────────
        // Settings are saved from the bar at the bottom (saveSettings, one PUT with
        // every changed field); this small indicator in it shows saving / saved / failed.

        let _autoSaveTimer = null;

        function _showAutosave(state) {
            // state: 'saving' | 'saved' | 'error'
            const row = document.getElementById('autosave-indicator');
            const spinner = document.getElementById('autosave-spinner');
            const check = document.getElementById('autosave-check');
            const text = document.getElementById('autosave-text');
            if (!row) return;
            row.classList.remove('hidden');
            spinner.classList.toggle('hidden', state !== 'saving');
            check.classList.toggle('hidden', state !== 'saved');
            if (state === 'saving') { text.textContent = 'Saving…'; text.style.color = 'var(--text3)'; }
            else if (state === 'saved') { text.textContent = 'Saved'; text.style.color = '#34d399'; }
            else { text.textContent = 'Save failed'; text.style.color = 'var(--red)'; }
            if (state === 'saved') {
                if (_autoSaveTimer) clearTimeout(_autoSaveTimer);
                _autoSaveTimer = setTimeout(() => row.classList.add('hidden'), 2500);
            }
        }

        // ── Runtimes ──────────────────────────────────────────────────────────────
        // What each runtime needs and how its entrypoint behaves comes from the
        // server (GET /api/runtimes), so a new runtime is one entry there.
        let RUNTIMES = [];

        function runtimeMeta(key) {
            return RUNTIMES.find(r => r.key === key) || null;
        }

        async function loadRuntimes() {
            try {
                const res = await fetch(`${API}/runtimes`);
                if (!res.ok) return;
                RUNTIMES = await res.json();
            } catch (e) { return; }   // the selects keep their built-in Python option
            const fill = (sel, forCreate) => {
                if (!sel) return;
                const keep = sel.value;
                sel.replaceChildren(...RUNTIMES.map(r => {
                    const o = document.createElement('option');
                    o.value = r.key;
                    o.textContent = r.label + (r.installed ? '' : ' — not installed');
                    if (forCreate && !r.installed) o.disabled = true;
                    return o;
                }));
                if (RUNTIMES.some(r => r.key === keep)) sel.value = keep;
            };
            fill(document.getElementById('setting-runtime'), false);
            fill(document.querySelector('#create-form select[name="runtime"]'), true);
            onRuntimeChange('create');
        }

        // The monitoring fields of the Settings tab as the API takes them.
        function _readMonitoringFields() {
            const num = (id, dflt) => { const n = parseInt(document.getElementById(id).value, 10); return isNaN(n) ? dflt : n; };
            return {
                healthcheck_path: document.getElementById('setting-health-path').value.trim(),
                health_interval: num('setting-health-interval', 30),
                health_failures: num('setting-health-failures', 3),
                health_restart: document.getElementById('setting-health-restart').checked,
                domain: document.getElementById('setting-domain').value.trim().toLowerCase(),
                disk_limit_mb: num('setting-disk-limit', 0),
            };
        }

        function onRuntimeChange(context) {
            let runtime, entryInp, labelEl, helpEl;
            if (context === 'create') {
                const form = document.getElementById('create-form');
                runtime = form.runtime.value;
                entryInp = form.entrypoint;
                labelEl = document.getElementById('create-entrypoint-label');
                helpEl = document.getElementById('create-entrypoint-hint');
            } else {
                runtime = document.getElementById('setting-runtime').value;
                entryInp = document.getElementById('setting-entrypoint');
                labelEl = document.getElementById('setting-entrypoint-label');
                helpEl = document.getElementById('setting-entrypoint-help');
            }
            const meta = runtimeMeta(runtime);
            if (!meta) return;
            if (context === 'create') {
                // A Python version can be chosen when the host has more than one.
                const row = document.getElementById('create-pyver-row');
                const sel = row.querySelector('select');
                const versions = runtime === 'python' ? (meta.versions || []) : [];
                row.classList.toggle('hidden', versions.length === 0);
                if (versions.length && sel.options.length !== versions.length + 1) {
                    sel.innerHTML = [['', 'System default']].concat(versions.map(v => [v, `Python ${v}`]))
                        .map(([v, l]) => `<option value="${escapeHtml(v)}">${escapeHtml(l)}</option>`).join('');
                }
                if (!versions.length) sel.value = '';
            }

            // Switching runtime: a value that was only the previous runtime's
            // suggestion (main.py, main.rs, ...) must not be carried over.
            const stale = RUNTIMES.some(r => r.entry_default && r.entry_default === entryInp.value);
            if (meta.entry === 'fixed') {
                entryInp.value = meta.entry_default;
            } else if (entryInp.value === '' || stale) {
                entryInp.value = context === 'create' ? '' : meta.entry === 'required' ? meta.entry_default : '';
            }
            const locked = meta.entry === 'fixed';
            entryInp.disabled = locked;
            entryInp.style.opacity = locked ? '0.5' : '';
            entryInp.style.cursor = locked ? 'not-allowed' : '';
            entryInp.placeholder = meta.entry_placeholder;
            if (labelEl) labelEl.textContent = meta.entry_label;
            if (helpEl) {
                if (context === 'create') helpEl.textContent = meta.entry === 'fixed' ? '' : meta.entry === 'required' ? `(e.g. ${meta.entry_default})` : '(optional)';
                else helpEl.textContent = meta.entry_help;
            }
        }

        async function saveSettings() {
            if (!activeAppId) return;
            // Pin the app this save is for — if the user switches apps while
            // the PUT is in flight, the response must not overwrite the
            // Settings form (or activeApp) now showing a different app.
            const targetAppId = activeAppId;
            const btn = document.getElementById('settings-save-btn');
            const btnText = document.getElementById('save-btn-text');

            const runtime = document.getElementById('setting-runtime').value;
            const policy = document.getElementById('setting-policy').value;
            const boot = document.getElementById('setting-boot').checked;
            const portsStr = document.getElementById('setting-port').value.trim();
            const manualPorts = portsStr.split(/[\s,]+/).map(p => parseInt(p.trim(), 10)).filter(p => !isNaN(p) && p > 0);
            const entrypoint = document.getElementById('setting-entrypoint').value.trim();
            const { memoryLimit, cpuLimit } = _readResourceLimits();

            if (portsStr && manualPorts.length === 0) {
                showToast('Invalid ports format. Use comma-separated numbers.', 'warn'); return;
            }
            // The port box also shows a port that was only detected. Sending
            // that back would pin it as a manual port: detection stops, and
            // the app is told to use it (PORT=…) on every later start. Only
            // send the ports when they are really set by hand.
            let storedManualPorts = [];
            try {
                const parsed = JSON.parse(activeApp?.manual_ports || '[]');
                if (Array.isArray(parsed)) storedManualPorts = parsed;
            } catch { }
            const portsUntouched = storedManualPorts.length === 0
                && manualPorts.length === 1 && manualPorts[0] === activeApp?.port;
            if (memoryLimit !== 0 && (memoryLimit < 16 || memoryLimit > 1048576)) {
                showToast('Memory limit must be between 16 and 1,048,576 MB (or 0 for unlimited).', 'warn'); return;
            }
            if (cpuLimit !== 0 && (cpuLimit < 1 || cpuLimit > 10000)) {
                showToast('CPU limit must be between 1 and 10,000% (or 0 for unlimited).', 'warn'); return;
            }

            // Hidden or undecryptable variables are not being edited: leave them
            // out of the request so saving anything else can't wipe them.
            const envState = envEditor.state();
            if (envState.error) {
                showToast(envState.error, 'error');
                envEditor.focusProblem();
                return;
            }
            const envUntouched = envState.untouched;
            const env = envState.vars;

            const body = {
                runtime: runtime,
                restart_policy: policy,
                start_on_boot: boot,
                ...(envUntouched ? {} : { env_vars: env }),
                entrypoint,
                ...(portsUntouched ? {} : { manual_ports: manualPorts }),
                url_source_pref: _getOpenUrlPref(),
                memory_limit_mb: memoryLimit,
                cpu_limit_percent: cpuLimit,
                ..._readMonitoringFields(),
                // The settings that sit in other cards (Build and run, Health, Limits …): the changed ones.
                ...formExtrasChanged(),
            };

            btn.disabled = true;
            btnText.innerText = 'Saving...';
            _showAutosave('saving');

            try {
                const res = await fetch(`${API}/apps/${targetAppId}`, {
                    method: 'PUT',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(body)
                });
                if (!res.ok) {
                    const e = await res.json().catch(() => ({ detail: 'Save failed' }));
                    showToast('Error: ' + (e.detail || 'Save failed'), 'error');
                    if (targetAppId === activeAppId) _showAutosave('error');
                    return;
                }
                const saved = await res.json();

                if (targetAppId !== activeAppId) {
                    // User switched to a different app while this save was in
                    // flight — the save itself succeeded server-side, but
                    // don't paint its response over the app now on screen.
                    // _showAutosave('saving') already ran for this save before
                    // the fetch — that indicator is shared DOM, not per-app, so
                    // without this it would stay stuck on "Saving…" over
                    // whichever app the user is now looking at.
                    document.getElementById('autosave-indicator')?.classList.add('hidden');
                    showToast(`Settings saved for ${saved.name || 'the app'}.`, 'success');
                    return;
                }
                activeApp = saved;

                // Sync UI
                let portsDisplay = activeApp.port ? String(activeApp.port) : '';
                try {
                    const m_ports = JSON.parse(activeApp.manual_ports || '[]');
                    if (Array.isArray(m_ports) && m_ports.length > 0) {
                        portsDisplay = m_ports.join(', ');
                    }
                } catch (e) { }
                document.getElementById('setting-port').value = portsDisplay;
                document.getElementById('dash-title').innerText = activeApp.name;
                document.title = `${activeApp.name} · Venvy`;
                _cachedApps = _cachedApps.map(a => a.id === activeApp.id ? activeApp : a);
                renderAppList(_cachedApps);
                document.getElementById('setting-entrypoint').value = activeApp.entrypoint || '';
                const savedMemLimit = activeApp.memory_limit_mb ?? 0, savedCpuLimit = activeApp.cpu_limit_percent ?? 0;
                _setResourceLimitsToggle(savedMemLimit > 0 || savedCpuLimit > 0);
                if (savedMemLimit > 0) _setSliderValue(document.getElementById('setting-memory-limit'), savedMemLimit);
                if (savedCpuLimit > 0) _setSliderValue(document.getElementById('setting-cpu-limit'), savedCpuLimit);
                _updateResourceLimitLabels();
                _tempOpenUrlPref = activeApp.url_source_pref || 'local';
                _renderOpenPrefButtons(_tempOpenUrlPref);
                _updateNetworkCard(activeApp);
                renderSettingsExtras(activeApp);
                if (typeof renderOverview === 'function') renderOverview(activeApp);
                // Deploy now reads the build command from the deploy state.
                if (currentTab === 'deploy' && typeof loadDeploy === 'function') loadDeploy();
                if (currentTab === 'network' && typeof loadHosting === 'function') loadHosting('network');

                _showAutosave('saved');
                checkSettingsDirty();
                loadCfRouteStatus();
                showToast('Saved.', 'success', 2000);
            } catch (e) {
                showToast('Network error: ' + e.message, 'error');
                if (targetAppId === activeAppId) _showAutosave('error');
            } finally {
                btn.disabled = false;
                btnText.innerText = 'Save';
            }
        }

        // Which settings fields differ from what is saved: [element id, …].
        // Each id says where the change is (the tab around it), for the
        // markers on the tabs and the "Unsaved changes in …" bar.
        function dirtySettingsFields() {
            if (!activeApp) return [];
            const out = [];
            const val = id => document.getElementById(id);
            const runtime = val('setting-runtime').value;
            if (runtime !== (activeApp.runtime || 'python')) out.push('setting-runtime');
            if (val('setting-policy').value !== activeApp.restart_policy) out.push('setting-policy');
            if (val('setting-boot').checked !== activeApp.start_on_boot) out.push('setting-boot');

            const portsStr = val('setting-port').value.trim();
            const manualPorts = portsStr.split(/[\s,]+/).map(p => parseInt(p.trim(), 10)).filter(p => !isNaN(p) && p > 0);
            let currentManualPorts = [];
            try {
                const parsed = JSON.parse(activeApp.manual_ports || '[]');
                if (Array.isArray(parsed) && parsed.length > 0) currentManualPorts = parsed;
            } catch { }
            if (currentManualPorts.length === 0 && activeApp.port) currentManualPorts = [activeApp.port];
            if (JSON.stringify(manualPorts) !== JSON.stringify(currentManualPorts)) out.push('setting-port');

            const fixedEntry = key => { const m = runtimeMeta(key); return m && m.entry === 'fixed' ? m.entry_default : null; };
            const currentEntryPoint = fixedEntry(activeApp.runtime) ?? fixedEntry(runtime) ?? (activeApp.entrypoint || '');
            const normalizedEntry = fixedEntry(runtime) ?? val('setting-entrypoint').value.trim();
            if (normalizedEntry !== currentEntryPoint) out.push('setting-entrypoint');
            if (_getOpenUrlPref() !== (activeApp.url_source_pref || 'local')) out.push('setting-port');

            const { memoryLimit, cpuLimit } = _readResourceLimits();
            if (memoryLimit !== (activeApp.memory_limit_mb ?? 0) || cpuLimit !== (activeApp.cpu_limit_percent ?? 0)) out.push('setting-memory-limit');
            const mon = _readMonitoringFields();
            if (mon.healthcheck_path !== (activeApp.healthcheck_path || '')) out.push('setting-health-path');
            if (mon.health_interval !== (activeApp.health_interval ?? 30)) out.push('setting-health-interval');
            if (mon.health_failures !== (activeApp.health_failures ?? 3)) out.push('setting-health-failures');
            if (mon.health_restart !== (activeApp.health_restart ?? true)) out.push('setting-health-restart');
            if (mon.domain !== (activeApp.domain || '')) out.push('setting-domain');
            if (mon.disk_limit_mb !== (activeApp.disk_limit_mb ?? 0)) out.push('setting-disk-limit');
            if (envEditor.differsFrom(activeApp)) out.push('env-rows');
            for (const key of Object.keys(formExtrasChanged())) out.push(`f-${key}`);
            return [...new Set(out)];
        }

        const _TAB_NAMES = { overview: 'Overview', deploy: 'Deploy', network: 'Network', config: 'Config', health: 'Health' };
        function checkSettingsDirty() {
            if (!activeApp) return;
            const fields = dirtySettingsFields();
            const isDirty = fields.length > 0;
            // The tabs the changed fields are on.
            const tabs = new Set();
            for (const id of fields) {
                const panel = document.getElementById(id)?.closest('.tab-content');
                if (panel) tabs.add(panel.id.replace(/^tab-/, ''));
            }

            const dot = document.getElementById('save-status-dot');
            const bar = document.getElementById('settings-save-bar');
            dot.classList.toggle('hidden', !isDirty);
            bar?.classList.toggle('hidden', !isDirty);
            document.getElementById('dashboard')?.classList.toggle('has-save-bar', isDirty);
            const where = document.getElementById('save-bar-where');
            if (where) {
                const names = [...tabs].map(t => _TAB_NAMES[t] || t);
                where.textContent = names.length ? `Unsaved changes in ${names.join(', ')}` : 'Unsaved changes';
            }
            // Unsaved work shows on the tabs that hold it.
            document.querySelectorAll('.tab-btn').forEach(tabBtn => {
                const has = tabs.has(tabBtn.dataset.tab);
                let mark = tabBtn.querySelector('.settings-dirty-dot');
                if (has && !mark) {
                    mark = document.createElement('span');
                    mark.className = 'settings-dirty-dot';
                    mark.setAttribute('aria-hidden', 'true');
                    mark.style.cssText = 'display:inline-block;width:5px;height:5px;border-radius:50%;background:var(--amber);margin-left:5px;vertical-align:middle';
                    tabBtn.appendChild(mark);
                } else if (!has && mark) {
                    mark.remove();
                }
            });
        }

        // Throw the unsaved changes away: the fields show what is saved again.
        function discardSettings() {
            if (!activeApp) return;
            document.getElementById('save-status-dot')?.classList.add('hidden');
            _tempOpenUrlPref = null;
            _renderDashboard(activeApp);
            if (currentTab === 'network' && typeof loadHosting === 'function') loadHosting('network');
            checkSettingsDirty();
        }

        // Rename from the ⋯ menu: the name alone, nothing else that is unsaved.
        async function renameApp() {
            if (!activeApp) return;
            const appId = activeAppId;
            const name = await promptDialog({
                title: 'Rename application', label: 'Name', value: activeApp.name || '', confirmLabel: 'Rename',
            });
            if (name == null) return;
            const clean = name.trim();
            if (!clean || clean === activeApp.name) return;
            const r = await apiJson('PUT', `/apps/${appId}`, { name: clean });
            if (!r.ok) { showToast(r.error, 'error'); return; }
            _cachedApps = _cachedApps.map(a => a.id === appId ? { ...a, name: r.data.name } : a);
            _lastAppListHash = '';
            renderAppList(_cachedApps);
            if (appId === activeAppId) {
                activeApp = { ...activeApp, name: r.data.name };
                document.getElementById('dash-title').innerText = r.data.name;
                document.title = `${r.data.name} · Venvy`;
            }
            showToast(`Renamed to ${r.data.name}.`, 'success', 2000);
        }

        let _settingsWired = false;
        function _wireSettingsDirtyCheck() {
            if (_settingsWired) return;
            _settingsWired = true;
            ['setting-runtime', 'setting-policy', 'setting-boot'].forEach(id => {
                document.getElementById(id)?.addEventListener('change', checkSettingsDirty);
            });
            ['setting-health-restart'].forEach(id => document.getElementById(id)?.addEventListener('change', checkSettingsDirty));
            ['setting-health-path', 'setting-health-interval', 'setting-health-failures', 'setting-domain', 'setting-disk-limit',
             'setting-entrypoint', 'setting-port', 'setting-memory-limit', 'setting-cpu-limit'].forEach(id => {
                document.getElementById(id)?.addEventListener('input', checkSettingsDirty);
            });
        }




        // ── Export App ────────────────────────────────────────────────────────────
        async function _batchedRun(fns, batchSize = 5) {
            const results = [];
            for (let i = 0; i < fns.length; i += batchSize) {
                const batch = fns.slice(i, i + batchSize);
                results.push(...await Promise.all(batch.map(fn => fn())));
            }
            return results;
        }
        async function downloadAppZip() {
            if (!activeAppId) return;
            // Pinned for the whole export: it takes a while, and switching to
            // another app halfway would otherwise finish the archive with
            // that app's files.
            const appId = activeAppId, appName = activeApp?.name || 'app';
            const btn = document.getElementById('btn-download-zip');
            const originalHTML = btn.innerHTML;
            btn.disabled = true;
            btn.innerHTML = `<div class="w-4 h-4 border-2 border-white/30 border-t-white rounded-full animate-spin"></div> Compressing...`;
            try {
                const zip = new JSZip();
                const unreadable = [];
                async function addFolderToZip(folderPath, zipInstance) {
                    const res = await fetch(`${API}/apps/${appId}/files/tree?path=${encodeURIComponent(folderPath)}`);
                    if (!res.ok) throw new Error("Failed to list files");
                    const items = await res.json();
                    const dirs = items.filter(i => i.is_dir), files = items.filter(i => !i.is_dir);
                    for (const dir of dirs) await addFolderToZip(dir.path, zipInstance.folder(dir.name));
                    await _batchedRun(files.map(file => async () => {
                        const fileRes = await fetch(`${API}/apps/${appId}/files/download?path=${encodeURIComponent(file.path)}`);
                        if (fileRes.ok) zipInstance.file(file.name, await fileRes.blob());
                        else unreadable.push(file.path);
                    }), 5);
                }
                await addFolderToZip("", zip);
                const content = await zip.generateAsync({ type: "blob" });
                const url = window.URL.createObjectURL(content);
                const a = document.createElement('a');
                a.href = url; a.download = `${appName.replace(/[\\/:*?"<>|]+/g, '_')}_source.zip`;
                document.body.appendChild(a); a.click();
                // Not straight away: some browsers only start reading the
                // blob after this handler has returned.
                setTimeout(() => { window.URL.revokeObjectURL(url); a.remove(); }, 1000);
                if (unreadable.length) {
                    showToast(`${unreadable.length} file(s) could not be read and are not in the archive: ${unreadable.slice(0, 3).join(', ')}${unreadable.length > 3 ? '…' : ''}`, 'warn', 10000);
                }
            } catch (e) { showToast("Export failed: " + e.message, "error"); }
            finally { btn.disabled = false; btn.innerHTML = originalHTML; _featherReplace(); }
        }

        function deleteApp() {
            if (!activeApp) return;
            document.getElementById('delete-app-name').textContent = activeApp.name;
            document.getElementById('delete-app-confirm-hint').textContent = activeApp.name;
            const input = document.getElementById('delete-app-confirm-input');
            input.value = '';
            input.placeholder = activeApp.name;
            onDeleteAppConfirmInput();
            openModal('delete-app-modal');
        }

        // Deleting an app is irreversible, so the button stays inert until the
        // name is typed out — the same guard GitHub and Vercel use.
        function onDeleteAppConfirmInput() {
            const input = document.getElementById('delete-app-confirm-input');
            const btn = document.getElementById('delete-app-confirm-btn');
            if (!input || !btn) return;
            const match = input.value.trim() === (activeApp?.name || '').trim() && !!activeApp;
            btn.disabled = !match;
            input.style.borderColor = !input.value ? '' : (match ? 'var(--green)' : 'rgba(var(--red-rgb),0.5)');
        }

        async function confirmDeleteApp() {
            const input = document.getElementById('delete-app-confirm-input');
            if (!activeApp || input.value.trim() !== activeApp.name.trim()) {
                showToast('Type the application name exactly to confirm.', 'warn', 3000);
                input.focus();
                return;
            }
            const deletedName = activeApp.name, deletedId = activeAppId;
            closeModal('delete-app-modal');
            // Clean up terminal resources before deleting
            _termDestroy();
            try {
                const res = await fetch(`${API}/apps/${deletedId}`, { method: 'DELETE' });
                const body = await res.json().catch(() => ({}));
                if (!res.ok) throw new Error(body.detail || `Server returned ${res.status}`);
                showToast(`Deleted "${deletedName}".`, 'success', 3000);
                // The app is gone, but something outside Venvy may still point
                // at it (a tunnel hostname Cloudflare would not let go of).
                (body.warnings || []).forEach(w => showToast(w, 'warn'));
                _cachedApps = _cachedApps.filter(a => a.id !== deletedId);
                if (activeAppId === deletedId) deselectApp();
                loadApps();
            } catch (e) {
                showToast('Delete failed: ' + (e.message || 'unknown error'), 'error');
                // Still there, so its terminal should be too.
                if (activeAppId === deletedId && tabAllowed('terminal')) initTerminal(deletedId);
            }
        }
