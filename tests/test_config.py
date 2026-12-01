"""Unit tests for lib/config.py."""
import pytest
import sys
import os
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))


class TestConfig:
    def test_project_root_exists(self):
        from lib.config import PROJECT_ROOT
        assert PROJECT_ROOT.exists()

    def test_local_data_dir_exists(self):
        from lib.config import LOCAL_DATA_DIR
        assert LOCAL_DATA_DIR.exists()

    def test_data_dir_exists(self):
        from lib.config import DATA_DIR
        assert DATA_DIR.exists()

    def test_monitored_airports_loads(self):
        from lib.config import get_monitored_airports
        airports = get_monitored_airports()
        assert isinstance(airports, list)
        assert len(airports) > 50  # Should have 127 airports

    def test_monitored_airports_have_iata(self):
        from lib.config import get_monitored_airports
        airports = get_monitored_airports()
        for ap in airports[:10]:
            assert 'iata' in ap, f"Airport missing iata field: {ap}"

    def test_get_secret_local_mode(self):
        from lib.config import get_secret
        os.environ['SKYPULSE_TEST_KEY'] = '{"api_key": "test123"}'
        secret = get_secret('skypulse/test_key')
        # Should return parsed JSON or fallback
        assert isinstance(secret, dict)


class TestDataFiles:
    def test_airports_csv_exists(self):
        from lib.config import DATA_DIR
        assert (DATA_DIR / 'airports.csv').exists()

    def test_aircraft_database_exists(self):
        from lib.config import DATA_DIR
        assert (DATA_DIR / 'aircraft_database.csv').exists()

    def test_event_calendar_valid_json(self):
        import json
        from lib.config import DATA_DIR
        data = json.loads((DATA_DIR / 'event_calendar.json').read_text())
        assert 'events' in data or isinstance(data, list)

    def test_notam_hardcoded_valid_json(self):
        import json
        from lib.config import DATA_DIR
        data = json.loads((DATA_DIR / 'notam_hardcoded.json').read_text())
        assert isinstance(data, (dict, list))

    def test_monitored_airports_valid_json(self):
        import json
        from lib.config import DATA_DIR
        data = json.loads((DATA_DIR / 'monitored_airports.json').read_text())
        assert 'airports' in data
        assert len(data['airports']) > 50
