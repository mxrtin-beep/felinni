"""Tests for felinni.geocode's location-anchor logic (the UCLA-building
case): a bare building/room name whose category matches a configured
anchor gets that anchor appended to the geocoding QUERY only, never to
the cached/displayed location string."""
import json
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "analysis"))

from felinni import geocode


def _fake_result(lat=34.07, lon=-118.44, city=None, country=None, state=None, osm_class=None, osm_type=None):
    result = MagicMock()
    result.latitude = lat
    result.longitude = lon
    result.address = "fake address"
    address = {}
    if city:
        address["city"] = city
    if country:
        address["country"] = country
    if state:
        address["state"] = state
    result.raw = {"address": address, "class": osm_class, "type": osm_type}
    return result


def test_anchor_appended_to_query_not_to_cache_key(tmp_path):
    cache_path = tmp_path / "cache.json"
    queries_seen = []

    def fake_geocode(query, **kwargs):
        queries_seen.append(query)
        return _fake_result()

    fake_geolocator = MagicMock()
    fake_geolocator.geocode.side_effect = fake_geocode

    with patch("geopy.geocoders.Nominatim", return_value=fake_geolocator):
        result = geocode.geocode_locations(
            ["North Campus Student Center"],
            cache_path=cache_path,
            diagnostics_path=tmp_path / "diagnostics.json", approximations_path=tmp_path / "approximations.json",
            rate_limit_seconds=0,
            location_categories={"North Campus Student Center": "UCLA Clubs"},
            anchors={"ucla": "UCLA, Los Angeles, CA"},
        )

    assert queries_seen == ["North Campus Student Center, UCLA, Los Angeles, CA"]
    # cached and returned under the *original* location string, unchanged
    assert "North Campus Student Center" in result
    assert result["North Campus Student Center"]["lat"] == 34.07


def test_dict_anchor_bounds_the_search_to_its_radius(tmp_path):
    cache_path = tmp_path / "cache.json"
    seen_kwargs = {}

    def fake_geocode(query, **kwargs):
        seen_kwargs.update(kwargs)
        return _fake_result()

    fake_geolocator = MagicMock()
    fake_geolocator.geocode.side_effect = fake_geocode

    with patch("geopy.geocoders.Nominatim", return_value=fake_geolocator):
        geocode.geocode_locations(
            ["Royce Hall"],
            cache_path=cache_path,
            diagnostics_path=tmp_path / "diagnostics.json", approximations_path=tmp_path / "approximations.json",
            rate_limit_seconds=0,
            location_categories={"Royce Hall": "UCLA Clubs"},
            anchors={"ucla": {"query": "UCLA, Los Angeles, CA", "lat": 34.0689, "lon": -118.4452, "radius_km": 3.0}},
        )

    assert seen_kwargs["bounded"] is True
    (lat_min, lon_min), (lat_max, lon_max) = seen_kwargs["viewbox"]
    assert lat_min < 34.0689 < lat_max
    assert lon_min < -118.4452 < lon_max
    # A ~3km radius is a small box, not the whole world.
    assert (lat_max - lat_min) < 0.2


def test_string_anchor_does_not_bound_the_search(tmp_path):
    cache_path = tmp_path / "cache.json"
    seen_kwargs = {}

    def fake_geocode(query, **kwargs):
        seen_kwargs.update(kwargs)
        return _fake_result()

    fake_geolocator = MagicMock()
    fake_geolocator.geocode.side_effect = fake_geocode

    with patch("geopy.geocoders.Nominatim", return_value=fake_geolocator):
        geocode.geocode_locations(
            ["North Campus Student Center"],
            cache_path=cache_path,
            diagnostics_path=tmp_path / "diagnostics.json", approximations_path=tmp_path / "approximations.json",
            rate_limit_seconds=0,
            location_categories={"North Campus Student Center": "UCLA Clubs"},
            anchors={"ucla": "UCLA, Los Angeles, CA"},
        )

    assert "bounded" not in seen_kwargs or seen_kwargs.get("bounded") is False


def test_no_anchor_when_category_does_not_match(tmp_path):
    cache_path = tmp_path / "cache.json"
    queries_seen = []
    fake_geolocator = MagicMock()
    fake_geolocator.geocode.side_effect = lambda q, **kwargs: queries_seen.append(q) or _fake_result()

    with patch("geopy.geocoders.Nominatim", return_value=fake_geolocator):
        geocode.geocode_locations(
            ["Nopa"],
            cache_path=cache_path,
            diagnostics_path=tmp_path / "diagnostics.json", approximations_path=tmp_path / "approximations.json",
            rate_limit_seconds=0,
            location_categories={"Nopa": "Social"},
            anchors={"ucla": "UCLA, Los Angeles, CA"},
        )

    assert queries_seen == ["Nopa"]


def test_failed_geocode_is_retried_on_next_run(tmp_path):
    cache_path = tmp_path / "cache.json"
    call_count = {"n": 0}

    def flaky_then_success(query, **kwargs):
        call_count["n"] += 1
        return None if call_count["n"] == 1 else _fake_result()

    fake_geolocator = MagicMock()
    fake_geolocator.geocode.side_effect = flaky_then_success

    with patch("geopy.geocoders.Nominatim", return_value=fake_geolocator):
        first = geocode.geocode_locations(["Mono Lake"], cache_path=cache_path, diagnostics_path=tmp_path / "diagnostics.json", approximations_path=tmp_path / "approximations.json", rate_limit_seconds=0)
        assert first["Mono Lake"] is None  # cached as a failure...

        second = geocode.geocode_locations(["Mono Lake"], cache_path=cache_path, diagnostics_path=tmp_path / "diagnostics.json", approximations_path=tmp_path / "approximations.json", rate_limit_seconds=0)
        # ...but retried (not treated as permanently resolved) and now succeeds.
        assert second["Mono Lake"] is not None
        assert call_count["n"] == 2


def test_unwrapped_exception_does_not_abort_the_whole_batch(tmp_path):
    cache_path = tmp_path / "cache.json"
    calls = []

    def flaky(query, **kwargs):
        calls.append(query)
        if query == "Bad Location":
            raise ConnectionError("network hiccup")  # not a GeocoderServiceError
        return _fake_result()

    fake_geolocator = MagicMock()
    fake_geolocator.geocode.side_effect = flaky

    with patch("geopy.geocoders.Nominatim", return_value=fake_geolocator):
        result = geocode.geocode_locations(
            ["Bad Location", "Good Location"], cache_path=cache_path, diagnostics_path=tmp_path / "diagnostics.json", approximations_path=tmp_path / "approximations.json", rate_limit_seconds=0,
        )

    assert calls == ["Bad Location", "Good Location"]  # kept going past the failure
    assert result["Bad Location"] is None
    assert result["Good Location"] is not None


def test_successful_geocode_captures_structured_city_and_country(tmp_path):
    cache_path = tmp_path / "cache.json"
    fake_geolocator = MagicMock()
    fake_geolocator.geocode.side_effect = lambda q, **kwargs: _fake_result(city="Santa Monica", country="United States")

    with patch("geopy.geocoders.Nominatim", return_value=fake_geolocator):
        result = geocode.geocode_locations(["Santa Monica Pier"], cache_path=cache_path, diagnostics_path=tmp_path / "diagnostics.json", approximations_path=tmp_path / "approximations.json", rate_limit_seconds=0)

    assert result["Santa Monica Pier"]["city"] == "Santa Monica"
    assert result["Santa Monica Pier"]["country"] == "United States"


