/**
 * Vision - Industrial Machine Vision HMI Controller
 * Developed by: Goose Industrial Solutions Pvt Ltd | Powered by MEXai
 */

document.addEventListener('DOMContentLoaded', () => {
    // Boot & Refresh Loading Splash Screen
    const bootSplash = document.getElementById('bootSplash');
    const splashShownAt = performance.now();
    let splashDismissed = false;

    function dismissBootSplash() {
        if (!bootSplash || splashDismissed) return;
        splashDismissed = true;
        const elapsed = performance.now() - splashShownAt;
        const remaining = Math.max(0, 800 - elapsed);
        setTimeout(() => {
            bootSplash.classList.remove('instant');
            bootSplash.classList.add('hidden');
        }, remaining);
    }

    let lastDownloadAt = 0;
    document.addEventListener('click', (e) => {
        const link = e.target && e.target.closest ? e.target.closest('a[href*="/api/shift/export"]') : null;
        if (link) lastDownloadAt = performance.now();
    });

    function showBootSplashInstant() {
        if (!bootSplash) return;
        if (performance.now() - lastDownloadAt < 1500) return;
        bootSplash.classList.add('instant');
        bootSplash.classList.remove('hidden');
        // Safety restore in case navigation is cancelled
        setTimeout(() => {
            bootSplash.classList.remove('instant');
            bootSplash.classList.add('hidden');
        }, 2500);
    }

    // Re-show loading screen immediately whenever the page refreshes or reloads
    window.addEventListener('beforeunload', showBootSplashInstant);
    window.addEventListener('pageshow', (e) => {
        if (e.persisted && bootSplash) {
            splashDismissed = false;
            dismissBootSplash();
        }
    });
    // Safety cap so splash never hangs even if telemetry is temporarily offline
    setTimeout(dismissBootSplash, 2000);

    // Navigation Tabs
    const btnNavMonitor = document.getElementById('btnNavMonitor');
    const btnNavOptions = document.getElementById('btnNavOptions');
    const viewMonitor = document.getElementById('viewMonitor');
    const viewOptions = document.getElementById('viewOptions');

    // Video Feeds
    const liveVideoFeed = document.getElementById('liveVideoFeed');
    const optionsVideoPreview = document.getElementById('optionsVideoPreview');

    function switchView(viewName) {
        const isMonitor = viewName === 'monitor';
        if (viewMonitor) viewMonitor.classList.toggle('active', isMonitor);
        if (viewOptions) viewOptions.classList.toggle('active', !isMonitor);
        if (btnNavMonitor) btnNavMonitor.classList.toggle('active', isMonitor);
        if (btnNavOptions) btnNavOptions.classList.toggle('active', !isMonitor);
        if (!isMonitor) {
            if (optionsVideoPreview && !optionsVideoPreview.getAttribute('src')) {
                optionsVideoPreview.src = `/video_feed?preview=${Date.now()}`;
            }
            fetchWbProfiles();
            fetchShiftHistory();
        } else if (optionsVideoPreview && optionsVideoPreview.getAttribute('src')) {
            // Setting src='' before removeAttribute aborts Chromium's open MJPEG HTTP socket cleanly
            optionsVideoPreview.src = '';
            optionsVideoPreview.removeAttribute('src');
        }
    }

    if (btnNavMonitor) btnNavMonitor.addEventListener('click', () => switchView('monitor'));
    if (btnNavOptions) btnNavOptions.addEventListener('click', () => switchView('options'));

    // Header & Telemetry Elements
    const clockEl = document.getElementById('clockDisplay');
    const telemetryFps = document.getElementById('telemetryFps');
    const telemetryExp = document.getElementById('telemetryExp');
    const telemetryStreamStats = document.getElementById('telemetryStreamStats');
    const expectedPouchesSelect = document.getElementById('expectedPouchesSelect');

    // Lens & Colour Correction Sliders (inside Options tab)
    const exposureRange = document.getElementById('exposureRange');
    const exposureVal = document.getElementById('exposureVal');
    const brightnessRange = document.getElementById('brightnessRange');
    const brightnessVal = document.getElementById('brightnessVal');
    const contrastRange = document.getElementById('contrastRange');
    const contrastVal = document.getElementById('contrastVal');
    const gammaRange = document.getElementById('gammaRange');
    const gammaVal = document.getElementById('gammaVal');
    const saturationRange = document.getElementById('saturationRange');
    const saturationVal = document.getElementById('saturationVal');
    const tempRange = document.getElementById('tempRange');
    const tempVal = document.getElementById('tempVal');
    const tintRange = document.getElementById('tintRange');
    const tintVal = document.getElementById('tintVal');
    const hueRange = document.getElementById('hueRange');
    const hueVal = document.getElementById('hueVal');
    const redGainRange = document.getElementById('redGainRange');
    const redGainVal = document.getElementById('redGainVal');
    const greenGainRange = document.getElementById('greenGainRange');
    const greenGainVal = document.getElementById('greenGainVal');
    const blueGainRange = document.getElementById('blueGainRange');
    const blueGainVal = document.getElementById('blueGainVal');
    const confRange = document.getElementById('confRange');
    const confVal = document.getElementById('confVal');

    // Slider wrappers disabled in LOCKED / AUTO modes
    const wbManualSliders = [
        { input: tempRange, wrap: document.getElementById('wrapTempSlider') },
        { input: tintRange, wrap: document.getElementById('wrapTintSlider') },
        { input: redGainRange, wrap: document.getElementById('wrapRedSlider') },
        { input: greenGainRange, wrap: document.getElementById('wrapGreenSlider') },
        { input: blueGainRange, wrap: document.getElementById('wrapBlueSlider') },
    ];

    // White Balance Mode, Profile, Calibration & Drift Controls
    const wbModeBadge = document.getElementById('wbModeBadge');
    const wbEffectiveGains = document.getElementById('wbEffectiveGains');
    const btnWbModeLocked = document.getElementById('btnWbModeLocked');
    const btnWbModeManual = document.getElementById('btnWbModeManual');
    const btnWbModeAuto = document.getElementById('btnWbModeAuto');
    const wbProfileSelect = document.getElementById('wbProfileSelect');
    const btnWbLockCurrent = document.getElementById('btnWbLockCurrent');
    const btnWbDeleteProfile = document.getElementById('btnWbDeleteProfile');
    const btnWbLegacyToggle = document.getElementById('btnWbLegacyToggle');
    const optionsPreviewWrap = document.getElementById('optionsPreviewWrap');
    const wbRoiOverlay = document.getElementById('wbRoiOverlay');
    const wbDriftOverlay = document.getElementById('wbDriftOverlay');
    const wbProfileNameInput = document.getElementById('wbProfileNameInput');
    const btnWbCalibrate = document.getElementById('btnWbCalibrate');
    const btnWbSetAutoRoi = document.getElementById('btnWbSetAutoRoi');
    const btnWbDriftToggle = document.getElementById('btnWbDriftToggle');
    const wbCalibResult = document.getElementById('wbCalibResult');
    const pouchColorCheckRow = document.getElementById('pouchColorCheckRow');

    // Colour Presets
    const btnPresetDairy = document.getElementById('btnPresetDairy');
    const btnPresetNeutral = document.getElementById('btnPresetNeutral');
    const btnPresetWarm = document.getElementById('btnPresetWarm');
    const btnPresetCool = document.getElementById('btnPresetCool');

    // Action & Toggle Buttons
    const btnTogglePouches = document.getElementById('btnTogglePouches');
    const btnToggleCrates = document.getElementById('btnToggleCrates');
    const btnQuickTogglePouches = document.getElementById('btnQuickTogglePouches');
    const btnQuickToggleCrates = document.getElementById('btnQuickToggleCrates');
    const btnToggleRoi = document.getElementById('btnToggleRoi');
    const btnResetTripwire = document.getElementById('btnResetTripwire');
    const btnResetAll = document.getElementById('btnResetAll');
    const btnResetAllOptions = document.getElementById('btnResetAllOptions');
    const btnExportPdf = document.getElementById('btnExportPdf');
    const btnExportCsv = document.getElementById('btnExportCsv');
    const btnResetLens = document.getElementById('btnResetLens');
    const btnSnapshot = document.getElementById('btnSnapshot');
    const btnFullscreen = document.getElementById('btnFullscreen');
    const btnRotateView = document.getElementById('btnRotateView');
    const btnRotateOptions = document.getElementById('btnRotateOptions');

    // Audit & Tracking Elements
    const crateAuditBadge = document.getElementById('crateAuditBadge');
    const dbWriteErrorBadge = document.getElementById('dbWriteErrorBadge');
    const cratePouchesCount = document.getElementById('cratePouchesCount');
    const loosePouchesCount = document.getElementById('loosePouchesCount');
    const lowConfCratesCount = document.getElementById('lowConfCratesCount');
    const tripwireCrossedCount = document.getElementById('tripwireCrossedCount');
    const cratesInViewCount = document.getElementById('cratesInViewCount');
    const cratesCrossedCount = document.getElementById('cratesCrossedCount');
    const activeTracksCount = document.getElementById('activeTracksCount');

    // Detections & Color Palettes
    const totalObjectsBadge = document.getElementById('totalObjectsBadge');
    const detectedChipsContainer = document.getElementById('detectedChipsContainer');
    const colorPaletteGrid = document.getElementById('colorPaletteGrid');

    // Shift Production Log Elements
    const activeShiftMeta = document.getElementById('activeShiftMeta');
    const shiftTotalCrates = document.getElementById('shiftTotalCrates');
    const shiftTotalPouches = document.getElementById('shiftTotalPouches');
    const shiftGreenPouches = document.getElementById('shiftGreenPouches');
    const shiftOrangePouches = document.getElementById('shiftOrangePouches');
    const shiftPurplePouches = document.getElementById('shiftPurplePouches');
    const shiftLowConfCrates = document.getElementById('shiftLowConfCrates');
    const shiftHistoryBody = document.getElementById('shiftHistoryBody');

    // Supervisor Auth & Modal Elements
    const btnAuthToggle = document.getElementById('btnAuthToggle');
    const pinModal = document.getElementById('pinModal');
    const pinModalSubtitle = document.getElementById('pinModalSubtitle');
    const pinModalFormWrap = document.getElementById('pinModalFormWrap');
    const pinModalInput = document.getElementById('pinModalInput');
    const pinModalMessage = document.getElementById('pinModalMessage');
    const btnPinModalClose = document.getElementById('btnPinModalClose');
    const btnPinCancel = document.getElementById('btnPinCancel');
    const btnPinSubmit = document.getElementById('btnPinSubmit');

    const resetConfirmModal = document.getElementById('resetConfirmModal');
    const resetConfirmInput = document.getElementById('resetConfirmInput');
    const btnResetModalClose = document.getElementById('btnResetModalClose');
    const btnCancelResetAll = document.getElementById('btnCancelResetAll');
    const btnConfirmResetAll = document.getElementById('btnConfirmResetAll');

    let isInteracting = false;
    let autoWbState = true;
    let authState = {
        pin_configured: true,
        unlocked: false,
        expires_in_s: 0,
        locked_out: false,
        lockout_remaining_s: 0,
        message: ''
    };

    const PROTECTED_SELECTOR = '[data-protected="true"]';

    function setPinModalMsg(msg, isError = false) {
        if (!pinModalMessage) return;
        if (!msg) {
            pinModalMessage.textContent = '';
            pinModalMessage.classList.add('hidden');
            pinModalMessage.classList.remove('is-error');
            return;
        }
        pinModalMessage.textContent = msg;
        pinModalMessage.classList.remove('hidden');
        pinModalMessage.classList.toggle('is-error', isError);
    }

    function openPinModal(customMsg = '') {
        if (!pinModal) return;
        const configured = authState.pin_configured !== false;
        if (pinModalFormWrap) pinModalFormWrap.classList.toggle('hidden', !configured);
        if (pinModalSubtitle) {
            pinModalSubtitle.textContent = configured
                ? 'Enter the 6–8 digit supervisor PIN to unlock controls for 15 minutes.'
                : 'State-changing controls are disabled until a supervisor PIN is configured on the device.';
        }
        if (!configured) {
            setPinModalMsg(
                customMsg || authState.message || 'Supervisor PIN not configured — run python app.py --set-pin',
                false
            );
        } else if (customMsg) {
            setPinModalMsg(customMsg, true);
        } else if (authState.locked_out && authState.lockout_remaining_s > 0) {
            setPinModalMsg(`Too many failed attempts. Try again in ${authState.lockout_remaining_s}s.`, true);
        } else {
            setPinModalMsg('', false);
        }
        pinModal.classList.remove('hidden');
        if (configured && pinModalInput) {
            pinModalInput.value = '';
            setTimeout(() => pinModalInput.focus(), 30);
        }
    }

    function closePinModal() {
        if (pinModal) pinModal.classList.add('hidden');
        if (pinModalInput) pinModalInput.value = '';
        setPinModalMsg('', false);
    }

    function syncAuthUI(nextAuth) {
        if (nextAuth && typeof nextAuth === 'object') {
            authState = { ...authState, ...nextAuth };
        }
        const configured = authState.pin_configured !== false;
        const unlocked = Boolean(configured && authState.unlocked);

        if (btnAuthToggle) {
            btnAuthToggle.classList.toggle('auth-unlocked', unlocked);
            btnAuthToggle.classList.toggle('auth-unconfigured', !configured);
            if (!configured) {
                btnAuthToggle.textContent = 'No PIN';
                btnAuthToggle.title = authState.message || 'Supervisor PIN not configured — run python app.py --set-pin';
            } else if (unlocked) {
                const mins = Math.max(1, Math.ceil((authState.expires_in_s || 0) / 60));
                btnAuthToggle.textContent = 'Unlocked';
                btnAuthToggle.title = `Supervisor unlocked (~${mins}m left) — click to lock`;
            } else {
                btnAuthToggle.textContent = 'Locked';
                btnAuthToggle.title = 'Controls locked — click to enter supervisor PIN';
            }
        }

        document.querySelectorAll(PROTECTED_SELECTOR).forEach((el) => {
            el.classList.toggle('auth-locked-control', !unlocked);
            el.setAttribute('aria-disabled', unlocked ? 'false' : 'true');
        });
    }

    async function protectedFetch(url, options = {}) {
        const headers = Object.assign(
            { 'X-Requested-With': 'VisionHMI' },
            options.headers || {}
        );
        const res = await fetch(url, { ...options, headers });
        if (res.status === 401 || res.status === 403) {
            try {
                const payload = await res.clone().json();
                if (payload && payload.code === 'PIN_NOT_CONFIGURED') {
                    syncAuthUI({ pin_configured: false, unlocked: false, message: payload.error });
                    openPinModal(payload.error);
                } else if (payload && payload.code === 'LOCKED') {
                    syncAuthUI({ unlocked: false, expires_in_s: 0 });
                    openPinModal('Session locked. Enter supervisor PIN to continue.');
                }
            } catch (_) {
                syncAuthUI({ unlocked: false });
                openPinModal('Supervisor unlock required.');
            }
        }
        return res;
    }

    // Intercept taps/drags/changes on visually locked controls -> prompt PIN instead of firing 401s
    ['pointerdown', 'mousedown', 'click', 'change', 'input'].forEach((evtName) => {
        document.addEventListener(evtName, (e) => {
            const target = e.target && e.target.closest ? e.target.closest(PROTECTED_SELECTOR) : null;
            if (!target || !target.classList.contains('auth-locked-control')) return;
            e.preventDefault();
            e.stopImmediatePropagation();
            if (evtName === 'click' || evtName === 'pointerdown') {
                openPinModal();
            }
        }, true);
    });

    async function submitSupervisorPin() {
        if (!pinModalInput) return;
        const pin = pinModalInput.value.trim();
        if (!/^\d{6,8}$/.test(pin)) {
            setPinModalMsg('PIN must be 6 to 8 numeric digits.', true);
            return;
        }
        if (btnPinSubmit) btnPinSubmit.disabled = true;
        try {
            const res = await fetch('/api/auth/unlock', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-Requested-With': 'VisionHMI'
                },
                body: JSON.stringify({ pin })
            });
            const d = await res.json().catch(() => ({}));
            if (res.ok && d.ok) {
                if (d.auth) syncAuthUI(d.auth);
                closePinModal();
                fetchStatus();
            } else {
                if (d.code === 'PIN_NOT_CONFIGURED') {
                    syncAuthUI({ pin_configured: false, unlocked: false, message: d.error });
                    openPinModal(d.error);
                } else {
                    setPinModalMsg(d.error || 'Incorrect supervisor PIN.', true);
                    if (pinModalInput) {
                        pinModalInput.value = '';
                        pinModalInput.focus();
                    }
                }
            }
        } catch (err) {
            setPinModalMsg(`Unlock request failed: ${err.message}`, true);
        } finally {
            if (btnPinSubmit) btnPinSubmit.disabled = false;
        }
    }

    async function lockSupervisorSession() {
        try {
            const res = await fetch('/api/auth/lock', {
                method: 'POST',
                headers: { 'X-Requested-With': 'VisionHMI' }
            });
            const d = await res.json().catch(() => ({}));
            if (d.auth) syncAuthUI(d.auth);
            else syncAuthUI({ unlocked: false, expires_in_s: 0 });
        } catch (err) {
            console.error('Error locking supervisor session:', err);
        }
    }

    if (btnAuthToggle) {
        btnAuthToggle.addEventListener('click', () => {
            if (authState.pin_configured && authState.unlocked) {
                lockSupervisorSession();
            } else {
                openPinModal();
            }
        });
    }
    if (btnPinSubmit) btnPinSubmit.addEventListener('click', submitSupervisorPin);
    if (btnPinCancel) btnPinCancel.addEventListener('click', closePinModal);
    if (btnPinModalClose) btnPinModalClose.addEventListener('click', closePinModal);
    if (pinModal) {
        pinModal.addEventListener('click', (e) => {
            if (e.target === pinModal) closePinModal();
        });
    }
    if (pinModalInput) {
        pinModalInput.addEventListener('keydown', (e) => {
            if (e.key === 'Enter') {
                e.preventDefault();
                submitSupervisorPin();
            } else if (e.key === 'Escape') {
                closePinModal();
            }
        });
    }

    // Typed RESET confirmation modal
    function openResetConfirmModal() {
        if (!resetConfirmModal) return;
        if (!authState.pin_configured || !authState.unlocked) {
            openPinModal();
            return;
        }
        if (resetConfirmInput) resetConfirmInput.value = '';
        if (btnConfirmResetAll) btnConfirmResetAll.disabled = true;
        resetConfirmModal.classList.remove('hidden');
        if (resetConfirmInput) setTimeout(() => resetConfirmInput.focus(), 30);
    }

    function closeResetConfirmModal() {
        if (resetConfirmModal) resetConfirmModal.classList.add('hidden');
        if (resetConfirmInput) resetConfirmInput.value = '';
        if (btnConfirmResetAll) btnConfirmResetAll.disabled = true;
    }

    if (resetConfirmInput && btnConfirmResetAll) {
        resetConfirmInput.addEventListener('input', () => {
            btnConfirmResetAll.disabled = resetConfirmInput.value.trim() !== 'RESET';
        });
        resetConfirmInput.addEventListener('keydown', (e) => {
            if (e.key === 'Enter' && !btnConfirmResetAll.disabled) {
                e.preventDefault();
                btnConfirmResetAll.click();
            } else if (e.key === 'Escape') {
                closeResetConfirmModal();
            }
        });
    }
    if (btnCancelResetAll) btnCancelResetAll.addEventListener('click', closeResetConfirmModal);
    if (btnResetModalClose) btnResetModalClose.addEventListener('click', closeResetConfirmModal);
    if (resetConfirmModal) {
        resetConfirmModal.addEventListener('click', (e) => {
            if (e.target === resetConfirmModal) closeResetConfirmModal();
        });
    }
    if (btnConfirmResetAll) {
        btnConfirmResetAll.addEventListener('click', async () => {
            if (!resetConfirmInput || resetConfirmInput.value.trim() !== 'RESET') return;
            closeResetConfirmModal();
            const res = await protectedFetch('/api/shift/reset_all', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({})
            });
            if (res.ok) {
                fetchStatus();
                fetchShiftHistory();
            }
        });
    }

    // Apply initial locked state before first status arrives
    syncAuthUI(authState);

    // Industrial Clock
    function updateClock() {
        if (!clockEl) return;
        const now = new Date();
        clockEl.textContent = now.toLocaleTimeString([], { hour12: false });
    }
    setInterval(updateClock, 1000);
    updateClock();

    const COLOR_HEX_MAP = {
        'RED': '#ef4444',
        'ORANGE': '#f97316',
        'YELLOW': '#eab308',
        'GREEN': '#22c55e',
        'CYAN': '#06b6d4',
        'BLUE': '#3b82f6',
        'PURPLE': '#a855f7',
        'PINK': '#ec4899',
        'BROWN': '#854d0e',
        'BLACK': '#1e293b',
        'WHITE': '#f8fafc',
        'GRAY': '#94a3b8'
    };

    let consecutiveStatusFailures = 0;

    async function fetchStatus() {
        try {
            const res = await fetch('/api/status', { cache: 'no-store' });
            if (!res.ok) {
                consecutiveStatusFailures += 1;
                return;
            }
            const data = await res.json();
            if (consecutiveStatusFailures >= 2) {
                // Server or Wi-Fi just recovered: reconnect MJPEG streams so frozen frames unstick
                refreshActiveStreams();
            }
            consecutiveStatusFailures = 0;
            updateUI(data);
        } catch (err) {
            consecutiveStatusFailures += 1;
            console.error('Error fetching telemetry:', err);
        }
    }

    function updateUI(data) {
        dismissBootSplash();

        if (data.auth) {
            syncAuthUI(data.auth);
        }

        // 1. Options Tab Diagnostics (FPS, Exposure & Camera Stream Health)
        if (telemetryFps) telemetryFps.textContent = `${(data.fps || 0.0).toFixed(1)} FPS`;
        if (telemetryExp) telemetryExp.textContent = `Exp: ${(data.exposure_ms || 5.0).toFixed(1)} ms`;
        if (telemetryStreamStats && data.camera_stream) {
            const cs = data.camera_stream;
            const streamFps = (cs.measured_fps && cs.measured_fps > 0)
                ? Number(cs.measured_fps)
                : Number(cs.configured_fps || 0);
            const incPerMin = Number(cs.incomplete_per_min || 0).toFixed(1);
            const qDrops = Number(cs.frames_dropped_queue_full || 0);
            telemetryStreamStats.textContent = `Stream: ${streamFps.toFixed(1)} fps \u00b7 incomplete ${incPerMin}/min \u00b7 queue drops ${qDrops}`;
        }

        // 3. Active Shift Summary (SQLite WAL)
        if (data.active_shift) {
            const sh = data.active_shift;
            const lowConf = Number(sh.low_confidence_crates || 0);
            if (activeShiftMeta && sh.shift_code) {
                const autoReset = data.auto_shift_reset && data.auto_shift_reset.enabled
                    ? ` | Daily Reset: ${data.auto_shift_reset.time}`
                    : '';
                activeShiftMeta.textContent = `Active Shift: ${sh.shift_code} | Started ${(sh.started_at || '').replace('T', ' ')} | Low Conf: ${lowConf}${autoReset}`;
            }
            if (shiftTotalCrates) shiftTotalCrates.textContent = (sh.total_crates || 0).toLocaleString();
            if (shiftTotalPouches) shiftTotalPouches.textContent = (sh.total_pouches || 0).toLocaleString();
            if (shiftGreenPouches) shiftGreenPouches.textContent = (sh.pouch_green || 0).toLocaleString();
            if (shiftOrangePouches) shiftOrangePouches.textContent = (sh.pouch_orange || 0).toLocaleString();
            if (shiftPurplePouches) shiftPurplePouches.textContent = (sh.pouch_purple || 0).toLocaleString();
            if (shiftLowConfCrates) shiftLowConfCrates.textContent = lowConf.toLocaleString();
        }

        // 4. Audit Verdict, DB Write Health & Counters
        if (crateAuditBadge && data.last_audit_status) {
            crateAuditBadge.textContent = data.last_audit_status;
            crateAuditBadge.className = `kpi-value ${data.last_audit_class || 'badge-neutral'}`;
        }
        if (dbWriteErrorBadge) {
            const dbh = data.db_health || {};
            const hasDbErr = Boolean(dbh.db_write_error);
            dbWriteErrorBadge.classList.toggle('hidden', !hasDbErr);
            if (hasDbErr) {
                const pending = Number(dbh.pending_count || 0);
                dbWriteErrorBadge.textContent = pending > 0
                    ? `DB WRITE ERROR · ${pending} QUEUED`
                    : 'DB WRITE ERROR';
                dbWriteErrorBadge.title = dbh.last_error || 'SQLite write failed; retrying every 5s';
            }
        }

        const expectedPouches = Number(data.expected_pouches) || 22;
        if (expectedPouchesSelect && document.activeElement !== expectedPouchesSelect) {
            const valStr = String(expectedPouches);
            if (![...expectedPouchesSelect.options].some(o => o.value === valStr)) {
                const opt = document.createElement('option');
                opt.value = valStr;
                opt.textContent = `${expectedPouches} / crate`;
                expectedPouchesSelect.appendChild(opt);
            }
            expectedPouchesSelect.value = valStr;
        }

        const isPouchActive = data.detect_pouches !== false;
        if (cratePouchesCount) {
            if (!isPouchActive) {
                cratePouchesCount.textContent = 'PAUSED';
            } else if (data.current_crate_pouches === null || data.current_crate_pouches === undefined) {
                cratePouchesCount.textContent = '\u2014';
            } else {
                cratePouchesCount.textContent = `${data.current_crate_pouches} / ${expectedPouches}`;
            }
            cratePouchesCount.style.opacity = isPouchActive ? '1' : '0.45';
        }
        if (loosePouchesCount) {
            loosePouchesCount.textContent = isPouchActive ? (data.loose_pouches_in_view || 0).toLocaleString() : '0';
        }
        if (lowConfCratesCount) {
            const lowConfVal = data.low_confidence_crates !== undefined
                ? data.low_confidence_crates
                : (data.active_shift ? data.active_shift.low_confidence_crates : 0);
            lowConfCratesCount.textContent = (lowConfVal || 0).toLocaleString();
            lowConfCratesCount.style.color = (lowConfVal || 0) > 0 ? '#fbbf24' : '';
        }
        if (tripwireCrossedCount && data.total_counted_pouches !== undefined) {
            tripwireCrossedCount.textContent = (data.total_counted_pouches).toLocaleString();
            tripwireCrossedCount.style.opacity = isPouchActive ? '1' : '0.45';
        }

        const isCrateActive = data.detect_crates !== false;
        if (cratesInViewCount) {
            cratesInViewCount.textContent = isCrateActive ? (data.current_crates_count || 0) : 'PAUSED';
            cratesInViewCount.style.opacity = isCrateActive ? '1' : '0.45';
        }
        if (cratesCrossedCount && data.total_counted_crates !== undefined) {
            cratesCrossedCount.textContent = (data.total_counted_crates).toLocaleString();
            cratesCrossedCount.style.opacity = isCrateActive ? '1' : '0.45';
        }

        if (activeTracksCount && data.active_tracks_count !== undefined) {
            activeTracksCount.textContent = data.active_tracks_count;
        }

        // 5. Sync Detection & ROI Toggle Buttons (Plain Text, No Emojis)
        if (btnTogglePouches) {
            btnTogglePouches.classList.toggle('active', isPouchActive);
            btnTogglePouches.classList.toggle('inactive', !isPouchActive);
            const span = btnTogglePouches.querySelector('span');
            if (span) span.textContent = isPouchActive ? 'Pouches: ON' : 'Pouches: OFF';
        }
        if (btnQuickTogglePouches) {
            btnQuickTogglePouches.classList.toggle('active', isPouchActive);
            btnQuickTogglePouches.classList.toggle('inactive', !isPouchActive);
            btnQuickTogglePouches.textContent = isPouchActive ? 'Pouches: ON' : 'Pouches: OFF';
        }

        if (btnToggleCrates) {
            btnToggleCrates.classList.toggle('active', isCrateActive);
            btnToggleCrates.classList.toggle('inactive', !isCrateActive);
            const span = btnToggleCrates.querySelector('span');
            if (span) span.textContent = isCrateActive ? 'Crates: ON' : 'Crates: OFF';
        }
        if (btnQuickToggleCrates) {
            btnQuickToggleCrates.classList.toggle('active', isCrateActive);
            btnQuickToggleCrates.classList.toggle('inactive', !isCrateActive);
            btnQuickToggleCrates.textContent = isCrateActive ? 'Crates: ON' : 'Crates: OFF';
        }

        if (btnToggleRoi && data.roi_enabled !== undefined) {
            btnToggleRoi.classList.toggle('active', data.roi_enabled);
            const span = btnToggleRoi.querySelector('span');
            if (span) span.textContent = data.roi_enabled ? 'Conveyor ROI: ON' : 'Conveyor ROI: OFF';
        }

        if (data.camera_rotation !== undefined) {
            const rot = Number(data.camera_rotation) || 0;
            if (btnRotateView) {
                btnRotateView.textContent = `Rotate: ${rot}°`;
                btnRotateView.classList.toggle('active', rot !== 0);
            }
            if (btnRotateOptions) {
                btnRotateOptions.classList.toggle('active', rot !== 0);
                const span = btnRotateOptions.querySelector('span');
                if (span) span.textContent = `Rotate: ${rot}°`;
            }
        }

        // 6. Sync Calibration & Colour Correction Sliders
        if (!isInteracting) {
            if (exposureRange && exposureVal && data.exposure_ms !== undefined) {
                exposureRange.value = data.exposure_ms;
                exposureVal.textContent = Math.round(data.exposure_ms);
            }
            const lens = data.lens_settings || {};
            const fmtSigned = (v) => (v > 0 ? `+${Math.round(v)}` : `${Math.round(v)}`);
            if (brightnessRange && brightnessVal && lens.brightness !== undefined) {
                brightnessRange.value = lens.brightness;
                brightnessVal.textContent = fmtSigned(lens.brightness);
            }
            if (contrastRange && contrastVal && lens.contrast !== undefined) {
                contrastRange.value = lens.contrast;
                contrastVal.textContent = Number(lens.contrast).toFixed(2);
            }
            if (gammaRange && gammaVal && lens.gamma !== undefined) {
                gammaRange.value = lens.gamma;
                gammaVal.textContent = Number(lens.gamma).toFixed(2);
            }
            if (saturationRange && saturationVal && lens.saturation !== undefined) {
                saturationRange.value = lens.saturation;
                saturationVal.textContent = Number(lens.saturation).toFixed(2);
            }
            if (tempRange && tempVal && lens.temperature !== undefined) {
                tempRange.value = lens.temperature;
                tempVal.textContent = fmtSigned(lens.temperature);
            }
            if (tintRange && tintVal && lens.tint !== undefined) {
                tintRange.value = lens.tint;
                tintVal.textContent = fmtSigned(lens.tint);
            }
            if (hueRange && hueVal && lens.hue_shift !== undefined) {
                hueRange.value = lens.hue_shift;
                hueVal.textContent = fmtSigned(lens.hue_shift);
            }
            if (redGainRange && redGainVal && lens.red_gain !== undefined) {
                redGainRange.value = lens.red_gain;
                redGainVal.textContent = Number(lens.red_gain).toFixed(2);
            }
            if (greenGainRange && greenGainVal && lens.green_gain !== undefined) {
                greenGainRange.value = lens.green_gain;
                greenGainVal.textContent = Number(lens.green_gain).toFixed(2);
            }
            if (blueGainRange && blueGainVal && lens.blue_gain !== undefined) {
                blueGainRange.value = lens.blue_gain;
                blueGainVal.textContent = Number(lens.blue_gain).toFixed(2);
            }
            if (confRange && confVal && data.confidence_cutoff !== undefined) {
                const confPct = Math.round(Number(data.confidence_cutoff) * 100);
                confRange.value = confPct;
                confVal.textContent = String(confPct);
            }
        }

        // 6b. Sync White Balance Mode Badge, Effective Gains, Disabled Sliders & Drift Alert
        if (data.wb) {
            syncWbUI(data.wb);
        }

        // 7. Live Pouch Colour Check (mean Hue/Sat per detected pouch class)
        const objects = data.detected_objects || [];
        if (totalObjectsBadge) {
            totalObjectsBadge.textContent = `${objects.length} Object${objects.length === 1 ? '' : 's'}`;
        }

        if (pouchColorCheckRow) {
            const pcc = data.pouch_color_check || {};
            const keys = Object.keys(pcc);
            if (keys.length === 0) {
                pouchColorCheckRow.innerHTML = '<span class="empty-state">Colour Check: awaiting green / orange / purple pouches...</span>';
            } else {
                const labelMap = {
                    pouch_green: { name: 'GREEN', hex: '#2ce6c8' },
                    pouch_orange: { name: 'ORANGE', hex: '#fb923c' },
                    pouch_purple: { name: 'PURPLE', hex: '#d946ef' },
                };
                pouchColorCheckRow.innerHTML = keys.map((k) => {
                    const m = pcc[k];
                    const meta = labelMap[k] || { name: k.toUpperCase(), hex: '#94a3b8' };
                    const flagClass = m.all_in_band ? '' : ' out-of-band';
                    const statusTxt = m.all_in_band ? 'OK' : 'CHECK HUE';
                    return `
                        <div class="color-check-pill${flagClass}" style="border-left: 3px solid ${meta.hex};">
                            <strong>${meta.name}</strong>
                            <span>x${m.count}</span>
                            <span>${m.avg_conf}%</span>
                            <span>H:${m.mean_h} S:${m.mean_s}</span>
                            <span>${statusTxt}</span>
                        </div>
                    `;
                }).join('');
            }
        }

        // 8. Active Color Mix
        if (colorPaletteGrid) {
            const colorDist = data.color_distribution || {};
            const colorEntries = Object.entries(colorDist);
            if (colorEntries.length === 0) {
                colorPaletteGrid.innerHTML = '<span class="empty-palette">Awaiting detections...</span>';
            } else {
                colorPaletteGrid.innerHTML = colorEntries.map(([colName, count]) => {
                    const hex = COLOR_HEX_MAP[colName] || '#64748b';
                    return `
                        <div class="palette-chip">
                            <span class="palette-swatch" style="background: ${hex}; box-shadow: 0 0 8px ${hex}88;"></span>
                            <span class="palette-label">${colName}</span>
                            <span class="palette-count">${count}</span>
                        </div>
                    `;
                }).join('');
            }
        }
    }

    // =========================================================================
    // CALIBRATION & LIVE COLOUR CORRECTION CONTROLS
    // =========================================================================
    let lensThrottleTimer = null;
    let pendingLensPatch = {};

    async function updateLensSettings(patch) {
        try {
            await protectedFetch('/api/set_lens', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(patch)
            });
        } catch (e) {
            console.error('Error updating lens settings:', e);
        }
    }

    function queueLiveLensUpdate(patch) {
        Object.assign(pendingLensPatch, patch);
        if (!lensThrottleTimer) {
            lensThrottleTimer = setTimeout(async () => {
                const toSend = { ...pendingLensPatch };
                pendingLensPatch = {};
                lensThrottleTimer = null;
                await updateLensSettings(toSend);
            }, 90);
        }
    }

    function bindLensSlider(rangeEl, valEl, key, formatFn) {
        if (!rangeEl || !valEl) return;
        rangeEl.addEventListener('input', (e) => {
            isInteracting = true;
            const num = parseFloat(e.target.value);
            valEl.textContent = formatFn(num);
            queueLiveLensUpdate({ [key]: num });
        });
        rangeEl.addEventListener('change', async (e) => {
            isInteracting = false;
            const num = parseFloat(e.target.value);
            valEl.textContent = formatFn(num);
            await updateLensSettings({ [key]: num });
            fetchStatus();
        });
    }

    const fmtSignedInt = (v) => (v > 0 ? `+${Math.round(v)}` : `${Math.round(v)}`);
    const fmtDec2 = (v) => Number(v).toFixed(2);

    if (exposureRange && exposureVal) {
        exposureRange.addEventListener('input', (e) => {
            isInteracting = true;
            exposureVal.textContent = e.target.value;
        });
        exposureRange.addEventListener('change', async (e) => {
            isInteracting = false;
            await protectedFetch('/api/set_exposure', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ exposure_ms: parseFloat(e.target.value) })
            });
            fetchStatus();
        });
    }

    bindLensSlider(brightnessRange, brightnessVal, 'brightness', fmtSignedInt);
    bindLensSlider(contrastRange, contrastVal, 'contrast', fmtDec2);
    bindLensSlider(gammaRange, gammaVal, 'gamma', fmtDec2);
    bindLensSlider(saturationRange, saturationVal, 'saturation', fmtDec2);
    bindLensSlider(tempRange, tempVal, 'temperature', fmtSignedInt);
    bindLensSlider(tintRange, tintVal, 'tint', fmtSignedInt);
    bindLensSlider(hueRange, hueVal, 'hue_shift', fmtSignedInt);
    bindLensSlider(redGainRange, redGainVal, 'red_gain', fmtDec2);
    bindLensSlider(greenGainRange, greenGainVal, 'green_gain', fmtDec2);
    bindLensSlider(blueGainRange, blueGainVal, 'blue_gain', fmtDec2);

    if (confRange && confVal) {
        confRange.addEventListener('input', (e) => {
            isInteracting = true;
            confVal.textContent = e.target.value;
        });
        confRange.addEventListener('change', async (e) => {
            isInteracting = false;
            await protectedFetch('/api/set_confidence', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ confidence: parseFloat(e.target.value) / 100.0 })
            });
            fetchStatus();
        });
    }

    // =========================================================================
    // WHITE BALANCE MODES, REFERENCE CALIBRATION, PROFILES & DRIFT MONITOR
    // =========================================================================
    let currentWbState = null;
    let selectedCalibRoi = null; // normalized [x1, y1, x2, y2]

    function getPreviewImageBox() {
        if (!optionsPreviewWrap || !optionsVideoPreview) return null;
        const wrapRect = optionsPreviewWrap.getBoundingClientRect();
        const nw = optionsVideoPreview.naturalWidth || 1280;
        const nh = optionsVideoPreview.naturalHeight || 960;
        const scale = Math.min(wrapRect.width / nw, wrapRect.height / nh);
        const dispW = nw * scale;
        const dispH = nh * scale;
        const offX = (wrapRect.width - dispW) / 2;
        const offY = (wrapRect.height - dispH) / 2;
        return { wrapRect, offX, offY, dispW, dispH };
    }

    function renderOverlayRect(overlayEl, roiNorm) {
        if (!overlayEl) return;
        if (!roiNorm || roiNorm.length !== 4) {
            overlayEl.classList.add('hidden');
            return;
        }
        const box = getPreviewImageBox();
        if (!box || box.dispW <= 0 || box.dispH <= 0) return;
        const [x1, y1, x2, y2] = roiNorm;
        overlayEl.style.left = `${box.offX + x1 * box.dispW}px`;
        overlayEl.style.top = `${box.offY + y1 * box.dispH}px`;
        overlayEl.style.width = `${Math.max(4, (x2 - x1) * box.dispW)}px`;
        overlayEl.style.height = `${Math.max(4, (y2 - y1) * box.dispH)}px`;
        overlayEl.classList.remove('hidden');
    }

    function showWbResult(msg, isError = false) {
        if (!wbCalibResult) return;
        wbCalibResult.textContent = msg;
        wbCalibResult.classList.remove('hidden', 'is-error', 'is-ok');
        wbCalibResult.classList.add(isError ? 'is-error' : 'is-ok');
    }

    function syncWbUI(wb) {
        currentWbState = wb;
        const mode = wb.mode || 'LOCKED';
        const driftAlert = wb.drift_enabled && wb.drift_status && wb.drift_status.drifted;

        if (wbModeBadge) {
            let txt = wb.badge_text || 'WB: NOT CALIBRATED';
            if (driftAlert) {
                txt = `${txt} · DRIFT ${wb.drift_status.max_deviation_pct}%`;
            }
            wbModeBadge.textContent = txt;
            wbModeBadge.className = `wb-badge wb-${driftAlert ? 'warn' : (wb.badge_level || 'uncalibrated')} font-mono`;
        }

        if (wbEffectiveGains && Array.isArray(wb.effective_gains)) {
            const [r, g, b] = wb.effective_gains;
            wbEffectiveGains.textContent = `Gains: ${Number(r).toFixed(2)} / ${Number(g).toFixed(2)} / ${Number(b).toFixed(2)}`;
        }

        if (btnWbModeLocked) btnWbModeLocked.classList.toggle('wb-mode-active', mode === 'LOCKED');
        if (btnWbModeManual) btnWbModeManual.classList.toggle('wb-mode-active', mode === 'MANUAL');
        if (btnWbModeAuto) btnWbModeAuto.classList.toggle('wb-mode-active', mode === 'AUTO');

        if (btnWbLockCurrent && !btnWbLockCurrent.disabled) {
            if (mode === 'AUTO') {
                btnWbLockCurrent.textContent = 'Lock Auto WB';
            } else if (mode === 'MANUAL') {
                btnWbLockCurrent.textContent = 'Lock Manual';
            } else {
                btnWbLockCurrent.textContent = 'Auto & Lock';
            }
        }

        // Amendment 5: disable Temperature/Tint/RGB sliders whenever mode is LOCKED (or AUTO)
        const allowManualSliders = mode === 'MANUAL';
        wbManualSliders.forEach(({ input, wrap }) => {
            if (input) input.disabled = !allowManualSliders;
            if (wrap) wrap.classList.toggle('slider-disabled', !allowManualSliders);
        });

        if (btnWbLegacyToggle) {
            btnWbLegacyToggle.textContent = wb.legacy_pipeline ? 'Pipeline: Legacy' : 'Pipeline: Linear';
        }

        if (btnWbDriftToggle) {
            const devTxt = driftAlert ? ` (${wb.drift_status.max_deviation_pct}%)` : '';
            btnWbDriftToggle.textContent = wb.drift_enabled ? `Drift: ON${devTxt}` : 'Drift: OFF';
        }

        if (wbDriftOverlay) {
            renderOverlayRect(wbDriftOverlay, wb.drift_enabled ? wb.drift_roi : null);
        }

        if (wbProfileSelect && !isInteracting) {
            const targetId = wb.active_profile ? String(wb.active_profile.id) : '';
            if (wbProfileSelect.value !== targetId && Array.from(wbProfileSelect.options).some(o => o.value === targetId)) {
                wbProfileSelect.value = targetId;
            }
        }
    }

    async function fetchWbProfiles() {
        try {
            const res = await fetch('/api/wb/state');
            if (!res.ok) return;
            const d = await res.json();
            populateWbProfiles(d.profiles || [], d.wb);
            if (d.wb) syncWbUI(d.wb);
        } catch (e) {
            console.error('Error fetching WB profiles:', e);
        }
    }

    function populateWbProfiles(profiles, wb) {
        if (!wbProfileSelect) return;
        const activeId = wb && wb.active_profile ? String(wb.active_profile.id) : '';
        wbProfileSelect.textContent = '';
        const defaultOpt = document.createElement('option');
        defaultOpt.value = '';
        defaultOpt.textContent = 'Uncalibrated (Neutral 1,1,1)';
        wbProfileSelect.appendChild(defaultOpt);
        profiles.forEach((p) => {
            const opt = document.createElement('option');
            opt.value = String(p.id);
            opt.textContent = `${p.name} (${Number(p.r_gain).toFixed(2)}/${Number(p.b_gain).toFixed(2)} @ ${Math.round(p.exposure_ms)}ms)`;
            wbProfileSelect.appendChild(opt);
        });
        wbProfileSelect.value = activeId;
    }

    // Interactive click-and-drag ROI selection on #optionsPreviewWrap
    if (optionsPreviewWrap) {
        let dragStart = null;

        const clientToNorm = (clientX, clientY) => {
            const box = getPreviewImageBox();
            if (!box || box.dispW <= 0 || box.dispH <= 0) return null;
            const nx = Math.max(0, Math.min(1, (clientX - box.wrapRect.left - box.offX) / box.dispW));
            const ny = Math.max(0, Math.min(1, (clientY - box.wrapRect.top - box.offY) / box.dispH));
            return [nx, ny];
        };

        optionsPreviewWrap.addEventListener('mousedown', (e) => {
            const pt = clientToNorm(e.clientX, e.clientY);
            if (!pt) return;
            dragStart = pt;
            selectedCalibRoi = [pt[0], pt[1], pt[0], pt[1]];
            renderOverlayRect(wbRoiOverlay, selectedCalibRoi);
        });

        window.addEventListener('mousemove', (e) => {
            if (!dragStart) return;
            const pt = clientToNorm(e.clientX, e.clientY);
            if (!pt) return;
            selectedCalibRoi = [
                Math.min(dragStart[0], pt[0]),
                Math.min(dragStart[1], pt[1]),
                Math.max(dragStart[0], pt[0]),
                Math.max(dragStart[1], pt[1]),
            ];
            renderOverlayRect(wbRoiOverlay, selectedCalibRoi);
        });

        window.addEventListener('mouseup', () => {
            if (!dragStart) return;
            const [x1, y1, x2, y2] = selectedCalibRoi || [0, 0, 0, 0];
            // Single click -> place default 12% x 12% calibration patch centered on click
            if ((x2 - x1) < 0.025 && (y2 - y1) < 0.025) {
                const cx = (x1 + x2) / 2;
                const cy = (y1 + y2) / 2;
                selectedCalibRoi = [
                    Math.max(0, cx - 0.06),
                    Math.max(0, cy - 0.06),
                    Math.min(1, cx + 0.06),
                    Math.min(1, cy + 0.06),
                ];
                renderOverlayRect(wbRoiOverlay, selectedCalibRoi);
            }
            dragStart = null;
        });

        window.addEventListener('resize', () => {
            if (selectedCalibRoi) renderOverlayRect(wbRoiOverlay, selectedCalibRoi);
            if (currentWbState && currentWbState.drift_enabled) {
                renderOverlayRect(wbDriftOverlay, currentWbState.drift_roi);
            }
        });
    }

    async function setWbMode(mode) {
        try {
            const res = await protectedFetch('/api/wb/mode', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ mode })
            });
            if (!res.ok) return;
            const d = await res.json();
            if (d.wb) syncWbUI(d.wb);
            fetchStatus();
        } catch (e) {
            console.error('Error setting WB mode:', e);
        }
    }

    if (btnWbModeLocked) btnWbModeLocked.addEventListener('click', () => setWbMode('LOCKED'));
    if (btnWbModeManual) btnWbModeManual.addEventListener('click', () => setWbMode('MANUAL'));
    if (btnWbModeAuto) btnWbModeAuto.addEventListener('click', () => setWbMode('AUTO'));

    if (wbProfileSelect) {
        wbProfileSelect.addEventListener('change', async (e) => {
            const val = e.target.value;
            const res = await protectedFetch('/api/wb/select_profile', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ profile_id: val ? parseInt(val, 10) : null })
            });
            if (!res.ok) return;
            const d = await res.json();
            if (d.wb) syncWbUI(d.wb);
            fetchStatus();
        });
    }

    if (btnWbCalibrate) {
        btnWbCalibrate.addEventListener('click', async () => {
            if (!selectedCalibRoi) {
                showWbResult('Click or drag a rectangle over a grey card / white paper on the preview first.', true);
                return;
            }
            const name = (wbProfileNameInput && wbProfileNameInput.value.trim()) || 'Line 1 - Dairy LED';
            btnWbCalibrate.disabled = true;
            btnWbCalibrate.textContent = 'Calibrating...';
            showWbResult('Sampling 15 raw frames in linear RGB...', false);
            try {
                const res = await protectedFetch('/api/wb/calibrate', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ roi: selectedCalibRoi, frames: 15, name, save: true, lock: true })
                });
                const d = await res.json();
                if (!res.ok || !d.ok) {
                    showWbResult(d.error || 'Calibration failed.', true);
                } else {
                    const before = d.before_rgb.join(', ');
                    const after = d.after_rgb.join(', ');
                    showWbResult(
                        `LOCKED "${name}" | Gains R:${d.r_gain.toFixed(2)} G:1.00 B:${d.b_gain.toFixed(2)} | ` +
                        `Patch RGB (${before}) -> (${after}) | Err: ${d.residual_error_8bit}/255 (${d.residual_error_pct}%)`,
                        false
                    );
                    if (d.profiles) populateWbProfiles(d.profiles, d.wb);
                    if (d.wb) syncWbUI(d.wb);
                    fetchStatus();
                }
            } catch (e) {
                showWbResult(`Calibration request failed: ${e.message}`, true);
            } finally {
                btnWbCalibrate.disabled = false;
                btnWbCalibrate.textContent = 'Calibrate WB';
            }
        });
    }

    if (btnWbLockCurrent) {
        btnWbLockCurrent.addEventListener('click', async () => {
            const mode = (currentWbState && currentWbState.mode) || 'LOCKED';
            const name = (wbProfileNameInput && wbProfileNameInput.value.trim()) || 'Line 1 - Auto Locked';
            btnWbLockCurrent.disabled = true;

            try {
                if (mode === 'LOCKED') {
                    // One-push Auto Assist -> settle 15 frames -> lock automatically into SQLite
                    btnWbLockCurrent.textContent = 'Auto Locking...';
                    showWbResult('Running Auto WB Assist (15 frames) and locking...', false);
                    const res = await protectedFetch('/api/wb/auto_lock', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ name, frames: 15 })
                    });
                    const d = await res.json();
                    if (!res.ok || !d.ok) {
                        showWbResult(d.error || 'Auto & Lock failed.', true);
                    } else {
                        showWbResult(
                            `AUTO LOCKED "${d.profile.name}" (${d.frames_used} frames) | ` +
                            `Gains R:${Number(d.r_gain).toFixed(2)} G:1.00 B:${Number(d.b_gain).toFixed(2)}`,
                            false
                        );
                        if (d.profiles) populateWbProfiles(d.profiles, d.wb);
                        if (d.wb) syncWbUI(d.wb);
                        fetchStatus();
                    }
                } else {
                    // Freeze live AUTO (or MANUAL) gains immediately into a LOCKED SQLite profile
                    btnWbLockCurrent.textContent = 'Locking...';
                    const res = await protectedFetch('/api/wb/lock_current', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ name })
                    });
                    const d = await res.json();
                    if (res.ok && d.ok && d.profile) {
                        showWbResult(
                            `LOCKED "${d.profile.name}" | ` +
                            `Gains R:${Number(d.profile.r_gain).toFixed(2)} G:1.00 B:${Number(d.profile.b_gain).toFixed(2)}`,
                            false
                        );
                        if (d.profiles) populateWbProfiles(d.profiles, d.wb);
                        if (d.wb) syncWbUI(d.wb);
                        fetchStatus();
                    } else if (!res.ok) {
                        showWbResult(d.error || 'Lock WB failed.', true);
                    }
                }
            } catch (e) {
                showWbResult(`Lock WB failed: ${e.message}`, true);
            } finally {
                btnWbLockCurrent.disabled = false;
                if (currentWbState) syncWbUI(currentWbState);
            }
        });
    }

    if (btnWbDeleteProfile) {
        btnWbDeleteProfile.addEventListener('click', async () => {
            if (!wbProfileSelect || !wbProfileSelect.value) return;
            const pid = parseInt(wbProfileSelect.value, 10);
            if (!confirm('Delete the selected saved WB calibration profile?')) return;
            const res = await protectedFetch(`/api/wb/profiles/${pid}`, { method: 'DELETE' });
            if (!res.ok) return;
            const d = await res.json();
            if (d.profiles) populateWbProfiles(d.profiles, d.wb);
            if (d.wb) syncWbUI(d.wb);
            fetchStatus();
        });
    }

    if (btnWbLegacyToggle) {
        btnWbLegacyToggle.addEventListener('click', async () => {
            const nextLegacy = !(currentWbState && currentWbState.legacy_pipeline);
            const res = await protectedFetch('/api/wb/config', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ legacy_pipeline: nextLegacy })
            });
            if (!res.ok) return;
            const d = await res.json();
            if (d.wb) syncWbUI(d.wb);
            fetchStatus();
        });
    }

    if (btnWbSetAutoRoi) {
        btnWbSetAutoRoi.addEventListener('click', async () => {
            const roiToSet = selectedCalibRoi || null;
            const res = await protectedFetch('/api/wb/config', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ auto_roi: roiToSet })
            });
            if (!res.ok) return;
            const d = await res.json();
            if (d.wb) syncWbUI(d.wb);
            showWbResult(
                roiToSet ? 'Saved drawn rectangle as AUTO assist background-only belt ROI.' : 'Cleared AUTO assist belt ROI (using full frame).',
                false
            );
        });
    }

    if (btnWbDriftToggle) {
        btnWbDriftToggle.addEventListener('click', async () => {
            const currentlyOn = Boolean(currentWbState && currentWbState.drift_enabled);
            if (!currentlyOn) {
                const roi = selectedCalibRoi || (currentWbState && currentWbState.drift_roi);
                if (!roi) {
                    showWbResult('Draw a rectangle over a fixed reference grey tile first to enable Drift Monitor.', true);
                    return;
                }
                const res = await protectedFetch('/api/wb/config', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ drift_enabled: true, drift_roi: roi })
                });
                if (!res.ok) return;
                const d = await res.json();
                if (d.wb) syncWbUI(d.wb);
                showWbResult('Reference-tile Drift Monitor enabled (warn-only in LOCKED mode; never auto-adjusts).', false);
            } else {
                const res = await protectedFetch('/api/wb/config', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ drift_enabled: false })
                });
                if (!res.ok) return;
                const d = await res.json();
                if (d.wb) syncWbUI(d.wb);
                showWbResult('Reference-tile Drift Monitor disabled.', false);
            }
        });
    }

    async function applyColorPreset(presetKey) {
        const res = await protectedFetch('/api/wb/preset', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ preset: presetKey })
        });
        if (!res.ok) return;
        const d = await res.json();
        if (d.wb) syncWbUI(d.wb);
        fetchStatus();
    }

    if (expectedPouchesSelect) {
        expectedPouchesSelect.addEventListener('change', async () => {
            const val = parseInt(expectedPouchesSelect.value, 10);
            if (!Number.isFinite(val)) return;
            const res = await protectedFetch('/api/set_expected_pouches', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ expected_pouches: val })
            });
            if (!res.ok) {
                fetchStatus();
                return;
            }
            fetchStatus();
        });
    }

    if (btnPresetDairy) btnPresetDairy.addEventListener('click', () => applyColorPreset('dairy'));
    if (btnPresetNeutral) btnPresetNeutral.addEventListener('click', () => applyColorPreset('neutral'));
    if (btnPresetWarm) btnPresetWarm.addEventListener('click', () => applyColorPreset('warm'));
    if (btnPresetCool) btnPresetCool.addEventListener('click', () => applyColorPreset('cool'));

    if (btnResetLens) {
        btnResetLens.addEventListener('click', async () => {
            // Amendment 5: Reset exposure & tone sliders only — NEVER delete saved WB profiles!
            if (exposureRange && exposureVal) { exposureRange.value = 5; exposureVal.textContent = '5'; }
            if (confRange && confVal) { confRange.value = 25; confVal.textContent = '25'; }

            const r1 = await protectedFetch('/api/set_exposure', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ exposure_ms: 5.0 })
            });
            if (!r1.ok) return;
            await updateLensSettings({
                brightness: 3,
                contrast: 1.00,
                gamma: 1.17,
                saturation: 1.15,
                hue_shift: 0,
                temperature: 0,
                tint: 0,
                red_gain: 1.0,
                green_gain: 1.0,
                blue_gain: 1.0
            });
            await protectedFetch('/api/set_confidence', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ confidence: 0.25 })
            });
            fetchStatus();
        });
    }

    fetchWbProfiles();

    // Detection Toggles
    async function toggleDetection(target) {
        try {
            await protectedFetch('/api/toggle_detection', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ target })
            });
            fetchStatus();
        } catch (e) {
            console.error(`Error toggling ${target} detection:`, e);
        }
    }

    if (btnTogglePouches) btnTogglePouches.addEventListener('click', () => toggleDetection('pouch'));
    if (btnQuickTogglePouches) btnQuickTogglePouches.addEventListener('click', () => toggleDetection('pouch'));
    if (btnToggleCrates) btnToggleCrates.addEventListener('click', () => toggleDetection('crate'));
    if (btnQuickToggleCrates) btnQuickToggleCrates.addEventListener('click', () => toggleDetection('crate'));

    if (btnToggleRoi) {
        btnToggleRoi.addEventListener('click', async () => {
            await protectedFetch('/api/toggle_roi', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({})
            });
            fetchStatus();
        });
    }

    async function cycleCameraOrientation() {
        try {
            await protectedFetch('/api/set_rotation', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ step: 90 })
            });
            fetchStatus();
        } catch (e) {
            console.error('Error rotating camera view:', e);
        }
    }

    if (btnRotateView) btnRotateView.addEventListener('click', cycleCameraOrientation);
    if (btnRotateOptions) btnRotateOptions.addEventListener('click', cycleCameraOrientation);

    // Shift Actions
    if (btnResetTripwire) {
        btnResetTripwire.addEventListener('click', async () => {
            if (!confirm('Archive current shift into SQLite history and start a new shift?')) {
                return;
            }
            const res = await protectedFetch('/api/shift/new', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({})
            });
            if (res.ok) {
                fetchStatus();
                fetchShiftHistory();
            }
        });
    }

    function handleResetAll() {
        openResetConfirmModal();
    }

    if (btnResetAll) btnResetAll.addEventListener('click', handleResetAll);
    if (btnResetAllOptions) btnResetAllOptions.addEventListener('click', handleResetAll);

    function triggerFileDownload(url) {
        lastDownloadAt = performance.now();
        const a = document.createElement('a');
        a.href = url;
        a.setAttribute('download', '');
        document.body.appendChild(a);
        a.click();
        document.body.removeChild(a);
    }

    if (btnExportPdf) {
        btnExportPdf.addEventListener('click', () => {
            triggerFileDownload(`/api/shift/export.pdf?t=${Date.now()}`);
        });
    }

    if (btnExportCsv) {
        btnExportCsv.addEventListener('click', () => {
            triggerFileDownload(`/api/shift/export.csv?t=${Date.now()}`);
        });
    }

    async function fetchShiftHistory() {
        if (!shiftHistoryBody) return;
        try {
            const res = await fetch('/api/shift/summary');
            if (!res.ok) return;
            const d = await res.json();
            const shifts = d.recent_shifts || [];
            if (shifts.length === 0) {
                shiftHistoryBody.innerHTML = '<tr><td colspan="7" class="empty-state">No shifts logged yet.</td></tr>';
                return;
            }
            shiftHistoryBody.innerHTML = shifts.map(s => {
                const isActive = !s.ended_at;
                const endedLabel = isActive
                    ? '<span class="badge-pass" style="padding:2px 7px;font-size:0.68rem;">ACTIVE</span>'
                    : (s.ended_at || '').replace('T', ' ');
                return `
                    <tr>
                        <td class="font-mono">${s.shift_code}</td>
                        <td class="font-mono">${(s.started_at || '').replace('T', ' ')}</td>
                        <td class="font-mono">${endedLabel}</td>
                        <td class="font-mono text-orange">${(s.total_crates || 0).toLocaleString()}</td>
                        <td class="font-mono text-neon">${(s.total_pouches || 0).toLocaleString()}</td>
                        <td class="font-mono">${s.pouch_green || 0} / ${s.pouch_orange || 0} / ${s.pouch_purple || 0}</td>
                        <td class="report-links">
                            <a href="/api/shift/export.pdf?shift_id=${s.id}" class="btn-pdf-mini">PDF</a>
                            <a href="/api/shift/export.csv?shift_id=${s.id}" class="btn-csv-mini">CSV</a>
                        </td>
                    </tr>
                `;
            }).join('');
        } catch (err) {
            console.error('Error fetching shift history:', err);
        }
    }
    fetchShiftHistory();
    setInterval(fetchShiftHistory, 5000);

    // Resilient Video Stream Recovery (single-flight fallback + automatic MJPEG restore)
    let framePollInterval = null;
    let framePollInFlight = false;
    let mjpegRetryTimer = null;
    let liveReconnectTimer = null;
    let optionsReconnectTimer = null;

    function stopFramePollingFallback() {
        if (framePollInterval) {
            clearInterval(framePollInterval);
            framePollInterval = null;
        }
        framePollInFlight = false;
        if (mjpegRetryTimer) {
            clearTimeout(mjpegRetryTimer);
            mjpegRetryTimer = null;
        }
    }

    function reconnectLiveMjpeg() {
        if (!liveVideoFeed) return;
        stopFramePollingFallback();
        if (liveReconnectTimer) {
            clearTimeout(liveReconnectTimer);
            liveReconnectTimer = null;
        }
        liveVideoFeed.src = `/video_feed?t=${Date.now()}`;
    }

    function refreshActiveStreams() {
        reconnectLiveMjpeg();
        if (optionsVideoPreview && viewOptions && viewOptions.classList.contains('active')) {
            optionsVideoPreview.src = `/video_feed?preview=${Date.now()}`;
        }
    }

    function startFramePollingFallback() {
        if (framePollInterval || !liveVideoFeed) return;
        framePollInFlight = false;
        framePollInterval = setInterval(() => {
            if (framePollInFlight) return;
            framePollInFlight = true;
            const nextImg = new Image();
            nextImg.onload = () => {
                framePollInFlight = false;
                if (framePollInterval) liveVideoFeed.src = nextImg.src;
            };
            nextImg.onerror = () => {
                framePollInFlight = false;
            };
            nextImg.src = `/api/frame?t=${Date.now()}`;
        }, 250);
        // Periodically try switching back to native MJPEG instead of polling forever
        mjpegRetryTimer = setTimeout(() => {
            reconnectLiveMjpeg();
        }, 10000);
    }

    if (liveVideoFeed) {
        liveVideoFeed.onload = () => {
            if ((liveVideoFeed.getAttribute('src') || '').includes('/video_feed')) {
                stopFramePollingFallback();
            }
        };
        liveVideoFeed.onerror = () => {
            if (liveReconnectTimer) clearTimeout(liveReconnectTimer);
            liveReconnectTimer = setTimeout(() => {
                liveReconnectTimer = null;
                reconnectLiveMjpeg();
            }, 1500);
        };
        setTimeout(() => {
            if (!liveVideoFeed.naturalWidth || liveVideoFeed.naturalWidth === 0) {
                startFramePollingFallback();
            }
        }, 4000);
    }

    if (optionsVideoPreview) {
        optionsVideoPreview.onerror = () => {
            if (!viewOptions || !viewOptions.classList.contains('active')) return;
            if (optionsReconnectTimer) clearTimeout(optionsReconnectTimer);
            optionsReconnectTimer = setTimeout(() => {
                optionsReconnectTimer = null;
                if (viewOptions && viewOptions.classList.contains('active')) {
                    optionsVideoPreview.src = `/video_feed?preview=${Date.now()}`;
                }
            }, 1500);
        };
    }

    if (btnSnapshot) {
        btnSnapshot.addEventListener('click', () => {
            const a = document.createElement('a');
            a.href = `/api/frame?t=${Date.now()}`;
            a.download = `vision_capture_${Date.now()}.jpg`;
            document.body.appendChild(a);
            a.click();
            document.body.removeChild(a);
        });
    }

    if (btnFullscreen && liveVideoFeed) {
        btnFullscreen.addEventListener('click', () => {
            if (!document.fullscreenElement) {
                liveVideoFeed.requestFullscreen().catch(() => {});
            } else {
                document.exitFullscreen();
            }
        });
    }

    // Custom Date & Time Range Report Export (PDF & CSV)
    const exportStartInput = document.getElementById('exportStartInput');
    const exportEndInput = document.getElementById('exportEndInput');
    const btnExportRangePdf = document.getElementById('btnExportRangePdf');
    const btnExportRangeCsv = document.getElementById('btnExportRangeCsv');
    const rangeExportFeedback = document.getElementById('rangeExportFeedback');

    function toLocalDatetimeValue(dt) {
        const pad = (n) => String(n).padStart(2, '0');
        return `${dt.getFullYear()}-${pad(dt.getMonth() + 1)}-${pad(dt.getDate())}T${pad(dt.getHours())}:${pad(dt.getMinutes())}`;
    }

    if (exportStartInput && exportEndInput) {
        const now = new Date();
        const startOfDay = new Date(now.getFullYear(), now.getMonth(), now.getDate(), 0, 0);
        if (!exportStartInput.value) exportStartInput.value = toLocalDatetimeValue(startOfDay);
        if (!exportEndInput.value) exportEndInput.value = toLocalDatetimeValue(now);
    }

    function showRangeFeedback(msg) {
        if (!rangeExportFeedback) return;
        if (!msg) {
            rangeExportFeedback.textContent = '';
            rangeExportFeedback.classList.add('hidden');
            return;
        }
        rangeExportFeedback.textContent = msg;
        rangeExportFeedback.classList.remove('hidden');
    }

    function triggerRangeExport(format) {
        if (!exportStartInput || !exportEndInput) return;
        const startVal = (exportStartInput.value || '').trim();
        const endVal = (exportEndInput.value || '').trim();
        if (!startVal && !endVal) {
            showRangeFeedback('Select a start and/or end date & time.');
            return;
        }
        if (startVal && endVal && startVal > endVal) {
            showRangeFeedback('Start date/time must be before End date/time.');
            return;
        }
        showRangeFeedback('');
        const params = new URLSearchParams();
        if (startVal) params.set('start', startVal);
        if (endVal) params.set('end', endVal);
        const endpoint = format === 'pdf' ? '/api/shift/export.pdf' : '/api/shift/export.csv';
        lastDownloadAt = performance.now();
        window.location.href = `${endpoint}?${params.toString()}`;
    }

    if (btnExportRangePdf) btnExportRangePdf.addEventListener('click', () => triggerRangeExport('pdf'));
    if (btnExportRangeCsv) btnExportRangeCsv.addEventListener('click', () => triggerRangeExport('csv'));

    // Sequential Polling Loop
    let isFetching = false;
    async function pollTelemetryLoop() {
        if (!isFetching) {
            isFetching = true;
            try {
                await fetchStatus();
            } finally {
                isFetching = false;
            }
        }
        setTimeout(pollTelemetryLoop, 350);
    }
    pollTelemetryLoop();
});
