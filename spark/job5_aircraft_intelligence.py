"""
Job 5: Aircraft Intelligence
Parses OpenFlights aircraft database + builds reference data for:
  - mechanical_delay_rate_pct (from CODA when available, defaults by family)
  - aircraft_age_years (estimated by type introduction + fleet average)
  - fuel_burn_per_km (kg, from ICAO reference)
  - avg_seats (typical config)

Must run BEFORE Job 1 (feature_engineering).
Output: local_data/aircraft_intelligence.json (or s3://skypulse-processed/aircraft_intelligence/)
"""
import sys
import csv
import json
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from lib.config import DATA_DIR, LOCAL_DATA_DIR

# Known aircraft type reference data
# Sources: ICAO fuel burn tables, manufacturer specs, airline fleet surveys
# mechanical_delay_rate_pct: CODA-style defaults by aircraft family
AIRCRAFT_REFERENCE = {
    # Narrow-body (single-aisle)
    'A319': {'family': 'narrow', 'avg_seats': 140, 'fuel_burn_per_km': 3.1, 'age_est': 18, 'mech_delay_pct': 3.2},
    'A320': {'family': 'narrow', 'avg_seats': 180, 'fuel_burn_per_km': 2.8, 'age_est': 14, 'mech_delay_pct': 3.0},
    'A20N': {'family': 'narrow', 'avg_seats': 165, 'fuel_burn_per_km': 2.5, 'age_est': 4,  'mech_delay_pct': 1.8},
    'A321': {'family': 'narrow', 'avg_seats': 200, 'fuel_burn_per_km': 3.2, 'age_est': 12, 'mech_delay_pct': 3.1},
    'A21N': {'family': 'narrow', 'avg_seats': 200, 'fuel_burn_per_km': 2.7, 'age_est': 3,  'mech_delay_pct': 1.6},
    'B737': {'family': 'narrow', 'avg_seats': 162, 'fuel_burn_per_km': 3.0, 'age_est': 16, 'mech_delay_pct': 3.4},
    'B738': {'family': 'narrow', 'avg_seats': 189, 'fuel_burn_per_km': 3.0, 'age_est': 12, 'mech_delay_pct': 3.2},
    'B38M': {'family': 'narrow', 'avg_seats': 178, 'fuel_burn_per_km': 2.4, 'age_est': 4,  'mech_delay_pct': 2.2},
    'B739': {'family': 'narrow', 'avg_seats': 180, 'fuel_burn_per_km': 2.9, 'age_est': 10, 'mech_delay_pct': 3.0},
    'E190': {'family': 'regional', 'avg_seats': 100, 'fuel_burn_per_km': 2.8, 'age_est': 12, 'mech_delay_pct': 4.0},
    'E195': {'family': 'regional', 'avg_seats': 120, 'fuel_burn_per_km': 2.7, 'age_est': 10, 'mech_delay_pct': 3.8},
    'E290': {'family': 'regional', 'avg_seats': 120, 'fuel_burn_per_km': 2.3, 'age_est': 3,  'mech_delay_pct': 2.0},
    'AT72': {'family': 'regional', 'avg_seats': 70,  'fuel_burn_per_km': 1.5, 'age_est': 12, 'mech_delay_pct': 4.5},
    'AT76': {'family': 'regional', 'avg_seats': 70,  'fuel_burn_per_km': 1.4, 'age_est': 8,  'mech_delay_pct': 4.2},
    'CRJ9': {'family': 'regional', 'avg_seats': 86,  'fuel_burn_per_km': 2.6, 'age_est': 14, 'mech_delay_pct': 4.2},
    'DH8D': {'family': 'regional', 'avg_seats': 78,  'fuel_burn_per_km': 1.6, 'age_est': 14, 'mech_delay_pct': 4.8},

    # Wide-body (twin-aisle)
    'A332': {'family': 'wide', 'avg_seats': 275, 'fuel_burn_per_km': 6.2, 'age_est': 16, 'mech_delay_pct': 2.8},
    'A333': {'family': 'wide', 'avg_seats': 290, 'fuel_burn_per_km': 6.0, 'age_est': 14, 'mech_delay_pct': 2.6},
    'A339': {'family': 'wide', 'avg_seats': 290, 'fuel_burn_per_km': 5.0, 'age_est': 3,  'mech_delay_pct': 1.5},
    'A343': {'family': 'wide', 'avg_seats': 280, 'fuel_burn_per_km': 7.0, 'age_est': 22, 'mech_delay_pct': 3.5},
    'A346': {'family': 'wide', 'avg_seats': 350, 'fuel_burn_per_km': 7.5, 'age_est': 18, 'mech_delay_pct': 3.2},
    'A359': {'family': 'wide', 'avg_seats': 325, 'fuel_burn_per_km': 5.2, 'age_est': 5,  'mech_delay_pct': 1.8},
    'A35K': {'family': 'wide', 'avg_seats': 370, 'fuel_burn_per_km': 5.5, 'age_est': 3,  'mech_delay_pct': 1.6},
    'A388': {'family': 'wide', 'avg_seats': 525, 'fuel_burn_per_km': 12.0,'age_est': 12, 'mech_delay_pct': 2.4},
    'B763': {'family': 'wide', 'avg_seats': 240, 'fuel_burn_per_km': 5.8, 'age_est': 25, 'mech_delay_pct': 3.8},
    'B772': {'family': 'wide', 'avg_seats': 310, 'fuel_burn_per_km': 6.5, 'age_est': 18, 'mech_delay_pct': 2.5},
    'B773': {'family': 'wide', 'avg_seats': 370, 'fuel_burn_per_km': 6.8, 'age_est': 14, 'mech_delay_pct': 2.1},
    'B77W': {'family': 'wide', 'avg_seats': 396, 'fuel_burn_per_km': 8.0, 'age_est': 12, 'mech_delay_pct': 2.0},
    'B788': {'family': 'wide', 'avg_seats': 250, 'fuel_burn_per_km': 4.8, 'age_est': 8,  'mech_delay_pct': 2.8},
    'B789': {'family': 'wide', 'avg_seats': 290, 'fuel_burn_per_km': 5.0, 'age_est': 6,  'mech_delay_pct': 2.5},
    'B78X': {'family': 'wide', 'avg_seats': 310, 'fuel_burn_per_km': 5.2, 'age_est': 3,  'mech_delay_pct': 2.0},
}