def test_successful_geocode_captures_structured_state(tmp_path):
    """A "City, State" region string (used by the Future tab's default
    event-search region, since "City, Country" alone is a weak search term
    outside a handful of globally-famous cities) needs `state` captured
    from Nominatim's structured address, not just city/country."""
    cache_path = tmp_path / "cache.json"
    fake_geolocator = MagicMock()
    fake_geolocator.geocode.side_effect = lambda q, **kwargs: _fake_result(city="Thousand Oaks", state="California", country="United States")

    with patch("geopy.geocoders.Nominatim", return_value=fake_geolocator):
        result = geocode.geocode_locations(
            ["Some Address"], cache_path=cache_path, diagnostics_path=tmp_path / "diagnostics.json",
            approximations_path=tmp_path / "approximations.json", rate_limit_seconds=0,
        )

    assert result["Some Address"]["state"] == "California"


def test_geocode_one_captures_structured_state():
    fake_geolocator = MagicMock()
    fake_geolocator.geocode.side_effect = lambda q, **kwargs: _fake_result(city="Thousand Oaks", state="California", country="United States")
    with patch("geopy.geocoders.Nominatim", return_value=fake_geolocator):
        result = geocode.geocode_one("Some Address, Thousand Oaks, CA")
    assert result["state"] == "California"


def test_overrides_win_over_cache_and_skip_network(tmp_path):
    cache_path = tmp_path / "cache.json"
    overrides_path = tmp_path / "overrides.json"
    overrides_path.write_text(json.dumps({
        "Santa Monica Pier": {"lat": 34.0094, "lon": -118.4973, "display_name": "override"},
    }))
    # Cache pre-seeded with a wrong answer, as if from a bad earlier run.
    cache_path.write_text(json.dumps({"Santa Monica Pier": {"lat": 48.0, "lon": 2.0, "display_name": "wrong"}}))

    fake_geolocator = MagicMock()
    fake_geolocator.geocode.side_effect = AssertionError("should never be called for an overridden location")

    with patch("geopy.geocoders.Nominatim", return_value=fake_geolocator):
        result = geocode.geocode_locations(
            ["Santa Monica Pier"], cache_path=cache_path, overrides_path=overrides_path,
            diagnostics_path=tmp_path / "diagnostics.json", approximations_path=tmp_path / "approximations.json", rate_limit_seconds=0,
        )

    assert result["Santa Monica Pier"]["lat"] == 34.0094


def test_force_reruns_already_cached_locations(tmp_path):
    cache_path = tmp_path / "cache.json"
    cache_path.write_text(json.dumps({"Nopa": {"lat": 1.0, "lon": 1.0, "display_name": "old"}}))
    fake_geolocator = MagicMock()
    fake_geolocator.geocode.side_effect = lambda q, **kwargs: _fake_result(lat=2.0, lon=2.0)

    with patch("geopy.geocoders.Nominatim", return_value=fake_geolocator):
        result = geocode.geocode_locations(["Nopa"], cache_path=cache_path, diagnostics_path=tmp_path / "diagnostics.json", approximations_path=tmp_path / "approximations.json", rate_limit_seconds=0, force=True)

    assert result["Nopa"]["lat"] == 2.0
    fake_geolocator.geocode.assert_called()


def test_force_does_not_touch_overridden_locations(tmp_path):
    cache_path = tmp_path / "cache.json"
    overrides_path = tmp_path / "overrides.json"
    overrides_path.write_text(json.dumps({"Nopa": {"lat": 9.0, "lon": 9.0, "display_name": "pinned"}}))
    fake_geolocator = MagicMock()
    fake_geolocator.geocode.side_effect = AssertionError("overridden location should never be queried")

    with patch("geopy.geocoders.Nominatim", return_value=fake_geolocator):
        result = geocode.geocode_locations(
            ["Nopa"], cache_path=cache_path, overrides_path=overrides_path,
            diagnostics_path=tmp_path / "diagnostics.json", approximations_path=tmp_path / "approximations.json", rate_limit_seconds=0, force=True,
        )

    assert result["Nopa"]["lat"] == 9.0


def test_save_override_then_effective_cache_reflects_it(tmp_path):
    cache_path = tmp_path / "cache.json"
    overrides_path = tmp_path / "overrides.json"
    cache_path.write_text(json.dumps({"Royce 160": {"lat": 37.3, "lon": -120.5, "display_name": "wrong, Merced"}}))

    geocode.save_override(
        "Royce 160", {"lat": 34.0722, "lon": -118.4441, "display_name": "Royce Hall, UCLA"},
        overrides_path=overrides_path,
    )

    effective = geocode.effective_cache(cache_path=cache_path, overrides_path=overrides_path)
    assert effective["Royce 160"]["lat"] == 34.0722
    assert effective["Royce 160"]["display_name"] == "Royce Hall, UCLA"


def test_save_override_rejects_non_numeric_coordinates(tmp_path):
    overrides_path = tmp_path / "overrides.json"
    import pytest
    with pytest.raises(ValueError):
        geocode.save_override("Somewhere", {"display_name": "no coords"}, overrides_path=overrides_path)


def test_geocode_one_returns_structured_result():
    fake_geolocator = MagicMock()
    fake_geolocator.geocode.side_effect = lambda q, **kwargs: _fake_result(city="Santa Monica", country="United States")
    with patch("geopy.geocoders.Nominatim", return_value=fake_geolocator):
        result = geocode.geocode_one("Santa Monica Pier, Santa Monica, CA")
    assert result["city"] == "Santa Monica"
    assert result["lat"] == 34.07


def test_geocode_one_returns_none_when_not_found():
    fake_geolocator = MagicMock()
    fake_geolocator.geocode.side_effect = lambda q, **kwargs: None
    with patch("geopy.geocoders.Nominatim", return_value=fake_geolocator):
        result = geocode.geocode_one("nonsense query")
    assert result is None


def test_geocode_locations_uses_a_generous_default_timeout(tmp_path):
    """geopy's own Nominatim default timeout is 1 second - far too short
    for real-world latency, and a location that times out is cached as an
    unresolved failure indistinguishable from "couldn't find this place at
    all" (see felinni.geocode's module docstring). A bulk run needs a much
    longer per-request timeout than geopy's default, or a slow (but
    otherwise perfectly geocodable) location silently drops out."""
    cache_path = tmp_path / "cache.json"
    fake_geolocator = MagicMock()
    fake_geolocator.geocode.side_effect = lambda q, **kwargs: _fake_result()

    with patch("geopy.geocoders.Nominatim", return_value=fake_geolocator) as mock_nominatim:
        geocode.geocode_locations(["Navy Beach, Lee Vining, CA"], cache_path=cache_path, diagnostics_path=tmp_path / "diagnostics.json", approximations_path=tmp_path / "approximations.json", rate_limit_seconds=0)

    assert mock_nominatim.call_args.kwargs["timeout"] == geocode.DEFAULT_TIMEOUT_SECONDS
    assert mock_nominatim.call_args.kwargs["timeout"] > 1


