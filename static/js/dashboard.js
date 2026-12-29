/**
 * Vision - Industrial Conveyor HMI Controller
 * Developed by: Goose Industrial Solutions Pvt Ltd | Powered by MEXai
 */

document.addEventListener('DOMContentLoaded', () => {
    // =========================================================================
    // BOOT / REFRESH SPLASH SCREEN
    // =========================================================================
    const bootSplash = document.getElementById('bootSplash');
    const splashShownAt = performance.now();
    let splashDismissed = false;

    function dismissBootSplash() {
        if (!bootSplash || splashDismissed) return;
        splashDismissed = true;
        const elapsed = performance.now() - splashShownAt;
        const remaining = Math.max(0, 600 - elapsed);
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
        setTimeout(() => {
            bootSplash.classList.remove('instant');
            bootSplash.classList.add('hidden');
        }, 2500);
    }

    window.addEventListener('beforeunload', showBootSplashInstant);
    window.addEventListener('pageshow', (e) => {
        if (e.persisted && bootSplash) {
            splashDismissed = false;
            dismissBootSplash();
        }
    });
    setTimeout(dismissBootSplash, 1600);

    // =========================================================================
    // DOM REFERENCES
    // =========================================================================
    const btnNavMonitor = document.getElementById('btnNavMonitor');
    const btnNavOptions = document.getElementById('btnNavOptions');
    const viewMonitor = document.getElementById('viewMonitor');
    const viewOptions = document.getElementById('viewOptions');

    // Header & Critical Banner
    const dbErrorBanner = document.getElementById('dbErrorBanner');
    const dbErrorBannerText = document.getElementById('dbErrorBannerText');
    const systemStatusText = document.getElementById('systemStatusText');
    const clockEl = document.getElementById('clockDisplay');
    const btnAuthToggle = document.getElementById('btnAuthToggle');
    const authToggleLabel = document.getElementById('authToggleLabel');
    const lockShacklePath = document.getElementById('lockShacklePath');
    const unlockedControlsBar = document.getElementById('unlockedControlsBar');

    // Camera Feed & Overlay States
    const cameraStage = document.getElementById('cameraStage');
    const liveVideoFeed = document.getElementById('liveVideoFeed');
    const cameraOverlayState = document.getElementById('cameraOverlayState');
    const cameraOverlayCard = document.getElementById('cameraOverlayCard');
    const cameraOverlayTitle = document.getElementById('cameraOverlayTitle');
    const cameraOverlaySub = document.getElementById('cameraOverlaySub');
    const optionsVideoPreview = document.getElementById('optionsVideoPreview');

    // Live Monitor Cards
    const lastCrateCard = document.getElementById('lastCrateCard');
    const lastCrateNumber = document.getElementById('lastCrateNumber');
    const lastCrateHeadline = document.getElementById('lastCrateHeadline');
    const lastCrateDetail = document.getElementById('lastCrateDetail');
    const lastCrateBlocks = document.getElementById('lastCrateBlocks');
    const summaryStaleNotice = document.getElementById('summaryStaleNotice');

    const crateInViewSub = document.getElementById('crateInViewSub');
    const crateInViewValue = document.getElementById('crateInViewValue');

    const shiftCratesBig = document.getElementById('shiftCratesBig');
    const shiftPouchesBig = document.getElementById('shiftPouchesBig');
    const shiftAverageVal = document.getElementById('shiftAverageVal');

    const last20Sub = document.getElementById('last20Sub');
    const last20CratesStrip = document.getElementById('last20CratesStrip');

    // Bottom Row
    const loosePouchesCount = document.getElementById('loosePouchesCount');
    const lowConfCratesCount = document.getElementById('lowConfCratesCount');
    const wbStatusValue = document.getElementById('wbStatusValue');
    const btnFullscreen = document.getElementById('btnFullscreen');
    const btnExportCsv = document.getElementById('btnExportCsv');
    const btnExportPdf = document.getElementById('btnExportPdf');

    // Unlocked Live Controls & Options Controls
    const btnQuickTogglePouches = document.getElementById('btnQuickTogglePouches');
    const btnQuickToggleCrates = document.getElementById('btnQuickToggleCrates');
    const btnRotateView = document.getElementById('btnRotateView');
    const btnResetTripwire = document.getElementById('btnResetTripwire');
    const btnResetAll = document.getElementById('btnResetAll');

    // Options Tab Elements
    const telemetryFps = document.getElementById('telemetryFps');
    const telemetryExp = document.getElementById('telemetryExp');
    const telemetryStreamStats = document.getElementById('telemetryStreamStats');
    const expectedPouchesSelect = document.getElementById('expectedPouchesSelect');
    const btnToggleOverlayDetails = document.getElementById('btnToggleOverlayDetails');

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

    const wbManualSliders = [
        { input: tempRange, wrap: document.getElementById('wrapTempSlider') },
        { input: tintRange, wrap: document.getElementById('wrapTintSlider') },
        { input: redGainRange, wrap: document.getElementById('wrapRedSlider') },
        { input: greenGainRange, wrap: document.getElementById('wrapGreenSlider') },
        { input: blueGainRange, wrap: document.getElementById('wrapBlueSlider') },
    ];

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

    const btnPresetDairy = document.getElementById('btnPresetDairy');
    const btnPresetNeutral = document.getElementById('btnPresetNeutral');
    const btnPresetWarm = document.getElementById('btnPresetWarm');
    const btnPresetCool = document.getElementById('btnPresetCool');

    const btnTogglePouches = document.getElementById('btnTogglePouches');
    const btnToggleCrates = document.getElementById('btnToggleCrates');
    const btnToggleRoi = document.getElementById('btnToggleRoi');
    const btnRotateOptions = document.getElementById('btnRotateOptions');
    const btnSnapshot = document.getElementById('btnSnapshot');
    const btnResetLens = document.getElementById('btnResetLens');
    const btnResetAllOptions = document.getElementById('btnResetAllOptions');

    const activeShiftMeta = document.getElementById('activeShiftMeta');
    const shiftTotalCrates = document.getElementById('shiftTotalCrates');
    const shiftTotalPouches = document.getElementById('shiftTotalPouches');
    const shiftGreenPouches = document.getElementById('shiftGreenPouches');
    const shiftOrangePouches = document.getElementById('shiftOrangePouches');
    const shiftPurplePouches = document.getElementById('shiftPurplePouches');
    const shiftLowConfCrates = document.getElementById('shiftLowConfCrates');
    const shiftHistoryBody = document.getElementById('shiftHistoryBody');

    // Modals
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

    // =========================================================================
    // VIEW NAVIGATION
    // =========================================================================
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
            fetchShiftSummary();
        } else if (optionsVideoPreview && optionsVideoPreview.getAttribute('src')) {
            optionsVideoPreview.src = '';
            optionsVideoPreview.removeAttribute('src');
        }
    }

    if (btnNavMonitor) btnNavMonitor.addEventListener('click', () => switchView('monitor'));
    if (btnNavOptions) btnNavOptions.addEventListener('click', () => switchView('options'));

    // =========================================================================
    // CLOCK
    // =========================================================================
    function formatTimeHHMMSS(dt) {
        return dt.toLocaleTimeString([], { hour12: false, hour: '2-digit', minute: '2-digit', second: '2-digit' });
    }

    function updateClock() {
        if (!clockEl) return;
        clockEl.textContent = formatTimeHHMMSS(new Date());
    }
    setInterval(updateClock, 1000);
    updateClock();

    // =========================================================================
    // SUPERVISOR AUTH & PROTECTED CONTROLS
    // =========================================================================
    let isInteracting = false;
    let currentOverlayDetails = false;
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
                ? 'Enter the 6 to 8 digit supervisor PIN to unlock controls for 15 minutes.'
                : 'Controls are disabled until a supervisor PIN is configured on the device.';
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
            btnAuthToggle.classList.toggle('is-unlocked', unlocked);
            if (!configured) {
                if (authToggleLabel) authToggleLabel.textContent = 'PIN not set';
                btnAuthToggle.title = authState.message || 'Supervisor PIN not configured — run python app.py --set-pin';
            } else if (unlocked) {
                const mins = Math.max(1, Math.ceil((authState.expires_in_s || 0) / 60));
                if (authToggleLabel) authToggleLabel.textContent = 'Lock controls';
                btnAuthToggle.title = `Controls unlocked (~${mins}m remaining) — click to lock`;
            } else {
                if (authToggleLabel) authToggleLabel.textContent = 'Unlock controls';
                btnAuthToggle.title = 'Enter supervisor PIN to unlock controls';
            }
        }

        if (lockShacklePath) {
            lockShacklePath.setAttribute(
                'd',
                unlocked ? 'M5.5 7V5a2.5 2.5 0 0 1 4.6-1.3' : 'M5.5 7V5a2.5 2.5 0 0 1 5 0v2'
            );
        }

        // Live Monitor: show New shift / Reset / Rotate / Pouches / Crates ONLY after unlock
        if (unlockedControlsBar) {
            unlockedControlsBar.classList.toggle('hidden', !unlocked);
        }

        const overlayNote = document.querySelector('.overlay-shared-note');
        if (overlayNote) {
            overlayNote.textContent = unlocked
                ? 'Shared by everyone viewing the stream.'
                : 'Shared by everyone viewing the stream. Unlock controls to change.';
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
            } else if (d.code === 'PIN_NOT_CONFIGURED') {
                syncAuthUI({ pin_configured: false, unlocked: false, message: d.error });
                openPinModal(d.error);
            } else {
                setPinModalMsg(d.error || 'Incorrect supervisor PIN.', true);
                if (pinModalInput) {
                    pinModalInput.value = '';
                    pinModalInput.focus();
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

    // Typed RESET Confirmation Modal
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
                await fetchShiftSummary();
                fetchStatus();
            }
        });
    }

    syncAuthUI(authState);

    // =========================================================================
    // LIVE MONITOR RENDERERS (Strict Single-Record Data Integrity)
    // =========================================================================
    const FETCH_TIMEOUT_MS = 3000;
    const CONNECTION_LOST_MS = 5000;
    const SUMMARY_STALE_MS = 10000;

    let lastKnownShiftId = null;
    let lastKnownShiftCrates = null;
    let lastGoodFrameAt = null;
    let lastSuccessfulStatusAt = Date.now();
    let lastSuccessfulSummaryAt = Date.now();
    let consecutiveStatusFailures = 0;
    let isConnectionLost = false;
    let isSummaryStale = false;
    let videoStreamErrored = false;

    /**
     * Fetch and parse JSON while keeping the AbortController timeout active until
     * the entire response body has been read and parsed (not just until headers arrive).
     */
    async function fetchJsonWithTimeout(url, options = {}, timeoutMs = FETCH_TIMEOUT_MS) {
        const controller = new AbortController();
        const timerId = setTimeout(() => controller.abort(), timeoutMs);
        try {
            const res = await fetch(url, { ...options, signal: controller.signal });
            if (!res.ok) {
                return { ok: false, status: res.status, data: null };
            }
            const data = await res.json();
            return { ok: true, status: res.status, data };
        } finally {
            clearTimeout(timerId);
        }
    }

    function applySummaryStaleUI(stale) {
        const showStale = Boolean(stale && !isConnectionLost);
        if (viewMonitor) viewMonitor.classList.toggle('summary-stale', showStale);
        if (summaryStaleNotice) summaryStaleNotice.classList.toggle('hidden', !showStale);
        if (last20Sub) {
            last20Sub.textContent = showStale ? 'Crate results not updating' : 'Newest at right';
        }
        if (showStale && lastCrateCard) {
            lastCrateCard.classList.remove('state-fault');
            lastCrateCard.classList.add('state-neutral');
        }
    }

    function markConnectionLostIfStale() {
        const now = Date.now();
        if (!isConnectionLost && (now - lastSuccessfulStatusAt) >= CONNECTION_LOST_MS) {
            dismissBootSplash();
            isConnectionLost = true;
            applySummaryStaleUI(false);
            renderCameraAndSystemStatus({});
            return;
        }
        if (!isConnectionLost && !isSummaryStale && (now - lastSuccessfulSummaryAt) >= SUMMARY_STALE_MS) {
            isSummaryStale = true;
            applySummaryStaleUI(true);
        }
    }

    function parseValidExpected(raw) {
        if (raw === null || raw === undefined || raw === '') return null;
        const n = Number(raw);
        if (!Number.isFinite(n) || n <= 0) return null;
        return Math.round(n);
    }

    function renderPouchBlocks(counted, expected) {
        if (!lastCrateBlocks) return;
        if (!expected || expected <= 0) {
            lastCrateBlocks.innerHTML = '';
            lastCrateBlocks.classList.add('hidden');
            return;
        }
        const safeCount = Math.max(0, Math.round(counted));
        const totalBlocks = Math.min(40, Math.max(expected, safeCount));
        const frag = document.createDocumentFragment();
        for (let i = 0; i < totalBlocks; i++) {
            const blk = document.createElement('span');
            if (i < Math.min(safeCount, expected)) {
                blk.className = 'pouch-block filled';
            } else if (i < expected) {
                blk.className = 'pouch-block missing';
            } else {
                blk.className = 'pouch-block extra';
            }
            frag.appendChild(blk);
        }
        lastCrateBlocks.innerHTML = '';
        lastCrateBlocks.appendChild(frag);
        lastCrateBlocks.classList.remove('hidden');
    }

    /**
     * Render Last Crate strictly from a single `recent_crates[0]` SQLite record.
     * Never mixes fields from /api/status (which may belong to a different crate).
     */
    function renderLastCrateFromRecord(record) {
        if (!lastCrateCard || !lastCrateHeadline || !lastCrateDetail || !lastCrateNumber) return;

        lastCrateCard.classList.remove('state-fault', 'state-neutral', 'state-check');
        lastCrateHeadline.classList.remove('is-waiting', 'is-check');

        if (!record) {
            lastCrateCard.classList.add('state-neutral');
            lastCrateNumber.textContent = '';
            lastCrateHeadline.textContent = 'Waiting for first crate';
            lastCrateHeadline.classList.add('is-waiting');
            lastCrateDetail.textContent = 'No crate has crossed the count line yet';
            renderPouchBlocks(0, null);
            return;
        }

        const seqNum = record.crate_seq !== undefined && record.crate_seq !== null
            ? String(record.crate_seq)
            : (record.crate_code ? String(record.crate_code).replace(/^CRATE-0*/i, '') : '');
        const counted = Number(record.pouch_count || 0);
        const expected = parseValidExpected(record.expected_pouches);
        const isLowConf = Number(record.low_confidence || 0) === 1;
        const fillStatus = String(record.fill_status || '').toUpperCase();
        const isNotCounted = (
            record.pouches_counted === 0 ||
            record.pouches_counted === false ||
            fillStatus === 'NOT_COUNTED'
        );

        lastCrateNumber.textContent = seqNum;

        // Pouch detection was off when this crate crossed: neutral "Not counted"
        if (isNotCounted) {
            lastCrateCard.classList.add('state-neutral');
            lastCrateHeadline.textContent = 'Not counted';
            lastCrateHeadline.classList.add('is-check');
            lastCrateDetail.textContent = 'Pouch detection was off';
            renderPouchBlocks(0, null);
            return;
        }

        // Low-confidence crate takes precedence: show "Check count" instead of "Full" or "Short by N"
        if (isLowConf) {
            lastCrateCard.classList.add('state-check');
            lastCrateHeadline.textContent = 'Check count';
            lastCrateHeadline.classList.add('is-check');
            lastCrateDetail.textContent = expected !== null
                ? `${counted} of ${expected} pouches \u00b7 Low confidence`
                : `${counted} pouches \u00b7 Low confidence`;
            renderPouchBlocks(counted, expected);
            return;
        }

        // Detection on (or legacy) with 0 pouches: neutral "Empty", never "Short by 22"
        if (counted === 0 || fillStatus === 'EMPTY') {
            lastCrateCard.classList.add('state-neutral');
            lastCrateHeadline.textContent = 'Empty';
            lastCrateDetail.textContent = expected !== null
                ? `0 of ${expected} pouches counted`
                : '0 pouches counted';
            renderPouchBlocks(0, null);
            return;
        }

        // Missing stored expected_pouches: show count in neutral grey with no verdict
        if (expected === null) {
            lastCrateCard.classList.add('state-neutral');
            lastCrateHeadline.textContent = `${counted} pouches`;
            lastCrateHeadline.classList.add('is-check');
            lastCrateDetail.textContent = 'Expected count not recorded for this crate';
            renderPouchBlocks(0, null);
            return;
        }

        if (counted < expected) {
            const shortBy = expected - counted;
            lastCrateCard.classList.add('state-fault');
            lastCrateHeadline.textContent = `Short by ${shortBy}`;
            lastCrateDetail.textContent = `${counted} of ${expected} pouches counted`;
            renderPouchBlocks(counted, expected);
        } else if (counted > expected) {
            const overBy = counted - expected;
            lastCrateCard.classList.add('state-fault');
            lastCrateHeadline.textContent = `Over by ${overBy}`;
            lastCrateDetail.textContent = `${counted} of ${expected} pouches counted`;
            renderPouchBlocks(counted, expected);
        } else {
            lastCrateCard.classList.add('state-neutral');
            lastCrateHeadline.textContent = 'Full';
            lastCrateDetail.textContent = `${counted} of ${expected} pouches counted`;
            renderPouchBlocks(0, null);
        }
    }

    /**
     * Render Last 20 Crates strip strictly from stored SQLite records (newest at right).
     * Each crate is compared strictly against its own stored `expected_pouches`.
     */
    function renderLast20Crates(recentCrates) {
        if (!last20CratesStrip) return;
        const list = Array.isArray(recentCrates) ? recentCrates : [];
        if (list.length === 0) {
            last20CratesStrip.classList.add('is-empty');
            last20CratesStrip.innerHTML = '<span class="last-20-empty">No crates recorded yet</span>';
            return;
        }

        last20CratesStrip.classList.remove('is-empty');
        // recent_crates arrives newest-first; take up to 20 and reverse so newest is at the right
        const latest20 = list.slice(0, 20).reverse();
        const emptySlots = Math.max(0, 20 - latest20.length);
        const frag = document.createDocumentFragment();

        for (let i = 0; i < emptySlots; i++) {
            const slot = document.createElement('div');
            slot.className = 'crate-tile is-slot-empty';
            slot.setAttribute('aria-hidden', 'true');
            frag.appendChild(slot);
        }

        latest20.forEach((c) => {
            const tile = document.createElement('div');
            const counted = Number(c.pouch_count || 0);
            const expected = parseValidExpected(c.expected_pouches);
            const isLowConf = Number(c.low_confidence || 0) === 1;
            const fillStatus = String(c.fill_status || '').toUpperCase();
            const isNotCounted = (
                c.pouches_counted === 0 ||
                c.pouches_counted === false ||
                fillStatus === 'NOT_COUNTED'
            );
            const seqLabel = c.crate_seq !== undefined && c.crate_seq !== null ? `#${c.crate_seq}` : (c.crate_code || 'Crate');

            let cls = 'crate-tile';
            let tileLabel = String(counted);
            let statusDesc = '';
            if (isNotCounted) {
                cls += ' is-not-counted';
                tileLabel = 'Not counted';
                statusDesc = 'Not counted (pouch detection was off)';
            } else if (isLowConf) {
                cls += ' is-check';
                statusDesc = expected !== null ? `Check count (${counted} of ${expected}, low confidence)` : `Check count (${counted}, low confidence)`;
            } else if (counted === 0 || fillStatus === 'EMPTY') {
                cls += ' is-empty-crate';
                tileLabel = 'Empty';
                statusDesc = expected !== null ? `Empty (0 of ${expected})` : 'Empty (0 pouches)';
            } else if (expected === null) {
                cls += ' is-unknown';
                statusDesc = `${counted} pouches (no expected count stored)`;
            } else if (counted !== expected) {
                cls += ' is-fault';
                statusDesc = counted < expected
                    ? `Short by ${expected - counted} (${counted} of ${expected})`
                    : `Over by ${counted - expected} (${counted} of ${expected})`;
            } else {
                statusDesc = `Full (${counted} of ${expected})`;
            }

            tile.className = cls;
            tile.textContent = tileLabel;
            tile.title = `${seqLabel}: ${statusDesc}`;
            tile.setAttribute('aria-label', `${seqLabel}, ${statusDesc}`);
            frag.appendChild(tile);
        });

        last20CratesStrip.innerHTML = '';
        last20CratesStrip.appendChild(frag);
    }

    function renderCameraAndSystemStatus(data) {
        if (isConnectionLost) {
            if (viewMonitor) viewMonitor.classList.add('connection-lost');
            if (systemStatusText) {
                systemStatusText.textContent = 'Connection lost';
                systemStatusText.classList.add('is-fault');
            }
            if (cameraOverlayState && cameraOverlayCard && cameraOverlayTitle && cameraOverlaySub) {
                cameraOverlayState.classList.remove('hidden');
                cameraOverlayCard.classList.add('is-fault');
                cameraOverlayTitle.textContent = 'Connection lost';
                cameraOverlaySub.textContent = lastGoodFrameAt
                    ? `Unable to reach Vision controller \u00b7 Last frame at ${formatTimeHHMMSS(lastGoodFrameAt)}`
                    : 'Unable to reach Vision controller';
            }
            return;
        }

        if (viewMonitor) viewMonitor.classList.remove('connection-lost');

        const cs = data.camera_stream || {};
        const camConnected = data.camera_connected !== false;
        const isStandby = Boolean(cs.standby_active);
        const isDisconnected = !camConnected || videoStreamErrored;

        // Track last good frame wall-clock time whenever stream is live
        if (!isDisconnected && !isStandby) {
            if (typeof cs.seconds_since_last_good_frame === 'number' && Number.isFinite(cs.seconds_since_last_good_frame)) {
                lastGoodFrameAt = new Date(Date.now() - Math.max(0, cs.seconds_since_last_good_frame) * 1000);
            } else {
                lastGoodFrameAt = new Date();
            }
        } else if (lastGoodFrameAt === null && typeof cs.seconds_since_last_good_frame === 'number' && Number.isFinite(cs.seconds_since_last_good_frame)) {
            lastGoodFrameAt = new Date(Date.now() - Math.max(0, cs.seconds_since_last_good_frame) * 1000);
        }

        // Camera overlay: Standby and Disconnected are distinct states
        if (cameraOverlayState && cameraOverlayCard && cameraOverlayTitle && cameraOverlaySub) {
            if (isDisconnected) {
                cameraOverlayState.classList.remove('hidden');
                cameraOverlayCard.classList.add('is-fault');
                cameraOverlayTitle.textContent = 'Camera disconnected';
                cameraOverlaySub.textContent = lastGoodFrameAt
                    ? `Last frame at ${formatTimeHHMMSS(lastGoodFrameAt)}`
                    : 'No frame received yet';
            } else if (isStandby) {
                cameraOverlayState.classList.remove('hidden');
                cameraOverlayCard.classList.remove('is-fault');
                cameraOverlayTitle.textContent = 'Camera on standby';
                cameraOverlaySub.textContent = lastGoodFrameAt
                    ? `Waiting for frames \u00b7 Last frame at ${formatTimeHHMMSS(lastGoodFrameAt)}`
                    : 'Waiting for live camera frames';
            } else {
                cameraOverlayState.classList.add('hidden');
                cameraOverlayCard.classList.remove('is-fault');
            }
        }

        // Header system status text (DB write errors are shown in the dedicated top banner)
        if (systemStatusText) {
            const detectCrates = data.detect_crates !== false;
            const detectPouches = data.detect_pouches !== false;

            if (isDisconnected) {
                systemStatusText.textContent = 'Camera disconnected';
                systemStatusText.classList.add('is-fault');
            } else if (isStandby) {
                systemStatusText.textContent = 'Camera on standby';
                systemStatusText.classList.remove('is-fault');
            } else if (detectCrates && detectPouches) {
                systemStatusText.textContent = 'Counting crates and pouches';
                systemStatusText.classList.remove('is-fault');
            } else if (detectCrates) {
                systemStatusText.textContent = 'Counting crates only';
                systemStatusText.classList.remove('is-fault');
            } else if (detectPouches) {
                systemStatusText.textContent = 'Counting pouches only';
                systemStatusText.classList.remove('is-fault');
            } else {
                systemStatusText.textContent = 'Detection paused';
                systemStatusText.classList.remove('is-fault');
            }
        }
    }

    function updateUI(data) {
        dismissBootSplash();
        isConnectionLost = false;

        if (data.auth) {
            syncAuthUI(data.auth);
        }

        // 1. Critical DB Write Error Banner at Top of Screen
        const dbh = data.db_health || {};
        const hasDbErr = Boolean(dbh.db_write_error);
        if (dbErrorBanner && dbErrorBannerText) {
            dbErrorBanner.classList.toggle('hidden', !hasDbErr);
            if (hasDbErr) {
                const pending = Number(dbh.pending_count || 0);
                dbErrorBannerText.textContent = pending > 0
                    ? `Counts are not being saved (${pending} queued for retry)`
                    : 'Counts are not being saved';
            }
        }

        // 2. Camera & Header System Status (Standby vs Disconnected)
        renderCameraAndSystemStatus(data);

        const expectedPouches = parseValidExpected(data.expected_pouches) || 22;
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

        // 3. Crate In View Card (strictly isolated from Last Crate)
        const cs = data.camera_stream || {};
        const camDisconnected = data.camera_connected === false || videoStreamErrored;
        const camStandby = Boolean(cs.standby_active);
        const isPouchActive = data.detect_pouches !== false;
        const isCrateActive = data.detect_crates !== false;
        if (crateInViewValue && crateInViewSub) {
            if (camDisconnected) {
                crateInViewValue.textContent = 'No crate';
                crateInViewValue.classList.add('is-empty');
                crateInViewSub.textContent = 'Camera disconnected';
            } else if (camStandby) {
                crateInViewValue.textContent = 'No crate';
                crateInViewValue.classList.add('is-empty');
                crateInViewSub.textContent = 'Camera on standby';
            } else if (!isPouchActive) {
                crateInViewValue.textContent = 'Paused';
                crateInViewValue.classList.add('is-empty');
                crateInViewSub.textContent = 'Pouch detection is off';
            } else if (data.current_crate_pouches === null || data.current_crate_pouches === undefined) {
                crateInViewValue.textContent = 'No crate';
                crateInViewValue.classList.add('is-empty');
                crateInViewSub.textContent = 'Waiting for crate';
            } else {
                crateInViewValue.classList.remove('is-empty');
                crateInViewValue.innerHTML = `${Number(data.current_crate_pouches)}<span class="of-expected"> / ${expectedPouches}</span>`;
                crateInViewSub.textContent = 'Not yet at the count line';
            }
        }

        // 4. This Shift Card (take crates AND pouches strictly from the SAME source: active_shift;
        // exclude crates saved with pouch detection off from the average)
        const sh = data.active_shift || null;
        if (sh) {
            const crates = Number(sh.total_crates || 0);
            const pouches = Number(sh.total_pouches || 0);
            const lowConf = Number(sh.low_confidence_crates || 0);
            const hasCountedBreakdown = typeof sh.pouches_counted_crates === 'number';
            const avgDenom = hasCountedBreakdown ? Number(sh.pouches_counted_crates) : crates;
            const avgNumer = (hasCountedBreakdown && typeof sh.pouches_in_counted_crates === 'number')
                ? Number(sh.pouches_in_counted_crates)
                : pouches;

            if (shiftCratesBig) shiftCratesBig.textContent = crates.toLocaleString();
            if (shiftPouchesBig) shiftPouchesBig.textContent = pouches.toLocaleString();
            if (shiftAverageVal) {
                shiftAverageVal.textContent = avgDenom > 0
                    ? `${(avgNumer / avgDenom).toFixed(1)} of ${expectedPouches}`
                    : '\u2014';
            }
            if (lowConfCratesCount) lowConfCratesCount.textContent = lowConf.toLocaleString();

            // Options tab shift stats
            if (activeShiftMeta && sh.shift_code) {
                const autoReset = data.auto_shift_reset && data.auto_shift_reset.enabled
                    ? ` | Daily reset: ${data.auto_shift_reset.time}`
                    : '';
                activeShiftMeta.textContent = `Active shift: ${sh.shift_code} | Started ${(sh.started_at || '').replace('T', ' ')} | Low conf: ${lowConf}${autoReset}`;
            }
            if (shiftTotalCrates) shiftTotalCrates.textContent = crates.toLocaleString();
            if (shiftTotalPouches) shiftTotalPouches.textContent = pouches.toLocaleString();
            if (shiftGreenPouches) shiftGreenPouches.textContent = Number(sh.pouch_green || 0).toLocaleString();
            if (shiftOrangePouches) shiftOrangePouches.textContent = Number(sh.pouch_orange || 0).toLocaleString();
            if (shiftPurplePouches) shiftPurplePouches.textContent = Number(sh.pouch_purple || 0).toLocaleString();
            if (shiftLowConfCrates) shiftLowConfCrates.textContent = lowConf.toLocaleString();

            // Trigger an immediate /api/shift/summary refresh whenever shift ID or committed crate count changes
            if (lastKnownShiftId !== sh.id || lastKnownShiftCrates !== crates) {
                lastKnownShiftId = sh.id;
                lastKnownShiftCrates = crates;
                fetchShiftSummary();
            }
        }

        // 5. Bottom Quiet Metrics
        if (loosePouchesCount) {
            loosePouchesCount.textContent = isPouchActive ? Number(data.loose_pouches_in_view || 0).toLocaleString() : '0';
        }
        if (wbStatusValue && data.wb) {
            const mode = String(data.wb.mode || 'LOCKED').toLowerCase();
            const uncal = data.wb.badge_level === 'uncalibrated';
            const drifted = Boolean(data.wb.drift_enabled && data.wb.drift_status && data.wb.drift_status.drifted);
            if (drifted) {
                wbStatusValue.textContent = `${mode} (drift)`;
            } else if (uncal && mode === 'locked') {
                wbStatusValue.textContent = 'not calibrated';
            } else {
                wbStatusValue.textContent = mode;
            }
        }

        // 6. Sync Detection, ROI, Rotation & Overlay Details Toggles
        if (btnQuickTogglePouches) {
            btnQuickTogglePouches.textContent = isPouchActive ? 'Pouches: On' : 'Pouches: Off';
            btnQuickTogglePouches.classList.toggle('is-off', !isPouchActive);
        }
        if (btnQuickToggleCrates) {
            btnQuickToggleCrates.textContent = isCrateActive ? 'Crates: On' : 'Crates: Off';
            btnQuickToggleCrates.classList.toggle('is-off', !isCrateActive);
        }
        if (btnTogglePouches) {
            btnTogglePouches.classList.toggle('active', isPouchActive);
            btnTogglePouches.classList.toggle('inactive', !isPouchActive);
            const span = btnTogglePouches.querySelector('span');
            if (span) span.textContent = isPouchActive ? 'Pouches: On' : 'Pouches: Off';
        }
        if (btnToggleCrates) {
            btnToggleCrates.classList.toggle('active', isCrateActive);
            btnToggleCrates.classList.toggle('inactive', !isCrateActive);
            const span = btnToggleCrates.querySelector('span');
            if (span) span.textContent = isCrateActive ? 'Crates: On' : 'Crates: Off';
        }
        if (btnToggleRoi && data.roi_enabled !== undefined) {
            btnToggleRoi.classList.toggle('active', data.roi_enabled);
            const span = btnToggleRoi.querySelector('span');
            if (span) span.textContent = data.roi_enabled ? 'ROI: On' : 'ROI: Off';
        }
        if (data.camera_rotation !== undefined) {
            const rot = Number(data.camera_rotation) || 0;
            if (btnRotateView) btnRotateView.textContent = `Rotate: ${rot}\u00b0`;
            if (btnRotateOptions) {
                const span = btnRotateOptions.querySelector('span');
                if (span) span.textContent = `Rotate: ${rot}\u00b0`;
            }
        }
        if (data.overlay_details !== undefined) {
            currentOverlayDetails = Boolean(data.overlay_details);
            if (btnToggleOverlayDetails) {
                btnToggleOverlayDetails.textContent = currentOverlayDetails
                    ? 'Detection details: On'
                    : 'Detection details: Off';
                btnToggleOverlayDetails.classList.toggle('is-active', currentOverlayDetails);
            }
        }

        // 7. Options Diagnostics (FPS, Exposure, Stream Health)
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

        // 8. Sync Calibration Sliders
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

        if (data.wb) {
            syncWbUI(data.wb);
        }

        // 9. Options Pouch Colour Check
        if (pouchColorCheckRow) {
            const pcc = data.pouch_color_check || {};
            const keys = Object.keys(pcc);
            if (keys.length === 0) {
                pouchColorCheckRow.innerHTML = '<span class="empty-state">Colour check: awaiting green / orange / purple pouches...</span>';
            } else {
                const labelMap = {
                    pouch_green: 'Green',
                    pouch_orange: 'Orange',
                    pouch_purple: 'Purple',
                };
                pouchColorCheckRow.innerHTML = keys.map((k) => {
                    const m = pcc[k];
                    const name = labelMap[k] || k;
                    const flagClass = m.all_in_band ? '' : ' out-of-band';
                    const statusTxt = m.all_in_band ? 'OK' : 'Check hue';
                    return `
                        <div class="color-check-pill${flagClass}">
                            <strong>${name}</strong>
                            <span>x${m.count}</span>
                            <span>${m.avg_conf}%</span>
                            <span>H:${m.mean_h} S:${m.mean_s}</span>
                            <span>${statusTxt}</span>
                        </div>
                    `;
                }).join('');
            }
        }
    }

    // =========================================================================
    // TELEMETRY & SHIFT SUMMARY POLLING
    // =========================================================================
    let summaryFetchInFlight = false;

    async function fetchShiftSummary() {
        if (summaryFetchInFlight) return false;
        summaryFetchInFlight = true;
        try {
            const result = await fetchJsonWithTimeout('/api/shift/summary', { cache: 'no-store' }, FETCH_TIMEOUT_MS);
            if (!result.ok || !result.data) {
                markConnectionLostIfStale();
                return false;
            }
            const d = result.data;
            lastSuccessfulSummaryAt = Date.now();
            isSummaryStale = false;
            applySummaryStaleUI(false);

            const recentCrates = Array.isArray(d.recent_crates) ? d.recent_crates : [];
            renderLastCrateFromRecord(recentCrates.length > 0 ? recentCrates[0] : null);
            renderLast20Crates(recentCrates);

            // Render Options shift history table
            if (shiftHistoryBody) {
                const shifts = d.recent_shifts || [];
                if (shifts.length === 0) {
                    shiftHistoryBody.innerHTML = '<tr><td colspan="7" class="empty-state">No shifts logged yet.</td></tr>';
                } else {
                    shiftHistoryBody.innerHTML = shifts.map(s => {
                        const isActive = !s.ended_at;
                        const endedLabel = isActive ? 'Active' : (s.ended_at || '').replace('T', ' ');
                        return `
                            <tr>
                                <td class="tabular">${s.shift_code}</td>
                                <td class="tabular">${(s.started_at || '').replace('T', ' ')}</td>
                                <td class="tabular">${endedLabel}</td>
                                <td class="tabular">${(s.total_crates || 0).toLocaleString()}</td>
                                <td class="tabular">${(s.total_pouches || 0).toLocaleString()}</td>
                                <td class="tabular">${s.pouch_green || 0} / ${s.pouch_orange || 0} / ${s.pouch_purple || 0}</td>
                                <td class="report-links">
                                    <a href="/api/shift/export.pdf?shift_id=${s.id}" class="btn-pdf-mini">PDF</a>
                                    <a href="/api/shift/export.csv?shift_id=${s.id}" class="btn-csv-mini">CSV</a>
                                </td>
                            </tr>
                        `;
                    }).join('');
                }
            }
            return true;
        } catch (err) {
            markConnectionLostIfStale();
            console.error('Error fetching shift summary:', err);
            return false;
        } finally {
            summaryFetchInFlight = false;
        }
    }

    async function fetchStatus() {
        try {
            const result = await fetchJsonWithTimeout('/api/status', { cache: 'no-store' }, FETCH_TIMEOUT_MS);
            if (!result.ok || !result.data) {
                consecutiveStatusFailures += 1;
                markConnectionLostIfStale();
                return;
            }
            const data = result.data;
            const wasLost = isConnectionLost;
            lastSuccessfulStatusAt = Date.now();
            consecutiveStatusFailures = 0;
            isConnectionLost = false;
            if (wasLost) {
                refreshActiveStreams();
            }
            updateUI(data);
            if ((Date.now() - lastSuccessfulSummaryAt) >= SUMMARY_STALE_MS) {
                isSummaryStale = true;
                applySummaryStaleUI(true);
            }
        } catch (err) {
            consecutiveStatusFailures += 1;
            markConnectionLostIfStale();
            console.error('Error fetching telemetry:', err);
        }
    }

    // =========================================================================
    // CALIBRATION, WB & OPTIONS CONTROLS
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

    if (btnToggleOverlayDetails) {
        btnToggleOverlayDetails.addEventListener('click', async () => {
            const res = await protectedFetch('/api/set_overlay_details', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ enabled: !currentOverlayDetails })
            });
            if (res.ok) {
                fetchStatus();
            }
        });
    }

    // White Balance Modes & Calibration
    let currentWbState = null;
    let selectedCalibRoi = null;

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

        if (wbEffectiveGains && Array.isArray(wb.effective_gains)) {
            const [r, g, b] = wb.effective_gains;
            wbEffectiveGains.textContent = `Gains: ${Number(r).toFixed(2)} / ${Number(g).toFixed(2)} / ${Number(b).toFixed(2)}`;
        }

        if (btnWbModeLocked) btnWbModeLocked.classList.toggle('wb-mode-active', mode === 'LOCKED');
        if (btnWbModeManual) btnWbModeManual.classList.toggle('wb-mode-active', mode === 'MANUAL');
        if (btnWbModeAuto) btnWbModeAuto.classList.toggle('wb-mode-active', mode === 'AUTO');

        if (btnWbLockCurrent && !btnWbLockCurrent.disabled) {
            if (mode === 'AUTO') btnWbLockCurrent.textContent = 'Lock Auto WB';
            else if (mode === 'MANUAL') btnWbLockCurrent.textContent = 'Lock Manual';
            else btnWbLockCurrent.textContent = 'Auto & Lock';
        }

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
            btnWbDriftToggle.textContent = wb.drift_enabled ? `Drift: On${devTxt}` : 'Drift: Off';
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
        const res = await protectedFetch('/api/wb/mode', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ mode })
        });
        if (!res.ok) return;
        const d = await res.json();
        if (d.wb) syncWbUI(d.wb);
        fetchStatus();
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
                    showWbResult(
                        `Locked "${name}" | Gains R:${d.r_gain.toFixed(2)} G:1.00 B:${d.b_gain.toFixed(2)} | Err: ${d.residual_error_8bit}/255`,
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
                    btnWbLockCurrent.textContent = 'Auto locking...';
                    const res = await protectedFetch('/api/wb/auto_lock', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ name, frames: 15 })
                    });
                    const d = await res.json();
                    if (!res.ok || !d.ok) showWbResult(d.error || 'Auto & Lock failed.', true);
                    else {
                        showWbResult(`Auto locked "${d.profile.name}" | Gains R:${Number(d.r_gain).toFixed(2)} G:1.00 B:${Number(d.b_gain).toFixed(2)}`, false);
                        if (d.profiles) populateWbProfiles(d.profiles, d.wb);
                        if (d.wb) syncWbUI(d.wb);
                        fetchStatus();
                    }
                } else {
                    btnWbLockCurrent.textContent = 'Locking...';
                    const res = await protectedFetch('/api/wb/lock_current', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ name })
                    });
                    const d = await res.json();
                    if (res.ok && d.ok && d.profile) {
                        showWbResult(`Locked "${d.profile.name}" | Gains R:${Number(d.profile.r_gain).toFixed(2)} G:1.00 B:${Number(d.profile.b_gain).toFixed(2)}`, false);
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
            showWbResult(roiToSet ? 'Saved AUTO assist belt ROI.' : 'Cleared AUTO assist belt ROI.', false);
        });
    }

    if (btnWbDriftToggle) {
        btnWbDriftToggle.addEventListener('click', async () => {
            const currentlyOn = Boolean(currentWbState && currentWbState.drift_enabled);
            if (!currentlyOn) {
                const roi = selectedCalibRoi || (currentWbState && currentWbState.drift_roi);
                if (!roi) {
                    showWbResult('Draw a rectangle over a fixed reference grey tile first.', true);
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
                showWbResult('Reference-tile Drift Monitor enabled.', false);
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
            await protectedFetch('/api/set_expected_pouches', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ expected_pouches: val })
            });
            fetchStatus();
        });
    }

    if (btnPresetDairy) btnPresetDairy.addEventListener('click', () => applyColorPreset('dairy'));
    if (btnPresetNeutral) btnPresetNeutral.addEventListener('click', () => applyColorPreset('neutral'));
    if (btnPresetWarm) btnPresetWarm.addEventListener('click', () => applyColorPreset('warm'));
    if (btnPresetCool) btnPresetCool.addEventListener('click', () => applyColorPreset('cool'));

    if (btnResetLens) {
        btnResetLens.addEventListener('click', async () => {
            if (exposureRange && exposureVal) { exposureRange.value = 5; exposureVal.textContent = '5'; }
            if (confRange && confVal) { confRange.value = 25; confVal.textContent = '25'; }
            const r1 = await protectedFetch('/api/set_exposure', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ exposure_ms: 5.0 })
            });
            if (!r1.ok) return;
            await updateLensSettings({
                brightness: 3, contrast: 1.00, gamma: 1.17, saturation: 1.15,
                hue_shift: 0, temperature: 0, tint: 0,
                red_gain: 1.0, green_gain: 1.0, blue_gain: 1.0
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

    // Detection, ROI, Rotation & Shift Actions
    async function toggleDetection(target) {
        await protectedFetch('/api/toggle_detection', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ target })
        });
        fetchStatus();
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
        await protectedFetch('/api/set_rotation', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ step: 90 })
        });
        fetchStatus();
    }

    if (btnRotateView) btnRotateView.addEventListener('click', cycleCameraOrientation);
    if (btnRotateOptions) btnRotateOptions.addEventListener('click', cycleCameraOrientation);

    if (btnResetTripwire) {
        btnResetTripwire.addEventListener('click', async () => {
            if (!confirm('Archive current shift into history and start a new shift?')) {
                return;
            }
            const res = await protectedFetch('/api/shift/new', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({})
            });
            if (res.ok) {
                await fetchShiftSummary();
                fetchStatus();
            }
        });
    }

    if (btnResetAll) btnResetAll.addEventListener('click', openResetConfirmModal);
    if (btnResetAllOptions) btnResetAllOptions.addEventListener('click', openResetConfirmModal);

    function triggerFileDownload(url) {
        lastDownloadAt = performance.now();
        const a = document.createElement('a');
        a.href = url;
        a.setAttribute('download', '');
        document.body.appendChild(a);
        a.click();
        document.body.removeChild(a);
    }

    if (btnExportPdf) btnExportPdf.addEventListener('click', () => triggerFileDownload(`/api/shift/export.pdf?t=${Date.now()}`));
    if (btnExportCsv) btnExportCsv.addEventListener('click', () => triggerFileDownload(`/api/shift/export.csv?t=${Date.now()}`));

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

    if (btnFullscreen && cameraStage) {
        btnFullscreen.addEventListener('click', () => {
            if (!document.fullscreenElement) {
                cameraStage.requestFullscreen().catch(() => {});
            } else {
                document.exitFullscreen();
            }
        });
    }

    // Custom Date & Time Range Report Export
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

    // =========================================================================
    // RESILIENT VIDEO STREAM RECOVERY
    // =========================================================================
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
                videoStreamErrored = false;
                if (framePollInterval) liveVideoFeed.src = nextImg.src;
            };
            nextImg.onerror = () => {
                framePollInFlight = false;
            };
            nextImg.src = `/api/frame?t=${Date.now()}`;
        }, 250);
        mjpegRetryTimer = setTimeout(() => reconnectLiveMjpeg(), 10000);
    }

    if (liveVideoFeed) {
        liveVideoFeed.onload = () => {
            videoStreamErrored = false;
            if ((liveVideoFeed.getAttribute('src') || '').includes('/video_feed')) {
                stopFramePollingFallback();
            }
        };
        liveVideoFeed.onerror = () => {
            videoStreamErrored = true;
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

    // Initial load, resilient self-resuming polling loops, and staleness watchdog
    setInterval(markConnectionLostIfStale, 500);

    async function pollSummaryLoop() {
        let ok = false;
        try {
            ok = await fetchShiftSummary();
        } catch (_) {
            ok = false;
        }
        setTimeout(pollSummaryLoop, ok ? 5000 : 1500);
    }
    pollSummaryLoop();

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
