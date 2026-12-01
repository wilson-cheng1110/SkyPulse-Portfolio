/**
 * Aircraft Intelligence — displays per-type mechanical delay rate, age, efficiency.
 */

function _esc(s) { const d = document.createElement('div'); d.textContent = s; return d.innerHTML; }

async function fetchAircraft() {
    const data = await apiFetch('/api/aircraft');
    if (data && typeof data === 'object' && !data.error) {
        renderAircraft(data);
    } else {
        const summary = await apiFetch('/api/summary');
        if (summary) {
            renderFallback(summary);
        } else {
            showError('aircraft-table-container', 'Failed to load aircraft data.');
        }
    }
}

function renderAircraft(data) {
    const container = document.getElementById('aircraft-table-container');
    if (!container) return;

    // Convert object to sorted array
    const aircraft = Object.values(data)
        .filter(a => a.family !== 'unknown')
        .sort((a, b) => a.mechanical_delay_rate_pct - b.mechanical_delay_rate_pct);

    if (aircraft.length === 0) {
        container.innerHTML = '<p style="color:#475569">No aircraft data available.</p>';
        return;
    }
    const fleetAvg = aircraft.reduce((s, a) => s + a.mechanical_delay_rate_pct, 0) / aircraft.length;

    container.innerHTML = `
        <p style="color:#475569;margin-bottom:1rem">Fleet average mechanical delay rate: <strong>${fleetAvg.toFixed(1)}%</strong></p>
        <table>
            <thead>
                <tr>
                    <th>ICAO</th>
                    <th>Name</th>
                    <th>Family</th>
                    <th>Mech Delay %</th>
                    <th>vs Fleet Avg</th>
                    <th>Age (est.)</th>
                    <th>Fuel kg/km</th>
                    <th>Seats</th>
                </tr>
            </thead>
            <tbody>
                ${aircraft.map(ac => {
                    const diff = ac.mechanical_delay_rate_pct - fleetAvg;
                    const diffColor = diff > 0.5 ? '#f87171' : diff < -0.5 ? '#4ade80' : '#fbbf24';
                    return `
                        <tr>
                            <td><strong>${_esc(ac.icao_aircraft_type)}</strong></td>
                            <td>${_esc(ac.name)}</td>
                            <td>${_esc(ac.family)}</td>
                            <td>${ac.mechanical_delay_rate_pct}%</td>
                            <td style="color:${diffColor}">${diff > 0 ? '+' : ''}${diff.toFixed(1)}%</td>
                            <td>${ac.aircraft_age_years}y</td>
                            <td>${ac.fuel_burn_per_km}</td>
                            <td>${ac.avg_seats}</td>
                        </tr>
                    `;
                }).join('')}
            </tbody>
        </table>
    `;
}

function renderFallback(summary) {
    const container = document.getElementById('aircraft-table-container');
    if (!container) return;
    container.innerHTML = `
        <p style="color:#475569">Aircraft intelligence data loading... Run Job 5 first.</p>
        <p style="color:#475569">Monitoring ${summary.length} routes.</p>
    `;
}

function showError(containerId, msg) {
    const el = document.getElementById(containerId);
    if (el) el.innerHTML = `<p style="color:#dc2626">${msg}</p>`;
}

document.addEventListener('DOMContentLoaded', () => {
    requireAuth(() => {
        fetchAircraft();
        setInterval(fetchAircraft, 30000);
    });
});