def test_geocode_locations_timeout_is_overridable(tmp_path):
    cache_path = tmp_path / "cache.json"
    fake_geolocator = MagicMock()
    fake_geolocator.geocode.side_effect = lambda q, **kwargs: _fake_result()

    with patch("geopy.geocoders.Nominatim", return_value=fake_geolocator) as mock_nominatim:
        geocode.geocode_locations(["Nopa"], cache_path=cache_path, diagnostics_path=tmp_path / "diagnostics.json", approximations_path=tmp_path / "approximations.json", rate_limit_seconds=0, timeout=30)

    assert mock_nominatim.call_args.kwargs["timeout"] == 30


def test_geocode_one_uses_a_generous_default_timeout():
    fake_geolocator = MagicMock()
    fake_geolocator.geocode.side_effect = lambda q, **kwargs: _fake_result()
    with patch("geopy.geocoders.Nominatim", return_value=fake_geolocator) as mock_nominatim:
        geocode.geocode_one("Navy Beach, Lee Vining, CA")
    assert mock_nominatim.call_args.kwargs["timeout"] == geocode.DEFAULT_TIMEOUT_SECONDS


def test_diagnostics_records_no_match_reason(tmp_path):
    cache_path = tmp_path / "cache.json"
    diagnostics_path = tmp_path / "diagnostics.json"
    fake_geolocator = MagicMock()
    fake_geolocator.geocode.side_effect = lambda q, **kwargs: None  # Nominatim ran fine, found nothing

    with patch("geopy.geocoders.Nominatim", return_value=fake_geolocator):
        geocode.geocode_locations(
            ["Boelter 5800"], cache_path=cache_path, diagnostics_path=diagnostics_path, approximations_path=tmp_path / "approximations.json", rate_limit_seconds=0,
        )

    diagnostics = geocode.load_diagnostics(diagnostics_path)
    assert diagnostics["Boelter 5800"] == "Nominatim found no match for this query"


def test_diagnostics_distinguishes_timeout_from_service_error_and_network_error(tmp_path):
    from geopy.exc import GeocoderServiceError, GeocoderTimedOut

    cache_path = tmp_path / "cache.json"
    diagnostics_path = tmp_path / "diagnostics.json"

    def flaky(query, **kwargs):
        if query == "Timeout Place":
            raise GeocoderTimedOut("timed out")
        if query == "Blocked Place":
            raise GeocoderServiceError("Non-successful status code 403")
        raise ConnectionError("dns failure")

    fake_geolocator = MagicMock()
    fake_geolocator.geocode.side_effect = flaky

    with patch("geopy.geocoders.Nominatim", return_value=fake_geolocator):
        geocode.geocode_locations(
            ["Timeout Place", "Blocked Place", "Broken Place"],
            cache_path=cache_path, diagnostics_path=diagnostics_path, approximations_path=tmp_path / "approximations.json", rate_limit_seconds=0,
        )

    diagnostics = geocode.load_diagnostics(diagnostics_path)
    assert "timed out" in diagnostics["Timeout Place"]
    assert "403" in diagnostics["Blocked Place"]
    assert "dns failure" in diagnostics["Broken Place"]


def test_diagnostics_includes_the_anchor_augmented_query_when_different(tmp_path):
    cache_path = tmp_path / "cache.json"
    diagnostics_path = tmp_path / "diagnostics.json"
    fake_geolocator = MagicMock()
    fake_geolocator.geocode.side_effect = lambda q, **kwargs: None

    with patch("geopy.geocoders.Nominatim", return_value=fake_geolocator):
        geocode.geocode_locations(
            ["North Campus Student Center"],
            cache_path=cache_path, diagnostics_path=diagnostics_path, approximations_path=tmp_path / "approximations.json", rate_limit_seconds=0,
            location_categories={"North Campus Student Center": "UCLA Clubs"},
            anchors={"ucla": "UCLA, Los Angeles, CA"},
        )

    diagnostics = geocode.load_diagnostics(diagnostics_path)
    assert "North Campus Student Center, UCLA, Los Angeles, CA" in diagnostics["North Campus Student Center"]


def test_diagnostics_entry_cleared_once_a_location_succeeds(tmp_path):
    cache_path = tmp_path / "cache.json"
    diagnostics_path = tmp_path / "diagnostics.json"
    call_count = {"n": 0}

    def flaky_then_success(query, **kwargs):
        call_count["n"] += 1
        return None if call_count["n"] == 1 else _fake_result()

    fake_geolocator = MagicMock()
    fake_geolocator.geocode.side_effect = flaky_then_success

    with patch("geopy.geocoders.Nominatim", return_value=fake_geolocator):
        geocode.geocode_locations(["Mono Lake"], cache_path=cache_path, diagnostics_path=diagnostics_path, approximations_path=tmp_path / "approximations.json", rate_limit_seconds=0)
        assert "Mono Lake" in geocode.load_diagnostics(diagnostics_path)

        geocode.geocode_locations(["Mono Lake"], cache_path=cache_path, diagnostics_path=diagnostics_path, approximations_path=tmp_path / "approximations.json", rate_limit_seconds=0)
        assert "Mono Lake" not in geocode.load_diagnostics(diagnostics_path)


def test_load_diagnostics_empty_when_no_file():
    assert geocode.load_diagnostics(Path("/nonexistent/diagnostics.json")) == {}


def test_clear_diagnostics_entry_removes_only_that_location(tmp_path):
    diagnostics_path = tmp_path / "diagnostics.json"
    diagnostics_path.write_text(json.dumps({"A": "reason A", "B": "reason B"}))

    geocode.clear_diagnostics_entry("A", diagnostics_path)

    remaining = geocode.load_diagnostics(diagnostics_path)
    assert remaining == {"B": "reason B"}


# --- Real failures a user hit: a UCLA-category address that already has its
# own city/state/ZIP getting a redundant, conflicting "UCLA, Los Angeles,
# CA" anchor appended, and a flattened multi-line address missing the comma
# between the street and city. ---

def test_insert_missing_city_comma_fixes_a_flattened_address():
    fixed = geocode._insert_missing_city_comma("11024 Strathmore Dr Los Angeles, CA, United States")
    assert fixed == "11024 Strathmore Dr, Los Angeles, CA, United States"


def test_insert_missing_city_comma_handles_multi_word_city():
    fixed = geocode._insert_missing_city_comma("1 Amgen Center Dr Newbury Park, CA, United States")
    assert fixed == "1 Amgen Center Dr, Newbury Park, CA, United States"


def test_insert_missing_city_comma_is_a_no_op_when_already_well_formed():
    already_fine = "Broad Art Center 240 Charles E Young Dr N, Los Angeles, CA 90095, United States"
    assert geocode._insert_missing_city_comma(already_fine) == already_fine


def test_looks_like_complete_address_true_for_zip_or_country():
    assert geocode._looks_like_complete_address("Covel Commons 200 De Neve Dr, Los Angeles, CA 90095, United States")
    assert geocode._looks_like_complete_address("1 Amgen Center Dr Newbury Park, CA, United States")


def test_looks_like_complete_address_false_for_a_bare_building_name():
    assert not geocode._looks_like_complete_address("North Campus Student Center")
    assert not geocode._looks_like_complete_address("Boelter 5800")


