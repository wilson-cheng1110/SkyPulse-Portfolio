/**
 * SkyPulse Auth Module
 * Programmatic login via POST /api/auth → Cognito AdminInitiateAuth.
 * Credentials are supplied by the user for their configured deployment.
 */

const API_BASE = window.SKYPULSE_API_BASE || '';
let localDemo = false;
const modeReady = fetch(`${API_BASE}/api/status`).then(r => r.ok ? r.json() : {})
    .then(data => { localDemo = data.mode === 'synthetic'; return data; }).catch(() => ({}));

const DEMO_USER = '';
const DEMO_PASS = '';

function getToken() {
    return localStorage.getItem('skypulse_id_token');
}

function isAuthenticated() {
    if (localDemo) return true;
    const token = getToken();
    if (!token) return false;
    try {
        const payload = JSON.parse(atob(token.split('.')[1]));
        return payload.exp * 1000 > Date.now();
    } catch {
        return false;
    }
}

function showLoginOverlay() {
    if (document.getElementById('login-overlay')) return;

    const overlay = document.createElement('div');
    overlay.id = 'login-overlay';
    overlay.className = 'auth-overlay';
    overlay.innerHTML = `
        <div class="auth-box">
            <h2>SkyPulse</h2>
            <p style="color:#475569;margin:0 0 1.25rem 0;font-size:0.9em;text-align:center">HKG Flight Delay Intelligence</p>
            <div id="login-error" style="color:#dc2626;margin-bottom:0.75rem;display:none;font-size:0.85rem"></div>
            <label style="color:#475569;font-size:0.85em;display:block;margin-bottom:0.25rem">Email</label>
            <input id="login-user" type="email" value="${DEMO_USER}" style="width:100%;margin-bottom:0.75rem;box-sizing:border-box">
            <label style="color:#475569;font-size:0.85em;display:block;margin-bottom:0.25rem">Password</label>
            <input id="login-pass" type="password" value="${DEMO_PASS}" style="width:100%;margin-bottom:1.25rem;box-sizing:border-box">
            <button id="login-btn">Sign In</button>
            <p style="color:#475569;font-size:0.75em;margin:1rem 0 0 0;text-align:center">
                Use an account for your configured deployment.
            </p>
        </div>
    `;
    document.body.appendChild(overlay);

    const btn = document.getElementById('login-btn');
    const passInput = document.getElementById('login-pass');
    btn.addEventListener('click', doLogin);
    passInput.addEventListener('keydown', (e) => { if (e.key === 'Enter') doLogin(); });
    document.getElementById('login-user').addEventListener('keydown', (e) => { if (e.key === 'Enter') doLogin(); });
}

async function doLogin() {
    const btn = document.getElementById('login-btn');
    const errEl = document.getElementById('login-error');
    const username = document.getElementById('login-user').value;
    const password = document.getElementById('login-pass').value;

    btn.textContent = 'Signing in...';
    btn.disabled = true;
    errEl.style.display = 'none';

    try {
        const resp = await fetch(`${API_BASE}/api/auth`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ username, password }),
        });
        const data = await resp.json();

        if (resp.ok && data.id_token) {
            localStorage.setItem('skypulse_id_token', data.id_token);
            localStorage.setItem('skypulse_access_token', data.access_token || '');
            localStorage.setItem('skypulse_refresh_token', data.refresh_token || '');
            const overlay = document.getElementById('login-overlay');
            if (overlay) overlay.remove();
            // Trigger page data load
            window.dispatchEvent(new Event('skypulse-authenticated'));
            return;
        }

        errEl.textContent = data.error || 'Login failed';
        errEl.style.display = 'block';
    } catch (err) {
        errEl.textContent = 'Connection error — check network';
        errEl.style.display = 'block';
    }

    btn.textContent = 'Sign In';
    btn.disabled = false;
}

function logout() {
    localStorage.removeItem('skypulse_id_token');
    localStorage.removeItem('skypulse_access_token');
    localStorage.removeItem('skypulse_refresh_token');
    window.location.reload();
}

async function apiFetch(path, options = {}) {
    await modeReady;
    const silent = options.silent;
    delete options.silent;
    const headers = {
        'Content-Type': 'application/json',
        ...(options.headers || {}),
    };
    const token = getToken();
    if (token) {
        headers['Authorization'] = `Bearer ${token}`;
    }
    try {
        const response = await fetch(`${API_BASE}${path}`, { ...options, headers });
        if (response.status === 401) {
            localStorage.removeItem('skypulse_id_token');
            if (!silent) showLoginOverlay();
            return null;
        }
        if (!response.ok) {
            console.warn(`API ${path} returned ${response.status}`);
            return null;
        }
        return await response.json();
    } catch (err) {
        console.error(`API error: ${path}`, err);
        return null;
    }
}

function requireAuth(onReady) {
    modeReady.then(() => { if (isAuthenticated()) {
        onReady();
    } else {
        showLoginOverlay();
        window.addEventListener('skypulse-authenticated', () => onReady(), { once: true });
    } });
}

// Non-blocking auth: call callback immediately, login in background
async function tryBackgroundLogin() {
    await modeReady;
    if (localDemo || !DEMO_USER || !DEMO_PASS) return;
    if (isAuthenticated()) return;
    try {
        const controller = new AbortController();
        const timeout = setTimeout(() => controller.abort(), 25000);
        const resp = await fetch(`${API_BASE}/api/auth`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ username: DEMO_USER, password: DEMO_PASS }),
            signal: controller.signal,
        });
        clearTimeout(timeout);
        const data = await resp.json();
        if (resp.ok && data.id_token) {
            localStorage.setItem('skypulse_id_token', data.id_token);
            localStorage.setItem('skypulse_access_token', data.access_token || '');
            localStorage.setItem('skypulse_refresh_token', data.refresh_token || '');
            window.dispatchEvent(new Event('skypulse-authenticated'));
            updateNavAuthState();
        }
    } catch (err) {
        console.warn('Background login failed:', err.name === 'AbortError' ? 'timeout (25s)' : err);
    }
}

function requireAuthNonBlocking(onReady) {
    onReady();
    if (!isAuthenticated()) {
        tryBackgroundLogin();
    }
}

function updateNavAuthState() {
    const btn = document.getElementById('logout-btn');
    if (!btn) return;
    if (localDemo) {
        btn.textContent = 'Synthetic demo';
        btn.disabled = true;
        return;
    }
    if (isAuthenticated()) {
        btn.textContent = 'Sign Out';
        btn.onclick = logout;
    } else {
        btn.textContent = 'Sign In';
        btn.onclick = () => showLoginOverlay();
    }
}

// Init
document.addEventListener('DOMContentLoaded', async () => {
    await modeReady;
    if (localDemo) {
        const notice = document.createElement('aside');
        notice.className = 'demo-notice';
        notice.textContent = 'Synthetic demo · Invented flights and scenario inputs. Risk, carbon and journey estimates illustrate the software; no validated forecasts or live travel advice.';
        document.querySelector('main')?.prepend(notice);
    }
    updateNavAuthState();
});
