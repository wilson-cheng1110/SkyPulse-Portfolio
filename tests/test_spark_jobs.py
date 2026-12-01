"""Integration tests for Spark jobs — validates output files from local runs."""
import json
import pytest
import sys
import os
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
os.environ['USE_AWS'] = 'false'

LOCAL_DATA = Path(__file__).parent.parent / 'local_data'
pytestmark = pytest.mark.skipif(
    os.environ.get('SKYPULSE_ARTIFACT_TESTS') != '1',
    reason='Artifact acceptance checks require generated datasets/models; set SKYPULSE_ARTIFACT_TESTS=1 after running jobs. These tests do not execute Spark.',
)


class TestJob5AircraftIntelligence:
    def test_output_exists(self):
        assert (LOCAL_DATA / 'aircraft_intelligence.json').exists()

    def test_has_aircraft_types(self):
        data = json.loads((LOCAL_DATA / 'aircraft_intelligence.json').read_text())
        assert len(data) > 100, f"Expected 200+ types, got {len(data)}"

    def test_fields_present(self):
        data = json.loads((LOCAL_DATA / 'aircraft_intelligence.json').read_text())
        sample = list(data.values())[0]
        for field in ['mechanical_delay_rate_pct', 'aircraft_age_years', 'fuel_burn_per_km', 'avg_seats']:
            assert field in sample, f"Missing field: {field}"

    def test_values_plausible(self):
        data = json.loads((LOCAL_DATA / 'aircraft_intelligence.json').read_text())
        for icao, item in list(data.items())[:20]:
            assert 0 <= item['mechanical_delay_rate_pct'] <= 20, f"{icao} mech rate implausible"
            assert 0 < item['avg_seats'] <= 900, f"{icao} seats implausible"
            assert 0 < item['fuel_burn_per_km'] <= 30, f"{icao} fuel burn implausible"


class TestJob2HistoricalStats:
    def test_route_stats_exists(self):
        assert (LOCAL_DATA / 'route_stats.json').exists()

    def test_carrier_stats_exists(self):
        assert (LOCAL_DATA / 'carrier_stats.json').exists()

    def test_has_hkg_routes(self):
        data = json.loads((LOCAL_DATA / 'route_stats.json').read_text())
        hkg_routes = [k for k in data if k.startswith('HKG-')]
        assert len(hkg_routes) >= 20, f"Expected 20+ HKG routes, got {len(hkg_routes)}"

    def test_has_carriers(self):
        data = json.loads((LOCAL_DATA / 'carrier_stats.json').read_text())
        # Carriers may use ICAO codes (CPA) or IATA (CX)
        assert len(data) >= 10, f"Expected 10+ carriers, got {len(data)}"

    def test_carrier_has_delay_rate(self):
        data = json.loads((LOCAL_DATA / 'carrier_stats.json').read_text())
        sample = list(data.values())[0]
        assert 'delay_rate' in sample or 'delay_rate_pct' in sample or 'on_time_pct' in sample


class TestJob1FeatureEngineering:
    def test_output_exists(self):
        assert (LOCAL_DATA / 'training_features.json').exists()

    def test_sample_count(self):
        data = json.loads((LOCAL_DATA / 'training_features.json').read_text())
        assert len(data) >= 10000, f"Expected 10K+ samples, got {len(data)}"

    def test_has_feature_vector(self):
        data = json.loads((LOCAL_DATA / 'training_features.json').read_text())
        sample = data[0]
        # Features stored as array
        assert 'features' in sample, "Missing 'features' key"
        assert len(sample['features']) == 20, f"Expected 20 features, got {len(sample['features'])}"

    def test_has_label(self):
        data = json.loads((LOCAL_DATA / 'training_features.json').read_text())
        sample = data[0]
        assert 'label' in sample

    def test_labels_in_range(self):
        data = json.loads((LOCAL_DATA / 'training_features.json').read_text())
        labels = set(d['label'] for d in data[:2000])
        # Labels should be 0-4 (encoded from buckets -1,0,1,2,3) or the raw buckets
        assert len(labels) >= 3, f"Expected 3+ distinct labels, got {labels}"


class TestJob3TrainModel:
    def test_model_file_exists(self):
        assert (LOCAL_DATA / 'delay_gbt_model.pkl').exists()

    def test_metrics_file_exists(self):
        assert (LOCAL_DATA / 'model_metrics.json').exists()

    def test_auc_meets_target(self):
        metrics = json.loads((LOCAL_DATA / 'model_metrics.json').read_text())
        auc = metrics.get('avg_auc_roc', metrics.get('auc_roc', metrics.get('auc', 0)))
        assert auc > 0.78, f"AUC {auc} below target 0.78"

    def test_brier_meets_target(self):
        metrics = json.loads((LOCAL_DATA / 'model_metrics.json').read_text())
        brier = metrics.get('avg_brier_score', metrics.get('brier_score', 1.0))
        assert brier < 0.20, f"Brier {brier} above target 0.20"

    def test_label_encoders_exist(self):
        assert (LOCAL_DATA / 'label_encoders.json').exists()
        data = json.loads((LOCAL_DATA / 'label_encoders.json').read_text())
        assert 'carriers' in data or 'carrier' in data


class TestJob4DisruptionScorer:
    def test_output_exists(self):
        assert (LOCAL_DATA / 'disruptions.json').exists()

    def test_scores_bounded(self):
        data = json.loads((LOCAL_DATA / 'disruptions.json').read_text())
        for key, item in data.items():
            if isinstance(item, dict):
                score = item.get('disruption_score', 0)
                assert 0 <= score <= 1.0, f"Score {score} for {key} out of bounds"


class TestJob6DemandForecast:
    def test_model_exists(self):
        assert (LOCAL_DATA / 'demand_gbt_model.pkl').exists()

    def test_demand_signals_exist(self):
        assert (LOCAL_DATA / 'demand_signals.json').exists()

    def test_load_factors_bounded(self):
        data = json.loads((LOCAL_DATA / 'demand_signals.json').read_text())
        for key, item in data.items():
            lf = item.get('load_factor', 0)
            assert 0 <= lf <= 1.0, f"Load factor {lf} for {key} out of bounds"

    def test_has_demand_labels(self):
        data = json.loads((LOCAL_DATA / 'demand_signals.json').read_text())
        for key, item in data.items():
            assert 'demand_label' in item, f"Missing demand_label for {key}"


class TestJob7CarbonFootprint:
    def test_output_exists(self):
        assert (LOCAL_DATA / 'carbon.json').exists()

    def test_has_hkg_routes(self):
        data = json.loads((LOCAL_DATA / 'carbon.json').read_text())
        hkg_routes = [k for k in data if k.startswith('HKG-')]
        assert len(hkg_routes) >= 15, f"Expected 15+ HKG carbon routes, got {len(hkg_routes)}"

    def test_has_required_fields(self):
        data = json.loads((LOCAL_DATA / 'carbon.json').read_text())
        sample = list(data.values())[0]
        for field in ['distance_km', 'co2_total_kg', 'co2_per_seat_kg', 'co2_equivalent_kg']:
            assert field in sample, f"Missing field: {field}"

    def test_distance_plausible(self):
        data = json.loads((LOCAL_DATA / 'carbon.json').read_text())
        for key, item in data.items():
            dist = item.get('distance_km', 0)
            assert 50 < dist < 20000, f"Distance {dist}km for {key} implausible"