def test_anchor_skipped_for_an_address_that_already_has_its_own_city_state(tmp_path):
    """A UCLA-category event whose location is already a full mailing
    address shouldn't get ", UCLA, Los Angeles, CA" tacked onto the end -
    that redundant, conflicting context is what was breaking an otherwise
    perfectly resolvable address."""
    cache_path = tmp_path / "cache.json"
    diagnostics_path = tmp_path / "diagnostics.json"
    queries_seen = []

    def fake_geocode(query, **kwargs):
        queries_seen.append(query)
        return _fake_result()

    fake_geolocator = MagicMock()
    fake_geolocator.geocode.side_effect = fake_geocode

    with patch("geopy.geocoders.Nominatim", return_value=fake_geolocator):
        geocode.geocode_locations(
            ["Broad Art Center 240 Charles E Young Dr N, Los Angeles, CA 90095, United States"],
            cache_path=cache_path, diagnostics_path=diagnostics_path, approximations_path=tmp_path / "approximations.json", rate_limit_seconds=0,
            location_categories={"Broad Art Center 240 Charles E Young Dr N, Los Angeles, CA 90095, United States": "UCLA Classes"},
            anchors={"ucla": "UCLA, Los Angeles, CA"},
        )

    assert queries_seen == ["Broad Art Center 240 Charles E Young Dr N, Los Angeles, CA 90095, United States"]


def test_unresolvable_anchored_location_falls_back_to_the_anchors_own_coordinates(tmp_path):
    """"Boelter 5800" is a UCLA room number, not its own addressable point -
    if even the anchored query ("Boelter 5800, UCLA, Los Angeles, CA")
    can't be resolved, it should land at UCLA's own coordinates rather than
    being left off the map entirely."""
    cache_path = tmp_path / "cache.json"
    diagnostics_path = tmp_path / "diagnostics.json"
    approximations_path = tmp_path / "approximations.json"
    fake_geolocator = MagicMock()
    fake_geolocator.geocode.side_effect = lambda q, **kwargs: None  # never resolves, anchored or not

    with patch("geopy.geocoders.Nominatim", return_value=fake_geolocator):
        result = geocode.geocode_locations(
            ["Boelter 5800"], cache_path=cache_path, diagnostics_path=diagnostics_path,
            approximations_path=approximations_path, rate_limit_seconds=0,
            location_categories={"Boelter 5800": "UCLA Classes"},
            anchors={"ucla": {"query": "UCLA, Los Angeles, CA", "lat": 34.0689, "lon": -118.4452, "radius_km": 3.0}},
        )

    assert result["Boelter 5800"]["lat"] == 34.0689
    assert result["Boelter 5800"]["lon"] == -118.4452
    assert "approximate" in result["Boelter 5800"]["display_name"]
    # Now has a usable pin, so it's not a "failure" - and it IS recorded as
    # an approximation, which is a distinct, non-alarming kind of note.
    assert "Boelter 5800" not in geocode.load_diagnostics(diagnostics_path)
    assert geocode.load_approximations(approximations_path)["Boelter 5800"] == "UCLA, Los Angeles, CA"


def test_string_anchor_has_no_coordinates_to_fall_back_to(tmp_path):
    """A plain-string anchor (just query-text context, e.g. "UCLA, Los
    Angeles, CA" appended with no known lat/lon of its own) can't provide a
    fallback pin - stays a real failure, same as before this feature."""
    cache_path = tmp_path / "cache.json"
    diagnostics_path = tmp_path / "diagnostics.json"
    approximations_path = tmp_path / "approximations.json"
    fake_geolocator = MagicMock()
    fake_geolocator.geocode.side_effect = lambda q, **kwargs: None

    with patch("geopy.geocoders.Nominatim", return_value=fake_geolocator):
        result = geocode.geocode_locations(
            ["Ackerman 2408"], cache_path=cache_path, diagnostics_path=diagnostics_path,
            approximations_path=approximations_path, rate_limit_seconds=0,
            location_categories={"Ackerman 2408": "UCLA Clubs"},
            anchors={"ucla": "UCLA, Los Angeles, CA"},
        )

    assert result["Ackerman 2408"] is None
    assert "Ackerman 2408" in geocode.load_diagnostics(diagnostics_path)
    assert geocode.load_approximations(approximations_path) == {}


def test_approximation_cleared_once_the_real_address_resolves(tmp_path):
    cache_path = tmp_path / "cache.json"
    diagnostics_path = tmp_path / "diagnostics.json"
    approximations_path = tmp_path / "approximations.json"
    call_count = {"n": 0}

    def flaky_then_success(query, **kwargs):
        call_count["n"] += 1
        return None if call_count["n"] == 1 else _fake_result(lat=34.069, lon=-118.442)

    fake_geolocator = MagicMock()
    fake_geolocator.geocode.side_effect = flaky_then_success
    anchors = {"ucla": {"query": "UCLA, Los Angeles, CA", "lat": 34.0689, "lon": -118.4452, "radius_km": 3.0}}

    with patch("geopy.geocoders.Nominatim", return_value=fake_geolocator):
        geocode.geocode_locations(
            ["Boelter 5800"], cache_path=cache_path, diagnostics_path=diagnostics_path,
            approximations_path=approximations_path, rate_limit_seconds=0,
            location_categories={"Boelter 5800": "UCLA Classes"}, anchors=anchors,
        )
        assert "Boelter 5800" in geocode.load_approximations(approximations_path)

        geocode.geocode_locations(
            ["Boelter 5800"], cache_path=cache_path, diagnostics_path=diagnostics_path,
            approximations_path=approximations_path, rate_limit_seconds=0,
            location_categories={"Boelter 5800": "UCLA Classes"}, anchors=anchors, force=True,
        )
        assert "Boelter 5800" not in geocode.load_approximations(approximations_path)


def test_clear_approximation_entry_removes_only_that_location(tmp_path):
    approximations_path = tmp_path / "approximations.json"
    approximations_path.write_text(json.dumps({"A": "UCLA, Los Angeles, CA", "B": "Amgen, Thousand Oaks, CA"}))

    geocode.clear_approximation_entry("A", approximations_path)

    assert geocode.load_approximations(approximations_path) == {"B": "Amgen, Thousand Oaks, CA"}


def test_load_approximations_empty_when_no_file():
    assert geocode.load_approximations(Path("/nonexistent/approximations.json")) == {}


def test_bounded_amgen_anchor_also_skipped_for_a_complete_address(tmp_path):
    cache_path = tmp_path / "cache.json"
    diagnostics_path = tmp_path / "diagnostics.json"
    seen_kwargs = {}

    def fake_geocode(query, **kwargs):
        seen_kwargs.update(kwargs)
        return _fake_result()

    fake_geolocator = MagicMock()
    fake_geolocator.geocode.side_effect = fake_geocode

    with patch("geopy.geocoders.Nominatim", return_value=fake_geolocator):
        geocode.geocode_locations(
            ["1 Amgen Center Dr Newbury Park, CA, United States"],
            cache_path=cache_path, diagnostics_path=diagnostics_path, approximations_path=tmp_path / "approximations.json", rate_limit_seconds=0,
            location_categories={"1 Amgen Center Dr Newbury Park, CA, United States": "Work"},
            anchors={"amgen": {"query": "Amgen, Thousand Oaks, CA", "lat": 34.2064, "lon": -118.8253, "radius_km": 2.0}},
        )

    assert "bounded" not in seen_kwargs


