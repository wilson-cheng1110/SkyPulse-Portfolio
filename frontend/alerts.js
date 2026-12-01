/**
 * Alerts — fetches /api/summary, filters HIGH/CRITICAL, auto-refreshes every 30s.
 */

function _esc(s) { const d = document.createElement('div'); d.textContent = s; return d.innerHTML; }

function renderAlerts(data) {
    const container = document.getElementById('alerts-container');
    if (!container) return;

    const highRisk = data.filter(r => r.risk_level === 'HIGH' || r.risk_level === 'CRITICAL' || r.delay_risk_pct > 50);

    if (highRisk.length === 0) {
        container.innerHTML = `
            <div style="text-align:center;padding:3rem;color:#475569">
                <h2>No high-risk flights detected</h2>
                <p>All monitored routes are operating normally.</p>
            </div>
        `;
        return;
    }

    container.innerHTML = highRisk.map(row => `
        <div class="alert-card" onclick="window.location.href='flight.html?origin=${row.origin}'"
             style="background:#1a2634;border-left:4px solid #f87171;padding:1rem;margin-bottom:0.75rem;border-radius:4px;cursor:pointer">
            <div style="display:flex;justify-content:space-between;align-items:center">
                <div>
                    <strong style="font-size:1.1em">${_esc(row.route)}</strong>
                    <span class="badge badge-red" style="margin-left:0.5rem">${_esc(row.risk_level)} ${row.delay_risk_pct}%</span>
                </div>
                <div style="color:#475569">${row.distance_km} km</div>
            </div>
            ${row.disruption !== 'none' ? `
                <div style="margin-top:0.5rem;color:#dc2626">
                    Disruption: ${_esc(row.disruption_description || row.disruption)}
                </div>
            ` : ''}
            <div style="margin-top:0.5rem;color:#475569;font-size:0.9em">
                Weather: ${_esc(String((row.origin_weather || {}).temp || 'N/A'))}C, ${_esc(String((row.origin_weather || {}).wind || 'N/A'))}kt ${_esc(String((row.origin_weather || {}).conditions || ''))}
                &bull; CO2: ${Math.round(row.co2_per_seat_kg)} kg/seat
            </div>
        </div>
    `).join('');

    const h1 = document.querySelector('h1');
    if (h1) h1.textContent = `High Risk Flights (${highRisk.length})`;
}

async function fetchAlerts() {
    const data = await apiFetch('/api/summary');
    if (data && Array.isArray(data)) {
        renderAlerts(data);
    } else {
        const c = document.getElementById('alerts-container');
        if (c) c.innerHTML = '<p style="color:#dc2626">Failed to load alerts.</p>';
    }
}

document.addEventListener('DOMContentLoaded', () => {
    requireAuth(() => {
        fetchAlerts();
        setInterval(fetchAlerts, 30000);
    });
});
