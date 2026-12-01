"""Unit tests for lib/local_store.py — local JSON store."""
import json
import time
import pytest
import sys
import os
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

# Force local mode
os.environ['USE_AWS'] = 'false'

import importlib
import lib.config
importlib.reload(lib.config)
import lib.local_store as local_store
importlib.reload(local_store)


@pytest.fixture(autouse=True)
def tmp_data_dir(tmp_path, monkeypatch):
    """Use a temp directory for all store operations."""
    monkeypatch.setattr(local_store, 'LOCAL_DATA_DIR', tmp_path)
    return tmp_path


class TestPutAndGetItem:
    def test_put_and_get(self, tmp_data_dir):
        local_store.put_item('test_table', {'flight_id': 'CX100', 'origin': 'HKG'}, pk_field='flight_id')
        item = local_store.get_item('test_table', 'CX100', pk_field='flight_id')
        assert item is not None
        assert item['origin'] == 'HKG'

    def test_get_nonexistent(self, tmp_data_dir):
        item = local_store.get_item('test_table', 'NOPE', pk_field='flight_id')
        assert item is None

    def test_ttl_expiry(self, tmp_data_dir):
        local_store.put_item('test_table', {
            'flight_id': 'CX101',
            'ttl': int(time.time()) - 10  # Already expired
        }, pk_field='flight_id')
        item = local_store.get_item('test_table', 'CX101', pk_field='flight_id')
        assert item is None

    def test_auto_ttl(self, tmp_data_dir):
        local_store.put_item('live_scores', {'flight_id': 'CX102'}, pk_field='flight_id')
        item = local_store.get_item('live_scores', 'CX102', pk_field='flight_id')
        assert item is not None
        assert 'ttl' in item
        # live_scores TTL is 90s
        assert item['ttl'] <= int(time.time()) + 91

    def test_overwrite(self, tmp_data_dir):
        local_store.put_item('test_table', {'flight_id': 'CX103', 'status': 'old'}, pk_field='flight_id')
        local_store.put_item('test_table', {'flight_id': 'CX103', 'status': 'new'}, pk_field='flight_id')
        item = local_store.get_item('test_table', 'CX103', pk_field='flight_id')
        assert item['status'] == 'new'


class TestScan:
    def test_scan_empty(self, tmp_data_dir):
        items = local_store.scan('empty_table')
        assert items == []

    def test_scan_filters_expired(self, tmp_data_dir):
        local_store.put_item('test_table', {'flight_id': 'A', 'ttl': int(time.time()) + 600}, pk_field='flight_id')
        local_store.put_item('test_table', {'flight_id': 'B', 'ttl': int(time.time()) - 10}, pk_field='flight_id')
        items = local_store.scan('test_table')
        assert len(items) == 1
        assert items[0]['flight_id'] == 'A'

    def test_scan_returns_all_valid(self, tmp_data_dir):
        for i in range(5):
            local_store.put_item('test_table', {'flight_id': f'F{i}'}, pk_field='flight_id')
        items = local_store.scan('test_table')
        assert len(items) == 5


class TestQuery:
    def test_query_by_key(self, tmp_data_dir):
        local_store.put_item('test_table', {'flight_id': 'CX1', 'origin_iata': 'HKG'}, pk_field='flight_id')
        local_store.put_item('test_table', {'flight_id': 'CX2', 'origin_iata': 'HKG'}, pk_field='flight_id')
        local_store.put_item('test_table', {'flight_id': 'SQ1', 'origin_iata': 'SIN'}, pk_field='flight_id')
        results = local_store.query('test_table', 'origin_iata', 'HKG')
        assert len(results) == 2

    def test_query_with_sort_range(self, tmp_data_dir):
        local_store.put_item('test_table', {'flight_id': 'F1', 'origin_iata': 'HKG', 'dep_time': '08:00'}, pk_field='flight_id')
        local_store.put_item('test_table', {'flight_id': 'F2', 'origin_iata': 'HKG', 'dep_time': '12:00'}, pk_field='flight_id')
        local_store.put_item('test_table', {'flight_id': 'F3', 'origin_iata': 'HKG', 'dep_time': '18:00'}, pk_field='flight_id')
        results = local_store.query('test_table', 'origin_iata', 'HKG', 'dep_time', '07:00', '13:00')
        assert len(results) == 2


class TestBatchWrite:
    def test_batch_write(self, tmp_data_dir):
        items = [{'flight_id': f'BW{i}', 'data': i} for i in range(10)]
        local_store.batch_write('test_table', items, pk_field='flight_id')
        all_items = local_store.scan('test_table')
        assert len(all_items) == 10

    def test_batch_write_uses_table_ttl(self, tmp_data_dir):
        items = [{'flight_id': 'BW_TTL'}]
        local_store.batch_write('weather_cache', items, pk_field='flight_id')
        stored = local_store.scan('weather_cache')
        # weather_cache TTL is 600s
        assert stored[0]['ttl'] <= int(time.time()) + 601


class TestTableTTLs:
    def test_live_scores_ttl(self):
        assert local_store.TABLE_TTLS['live_scores'] == 90

    def test_weather_cache_ttl(self):
        assert local_store.TABLE_TTLS['weather_cache'] == 600

    def test_airport_congestion_ttl(self):
        assert local_store.TABLE_TTLS['airport_congestion'] == 90

    def test_demand_signals_ttl(self):
        assert local_store.TABLE_TTLS['demand_signals'] == 172800