# --- A second real-world batch: near-100% "found no match" across
# otherwise perfectly valid, well-known addresses. One failure exposed the
# actual request URL and it contained a raw embedded newline between the
# venue name and the street address - so these fixes are: normalize
# whitespace before querying, handle a fully comma-less "Street City ST
# ZIP", and retry with the business name stripped when a name is glued
# directly onto its own house number. ---

def test_normalize_whitespace_collapses_newlines_and_tabs():
    assert geocode._normalize_whitespace("Pub Saint Pierre\n410 Rue Saint-Pierre, Montréal QC") == \
        "Pub Saint Pierre 410 Rue Saint-Pierre, Montréal QC"
    assert geocode._normalize_whitespace("A   B\t\tC") == "A B C"
    assert geocode._normalize_whitespace("  leading and trailing  ") == "leading and trailing"


def test_insert_missing_city_comma_handles_a_fully_commaless_address():
    fixed = geocode._insert_missing_city_comma("232 Shumway Lane Mountain View CA 94041")
    assert fixed == "232 Shumway Lane, Mountain View, CA 94041"


def test_looks_like_complete_address_recognizes_canada():
    assert geocode._looks_like_complete_address("245 Queens Quay W, Toronto ON M5J 2K9, Canada")


@pytest.mark.parametrize("loc,expected", [
    ("10 Speed Coffee 1947 Sawtelle Blvd, Unit B, Los Angeles, CA 90025, United States",
     "1947 Sawtelle Blvd, Unit B, Los Angeles, CA 90025, United States"),
    ("101 Boxing Club 1714 Newbury Rd, Unit S, Newbury Park, CA 91320, United States",
     "1714 Newbury Rd, Unit S, Newbury Park, CA 91320, United States"),
    ("212 Hisae's 212 E Ninth St, New York, NY 10003, United States",
     "212 E Ninth St, New York, NY 10003, United States"),
    # The business's own name is "22nd Street Sportfishing" - its "22" has
    # no word boundary before "nd", so it's correctly never treated as a
    # candidate house number, only "141" is.
    ("22nd Street Sportfishing 141 W 22nd St, San Pedro, CA 90731, United States",
     "141 W 22nd St, San Pedro, CA 90731, United States"),
    ("Broad Art Center 240 Charles E Young Dr N, Los Angeles, CA 90095, United States",
     "240 Charles E Young Dr N, Los Angeles, CA 90095, United States"),
])
def test_strip_business_name_prefix_finds_the_real_house_number(loc, expected):
    assert geocode._strip_business_name_prefix(loc) == expected


def test_strip_business_name_prefix_none_when_address_already_starts_at_its_number():
    assert geocode._strip_business_name_prefix("1 Amgen Center Dr Newbury Park, CA, United States") is None
    assert geocode._strip_business_name_prefix("11024 Strathmore Dr Los Angeles, CA, United States") is None


def test_strip_business_name_prefix_none_when_only_a_unit_number_follows_the_real_address():
    """"1129 W 30th St Unit 9 Los Angeles..." has no business name to
    strip - "30th" is excluded as an ordinal street number, and "9" (the
    unit number) doesn't lead into any recognizable street suffix, so
    there's nothing safe to strip. Should stay a real failure rather than
    risk mangling a fine address into "9 Los Angeles, ..."."""
    assert geocode._strip_business_name_prefix("1129 W 30th St Unit 9 Los Angeles, CA, United States") is None


def test_strip_business_name_prefix_none_without_a_recognized_tail():
    assert geocode._strip_business_name_prefix("Boelter 5800") is None


def test_geocode_locations_retries_with_stripped_prefix_on_failure(tmp_path):
    cache_path = tmp_path / "cache.json"
    diagnostics_path = tmp_path / "diagnostics.json"
    approximations_path = tmp_path / "approximations.json"
    queries_seen = []

    def flaky(query, **kwargs):
        queries_seen.append(query)
        if query == "1947 Sawtelle Blvd, Unit B, Los Angeles, CA 90025, United States":
            return _fake_result()
        return None

    fake_geolocator = MagicMock()
    fake_geolocator.geocode.side_effect = flaky

    with patch("geopy.geocoders.Nominatim", return_value=fake_geolocator):
        result = geocode.geocode_locations(
            ["10 Speed Coffee 1947 Sawtelle Blvd, Unit B, Los Angeles, CA 90025, United States"],
            cache_path=cache_path, diagnostics_path=diagnostics_path,
            approximations_path=approximations_path, rate_limit_seconds=0,
        )

    assert len(queries_seen) == 2  # the original query, then the stripped retry
    assert result["10 Speed Coffee 1947 Sawtelle Blvd, Unit B, Los Angeles, CA 90025, United States"]["lat"] == 34.07
    assert "10 Speed Coffee 1947 Sawtelle Blvd, Unit B, Los Angeles, CA 90025, United States" not in geocode.load_diagnostics(diagnostics_path)


def test_geocode_locations_records_both_attempts_when_the_retry_also_fails(tmp_path):
    cache_path = tmp_path / "cache.json"
    diagnostics_path = tmp_path / "diagnostics.json"
    approximations_path = tmp_path / "approximations.json"
    fake_geolocator = MagicMock()
    fake_geolocator.geocode.side_effect = lambda q, **kwargs: None

    with patch("geopy.geocoders.Nominatim", return_value=fake_geolocator):
        geocode.geocode_locations(
            ["10 Speed Coffee 1947 Sawtelle Blvd, Unit B, Los Angeles, CA 90025, United States"],
            cache_path=cache_path, diagnostics_path=diagnostics_path,
            approximations_path=approximations_path, rate_limit_seconds=0,
        )

    reason = geocode.load_diagnostics(diagnostics_path)["10 Speed Coffee 1947 Sawtelle Blvd, Unit B, Los Angeles, CA 90025, United States"]
    assert "also tried stripping the likely business name" in reason
    assert "1947 Sawtelle" in reason


def test_geocode_locations_does_not_retry_a_bare_building_name():
    """The retry only fires for something that already looks like a
    complete address - a bare name like "Boelter 5800" has no business
    name glued onto a house number to strip in the first place."""
    cache_path_unused = None  # this test only needs to confirm call count
    queries_seen = []

    def fake_geocode(query, **kwargs):
        queries_seen.append(query)
        return None

    fake_geolocator = MagicMock()
    fake_geolocator.geocode.side_effect = fake_geocode

    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        with patch("geopy.geocoders.Nominatim", return_value=fake_geolocator):
            geocode.geocode_locations(
                ["Boelter 5800"], cache_path=tmp_path / "cache.json",
                diagnostics_path=tmp_path / "diagnostics.json",
                approximations_path=tmp_path / "approximations.json", rate_limit_seconds=0,
            )

    assert len(queries_seen) == 1  # no retry attempted


def test_insert_missing_city_comma_fixes_a_missing_state_comma():
    """"...Venice CA 90291..." - the street already has its comma before
    the city (unlike the flattened-address case), but the city runs
    straight into its state code with no comma of its own."""
    fixed = geocode._insert_missing_city_comma(
        "lululemon 1130 Abbot Kinney Blvd, Venice CA 90291, United States"
    )
    assert fixed == "lululemon 1130 Abbot Kinney Blvd, Venice, CA 90291, United States"


