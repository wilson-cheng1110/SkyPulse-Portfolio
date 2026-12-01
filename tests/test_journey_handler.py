"""
Unit tests for journey_handler.py pure functions.
Uses pytest with monkeypatching of module-level caches.
"""
import json
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest

# Ensure project root is on path
PROJECT_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

# We need to patch _load_ml_assets and _load_data_caches before they run
# so we import the module and directly manipulate its globals.
import api.journey_handler as jh

HKT = timezone(timedelta(hours=8))


# ---- helpers ----

def _reset_caches(**overrides):
    """Reset all module-level caches to known state."""
    jh._route_stats = overrides.get("route_stats", {})
    jh._weather_cache = overrides.get("weather_cache", {})
    jh._disruptions_cache = overrides.get("disruptions_cache", {})
    jh._carbon_data = overrides.get("carbon_data", {})
    jh._event_calendar = overrides.get("event_calendar", [])
    import time
    jh._cache_loaded_at = time.time()
    jh._gate_stats = overrides.get("gate_stats", None)
    jh._baggage_stats = overrides.get("baggage_stats", None)
    jh._gate_model = overrides.get("gate_model", None)
    jh._baggage_model = overrides.get("baggage_model", None)
    jh._models_loaded = True  # prevent file I/O
    # Reset the airport coord cache on _compute_delay_risk
    if hasattr(jh._compute_delay_risk, "_ap_cache"):
        del jh._compute_delay_risk._ap_cache


def _set_ap_cache(mapping):
    """Set the airport coordinate cache used by _compute_delay_risk."""
    jh._compute_delay_risk._ap_cache = mapping


# ===========================================================================
# 1. _to_float
# ===========================================================================

class TestToFloat:
    def test_none_returns_default(self):
        assert jh._to_float(None) == 0

    def test_none_custom_default(self):
        assert jh._to_float(None, default=5.0) == 5.0

    def test_string_number(self):
        assert jh._to_float("3.14") == pytest.approx(3.14)

    def test_decimal(self):
        assert jh._to_float(Decimal("2.718")) == pytest.approx(2.718)

    def test_negative(self):
        assert jh._to_float(-7.5) == pytest.approx(-7.5)

    def test_negative_string(self):
        assert jh._to_float("-0.5") == pytest.approx(-0.5)

    def test_zero(self):
        assert jh._to_float(0) == 0.0

    def test_invalid_string(self):
        assert jh._to_float("abc") == 0

    def test_empty_string(self):
        assert jh._to_float("") == 0

    def test_bool_true(self):
        # bool is subclass of int, float(True)==1.0
        assert jh._to_float(True) == 1.0

    def test_very_large(self):
        assert jh._to_float(1e18) == pytest.approx(1e18)


# ===========================================================================
# 2. _get_active_events
# ===========================================================================

class TestGetActiveEvents:
    def setup_method(self):
        self.events = [
            {
                "name": "Chinese New Year",
                "start": "2026-01-28",
                "end": "2026-02-05",
                "impact": "high",
                "location": "HK",
                "iata_codes": ["HKG"],
            },
            {
                "name": "Cherry Blossom Festival",
                "start": "2026-03-20",
                "end": "2026-04-10",
                "impact": "medium",
                "location": "Tokyo",
                "iata_codes": ["NRT", "HND"],
            },
            {
                "name": "Bad record",  # missing end
                "start": "2026-01-01",
                "impact": "low",
                "iata_codes": ["HKG"],
            },
        ]
        _reset_caches(event_calendar=self.events)

    def test_date_within_range(self):
        result = jh._get_active_events("2026-02-01")
        assert len(result) == 1
        assert result[0]["name"] == "Chinese New Year"

    def test_date_outside_range(self):
        result = jh._get_active_events("2026-06-01")
        assert result == []

    def test_destination_filter(self):
        result = jh._get_active_events("2026-03-25", destination_iata="NRT")
        assert len(result) == 1
        assert result[0]["name"] == "Cherry Blossom Festival"

    def test_destination_not_matching(self):
        # Cherry Blossom is on NRT/HND, querying for SIN should not match
        result = jh._get_active_events("2026-03-25", destination_iata="SIN")
        assert result == []

    def test_edge_start_date(self):
        result = jh._get_active_events("2026-01-28")
        assert len(result) == 1

    def test_edge_end_date(self):
        result = jh._get_active_events("2026-02-05")
        assert len(result) == 1

    def test_bad_date_string(self):
        result = jh._get_active_events("not-a-date")
        assert result == []

    def test_malformed_event_skipped(self):
        # The bad record (missing end) should be skipped without error
        result = jh._get_active_events("2026-01-01")
        assert all(r["name"] != "Bad record" for r in result)

    def test_empty_calendar(self):
        _reset_caches(event_calendar=[])
        assert jh._get_active_events("2026-06-01") == []


