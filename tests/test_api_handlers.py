"""Unit tests for API Lambda handlers."""
import json
import time
import pytest
import sys
import os
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent.parent))
os.environ['USE_AWS'] = 'false'

import importlib
import lib.config
importlib.reload(lib.config)


@pytest.fixture(autouse=True)
def tmp_data_dir(tmp_path, monkeypatch):
    """Redirect all data reads to temp directory."""
    monkeypatch.setattr('lib.config.LOCAL_DATA_DIR', tmp_path)
    import lib.local_store as ls
    monkeypatch.setattr(ls, 'LOCAL_DATA_DIR', tmp_path)
    # Create minimal data files
    (tmp_path / 'carbon.json').write_text(json.dumps({
        'HKG-NRT': {'distance_km': 2900, 'co2_equivalent_kg': 450, 'co2_per_seat_kg': 180},
        'HKG-SIN': {'distance_km': 2580, 'co2_equivalent_kg': 380, 'co2_per_seat_kg': 150},
    }))
    (tmp_path / 'weather_cache.json').write_text(json.dumps({
        'HKG': {'airport_iata': 'HKG', 'temperature_celsius': 28, 'wind_speed_knots': 12,
                'visibility_metres': 9000, 'conditions': 'Clear', 'ttl': int(time.time()) + 600},
    }))
    (tmp_path / 'disruptions.json').write_text(json.dumps({
        'HKG': {'route': 'HKG', 'disruption_score': 0.1, 'severity': 'none', 'ttl': int(time.time()) + 600},
    }))
    (tmp_path / 'aircraft_intelligence.json').write_text(json.dumps({}))
    (tmp_path / 'live_scores.json').write_text(json.dumps({
        'CX100': {'flight_id': 'CX100', 'callsign': 'CPA100', 'origin_iata': 'HKG',
                  'latitude': 25.0, 'longitude': 120.0, 'altitude_m': 10000,
                  'velocity_knots': 450, 'heading': 45, 'on_ground': False,
                  'timestamp': '2026-04-11T12:00:00Z', 'ttl': int(time.time()) + 600},
    }))
    (tmp_path / 'airport_congestion.json').write_text(json.dumps({
        'HKG': {'airport_iata': 'HKG', 'congestion_label': 'BUSY', 'congestion_ratio': 1.3,
                'departure_count': 45, 'ttl': int(time.time()) + 600},
    }))
    (tmp_path / 'demand_signals.json').write_text(json.dumps({
        'HKG-NRT': {'route': 'HKG-NRT', 'load_factor': 0.85, 'demand_label': 'BUSY',
                    'booking_pace': 'accelerating', 'trend': '+5% YoY',
                    'ttl': int(time.time()) + 172800},
    }))
    return tmp_path


class TestFlightHandler:
    def test_missing_flight_id(self):
        from api.flight_handler import lambda_handler
        resp = lambda_handler({'pathParameters': {}}, None)
        assert resp['statusCode'] == 400

    def test_flight_not_found(self):
        from api.flight_handler import lambda_handler
        resp = lambda_handler({'pathParameters': {'id': 'NONEXISTENT'}}, None)
        assert resp['statusCode'] == 404

    def test_flight_found(self):
        from api.flight_handler import lambda_handler
        resp = lambda_handler({'pathParameters': {'id': 'CX100'}}, None)
        assert resp['statusCode'] == 200
        body = json.loads(resp['body'])
        assert body['flight_id'] == 'CX100'
        assert body['origin_iata'] == 'HKG'
        assert 'delay' in body
        assert 'disruption' in body
        assert 'aircraft' in body
        assert 'demand' in body
        assert 'carbon' in body

    def test_cors_headers(self):
        from api.flight_handler import lambda_handler
        resp = lambda_handler({'pathParameters': {'id': 'CX100'}}, None)
        assert resp['headers']['Access-Control-Allow-Origin'] == '*'


class TestSummaryHandler:
    def test_returns_200(self):
        from api.summary_handler import lambda_handler
        resp = lambda_handler({}, None)
        assert resp['statusCode'] == 200

    def test_returns_list(self):
        from api.summary_handler import lambda_handler
        resp = lambda_handler({}, None)
        body = json.loads(resp['body'])
        assert isinstance(body, list)

    def test_routes_have_required_fields(self):
        from api.summary_handler import lambda_handler
        resp = lambda_handler({}, None)
        body = json.loads(resp['body'])
        if body:
            route = body[0]
            for field in ['route', 'origin', 'destination', 'delay_risk_pct', 'risk_level']:
                assert field in route, f"Missing field: {field}"

    def test_sorted_by_risk(self):
        from api.summary_handler import lambda_handler
        resp = lambda_handler({}, None)
        body = json.loads(resp['body'])
        if len(body) >= 2:
            assert body[0]['delay_risk_pct'] >= body[1]['delay_risk_pct']


class TestCongestionHandler:
    def test_returns_200(self):
        from api.congestion_handler import lambda_handler
        resp = lambda_handler({}, None)
        assert resp['statusCode'] == 200

    def test_returns_list(self):
        from api.congestion_handler import lambda_handler
        resp = lambda_handler({}, None)
        body = json.loads(resp['body'])
        assert isinstance(body, dict)
        assert isinstance(body['airports'], list)
        assert isinstance(body['flights'], list)


class TestDemandHandler:
    def test_returns_demand(self):
        from api.demand_handler import lambda_handler
        resp = lambda_handler({'pathParameters': {'route': 'HKG-NRT'}}, None)
        assert resp['statusCode'] == 200
        body = json.loads(resp['body'])
        assert body['demand_label'] == 'BUSY'

    def test_missing_route(self):
        from api.demand_handler import lambda_handler
        resp = lambda_handler({'pathParameters': {'route': 'XXX-YYY'}}, None)
        # Should return 404 or empty data
        assert resp['statusCode'] in [200, 404]


class TestCarbonHandler:
    def test_returns_carbon(self):
        from api.carbon_handler import lambda_handler
        resp = lambda_handler({'pathParameters': {'route': 'HKG-NRT'}}, None)
        assert resp['statusCode'] == 200
        body = json.loads(resp['body'])
        assert 'distance_km' in body or 'co2_equivalent_kg' in body


class TestAuthHandler:
    def test_missing_credentials(self):
        from api.auth_handler import lambda_handler
        resp = lambda_handler({'body': '{}'}, None)
        assert resp['statusCode'] == 400

    def test_local_dev_accepts_any(self):
        from api.auth_handler import lambda_handler
        resp = lambda_handler({'body': json.dumps({'username': 'test', 'password': 'test'})}, None)
        assert resp['statusCode'] == 200
        body = json.loads(resp['body'])
        assert 'id_token' in body
        assert 'access_token' in body

    def test_mock_jwt_structure(self):
        from api.auth_handler import lambda_handler
        resp = lambda_handler({'body': json.dumps({'username': 'demo', 'password': 'pass'})}, None)
        body = json.loads(resp['body'])
        parts = body['id_token'].split('.')
        assert len(parts) == 3  # header.payload.signature


class TestDisruptionHandler:
    def test_returns_200(self):
        from api.disruption_handler import lambda_handler
        resp = lambda_handler({'pathParameters': None}, None)
        assert resp['statusCode'] == 200

    def test_cors_headers(self):
        from api.disruption_handler import lambda_handler
        resp = lambda_handler({'pathParameters': None}, None)
        assert resp['headers']['Access-Control-Allow-Origin'] == '*'