def test_strip_unit_designator_drops_a_comma_delimited_unit_clause():
    assert geocode._strip_unit_designator(
        "3096 McClintock Ave, Unit 1420, Los Angeles, CA 90007, United States"
    ) == "3096 McClintock Ave, Los Angeles, CA 90007, United States"
    assert geocode._strip_unit_designator(
        "1714 Newbury Rd, Unit S, Newbury Park, CA 91320, United States"
    ) == "1714 Newbury Rd, Newbury Park, CA 91320, United States"
    assert geocode._strip_unit_designator(
        "930 S Westwood Blvd, Ste 210, Los Angeles, CA 90024, United States"
    ) == "930 S Westwood Blvd, Los Angeles, CA 90024, United States"


def test_strip_unit_designator_none_when_nothing_to_drop():
    assert geocode._strip_unit_designator("1449 Second St, Santa Monica, CA 90401, United States") is None


def test_retry_queries_chains_business_name_and_unit_stripping():
    query = "Cafe Dulce 3096 McClintock Ave, Unit 1420, Los Angeles, CA 90007, United States"
    candidates = geocode._retry_queries(query)
    labels = [label for _, label in candidates]
    assert labels[:2] == ["stripping the likely business name", "dropping the unit/suite"]
    assert candidates[0][0] == "3096 McClintock Ave, Unit 1420, Los Angeles, CA 90007, United States"
    assert candidates[1][0] == "3096 McClintock Ave, Los Angeles, CA 90007, United States"


def test_geocode_locations_retries_through_business_name_then_unit_strip(tmp_path):
    cache_path = tmp_path / "cache.json"
    diagnostics_path = tmp_path / "diagnostics.json"
    approximations_path = tmp_path / "approximations.json"
    queries_seen = []

    def flaky(query, **kwargs):
        queries_seen.append(query)
        if query == "3096 McClintock Ave, Los Angeles, CA 90007, United States":
            return _fake_result()
        return None

    fake_geolocator = MagicMock()
    fake_geolocator.geocode.side_effect = flaky

    with patch("geopy.geocoders.Nominatim", return_value=fake_geolocator):
        result = geocode.geocode_locations(
            ["Cafe Dulce 3096 McClintock Ave, Unit 1420, Los Angeles, CA 90007, United States"],
            cache_path=cache_path, diagnostics_path=diagnostics_path,
            approximations_path=approximations_path, rate_limit_seconds=0,
        )

    assert len(queries_seen) == 3  # original, business-name-stripped, then unit-stripped
    loc = "Cafe Dulce 3096 McClintock Ave, Unit 1420, Los Angeles, CA 90007, United States"
    assert result[loc]["lat"] == 34.07
    assert loc not in geocode.load_diagnostics(diagnostics_path)


# --- A third real-world batch: street suffixes this module didn't
# recognize at all ("Avenida", "Row"), a missing comma between the
# state/ZIP and the country, and a unit/apartment clause with no comma
# anywhere near it (not just missing one comma, unlike the earlier
# "Unit 1420," case). ---

def test_insert_missing_city_comma_recognizes_row_at_the_end_of_a_street_name():
    assert geocode._insert_missing_city_comma(
        "377 Santana Row San Jose CA 95128"
    ) == "377 Santana Row, San Jose, CA 95128"


def test_strip_business_name_prefix_recognizes_avenida_and_row():
    assert geocode._strip_business_name_prefix(
        "Wildwood Regional Park 928 W Avenida de los Arboles, Thousand Oaks, CA 91360, United States"
    ) == "928 W Avenida de los Arboles, Thousand Oaks, CA 91360, United States"
    assert geocode._strip_business_name_prefix(
        "Zazil Cocina Mexicana 377 Santana Row, San Jose, CA 95128, United States"
    ) == "377 Santana Row, San Jose, CA 95128, United States"


def test_insert_missing_city_comma_fixes_a_missing_country_comma():
    assert geocode._insert_missing_city_comma(
        "1 Amgen Center Dr, Newbury Park, CA 91320 United States"
    ) == "1 Amgen Center Dr, Newbury Park, CA 91320, United States"


def test_insert_missing_city_comma_country_fix_is_a_no_op_when_already_correct():
    already_fine = "1 Amgen Center Dr, Newbury Park, CA 91320, United States"
    assert geocode._insert_missing_city_comma(already_fine) == already_fine


def test_strip_unit_designator_handles_a_clause_with_no_surrounding_commas_at_all():
    """"19401 Parthenia St Apt 1076 Northridge, CA, United States" has no
    comma anywhere near "Apt 1076" - dropping it must also repair the
    street->city gap it was masking, not just remove the clause and leave
    "St  Northridge" unfixed."""
    assert geocode._strip_unit_designator(
        "19401 Parthenia St Apt 1076 Northridge, CA, United States"
    ) == "19401 Parthenia St, Northridge, CA, United States"


def test_geocode_locations_retries_unit_strip_without_a_leading_comma(tmp_path):
    cache_path = tmp_path / "cache.json"
    diagnostics_path = tmp_path / "diagnostics.json"
    approximations_path = tmp_path / "approximations.json"
    queries_seen = []

    def flaky(query, **kwargs):
        queries_seen.append(query)
        if query == "19401 Parthenia St, Northridge, CA, United States":
            return _fake_result()
        return None

    fake_geolocator = MagicMock()
    fake_geolocator.geocode.side_effect = flaky

    with patch("geopy.geocoders.Nominatim", return_value=fake_geolocator):
        result = geocode.geocode_locations(
            ["19401 Parthenia St Apt 1076 Northridge, CA, United States"],
            cache_path=cache_path, diagnostics_path=diagnostics_path,
            approximations_path=approximations_path, rate_limit_seconds=0,
        )

    loc = "19401 Parthenia St Apt 1076 Northridge, CA, United States"
    assert result[loc]["lat"] == 34.07
    assert loc not in geocode.load_diagnostics(diagnostics_path)


def test_strip_unit_designator_handles_a_period_after_the_keyword():
    """"Apt. 309" has a period right after the keyword - `\\.?\\b` (the old
    ordering) never matched here, since a period and the following space
    are both non-word characters and there's no boundary between them.
    The keyword's own trailing boundary has to be checked before the
    optional period."""
    assert geocode._strip_unit_designator(
        "679 Gayley Ave Apt. 309, Los Angeles, CA, United States"
    ) == "679 Gayley Ave, Los Angeles, CA, United States"


def test_strip_unit_designator_handles_suite_hash_combo_without_orphaning_suite():
    """"Suite #20" previously only matched the "#20" half (`[\\w-]+` doesn't
    match "#"), leaving "Suite" behind to get wrongly absorbed as part of
    the city by the comma-insertion pass. The keyword and an optional "#"
    now match as one unit."""
    assert geocode._strip_unit_designator(
        "515 South Dr Suite #20 Mountain View, CA, United States"
    ) == "515 South Dr, Mountain View, CA, United States"


def test_strip_unit_designator_handles_ampersand_in_unit_id():
    """"Unit A&D" previously only matched "Unit A" (`[\\w-]+` doesn't match
    "&"), leaving "&D" glued onto the street name."""
    assert geocode._strip_unit_designator(
        "3170 Glendale Blvd, Unit A&D, Los Angeles, CA 90039, United States"
    ) == "3170 Glendale Blvd, Los Angeles, CA 90039, United States"


def test_strip_unit_designator_still_rejects_united_as_a_false_match():
    assert geocode._strip_unit_designator(
        "1714 Newbury Rd, Newbury Park, CA 91320, United States"
    ) is None