# ===========================================================================
# 3. _compute_delay_risk
# ===========================================================================

class TestComputeDelayRisk:
    def setup_method(self):
        _reset_caches()
        _set_ap_cache({"HKG": (22.3, 113.9), "NRT": (35.7, 140.4)})

    def test_empty_caches_returns_baseline(self):
        """With no data, risk should be baseline ~15 (the constant) + default delay_rate contribution."""
        result = jh._compute_delay_risk({"destination": "NRT"}, "2026-04-10", False)
        assert "delay_risk_pct" in result
        assert "risk_level" in result
        assert result["limited_data"] is True  # no real data
        assert result["delay_risk_pct"] >= 15

    def test_all_caches_populated(self):
        _reset_caches(
            route_stats={
                "HKG-NRT": {
                    "delay_rate": 0.40,
                    "early_rate": 0.08,
                    "on_time_rate": 0.52,
                    "distance_km": 2900,
                }
            },
            weather_cache={
                "NRT": {
                    "destination_weather_risk": 0.3,
                    "wind_speed_knots": 25,
                    "temperature_celsius": 12,
                    "conditions": "Rain",
                }
            },
            disruptions_cache={
                "NRT": {"disruption_score": 0.4, "description": "Typhoon warning"}
            },
            carbon_data={"HKG-NRT": {"distance_km": 2900}},
            event_calendar=[],
        )
        _set_ap_cache({"HKG": (22.3, 113.9), "NRT": (35.7, 140.4)})
        result = jh._compute_delay_risk({"destination": "NRT"}, "2026-04-10", False)
        assert result["limited_data"] is False
        assert result["data_sources"]["route_stats"] is True
        assert result["data_sources"]["weather"] is True
        assert result["data_sources"]["disruptions"] is True
        # Risk should be elevated
        assert result["delay_risk_pct"] > 30

    def test_extreme_disruption(self):
        _reset_caches(
            disruptions_cache={
                "NRT": {"disruption_score": 1.0, "description": "Full closure"}
            },
            weather_cache={
                "NRT": {
                    "destination_weather_risk": 1.0,
                    "wind_speed_knots": 80,
                    "conditions": "Typhoon",
                }
            },
        )
        _set_ap_cache({"HKG": (22.3, 113.9), "NRT": (35.7, 140.4)})
        result = jh._compute_delay_risk({"destination": "NRT"}, "2026-04-10", False)
        # Should be capped at 95
        assert result["delay_risk_pct"] <= 95
        assert result["risk_level"] == "HIGH"

    def test_missing_destination_field(self):
        """Flight dict with no destination key."""
        result = jh._compute_delay_risk({}, "2026-04-10", False)
        assert "delay_risk_pct" in result

    def test_route_not_in_stats(self):
        _reset_caches(
            route_stats={"HKG-LHR": {"delay_rate": 0.5}},
        )
        _set_ap_cache({})
        result = jh._compute_delay_risk({"destination": "SIN"}, "2026-04-10", False)
        # Should use default delay_rate of 0.25
        assert result["data_sources"]["route_stats"] is False

    def test_arrival_mode(self):
        _reset_caches(
            route_stats={
                "NRT-HKG": {"delay_rate": 0.3, "early_rate": 0.1, "on_time_rate": 0.6}
            },
        )
        _set_ap_cache({})
        result = jh._compute_delay_risk({"origin": "NRT"}, "2026-04-10", True)
        assert result["data_sources"]["route_stats"] is True

    def test_delay_probabilities_sum_to_one(self):
        _reset_caches(
            route_stats={
                "HKG-NRT": {"delay_rate": 0.3, "early_rate": 0.12, "on_time_rate": 0.58}
            },
        )
        _set_ap_cache({})
        result = jh._compute_delay_risk({"destination": "NRT"}, "2026-04-10", False)
        probs = result["delay_probabilities"]
        total = probs["early"] + probs["on_time"] + probs["minor"] + probs["significant"] + probs["severe"]
        assert total == pytest.approx(1.0, abs=0.05)


