/**
 * Global Airspace Map — Leaflet.js with Live Radar and Aircraft tracking.
 */

function _esc(s) { const d = document.createElement('div'); d.textContent = s; return d.innerHTML; }

let map = null;
let airportMarkers = [];
let flightMarkers = [];
let rainLayer = null;

const CONGESTION_COLORS = {
    QUIET: '#4ade80',
    NORMAL: '#fbbf24',
    BUSY: '#fb923c',
    CONGESTED: '#f87171',
};

async function initMap() {
    // Center on Hong Kong / APAC
    map = L.map('map').setView([22.3, 114.2], 5); 

    // Base Dark Layer
    const baseLayer = L.tileLayer('https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png', {
        attribution: '&copy; CartoDB',
        maxZoom: 18,
    }).addTo(map);

    try {
        // Fetch RainViewer timestamp dynamically
        const rvResp = await fetch('https://api.rainviewer.com/public/weather-maps.json');
        const rvData = await rvResp.json();
        const latestTime = rvData.radar.past[rvData.radar.past.length - 1].time;

        // Overlay Weather Radar TileLayer
        rainLayer = L.tileLayer(`https://tilecache.rainviewer.com/v2/radar/${latestTime}/256/{z}/{x}/{y}/2/1_1.png`, {
            opacity: 0.65,
            zIndex: 10
        }).addTo(map);
    } catch (e) {
        console.warn('RainViewer API failed to load:', e);
    }

    // Leaflet Layers Control
    const overlays = {};
    if (rainLayer) overlays["Weather Radar (RainViewer)"] = rainLayer;
    L.control.layers({"Dark Map": baseLayer}, overlays).addTo(map);
}

function clearLayers(layerArray) {
    if (!map) return;
    layerArray.forEach(m => map.removeLayer(m));
    layerArray.length = 0;
}

function renderCongestion(airports) {
    if (!map || !Array.isArray(airports)) return;
    clearLayers(airportMarkers);

    airports.forEach(airport => {
        const lat = airport.lat;
        const lon = airport.lon;
        if (!lat || !lon) return;

        const color = CONGESTION_COLORS[airport.congestion_label] || '#8899aa';
        const radius = Math.max(10, Math.min(35, (airport.departure_count || 5) * 0.5));

        const marker = L.circleMarker([lat, lon], {
            radius: radius,
            fillColor: color,
            color: color,
            weight: 2,
            opacity: 0.9,
            fillOpacity: 0.4,
            className: 'airport-glow' // For CSS animations if needed
        }).addTo(map);

        const ratio = airport.congestion_ratio || 0;
        const popupHtml = `
            <div style="min-width:200px; color:#1a2634">
                <strong>${_esc(airport.name || airport.airport_iata)}</strong> (${_esc(airport.airport_iata)})<br>
                <span style="color:${color};font-weight:bold">${_esc(airport.congestion_label)}</span>
                ${ratio ? ` &mdash; ${ratio}x normal` : ''}<br>
                Departures: ${airport.departure_count || 0}<br>
                ${airport.top_cause ? `Top cause: ${_esc(airport.top_cause)}` : ''}
            </div>
        `;
        marker.bindPopup(popupHtml);
        airportMarkers.push(marker);
    });
}

function renderFlights(flights) {
    if (!map || !Array.isArray(flights)) return;
    clearLayers(flightMarkers);

    flights.forEach(f => {
        if (!f.latitude || !f.longitude) return;
        
        // Custom div icon rotating by heading
        const heading = f.heading || 0;
        const planeIcon = L.divIcon({
            html: `<div class="plane-icon" style="transform: rotate(${heading}deg);"></div>`,
            className: 'live-plane',
            iconSize: [24, 24],
            iconAnchor: [12, 12]
        });

        const marker = L.marker([f.latitude, f.longitude], {
            icon: planeIcon,
            zIndexOffset: 1000 // planes rendered above heat circles
        }).addTo(map);

        marker.bindPopup(`<strong style="color:#111827">${f.callsign}</strong><br>Origin: ${f.origin_iata}`);
        flightMarkers.push(marker);
    });
}

async function fetchLiveAirspace() {
    const data = await apiFetch('/api/congestion');
    if (data && data.airports) {
        renderCongestion(data.airports);
        if (data.flights) renderFlights(data.flights);
    } else if (data && Array.isArray(data)) {
        // Fallback for old API format if lambda hasn't refreshed
        renderCongestion(data);
    } else {
        console.warn('Airspace data unavailable');
    }
}

document.addEventListener('DOMContentLoaded', () => {
    initMap();
    requireAuth(() => {
        fetchLiveAirspace();
        setInterval(fetchLiveAirspace, 30000);
    });
});
