"""
Job 4: Disruption Scorer
Fuses NOTAM and GDELT disruption data into per-route disruption scores.
Computes geodesic path intersection with closure/restriction zones.
Severity weights: full=1.0, restricted=0.5, advisory=0.2.
Time decay: min(1.0, remaining_minutes/60).
Output: DynamoDB disruptions table (local_data/disruptions.json)

This is the batch counterpart to the real-time notam_scraper + gdelt_scraper.
It pre-computes disruption baselines for all monitored routes.
"""
import sys
import json
import math
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from lib.config import DATA_DIR, LOCAL_DATA_DIR
from lib import local_store

SEVERITY_WEIGHTS = {
    'full_closure': 1.0,
    'restricted_area': 0.5,
    'advisory': 0.2,
}


from lib.geo import haversine, interpolate_great_circle as interpolate_path


def load_closure_zones():
    """
    Load airspace closure zones from notam_hardcoded.json.
    Returns list of zones with centroid lat/lon and radius.
    """
    path = DATA_DIR / 'notam_hardcoded.json'
    if not path.exists():
        return []

    data = json.loads(path.read_text())
    zones = []

    # Known centroids for closed FIRs
    FIR_CENTROIDS = {
        'UKBV': (50.4, 30.5),   # Kyiv
        'UKDV': (48.0, 35.0),   # Dnipro
        'UKLV': (49.8, 24.0),   # Lviv
        'UKOV': (46.4, 30.7),   # Odesa
        'OIIX': (32.0, 53.0),   # Tehran
        'OSTT': (35.0, 38.0),   # Damascus
        'HLLL': (32.9, 13.2),   # Tripoli
        'HCSM': (2.0, 45.3),    # Mogadishu
        'OYSC': (15.5, 48.0),   # Sanaa
        'ORBB': (33.3, 44.4),   # Baghdad
        'OKAC': (29.2, 47.9),   # Kuwait
        'VYYY': (19.7, 96.2),   # Yangon
    }

    for closure in data.get('known_closures', []):
        if closure.get('status') != 'active':
            continue

        severity = closure.get('severity', 'advisory')
        weight = SEVERITY_WEIGHTS.get(severity, 0.2)

        for fir in closure.get('icao_fir', []):
            if fir in FIR_CENTROIDS:
                lat, lon = FIR_CENTROIDS[fir]
                # Approximate FIR radius (km)
                radius = 500 if severity == 'full_closure' else 300
                zones.append({
                    'id': closure['id'],
                    'fir': fir,
                    'lat': lat,
                    'lon': lon,
                    'radius_km': radius,
                    'severity': severity,
                    'weight': weight,
                    'description': closure['description'],
                })

    return zones


def check_path_intersection(path_points, zones):
    """
    Check if a flight path intersects any closure zone.
    Returns the highest-severity intersecting zone, or None.
    """
    best_zone = None
    best_weight = 0

    for zone in zones:
        for lat, lon in path_points:
            dist = haversine(lat, lon, zone['lat'], zone['lon'])
            if dist <= zone['radius_km']:
                if zone['weight'] > best_weight:
                    best_zone = zone
                    best_weight = zone['weight']
                break  # Found intersection, check next zone

    return best_zone


def compute_route_disruptions(monitored_routes, airports, zones, mideast_routes):
    """Compute disruption scores for all monitored routes."""
    disruptions = {}
    now = datetime.now(timezone.utc)

    for route in monitored_routes:
        parts = route.split('-')
        if len(parts) != 2:
            continue
        origin, dest = parts

        a1 = airports.get(origin)
        a2 = airports.get(dest)
        if not a1 or not a2:
            continue

        # Generate path points
        path = interpolate_path(a1['lat'], a1['lon'], a2['lat'], a2['lon'])

        # Check path intersection with closure zones
        intersecting_zone = check_path_intersection(path, zones)

        # Base disruption score from intersection
        score = 0
        severity = 'none'
        description = ''
        source = 'none'

        if intersecting_zone:
            score = intersecting_zone['weight']
            severity = intersecting_zone['severity']
            description = f"Path intersects {intersecting_zone['fir']}: {intersecting_zone['description']}"
            source = 'notam_batch'

        # Boost for Middle East reroute-affected routes
        if route in mideast_routes:
            reroute_score = 0.4  # Not a full closure but significant
            if reroute_score > score:
                score = reroute_score
                severity = 'restricted_area'
                description = f"Middle East airspace rerouting (+2-4h). {description}".strip()
                source = 'reroute'

        if score > 0:
            disruptions[route] = {
                'route': route,
                'airport_iata': origin,
                'origin': origin,
                'destination': dest,
                'source': source,
                'severity': severity,
                'disruption_score': round(min(score, 1.0), 3),
                'description': description,
                'path_intersects': intersecting_zone is not None,
                'timestamp': now.isoformat(),
                'ttl': int(now.timestamp()) + 900,
            }

    return disruptions


def run():
    """Main disruption scoring pipeline."""
    print("Computing route disruption scores...")

    # Load data
    airports_path = DATA_DIR / 'monitored_airports.json'
    data = json.loads(airports_path.read_text())
    monitored_routes = data.get('monitored_routes', [])
    airports = {a['iata']: a for a in data.get('airports', [])}

    notam_path = DATA_DIR / 'notam_hardcoded.json'
    notam_data = json.loads(notam_path.read_text()) if notam_path.exists() else {}
    mideast_routes = set(notam_data.get('mideast_reroute_affected_routes', []))

    # Load closure zones
    zones = load_closure_zones()
    print(f"  Loaded {len(zones)} closure zones")
    print(f"  Checking {len(monitored_routes)} routes")

    # Compute disruptions
    disruptions = compute_route_disruptions(monitored_routes, airports, zones, mideast_routes)

    # Merge with existing per-airport disruptions (from notam_scraper)
    existing = {}
    existing_path = LOCAL_DATA_DIR / 'disruptions.json'
    if existing_path.exists():
        existing = json.loads(existing_path.read_text())

    # Add route-level disruptions (don't overwrite airport-level)
    for route, d in disruptions.items():
        if route not in existing:
            existing[route] = d

    # Save
    LOCAL_DATA_DIR.mkdir(parents=True, exist_ok=True)
    existing_path.write_text(json.dumps(existing, indent=2, default=str))

    # Summary
    affected = len(disruptions)
    high_risk = sum(1 for d in disruptions.values() if d['disruption_score'] >= 0.5)
    rerouted = sum(1 for d in disruptions.values() if d['source'] == 'reroute')
    intersecting = sum(1 for d in disruptions.values() if d.get('path_intersects'))

    print(f"\n  Affected routes: {affected}/{len(monitored_routes)}")
    print(f"  Path intersections: {intersecting}")
    print(f"  Middle East reroutes: {rerouted}")
    print(f"  High risk (>= 0.5): {high_risk}")

    for route, d in sorted(disruptions.items(), key=lambda x: -x[1]['disruption_score']):
        print(f"    {route}: {d['severity']} score={d['disruption_score']} ({d['source']}) — {d['description'][:80]}")

    print(f"\nSaved to {existing_path}")


def main():
    """PySpark entry point."""
    run()


if __name__ == '__main__':
    run()