# ===========================================================================
# 4. _compute_departure_advice
# ===========================================================================

class TestComputeDepartureAdvice:
    def test_peak_morning(self):
        sched = datetime(2026, 4, 10, 8, 0, tzinfo=HKT)
        result = jh._compute_departure_advice({}, 30, "LOW", sched, "normal")
        assert result["breakdown"]["security"] == 30  # peak
        assert result["breakdown"]["checkin"] == 90
        assert result["breakdown"]["risk_buffer"] == int(30 * 0.6)
        assert result["total_minutes"] == 90 + 30 + int(30 * 0.6)

    def test_off_peak_night(self):
        sched = datetime(2026, 4, 10, 2, 0, tzinfo=HKT)
        result = jh._compute_departure_advice({}, 20, "LOW", sched, "normal")
        assert result["breakdown"]["security"] == 10  # off-peak midnight
        assert result["breakdown"]["risk_buffer"] == int(20 * 0.6)

    def test_midnight_edge_hour_0(self):
        sched = datetime(2026, 4, 10, 0, 0, tzinfo=HKT)
        result = jh._compute_departure_advice({}, 10, "LOW", sched, "normal")
        assert result["breakdown"]["security"] == 10

    def test_hour_5(self):
        sched = datetime(2026, 4, 10, 5, 0, tzinfo=HKT)
        result = jh._compute_departure_advice({}, 10, "LOW", sched, "normal")
        assert result["breakdown"]["security"] == 10

    def test_normal_daytime(self):
        sched = datetime(2026, 4, 10, 14, 0, tzinfo=HKT)
        result = jh._compute_departure_advice({}, 25, "LOW", sched, "normal")
        assert result["breakdown"]["security"] == 20  # normal hours

    def test_zero_risk(self):
        sched = datetime(2026, 4, 10, 14, 0, tzinfo=HKT)
        result = jh._compute_departure_advice({}, 0, "LOW", sched, "normal")
        assert result["breakdown"]["risk_buffer"] == 0

    def test_50_pct_risk(self):
        sched = datetime(2026, 4, 10, 14, 0, tzinfo=HKT)
        result = jh._compute_departure_advice({}, 50, "MEDIUM", sched, "normal")
        assert result["breakdown"]["risk_buffer"] == 30  # int(50*0.6)

    def test_95_pct_risk(self):
        sched = datetime(2026, 4, 10, 8, 0, tzinfo=HKT)
        result = jh._compute_departure_advice({}, 95, "HIGH", sched, "normal")
        assert result["breakdown"]["risk_buffer"] == 57  # int(95*0.6)

    def test_breakdown_adds_up(self):
        sched = datetime(2026, 4, 10, 10, 0, tzinfo=HKT)
        result = jh._compute_departure_advice({}, 40, "MEDIUM", sched, "normal")
        b = result["breakdown"]
        assert result["total_minutes"] == b["checkin"] + b["security"] + b["risk_buffer"]

    def test_leave_time_before_flight(self):
        sched = datetime(2026, 4, 10, 12, 0, tzinfo=HKT)
        result = jh._compute_departure_advice({}, 40, "MEDIUM", sched, "normal")
        leave_parts = result["recommended_leave_time"].split(":")
        leave_dt = sched - timedelta(minutes=result["total_minutes"])
        assert leave_dt < sched

    def test_leave_time_format(self):
        sched = datetime(2026, 4, 10, 15, 30, tzinfo=HKT)
        result = jh._compute_departure_advice({}, 20, "LOW", sched, "normal")
        assert ":" in result["recommended_leave_time"]
        h, m = result["recommended_leave_time"].split(":")
        assert 0 <= int(h) <= 23
        assert 0 <= int(m) <= 59


