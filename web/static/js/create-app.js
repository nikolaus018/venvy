// New-application modal, plus page lifecycle handlers (unload guard, visibility, bfcache resume).
// A classic script: it shares one global scope with the other files in this
// directory, in the order web/index.html loads them.
        // ── Create App Modal Logic ────────────────────────────────────────────────
        let _createAppDroppedFiles = [];
        // Where the new app's code comes from: a Git repository (cloned by the
        // first deploy) or files uploaded from this computer.
        let _createSource = 'git';
        function setCreateSource(src) {
            _createSource = src === 'upload' ? 'upload' : 'git';
            const git = _createSource === 'git';
            document.getElementById('create-git-fields').classList.toggle('hidden', !git);
            document.getElementById('create-app-dropzone').classList.toggle('hidden', git);
            for (const [id, on] of [['create-src-git', git], ['create-src-upload', !git]]) {
                const b = document.getElementById(id);
                b.classList.toggle('active', on);
                b.setAttribute('aria-checked', on ? 'true' : 'false');
            }
            document.getElementById('create-start-label').textContent = git
                ? 'Deploy and start it right away' : 'Start it right away';
        }

        function openCreateApp(source) {
            setCreateSource(source || _createSource);
            openModal('create-app-modal');
        }

        // The repository's name is a good default for the app's.
        document.getElementById('create-git-url').addEventListener('input', e => {
            const nameInp = document.getElementById('create-app-name');
            if (nameInp.dataset.touched) return;
            const m = e.target.value.trim().match(/([^/:]+?)(?:\.git)?\/?$/);
            nameInp.value = m ? m[1] : '';
        });
        document.getElementById('create-app-name').addEventListener('input', e => {
            e.target.dataset.touched = e.target.value ? '1' : '';
        });

        document.getElementById('create-form').addEventListener('reset', () => {
            _createAppDroppedFiles = [];
            ['create-git-url', 'create-git-branch', 'create-git-token'].forEach(id => { document.getElementById(id).value = ''; });
            document.getElementById('create-app-name').dataset.touched = '';
            document.getElementById('create-start').checked = true;
            document.getElementById('create-keep-running').checked = true;
            document.getElementById('create-app-files-text').innerHTML = `Drop files/folders here<br><span class="text-xs" style="color:var(--text3)">or click to browse</span>`;
            setTimeout(() => onRuntimeChange('create'), 0);   // after the form has really reset
        });

        document.getElementById('create-app-file-input').addEventListener('change', e => {
            _createAppDroppedFiles = []; // overriding drop with normal select
            const count = e.target.files.length;
            document.getElementById('create-app-files-text').innerHTML = count > 0
                ? `<span style="color:var(--text)">${count} file(s) selected</span>`
                : `Drop files/folders here<br><span class="text-xs" style="color:var(--text3)">or click to browse</span>`;
        });

        const createAppDropArea = document.getElementById('create-app-drop-area');
        createAppDropArea.addEventListener('dragover', e => {
            e.preventDefault();
            createAppDropArea.style.borderColor = 'var(--accent)';
            createAppDropArea.style.background = 'rgba(var(--accent-rgb),0.1)';
        });
        createAppDropArea.addEventListener('dragleave', e => {
            e.preventDefault();
            createAppDropArea.style.borderColor = 'var(--border)';
            createAppDropArea.style.background = 'var(--surface2)';
        });
        createAppDropArea.addEventListener('drop', async e => {
            e.preventDefault();
            createAppDropArea.style.borderColor = 'var(--border)';
            createAppDropArea.style.background = 'var(--surface2)';

            if (e.dataTransfer.items && e.dataTransfer.items.length > 0) {
                const entries = Array.from(e.dataTransfer.items).map(i => i.webkitGetAsEntry()).filter(Boolean);
                if (entries.length > 0) {
                    document.getElementById('create-app-files-text').innerHTML = `<svg class="w-4 h-4 animate-spin inline-block mb-1 mx-auto" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 12a9 9 0 11-6.219-8.56"/></svg><br><span class="text-xs" style="color:var(--text3)">Scanning folders…</span>`;

                    const resultFiles = await collectDroppedEntries(entries).catch(() => []);
                    _createAppDroppedFiles = resultFiles;

                    // Clear the native input to avoid double payloads
                    document.getElementById('create-app-file-input').value = '';
                    document.getElementById('create-app-files-text').innerHTML = `<span style="color:var(--text)">${resultFiles.length} file(s) loaded</span>`;
                }
            } else if (e.dataTransfer.files && e.dataTransfer.files.length > 0) {
                document.getElementById('create-app-file-input').files = e.dataTransfer.files;
                _createAppDroppedFiles = [];
                document.getElementById('create-app-files-text').innerHTML = `<span style="color:var(--text)">${e.dataTransfer.files.length} file(s) selected</span>`;
            }
        });

        document.getElementById('create-form').onsubmit = async (e) => {
            e.preventDefault();
            const btn = e.target.querySelector('button[type="submit"]');
            const originalText = btn.innerText;
            const fromGit = _createSource === 'git';
            const gitUrl = document.getElementById('create-git-url').value.trim();
            const gitBranch = document.getElementById('create-git-branch').value.trim() || 'main';
            const gitToken = document.getElementById('create-git-token').value.trim();
            const startNow = document.getElementById('create-start').checked;
            if (fromGit && !gitUrl) {
                showToast('Enter the address of the repository.', 'warn');
                document.getElementById('create-git-url').focus();
                return;
            }

            // Show staged progress — venv creation + pip install can take 30-120s
            const stages = ['Creating…', 'Setting up the environment…', 'Installing dependencies…', 'Almost done…'];
            let stageIdx = 0;
            btn.innerText = stages[0]; btn.disabled = true;
            const stageTimer = setInterval(() => {
                stageIdx = Math.min(stageIdx + 1, stages.length - 1);
                btn.innerText = stages[stageIdx];
            }, 8000);

            let newApp = null;
            try {
                const fd = new FormData(e.target);
                fd.delete('files');
                if (document.getElementById('create-keep-running').checked) {
                    fd.set('restart_policy', 'on-failure');
                    fd.set('start_on_boot', 'true');
                }
                if (fromGit) {
                    fd.set('git_url', gitUrl);
                    fd.set('git_branch', gitBranch);
                    if (gitToken) fd.set('git_token', gitToken);
                }

                // Files are uploaded in chunks after the app exists (see below),
                // not inside this request.
                let uploadItems = [];
                if (!fromGit) {
                    uploadItems = _createAppDroppedFiles;
                    if (!uploadItems.length) {
                        const fileInput = e.target.querySelector('input[name="files"]');
                        uploadItems = Array.from(fileInput?.files || [], f => ({ file: f, relPath: f.webkitRelativePath || f.name }));
                    }
                }

                // Increase fetch timeout for app creation since it involves venv/pip
                const controller = new AbortController();
                const timeoutId = setTimeout(() => controller.abort(), 600000); // 10 min
                const res = await fetch(`${API}/apps/upload`, {
                    method: 'POST',
                    body: fd,
                    signal: controller.signal
                });
                clearTimeout(timeoutId);
                // venv + pip run as a server-side job; wait for it here.
                newApp = await waitForJob(res);
                clearInterval(stageTimer);
                let note = '';
                if (fromGit && newApp?.id) {
                    if (/^(ssh:\/\/|[^\/@:]+@)/.test(gitUrl)) {
                        // An ssh repository needs this app's deploy key before anything can be fetched.
                        const k = await apiJson('POST', `/apps/${newApp.id}/git/key`);
                        note = k.ok ? 'App created. Add its deploy key (Deploy → Source) to the repository, then deploy.'
                            : `App created, but no deploy key was made: ${k.error}`;
                    } else if (startNow) {
                        const d = await apiJson('POST', `/apps/${newApp.id}/deploy`, { start: true });
                        if (!d.ok) note = `App created, but the first deploy did not start: ${d.error}`;
                    }
                } else if (uploadItems.length && newApp?.id) {
                    btn.innerText = 'Uploading files…';
                    const up = await uploadFilesChunked(newApp.id, '', uploadItems, `Uploading ${uploadItems.length} file${uploadItems.length === 1 ? '' : 's'} to ${newApp.name}`);
                    if (up.failed.length || up.cancelled) {
                        reportUploadResult(up);
                        note = 'App created, but not all files were uploaded — retry them from Code → Files.';
                    } else if (startNow) {
                        const c = await apiJson('POST', `/apps/${newApp.id}/control?action=start`);
                        if (!c.ok) note = `App created, but it did not start: ${c.error}`;
                    }
                }
                if (note) showToast(note, 'warn', 9000);
                else if (fromGit && startNow) showToast(`${newApp.name} created — the first deploy is running.`, 'success');
                else if (!fromGit && startNow && uploadItems.length) showToast(`${newApp.name} created and starting.`, 'success');
                else showToast(`${newApp?.name || 'App'} created.`, 'success');
                _createAppDroppedFiles = [];
                // Reset form before closing so it's clean next time
                e.target.reset();
                closeModal('create-app-modal');
                // Immediately inject the new app into the cache and force a sidebar refresh.
                // We reset the hash guard so renderAppList always re-paints the list —
                // without this the deduplication check can suppress the new entry.
                if (newApp?.id) {
                    _cachedApps = [..._cachedApps.filter(a => a.id !== newApp.id), newApp];
                    _lastAppListHash = ''; // force re-render
                    renderAppList(_cachedApps);
                    // Straight to where the next step is: the deploy's log, the
                    // files to add, or the overview of an app that is starting.
                    const tab = fromGit ? 'deploy' : (uploadItems.length ? 'overview' : 'files');
                    selectApp(newApp.id, { tab, force: true });
                }
                // Background refresh to ensure data is authoritative
                loadApps();
            } catch (err) {
                clearInterval(stageTimer);
                showToast('Creation failed: ' + (err.message || err), 'error');
            } finally {
                btn.innerText = originalText; btn.disabled = false;
            }
        };

        window.addEventListener('beforeunload', (e) => {
            if (_editorDirty || isSettingsDirty() || _activeUpload) { e.preventDefault(); e.returnValue = ''; }
        });
        document.addEventListener('visibilitychange', () => {
            const logsTabVisible = !document.getElementById('tab-logs').classList.contains('hidden');
            if (document.hidden) {
                if (logInterval) { clearInterval(logInterval); logInterval = null; }
            } else {
                // Page became visible — re-check auth first (handles iOS PWA session restore)
                // then resume live-polling and log streaming if they had stopped
                if (currentUser) {
                    if (!pollInterval) {
                        // Re-verify session is still good before resuming poll
                        fetch(`${API}/auth/status`).then(r => { if (!r.ok) throw new Error(); return r.json(); }).then(d => {
                            if (d.authenticated) {
                                startPolling();
                                if (logsTabVisible && activeAppId) startLogPolling();
                            } else {
                                _showReAuthOverlay();
                            }
                        }).catch(() => { startPolling(); }); // network/proxy error — optimistically resume
                    } else {
                        if (logsTabVisible && activeAppId && !logInterval) startLogPolling();
                    }
                }
            }
        });

        // iOS Safari fires 'pageshow' when restoring a PWA from the background
        // (bfcache / app switcher resume). The polling interval is dead at this point —
        // we re-check auth and restart it without any visual flash.
        window.addEventListener('pageshow', (e) => {
            // e.persisted = true means restored from bfcache (iOS background)
            if (e.persisted && currentUser) {
                if (pollInterval) { clearInterval(pollInterval); pollInterval = null; }
                fetch(`${API}/auth/status`).then(r => { if (!r.ok) throw new Error(); return r.json(); }).then(d => {
                    if (d.authenticated) { startPolling(); }
                    else { _showReAuthOverlay(); }
                }).catch(() => startPolling());
            }
        });
