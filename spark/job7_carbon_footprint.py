"""
Job 7: Carbon Footprint
ICAO fuel burn formula:
  distance_km       = haversine(origin, dest)
  fuel_burn_kg      = fuel_burn_per_km * distance_km
  co2_total_kg      = fuel_burn_kg * 3.16 (kerosene factor)
  co2_per_seat_kg   = co2_total_kg / (avg_seats * avg_load_factor)
  co2_equivalent_kg = co2_per_seat_kg * 1.9 (IPCC radiative forcing)

Depends on Job 2 (historical_stats) for avg_load_factor and Job 5 for fuel_burn_per_km.
Output: local_data/carbon.json (or s3://skypulse-processed/carbon/)
"""
import sys
import csv
import json
import math
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from lib.config import DATA_DIR, LOCAL_DATA_DIR
from lib.geo import haversine

KEROSENE_CO2_FACTOR = 3.16  # kg CO2 per kg kerosene
RADIATIVE_FORCING = 1.9     # IPCC multiplier for aviation
DEFAULT_LOAD_FACTOR = 0.82  # Average European load factor
KM_PER_KG_CO2_DRIVING = 0.17  # avg car: ~170g CO2/km


def load_airports():
    """Load airport coordinates from airports.csv (OpenFlights format)."""
    airports = {}
    path = DATA_DIR / 'airports.csv'
    with open(path, 'r', encoding='utf-8') as f:
        reader = csv.reader(f)
        for row in reader:
            if len(row) >= 8:
                iata = row[4].strip('"')
                if iata and iata != '\\N' and len(iata) == 3:
                    try:
                        airports[iata] = {
                            'name': row[1].strip('"'),
                            'city': row[2].strip('"'),
                            'country': row[3].strip('"'),
                            'lat': float(row[6]),
                            'lon': float(row[7]),
                        }
                    except (ValueError, IndexError):
                        continue
    return airports


def load_aircraft_intelligence():
    """Load aircraft intelligence from Job 5 output."""
    path = LOCAL_DATA_DIR / 'aircraft_intelligence.json'
    if path.exists():
        return json.loads(path.read_text())
    return {}


def distance_bucket(km):
    """Classify route by distance."""
    if km < 1500:
        return 'short_haul'
    elif km < 4000:
        return 'medium_haul'
    else:
        return 'long_haul'


# Fallback fuel burn per km by distance bucket (when aircraft type unknown)
BUCKET_FUEL_DEFAULTS = {
    'short_haul': 3.5,   # kg/km — higher burn rate for short flights (climb/descent ratio)
    'medium_haul': 3.0,
    'long_haul': 2.8,    # More efficient cruise phase
}

BUCKET_SEAT_DEFAULTS = {
    'short_haul': 170,
    'medium_haul': 220,
    'long_haul': 310,
}


def compute_carbon(origin_iata, dest_iata, airports, aircraft_intel,
                   icao_type=None, load_factor=None):
    """Compute carbon footprint for a single route."""
    origin = airports.get(origin_iata)
    dest = airports.get(dest_iata)
    if not origin or not dest:
        return None

    distance_km = haversine(origin['lat'], origin['lon'], dest['lat'], dest['lon'])
    if distance_km < 20:
        return None  # Skip unrealistic routes (HKG-MFM is ~41km)

    bucket = distance_bucket(distance_km)
    lf = load_factor or DEFAULT_LOAD_FACTOR

    # Get aircraft-specific data or use distance bucket defaults
    if icao_type and icao_type in aircraft_intel:
        ac = aircraft_intel[icao_type]
        fuel_per_km = ac['fuel_burn_per_km']
        avg_seats = ac['avg_seats']
    else:
        fuel_per_km = BUCKET_FUEL_DEFAULTS[bucket]
        avg_seats = BUCKET_SEAT_DEFAULTS[bucket]

    # ICAO formula
    fuel_burn_kg = fuel_per_km * distance_km
    co2_total_kg = fuel_burn_kg * KEROSENE_CO2_FACTOR
    co2_per_seat_kg = co2_total_kg / (avg_seats * lf)
    co2_equivalent_kg = co2_per_seat_kg * RADIATIVE_FORCING
    km_equivalent = round(co2_equivalent_kg / KM_PER_KG_CO2_DRIVING)

    return {
        'route': f'{origin_iata}-{dest_iata}',
        'origin_iata': origin_iata,
        'destination_iata': dest_iata,
        'distance_km': round(distance_km),
        'distance_bucket': bucket,
        'icao_aircraft_type': icao_type or 'default',
        'fuel_burn_kg': round(fuel_burn_kg, 1),
        'co2_total_kg': round(co2_total_kg, 1),
        'co2_per_seat_kg': round(co2_per_seat_kg, 1),
        'co2_equivalent_kg': round(co2_equivalent_kg, 1),
        'km_driven_equivalent': km_equivalent,
        'avg_seats': avg_seats,
        'load_factor': lf,
    }


def run():
    """Main job — compute carbon for all monitored routes."""
    print("Loading data...")
    airports = load_airports()
    print(f"  Airports: {len(airports)}")

    aircraft_intel = load_aircraft_intelligence()
    print(f"  Aircraft types: {len(aircraft_intel)}")

    # Load monitored routes
    routes_path = DATA_DIR / 'monitored_airports.json'
    routes_data = json.loads(routes_path.read_text())
    routes = routes_data.get('monitored_routes', [])

    print(f"\nComputing carbon for {len(routes)} routes...")
    results = {}
    route_avg_co2 = []

    # Common aircraft types for European routes
    common_types = ['A320', 'A20N', 'B738', 'B38M', 'A321', 'B789', 'A359', 'B773']

    for route_str in routes:
        origin, dest = route_str.split('-')

        # Compute for the most common wide-body (long-haul) or narrow-body (short-haul)
        test_distance = haversine(
            airports.get(origin, {}).get('lat', 0),
            airports.get(origin, {}).get('lon', 0),
            airports.get(dest, {}).get('lat', 0),
            airports.get(dest, {}).get('lon', 0),
        ) if origin in airports and dest in airports else 0

        # Pick representative aircraft
        if test_distance > 4000:
            default_type = 'B789'  # Long-haul
        elif test_distance > 1500:
            default_type = 'A321'  # Medium-haul
        else:
            default_type = 'A320'  # Short-haul

        result = compute_carbon(origin, dest, airports, aircraft_intel, default_type)
        if result:
            results[route_str] = result
            route_avg_co2.append(result['co2_equivalent_kg'])
            print(f"  {route_str}: {result['distance_km']}km, "
                  f"{result['co2_equivalent_kg']} kg CO2e/seat, "
                  f"~{result['km_driven_equivalent']}km driven")

    # Add route average comparison
    if route_avg_co2:
        avg = sum(route_avg_co2) / len(route_avg_co2)
        for route_str, result in results.items():
            result['vs_route_avg_pct'] = round(
                (result['co2_equivalent_kg'] - avg) / avg * 100, 1
            )

    # Save
    LOCAL_DATA_DIR.mkdir(parents=True, exist_ok=True)
    output_path = LOCAL_DATA_DIR / 'carbon.json'
    with open(output_path, 'w') as f:
        json.dump(results, f, indent=2)

    print(f"\nDone: {len(results)} routes computed")
    print(f"Average CO2e/seat: {round(avg, 1)} kg" if route_avg_co2 else "")
    print(f"Saved to {output_path}")


def main():
    run()


if __name__ == '__main__':
    run()