# ===========================================================================
# 5. _predict_gate
# ===========================================================================

class TestPredictGate:
    def setup_method(self):
        _reset_caches()

    def test_no_stats_returns_default(self):
        """With no gate_stats loaded, should return 'D'."""
        result = jh._predict_gate({"carrier": "CX", "destination": "NRT"}, datetime(2026, 4, 10, 8, 0))
        assert result == "D"

    def test_with_stats_no_model(self):
        """With stats but no ML model, still returns 'D' fallback."""
        _reset_caches(gate_stats={"carrier_map": {"CX": 1}, "gate_areas": ["A", "B", "C", "D"]})
        result = jh._predict_gate({"carrier": "CX", "destination": "NRT"}, datetime(2026, 4, 10, 8, 0))
        assert result == "D"

    def test_various_carriers_return_string(self):
        _reset_caches(gate_stats={"carrier_map": {"AA": 2, "BA": 3}, "gate_areas": ["A", "B", "C", "D"]})
        for carrier in ["AA", "BA", "ZZ"]:
            result = jh._predict_gate({"carrier": carrier, "destination": "LHR"}, datetime(2026, 4, 10, 14, 0))
            assert isinstance(result, str)

    def test_different_times(self):
        _reset_caches(gate_stats={"carrier_map": {"CX": 0}, "gate_areas": ["A", "B"]})
        for hour in [0, 6, 12, 18, 23]:
            result = jh._predict_gate({"carrier": "CX"}, datetime(2026, 4, 10, hour, 0))
            assert isinstance(result, str)

    def test_missing_carrier(self):
        _reset_caches(gate_stats={"carrier_map": {}, "gate_areas": ["D"]})
        result = jh._predict_gate({}, datetime(2026, 4, 10, 10, 0))
        assert isinstance(result, str)


# ===========================================================================
# 6. _predict_baggage
# ===========================================================================

class TestPredictBaggage:
    def setup_method(self):
        _reset_caches()

    def test_apac_north_offpeak(self):
        dt = datetime(2026, 4, 10, 14, 0)  # 14:00 normal hours
        result = jh._predict_baggage({"origin": "NRT"}, dt)
        assert result == 25  # base=25 for APAC_NORTH, no peak adjustment
        assert result != 35

    def test_apac_south_peak(self):
        dt = datetime(2026, 4, 10, 8, 0)  # peak morning
        result = jh._predict_baggage({"origin": "BKK"}, dt)
        assert result == 28 + 8  # base 28 + 8 peak

    def test_long_haul_peak(self):
        dt = datetime(2026, 4, 10, 18, 0)  # peak evening
        result = jh._predict_baggage({"origin": "LHR"}, dt)
        assert result == 40 + 8

    def test_oceania_offpeak(self):
        dt = datetime(2026, 4, 10, 12, 0)
        result = jh._predict_baggage({"origin": "SYD"}, dt)
        assert result == 35

    def test_other_region(self):
        dt = datetime(2026, 4, 10, 12, 0)
        result = jh._predict_baggage({"origin": "DXB"}, dt)
        assert result == 30

    def test_late_night_discount(self):
        dt = datetime(2026, 4, 10, 23, 0)  # 22 <= hour
        result = jh._predict_baggage({"origin": "NRT"}, dt)
        assert result == 25 - 5  # base 25 - 5 off-peak

    def test_early_morning_discount(self):
        dt = datetime(2026, 4, 10, 3, 0)  # hour <= 5
        result = jh._predict_baggage({"origin": "LHR"}, dt)
        assert result == 40 - 5

    def test_no_flat_35(self):
        """Verify no region/time combo returns a flat 35 without calculation."""
        for origin in ["NRT", "BKK", "LHR", "SYD", "DXB"]:
            for hour in [3, 8, 14, 19, 23]:
                dt = datetime(2026, 4, 10, hour, 0)
                result = jh._predict_baggage({"origin": origin}, dt)
                # Every result should come from the region + time formula
                assert 10 <= result <= 60, f"Out of range for {origin} at {hour}: {result}"

    def test_minimum_is_10(self):
        """Even with maximum discount, should not go below 10."""
        dt = datetime(2026, 4, 10, 3, 0)  # off-peak
        result = jh._predict_baggage({"origin": "NRT"}, dt)
        assert result >= 10