def test_retry_queries_tries_business_name_again_after_unit_strip():
    """"Home 6330 Randi Avenue #E208 Woodland Hills, CA 91367, United
    States" - the business name "Home" can't be split off until the "#E208"
    clause is gone, since the split point's boundary check needs the
    already-formed "..., Woodland Hills, CA ..." tail."""
    query = "Home 6330 Randi Avenue #E208 Woodland Hills, CA 91367, United States"
    candidates = geocode._retry_queries(query)
    labels = [label for _, label in candidates]
    assert "stripping the likely business name and dropping the unit/suite" in labels
    combined = dict(candidates)
    reverse = {label: cand for cand, label in candidates}
    assert reverse["stripping the likely business name and dropping the unit/suite"] == (
        "6330 Randi Avenue, Woodland Hills, CA 91367, United States"
    )


def test_business_name_and_city_for_a_landmark_whose_street_wont_resolve():
    """"Balboa Park 1549 El Prado, San Diego, CA 92101, United States" - "El
    Prado" isn't a recognized street suffix at all, so the business-name
    split alone can't confirm a real address tail, but the park's own
    name plus its city resolves fine on its own."""
    assert geocode._business_name_and_city(
        "Balboa Park 1549 El Prado, San Diego, CA 92101, United States"
    ) == "Balboa Park, San Diego"


def test_business_name_and_city_ignores_a_unit_number_when_picking_the_split():
    """A unit/suite number ("...Ave, Unit 1420") must not be mistaken for
    the real house number when picking where the business name ends."""
    assert geocode._business_name_and_city(
        "Cafe Dulce 3096 McClintock Ave, Unit 1420, Los Angeles, CA 90007, United States"
    ) == "Cafe Dulce, Los Angeles"


def test_business_name_and_city_is_none_without_a_business_name_to_split_off():
    assert geocode._business_name_and_city(
        "1549 El Prado, San Diego, CA 92101, United States"
    ) is None


def test_retry_queries_offers_name_and_city_for_a_landmark():
    query = "Balboa Park 1549 El Prado, San Diego, CA 92101, United States"
    candidates = geocode._retry_queries(query)
    reverse = {label: cand for cand, label in candidates}
    assert reverse["trying just the name and city"] == "Balboa Park, San Diego"


def test_substitute_la_neighborhood_city_swaps_a_known_neighborhood():
    assert geocode._substitute_la_neighborhood_city(
        "7610 Woodley Ave, Van Nuys, CA, United States"
    ) == "7610 Woodley Ave, Los Angeles, CA, United States"
    assert geocode._substitute_la_neighborhood_city(
        "580 Los Liones Dr, Pacific Palisades, CA, United States"
    ) == "580 Los Liones Dr, Los Angeles, CA, United States"


def test_substitute_la_neighborhood_city_is_none_for_an_unrecognized_city():
    assert geocode._substitute_la_neighborhood_city(
        "1549 El Prado, San Diego, CA 92101, United States"
    ) is None


def test_retry_queries_offers_la_neighborhood_substitution_as_a_last_resort():
    query = "7610 Woodley Ave, Van Nuys, CA, United States"
    candidates = geocode._retry_queries(query)
    reverse = {label: cand for cand, label in candidates}
    assert reverse["trying the containing city (Los Angeles) instead of the neighborhood"] == (
        "7610 Woodley Ave, Los Angeles, CA, United States"
    )


def test_geocode_locations_falls_back_through_neighborhood_substitution(tmp_path):
    cache_path = tmp_path / "cache.json"
    diagnostics_path = tmp_path / "diagnostics.json"
    approximations_path = tmp_path / "approximations.json"

    def flaky(query, **kwargs):
        if query == "7610 Woodley Ave, Los Angeles, CA, United States":
            return _fake_result()
        return None

    fake_geolocator = MagicMock()
    fake_geolocator.geocode.side_effect = flaky

    with patch("geopy.geocoders.Nominatim", return_value=fake_geolocator):
        result = geocode.geocode_locations(
            ["7610 Woodley Ave, Van Nuys, CA, United States"],
            cache_path=cache_path, diagnostics_path=diagnostics_path,
            approximations_path=approximations_path, rate_limit_seconds=0,
        )

    loc = "7610 Woodley Ave, Van Nuys, CA, United States"
    assert result[loc]["lat"] == 34.07
    assert loc not in geocode.load_diagnostics(diagnostics_path)


def test_insert_missing_city_comma_handles_a_two_letter_directional_suffix():
    """"St NW Washington DC 20001" - without treating "NW" as part of the
    street suffix, it's indistinguishable from a short capitalized city
    name and gets wrongly swallowed into the city capture ("NW
    Washington" instead of "Washington")."""
    assert geocode._insert_missing_city_comma(
        "1234 4th St NW Washington DC 20001"
    ) == "1234 4th St NW, Washington, DC 20001"


def test_insert_missing_city_comma_handles_a_single_letter_directional_suffix():
    """A single-letter direction ("...Blvd W...") is too short to match the
    city-word pattern at all, which previously blocked the whole regex
    from matching anywhere and left no comma inserted."""
    assert geocode._insert_missing_city_comma(
        "500 Wilshire Blvd W Los Angeles CA 90017"
    ) == "500 Wilshire Blvd W, Los Angeles, CA 90017"


def test_insert_missing_city_comma_directional_suffix_with_existing_state_comma():
    assert geocode._insert_missing_city_comma(
        "1234 4th St NW Washington, DC"
    ) == "1234 4th St NW, Washington, DC"


def test_geocode_locations_resolves_a_directional_street_suffix(tmp_path):
    cache_path = tmp_path / "cache.json"
    diagnostics_path = tmp_path / "diagnostics.json"
    approximations_path = tmp_path / "approximations.json"

    def flaky(query, **kwargs):
        if query == "1234 4th St NW, Washington, DC 20001":
            return _fake_result()
        return None

    fake_geolocator = MagicMock()
    fake_geolocator.geocode.side_effect = flaky

    with patch("geopy.geocoders.Nominatim", return_value=fake_geolocator):
        result = geocode.geocode_locations(
            ["1234 4th St NW Washington DC 20001"],
            cache_path=cache_path, diagnostics_path=diagnostics_path,
            approximations_path=approximations_path, rate_limit_seconds=0,
        )

    loc = "1234 4th St NW Washington DC 20001"
    assert result[loc]["lat"] == 34.07
    assert loc not in geocode.load_diagnostics(diagnostics_path)


def test_strip_street_direction_drops_a_two_letter_direction():
    assert geocode._strip_street_direction(
        "1234 4th St NW, Washington, DC 20001"
    ) == "1234 4th St, Washington, DC 20001"


def test_strip_street_direction_drops_a_single_letter_direction():
    assert geocode._strip_street_direction(
        "500 Wilshire Blvd W, Los Angeles, CA 90017, United States"
    ) == "500 Wilshire Blvd, Los Angeles, CA 90017, United States"


def test_strip_street_direction_is_none_without_a_direction_to_drop():
    assert geocode._strip_street_direction(
        "500 Wilshire Blvd, Los Angeles, CA 90017, United States"
    ) is None


