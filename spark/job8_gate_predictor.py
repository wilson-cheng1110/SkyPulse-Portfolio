"""
Job 8: Gate Area Predictor
XGBoost classifier to predict which concourse/gate area a flight will use.
Trained on 91 days of HKIA historical departure data (~40K records).

Gate areas: A (1-9), B (10-19), BC (20-29), C (30-39), D (40-49), E (50-59), G (60-69), D (200+)
Features: carrier, destination_region, hour_of_day, day_of_week, is_weekend
Target: gate_area (7 classes)

Output: local_data/gate_predictor_model.pkl, local_data/gate_stats.json
"""
import json
import sys
import time
import numpy as np
from pathlib import Path
from collections import Counter

sys.path.insert(0, str(Path(__file__).parent.parent))
from lib.config import LOCAL_DATA_DIR

REGIONS = {
    'APAC_NORTH': ['NRT', 'HND', 'KIX', 'NGO', 'FUK', 'CTS', 'OKA', 'ICN', 'GMP', 'PUS', 'TPE', 'KHH', 'PEK', 'PVG', 'CAN', 'SZX', 'CTU', 'KMG', 'XMN', 'NKG', 'WUH', 'CSX', 'HGH', 'TAO', 'DLC', 'SHE', 'CGO', 'TNA', 'SJW', 'MFM'],
    'APAC_SOUTH': ['SIN', 'BKK', 'DMK', 'KUL', 'MNL', 'CEB', 'CGK', 'DPS', 'SGN', 'HAN', 'DAD', 'RGN', 'PNH', 'REP', 'CMB'],
    'SOUTH_ASIA': ['DEL', 'BOM', 'MAA', 'BLR', 'CCU', 'DAC', 'KTM', 'CMB', 'MLE'],
    'OCEANIA': ['SYD', 'MEL', 'BNE', 'PER', 'AKL', 'CHC'],
    'MIDDLE_EAST': ['DXB', 'DOH', 'AUH', 'RUH', 'JED', 'BAH', 'KWI', 'MCT'],
    'EUROPE': ['LHR', 'CDG', 'FRA', 'AMS', 'FCO', 'MAD', 'BCN', 'ZRH', 'MUC', 'IST', 'VIE', 'CPH', 'ARN', 'HEL', 'MAN', 'DUB'],
    'AMERICAS': ['JFK', 'LAX', 'SFO', 'ORD', 'YVR', 'YYZ', 'EWR', 'BOS', 'SEA', 'DFW'],
    'AFRICA': ['JNB', 'CPT', 'NBO', 'ADD', 'CAI', 'CMN'],
}


def _get_region(iata):
    for region, codes in REGIONS.items():
        if iata in codes:
            return region
    return 'OTHER'


def run():
    print("Loading HKIA historical data...")
    data_path = LOCAL_DATA_DIR / 'hkia_historical.json'
    if not data_path.exists():
        print("ERROR: Run ingestion.hkia_scraper first")
        return

    raw = json.loads(data_path.read_text())
    departures = [r for r in raw if not r.get('is_arrival') and r.get('gate_area')]

    print(f"  Total departures with gate data: {len(departures)}")

    # Encode features
    carriers = sorted(set(r['carrier'] for r in departures))
    carrier_map = {c: i for i, c in enumerate(carriers)}

    regions = sorted(set(_get_region(r.get('destination', '')) for r in departures))
    region_map = {r: i for i, r in enumerate(regions)}

    gate_areas = sorted(set(r['gate_area'] for r in departures))
    gate_map = {g: i for i, g in enumerate(gate_areas)}

    print(f"  Carriers: {len(carriers)}")
    print(f"  Regions: {regions}")
    print(f"  Gate areas: {gate_areas}")
    print(f"  Gate distribution: {Counter(r['gate_area'] for r in departures)}")

    # Build feature matrix
    X = []
    y = []
    for r in departures:
        dest_region = _get_region(r.get('destination', ''))
        X.append([
            carrier_map.get(r['carrier'], 0),
            region_map.get(dest_region, 0),
            r.get('hour_of_day', 0),
            r.get('day_of_week', 0),
            int(r.get('is_weekend', False)),
        ])
        y.append(gate_map[r['gate_area']])

    X = np.array(X, dtype=np.float32)
    y = np.array(y, dtype=np.int32)

    # Time-based split: first 75 days train, last 16 days test
    n_train = int(len(X) * 0.82)
    X_train, X_test = X[:n_train], X[n_train:]
    y_train, y_test = y[:n_train], y[n_train:]

    print(f"\n  Train: {len(X_train)}, Test: {len(X_test)}")

    # Train XGBoost
    import xgboost as xgb
    from sklearn.metrics import accuracy_score, classification_report

    start = time.time()
    model = xgb.XGBClassifier(
        n_estimators=100,
        max_depth=5,
        learning_rate=0.1,
        num_class=len(gate_areas),
        objective='multi:softprob',
        eval_metric='mlogloss',
        use_label_encoder=False,
        verbosity=0,
    )
    model.fit(X_train, y_train)
    elapsed = time.time() - start

    # Evaluate
    y_pred = model.predict(X_test)
    acc = accuracy_score(y_test, y_pred)
    print(f"\n  Accuracy: {acc:.4f}")
    print(f"  Training time: {elapsed:.1f}s")
    print(f"\n  Classification Report:")
    print(classification_report(y_test, y_pred, target_names=gate_areas))

    # Save model
    import joblib
    model_path = LOCAL_DATA_DIR / 'gate_predictor_model.pkl'
    joblib.dump(model, model_path)
    print(f"  Model saved to {model_path}")

    # Save encoders and stats
    stats = {
        'carrier_map': carrier_map,
        'region_map': region_map,
        'gate_areas': gate_areas,
        'gate_map': gate_map,
        'accuracy': round(acc, 4),
        'train_samples': len(X_train),
        'test_samples': len(X_test),
        'train_time': round(elapsed, 1),
        'feature_names': ['carrier_idx', 'region_idx', 'hour_of_day', 'day_of_week', 'is_weekend'],
    }
    stats_path = LOCAL_DATA_DIR / 'gate_stats.json'
    stats_path.write_text(json.dumps(stats, indent=2))
    print(f"  Stats saved to {stats_path}")


if __name__ == '__main__':
    run()