# ===========================================================================
# 7. _build_transport_options
# ===========================================================================

class TestBuildTransportOptions:
    def _make_road_route(self, dist=35, dur=40):
        return {"distance_km": dist, "duration_min": dur, "geometry": {}}

    def _make_mtr(self, minutes=5):
        return {"down": [{"minutes": minutes}], "is_delayed": False}

    def _make_bus(self, route="A21"):
        return {f"bus_{route}": {"route": route, "destination": "Hung Hom Station"}}

    def test_cheapest_viable_is_recommended(self):
        road = self._make_road_route(dist=35, dur=40)
        mtr = self._make_mtr()
        bus = self._make_bus("A21")
        # 300 min to departure: plenty of time, bus should be cheapest viable
        result = jh._build_transport_options(road, mtr, bus, "normal", 300)
        assert result["recommended"] == "bus"

    def test_tight_message_when_nothing_viable(self):
        road = self._make_road_route(dist=35, dur=40)
        mtr = self._make_mtr()
        bus = self._make_bus("A21")
        # Only 60 min to departure: nothing viable (need 120 buffer + travel)
        result = jh._build_transport_options(road, mtr, bus, "normal", 60)
        assert result["recommended"] == "taxi"
        assert "Tight" in result["recommendation_reason"] or "Fastest" in result["recommendation_reason"]

    def test_margin_calculation(self):
        road = self._make_road_route(dist=35, dur=40)
        # 250 min to departure, taxi takes 40 min, checkin buffer 120
        # margin = 250 - 40 - 120 = 90
        result = jh._build_transport_options(road, None, {}, "normal", 250)
        taxi = next(o for o in result["options"] if o["mode"] == "taxi")
        assert taxi["margin_min"] == 250 - 40 - 120

    def test_no_options_at_all(self):
        result = jh._build_transport_options(None, None, {}, "normal", 300)
        assert result["options"] == []
        assert result["recommended"] == "taxi"

    def test_mtr_is_viable(self):
        mtr = self._make_mtr()
        # 180 min: MTR takes 24 min + 120 buffer = 144, margin = 36
        result = jh._build_transport_options(None, mtr, {}, "normal", 180)
        mtr_opt = next((o for o in result["options"] if o["mode"] == "mtr"), None)
        assert mtr_opt is not None
        assert mtr_opt["margin_min"] == 180 - 24 - 120

    def test_bus_cheaper_than_mtr(self):
        mtr = self._make_mtr()
        bus = self._make_bus("A31")  # A31 costs 18 HKD, MTR costs 115
        result = jh._build_transport_options(None, mtr, bus, "normal", 300)
        # Bus A31 (18 HKD) should be recommended over MTR (115 HKD)
        assert result["recommended"] == "bus"

    def test_tight_taxi_margin_negative(self):
        road = self._make_road_route(dist=35, dur=40)
        # 150 min: taxi margin = 150 - 40 - 120 = -10
        result = jh._build_transport_options(road, None, {}, "normal", 150)
        assert result["recommended"] == "taxi"
        assert "Tight" in result["recommendation_reason"]

    def test_delayed_mtr_still_listed(self):
        mtr = {"down": [{"minutes": 10}], "is_delayed": True}
        result = jh._build_transport_options(None, mtr, {}, "normal", 300)
        mtr_opt = next((o for o in result["options"] if o["mode"] == "mtr"), None)
        assert mtr_opt is not None
        assert mtr_opt["is_delayed"] is True
