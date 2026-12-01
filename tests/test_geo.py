"""Unit tests for lib/geo.py — haversine and great-circle interpolation."""
import math
import pytest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from lib.geo import haversine, interpolate_great_circle


class TestHaversine:
    def test_same_point_returns_zero(self):
        assert haversine(22.308, 113.918, 22.308, 113.918) == 0.0

    def test_hkg_to_nrt(self):
        # HKG (22.308, 113.918) -> NRT (35.764, 140.386)
        dist = haversine(22.308, 113.918, 35.764, 140.386)
        assert 2800 < dist < 2970, f"HKG-NRT should be ~2900km, got {dist}"

    def test_hkg_to_sin(self):
        # HKG -> SIN (1.350, 103.994)
        dist = haversine(22.308, 113.918, 1.350, 103.994)
        assert 2500 < dist < 2650, f"HKG-SIN should be ~2580km, got {dist}"

    def test_hkg_to_lhr(self):
        # HKG -> LHR (51.470, -0.461)
        dist = haversine(22.308, 113.918, 51.470, -0.461)
        assert 9500 < dist < 9700, f"HKG-LHR should be ~9600km, got {dist}"

    def test_symmetry(self):
        d1 = haversine(22.308, 113.918, 35.764, 140.386)
        d2 = haversine(35.764, 140.386, 22.308, 113.918)
        assert abs(d1 - d2) < 0.01

    def test_antipodal_points(self):
        dist = haversine(0, 0, 0, 180)
        assert abs(dist - math.pi * 6371) < 1  # Half circumference

    def test_equator_90_degrees(self):
        dist = haversine(0, 0, 0, 90)
        expected = math.pi * 6371 / 2  # Quarter circumference
        assert abs(dist - expected) < 1


class TestInterpolateGreatCircle:
    def test_same_point(self):
        pts = interpolate_great_circle(22.308, 113.918, 22.308, 113.918)
        assert len(pts) == 1
        assert pts[0] == (22.308, 113.918)

    def test_returns_correct_count(self):
        pts = interpolate_great_circle(22.308, 113.918, 35.764, 140.386, n_points=10)
        assert len(pts) == 11  # n_points + 1 (includes both endpoints)

    def test_endpoints_match(self):
        pts = interpolate_great_circle(22.308, 113.918, 35.764, 140.386, n_points=20)
        assert abs(pts[0][0] - 22.308) < 0.01
        assert abs(pts[0][1] - 113.918) < 0.01
        assert abs(pts[-1][0] - 35.764) < 0.01
        assert abs(pts[-1][1] - 140.386) < 0.01

    def test_midpoint_plausible(self):
        pts = interpolate_great_circle(22.308, 113.918, 35.764, 140.386, n_points=2)
        mid = pts[1]
        # Midpoint should be between the two latitudes
        assert 22 < mid[0] < 36
        assert 113 < mid[1] < 141

    def test_points_on_sphere(self):
        """All interpolated points should be on the Earth's surface (lat in [-90,90], lon in [-180,180])."""
        pts = interpolate_great_circle(22.308, 113.918, 51.470, -0.461, n_points=50)
        for lat, lon in pts:
            assert -90 <= lat <= 90, f"Invalid lat: {lat}"
            assert -180 <= lon <= 180, f"Invalid lon: {lon}"

    def test_monotonic_distance_increase(self):
        """Distance from origin should increase monotonically along the path."""
        pts = interpolate_great_circle(22.308, 113.918, 35.764, 140.386, n_points=10)
        dists = [haversine(22.308, 113.918, p[0], p[1]) for p in pts]
        for i in range(1, len(dists)):
            assert dists[i] >= dists[i - 1] - 0.1  # Allow tiny floating point error