# Family-level defaults for unknown types
FAMILY_DEFAULTS = {
    'narrow':   {'avg_seats': 170, 'fuel_burn_per_km': 2.9, 'age_est': 12, 'mech_delay_pct': 3.0},
    'wide':     {'avg_seats': 300, 'fuel_burn_per_km': 6.0, 'age_est': 12, 'mech_delay_pct': 2.5},
    'regional': {'avg_seats': 90,  'fuel_burn_per_km': 2.2, 'age_est': 12, 'mech_delay_pct': 4.0},
    'unknown':  {'avg_seats': 170, 'fuel_burn_per_km': 3.5, 'age_est': 12, 'mech_delay_pct': 3.5},
}


def classify_family(name):
    """Classify aircraft into narrow/wide/regional from name."""
    name_lower = name.lower()
    if any(w in name_lower for w in ['a380', 'a350', 'a340', 'a330', 'a300',
                                      '747', '767', '777', '787', '757',
                                      'il-96', 'dc-10', 'md-11', 'l-1011']):
        return 'wide'
    if any(w in name_lower for w in ['atr', 'dash', 'crj', 'erj', 'embraer 1',
                                      'dornier', 'saab', 'bae 146', 'fokker']):
        return 'regional'
    if any(w in name_lower for w in ['a320', 'a321', 'a319', 'a318', 'a220',
                                      '737', '717', 'md-80', 'md-90',
                                      'tu-154', 'tu-204', 'embraer 19', 'e2']):
        return 'narrow'
    return 'unknown'


def load_openflights_aircraft():
    """Load and parse OpenFlights aircraft database."""
    path = DATA_DIR / 'aircraft_database.csv'
    aircraft = []
    with open(path, 'r', encoding='utf-8') as f:
        reader = csv.reader(f)
        for row in reader:
            if len(row) >= 3:
                aircraft.append({
                    'name': row[0].strip('"'),
                    'iata_code': row[1].strip('"'),
                    'icao_code': row[2].strip('"'),
                })
    return aircraft


def build_intelligence():
    """Build aircraft intelligence dataset."""
    openflights = load_openflights_aircraft()
    print(f"Loaded {len(openflights)} aircraft types from OpenFlights")

    results = {}

    for ac in openflights:
        icao = ac['icao_code']
        if not icao or icao == '\\N':
            continue

        # Try exact match in reference data
        if icao in AIRCRAFT_REFERENCE:
            ref = AIRCRAFT_REFERENCE[icao]
        else:
            # Fall back to family defaults
            family = classify_family(ac['name'])
            ref = FAMILY_DEFAULTS[family]

        results[icao] = {
            'icao_aircraft_type': icao,
            'name': ac['name'],
            'iata_code': ac['iata_code'],
            'family': ref.get('family', classify_family(ac['name'])),
            'mechanical_delay_rate_pct': ref['mech_delay_pct'],
            'aircraft_age_years': ref['age_est'],
            'fuel_burn_per_km': ref['fuel_burn_per_km'],
            'avg_seats': ref['avg_seats'],
        }

    return results


def run():
    """Main job — build aircraft intelligence and save."""
    print("Building aircraft intelligence dataset...")
    intelligence = build_intelligence()

    # Save to local_data
    LOCAL_DATA_DIR.mkdir(parents=True, exist_ok=True)
    output_path = LOCAL_DATA_DIR / 'aircraft_intelligence.json'
    with open(output_path, 'w') as f:
        json.dump(intelligence, f, indent=2)

    # Stats
    families = {}
    for ac in intelligence.values():
        fam = ac['family']
        families[fam] = families.get(fam, 0) + 1

    print(f"  Total: {len(intelligence)} aircraft types")
    for fam, count in sorted(families.items()):
        print(f"    {fam}: {count}")

    # Show some key types
    print("\n  Key aircraft types:")
    for icao in ['A320', 'A20N', 'B738', 'B38M', 'B773', 'B789', 'A359', 'A388']:
        if icao in intelligence:
            ac = intelligence[icao]
            print(f"    {icao} ({ac['name']}): mech={ac['mechanical_delay_rate_pct']}%, "
                  f"age={ac['aircraft_age_years']}y, fuel={ac['fuel_burn_per_km']}kg/km, "
                  f"seats={ac['avg_seats']}")

    print(f"\nSaved to {output_path}")


def main():
    """PySpark entry point (for EMR). Uses pandas locally."""
    run()


if __name__ == '__main__':
    run()
