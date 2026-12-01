"""Integration tests — end-to-end flows across multiple components."""
import json
import time
import pytest
import sys
import os
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
os.environ['USE_AWS'] = 'false'

LOCAL_DATA = Path(__file__).parent.parent / 'local_data'


class TestScorerPipeline:
    """Test that the live scorer can process flights end-to-end."""

    def test_scorer_runs_without_crash(self):
        from realtime.live_scorer_lambda import lambda_handler
        resp = lambda_handler({}, None)
        assert resp['statusCode'] == 200

    def test_scorer_returns_timing(self):
        from realtime.live_scorer_lambda import lambda_handler
        resp = lambda_handler({}, None)
        body = json.loads(resp['body'])
        assert 'elapsed_seconds' in body or 'flights_scored' in body


class TestCongestionPipeline:
    """Test that congestion aggregator runs end-to-end."""

    def test_aggregator_runs_without_crash(self):
        from realtime.congestion_aggregator import lambda_handler
        resp = lambda_handler({}, None)
        assert resp['statusCode'] == 200


class TestFullAPIFlow:
    """Test the full flow: summary -> flight detail -> all sub-APIs."""

    def test_summary_then_flight_detail(self):
        from api.summary_handler import lambda_handler as summary_handler
        from api.flight_handler import lambda_handler as flight_handler

        # Get summary
        summary_resp = summary_handler({}, None)
        assert summary_resp['statusCode'] == 200
        routes = json.loads(summary_resp['body'])

        # If we have live flights, try to get a flight detail
        if LOCAL_DATA.joinpath('live_scores.json').exists():
            scores = json.loads(LOCAL_DATA.joinpath('live_scores.json').read_text())
            if scores:
                flight_id = list(scores.keys())[0]
                detail_resp = flight_handler({'pathParameters': {'id': flight_id}}, None)
                # May be 200 or 404 depending on TTL
                assert detail_resp['statusCode'] in [200, 404]

    def test_all_api_endpoints_return_valid_json(self):
        """Every API handler should return valid JSON without crashing."""
        from api.summary_handler import lambda_handler as summary
        from api.congestion_handler import lambda_handler as congestion
        from api.disruption_handler import lambda_handler as disruption
        from api.auth_handler import lambda_handler as auth

        for name, handler, event in [
            ('summary', summary, {}),
            ('congestion', congestion, {}),
            ('disruption', disruption, {'pathParameters': None}),
            ('auth', auth, {'body': json.dumps({'username': 'test', 'password': 'test'})}),
        ]:
            resp = handler(event, None)
            assert resp['statusCode'] in [200, 400, 404], f"{name} returned {resp['statusCode']}"
            body = json.loads(resp['body'])
            assert body is not None, f"{name} returned null body"


class TestModelInference:
    """Test that the trained model can make predictions."""

    def test_model_loads(self):
        model_path = LOCAL_DATA / 'delay_gbt_model.pkl'
        if not model_path.exists():
            pytest.skip("Model not trained yet")
        import joblib
        model = joblib.load(model_path)
        assert model is not None

    def test_model_predicts(self):
        model_path = LOCAL_DATA / 'delay_gbt_model.pkl'
        if not model_path.exists():
            pytest.skip("Model not trained yet")
        import joblib
        import numpy as np
        model = joblib.load(model_path)
        # Create a dummy feature vector (20 features)
        X = np.zeros((1, 20))
        proba = model.predict_proba(X)
        assert proba.shape[1] == 5  # 5 outcome buckets
        assert abs(proba.sum() - 1.0) < 0.01  # Probabilities sum to 1

    def test_demand_model_loads(self):
        model_path = LOCAL_DATA / 'demand_gbt_model.pkl'
        if not model_path.exists():
            pytest.skip("Demand model not trained yet")
        import joblib
        model = joblib.load(model_path)
        assert model is not None


class TestDataConsistency:
    """Cross-validate data across components."""

    def test_carbon_routes_match_monitored(self):
        """All carbon routes should involve monitored airports."""
        from lib.config import get_monitored_airports
        airports = {a['iata'] for a in get_monitored_airports()}
        if not (LOCAL_DATA / 'carbon.json').exists():
            pytest.skip('Optional generated carbon artifact absent; run job7 first')
        carbon = json.loads((LOCAL_DATA / 'carbon.json').read_text())
        for route in carbon:
            parts = route.split('-')
            if len(parts) == 2:
                assert parts[0] in airports or parts[1] in airports, \
                    f"Route {route} has no monitored airport"

    def test_disruption_scores_bounded(self):
        if not (LOCAL_DATA / 'disruptions.json').exists():
            pytest.skip("No disruptions data")
        data = json.loads((LOCAL_DATA / 'disruptions.json').read_text())
        for key, item in data.items():
            if isinstance(item, dict):
                score = item.get('disruption_score', 0)
                assert 0 <= score <= 1.0

    def test_label_encoders_cover_carriers(self):
        if not (LOCAL_DATA / 'label_encoders.json').exists():
            pytest.skip("No label encoders")
        encoders = json.loads((LOCAL_DATA / 'label_encoders.json').read_text())
        carriers = encoders.get('carriers', encoders.get('carrier', {}))
        # Must have carriers encoded
        assert len(carriers) >= 10, f"Expected 10+ carriers in encoders, got {len(carriers)}"