def test_retry_queries_offers_dropping_the_directional_suffix():
    query = "1234 4th St NW, Washington, DC 20001"
    candidates = geocode._retry_queries(query)
    reverse = {label: cand for cand, label in candidates}
    assert reverse["dropping the street's directional suffix"] == "1234 4th St, Washington, DC 20001"


def test_retry_queries_chains_direction_stripping_with_business_name_and_unit():
    """A business name AND a unit clause AND a directional suffix, all at
    once - each fixup should still get a chance once the others are
    cleared, not just the first one tried."""
    query = "HomeState 3170 Glendale Blvd NW, Unit A&D, Los Angeles, CA 90039, United States"
    candidates = geocode._retry_queries(query)
    reverse = {label: cand for cand, label in candidates}
    assert reverse["dropping the unit/suite"] == "3170 Glendale Blvd NW, Los Angeles, CA 90039, United States"
    assert reverse["dropping the street's directional suffix"] == "3170 Glendale Blvd, Los Angeles, CA 90039, United States"


def test_geocode_locations_resolves_after_dropping_directional_suffix(tmp_path):
    cache_path = tmp_path / "cache.json"
    diagnostics_path = tmp_path / "diagnostics.json"
    approximations_path = tmp_path / "approximations.json"

    def flaky(query, **kwargs):
        if query == "1234 4th St, Washington, DC 20001":
            return _fake_result()
        return None

    fake_geolocator = MagicMock()
    fake_geolocator.geocode.side_effect = flaky

    with patch("geopy.geocoders.Nominatim", return_value=fake_geolocator):
        result = geocode.geocode_locations(
            ["1234 4th St NW Washington DC 20001"],
            cache_path=cache_path, diagnostics_path=diagnostics_path,
            approximations_path=approximations_path, rate_limit_seconds=0,
        )

    loc = "1234 4th St NW Washington DC 20001"
    assert result[loc]["lat"] == 34.07
    assert loc not in geocode.load_diagnostics(diagnostics_path)


@pytest.mark.parametrize("osm_class,osm_type,expected", [
    ("place", "house", "residential"),
    ("building", "apartments", "residential"),
    ("shop", "supermarket", "commercial"),
    ("office", "company", "commercial"),
    ("amenity", "restaurant", "commercial"),
    ("amenity", "school", "public"),
    ("amenity", "some_new_amenity_type_not_in_either_list", "public"),
    ("leisure", "park", "recreational"),
    ("tourism", "museum", "recreational"),
    (None, None, "unknown"),
    ("highway", "residential", "unknown"),  # a road's own OSM type, not a building's - not actually residential
])
def test_classify_place(osm_class, osm_type, expected):
    assert geocode._classify_place(osm_class, osm_type) == expected


def test_geocode_locations_records_place_type_from_osm_class_and_type(tmp_path):
    cache_path = tmp_path / "cache.json"
    fake_geolocator = MagicMock()
    fake_geolocator.geocode.return_value = _fake_result(osm_class="amenity", osm_type="restaurant")

    with patch("geopy.geocoders.Nominatim", return_value=fake_geolocator):
        result = geocode.geocode_locations(
            ["Some Restaurant, Los Angeles, CA"],
            cache_path=cache_path,
            diagnostics_path=tmp_path / "diagnostics.json",
            approximations_path=tmp_path / "approximations.json",
            rate_limit_seconds=0,
        )

    assert result["Some Restaurant, Los Angeles, CA"]["place_type"] == "commercial"


def test_geocode_locations_approximate_anchor_placement_has_unknown_place_type(tmp_path):
    fake_geolocator = MagicMock()
    fake_geolocator.geocode.return_value = None  # never resolves, even with the anchor appended

    with patch("geopy.geocoders.Nominatim", return_value=fake_geolocator):
        result = geocode.geocode_locations(
            ["Boelter 5800"],
            cache_path=tmp_path / "cache.json",
            diagnostics_path=tmp_path / "diagnostics.json",
            approximations_path=tmp_path / "approximations.json",
            rate_limit_seconds=0,
            location_categories={"Boelter 5800": "UCLA Clubs"},
            anchors={"ucla": {"query": "UCLA, Los Angeles, CA", "lat": 34.0689, "lon": -118.4452, "radius_km": 3.0}},
        )

    assert result["Boelter 5800"]["place_type"] == "unknown"


def test_refresh_place_details_updates_details_but_never_position_or_address(tmp_path):
    cache_path = tmp_path / "cache.json"
    overrides_path = tmp_path / "overrides.json"
    cache_path.write_text(json.dumps({
        "Cafe": {"lat": 1.0, "lon": 2.0, "display_name": "Old Cafe address", "city": "Old", "country": None,
                 "neighbourhood": None, "state": None, "place_type": "unknown"},
        "Nowhere": None,
    }))
    # A hand-fixed location: only lat/lon/display_name, no place details yet.
    overrides_path.write_text(json.dumps({"Pier": {"lat": 34.0, "lon": -118.5, "display_name": "My fixed pier"}}))

    reverse_calls = []
    def fake_reverse(point, **kwargs):
        reverse_calls.append(point)
        result = _fake_result(lat=99.0, lon=99.0, city="Santa Monica", country="United States", state="California", osm_class="amenity", osm_type="cafe")
        result.address = "A DIFFERENT address"
        return result

    fake_geolocator = MagicMock()
    fake_geolocator.reverse.side_effect = fake_reverse
    with patch("geopy.geocoders.Nominatim", return_value=fake_geolocator):
        counts = geocode.refresh_place_details(
            ["Cafe", "Pier", "Nowhere", "Unseen"], cache_path=cache_path, overrides_path=overrides_path, rate_limit_seconds=0,
        )

    assert counts == {"updated": 2, "skipped": 2, "failed": 0}
    assert reverse_calls == [(1.0, 2.0), (34.0, -118.5)]
    cache = json.loads(cache_path.read_text())
    overrides = json.loads(overrides_path.read_text())
    assert cache["Cafe"]["lat"] == 1.0 and cache["Cafe"]["lon"] == 2.0
    assert cache["Cafe"]["display_name"] == "Old Cafe address"
    assert (cache["Cafe"]["city"], cache["Cafe"]["country"], cache["Cafe"]["state"], cache["Cafe"]["place_type"]) == \
        ("Santa Monica", "United States", "California", "commercial")
    assert cache["Nowhere"] is None
    assert overrides["Pier"]["display_name"] == "My fixed pier"
    assert (overrides["Pier"]["lat"], overrides["Pier"]["lon"]) == (34.0, -118.5)
    assert overrides["Pier"]["country"] == "United States"


def test_refresh_place_details_leaves_entry_alone_when_lookup_fails(tmp_path):
    cache_path = tmp_path / "cache.json"
    original = {"lat": 1.0, "lon": 2.0, "display_name": "x", "city": "Keep", "country": "Keepland",
                "neighbourhood": None, "state": None, "place_type": "residential"}
    cache_path.write_text(json.dumps({"Home": original}))
    fake_geolocator = MagicMock()
    fake_geolocator.reverse.side_effect = TimeoutError("slow")
    with patch("geopy.geocoders.Nominatim", return_value=fake_geolocator):
        counts = geocode.refresh_place_details(["Home"], cache_path=cache_path, overrides_path=tmp_path / "o.json", rate_limit_seconds=0)
    assert counts == {"updated": 0, "skipped": 0, "failed": 1}
    assert json.loads(cache_path.read_text())["Home"] == original
