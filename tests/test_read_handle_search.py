"""Native indexed search bindings over real, pinned .pact files."""

from __future__ import annotations

import json

import pytest

import pactree
from pactree import ContextTree, Placement
from pactree.components import TextContent


@pytest.fixture
def search_file(tmp_path):
    path = tmp_path / "search.pact"
    tree = ContextTree.with_id("indexed_search_binding")
    tree.save(path)
    ids = []
    for content in ("a€ bounded needle", "external needle " * 1000):
        trace = tree.insert(TextContent(content=content), Placement(-1, 0))
        ids.append(trace.produced_component_ids[0])
    tree.send()
    return tree, path, ids


def test_selector_identity_and_payload_free_metadata_pages(search_file):
    _, path, ids = search_file
    with pactree.open_handle(path) as handle:
        eligible = handle.search_selector_eligibility(f"#{ids[0]}")
        first = handle.search_source_page(max_components=1, max_metadata_bytes=4096)
        second = handle.search_source_page(after_ordinal=first["next_ordinal"])
        rows = first["components"] + second["components"]
        assert eligible["eligible_components"] == 1
        assert eligible["execution_plan"] == "indexed_bitmap"
        assert {row["component_id"] for row in rows} == {*ids, "system"}
        assert [row["component_id"] for row in rows
                if row["ordinal"] in eligible["eligible_ordinals"]] == [ids[0]]
        assert first["total_components"] + 1 == eligible["total_components"]
        assert first["next_ordinal"] == 1
        assert second["next_ordinal"] is None
        assert len(json.dumps(first, separators=(",", ":")).encode()) <= 4096
        assert all(row["fields"] == [{"field": "content", "is_json": False}]
                   for row in rows if row["component_id"] in ids)
        assert next(row for row in rows if row["component_id"] == "system")["fields"] == []
        assert all("content" not in row and "content_ref" not in row for row in rows)


def test_search_field_pages_preserve_utf8_and_external_content(search_file):
    _, path, ids = search_file
    with pactree.open_handle(path) as handle:
        locator = {"component_id": ids[0], "field": "content", "offset": 0}
        first = handle.read_search_field(locator, max_bytes=3)
        assert first == {"locator": locator, "data": [97], "next_offset": 1}
        second = handle.read_search_field({**locator, "offset": 1}, max_bytes=3)
        assert bytes(second["data"]).decode() == "€"
        assert second["next_offset"] == 4
        external = handle.read_search_field(
            {**locator, "component_id": ids[1]}, max_bytes=16,
        )
        assert bytes(external["data"]) == b"external needle "
        assert external["next_offset"] == 16


def test_hydration_preserves_locators_and_total_byte_budget(search_file):
    _, path, ids = search_file
    with pactree.open_handle(path) as handle:
        hits = [{"component_id": component_id, "field": "content", "offset": 0, "max_bytes": 4}
                for component_id in ids]
        hydrated = handle.hydrate_search_hits(hits, max_total_bytes=6)
        assert [row["component_id"] for row in hydrated] == ids
        assert [bytes(row["field"]["data"]).decode() for row in hydrated] == ["a€", "ex"]
        assert sum(len(row["field"]["data"]) for row in hydrated) == 6
        assert hydrated[1]["field"]["locator"] == {key: value for key, value in hits[1].items()
                                                     if key != "max_bytes"}
        with pytest.raises(pactree.PactInvalidInput, match="total byte budget"):
            handle.hydrate_search_hits(hits, max_total_bytes=4)


@pytest.mark.parametrize("kwargs", [
    {"max_components": 0}, {"max_components": 4097},
    {"max_metadata_bytes": 0}, {"max_metadata_bytes": 1},
    {"max_metadata_bytes": 16 * 1024 * 1024 + 1}, {"after_ordinal": 100},
])
def test_source_page_rejects_invalid_limits(search_file, kwargs):
    _, path, _ = search_file
    with pactree.open_handle(path) as handle:
        with pytest.raises(pactree.PactInvalidInput):
            handle.search_source_page(**kwargs)


def test_search_rejects_invalid_locators_fields_and_budgets(search_file):
    _, path, ids = search_file
    locator = {"component_id": ids[0], "field": "content", "offset": 0}
    with pactree.open_handle(path) as handle:
        for invalid in ({}, {**locator, "offset": -1}):
            with pytest.raises(pactree.PactInvalidInput):
                handle.read_search_field(invalid, max_bytes=16)
        for invalid in ({**locator, "component_id": "missing"}, {**locator, "field": "absent"}):
            with pytest.raises(pactree.PactNotFound):
                handle.read_search_field(invalid, max_bytes=16)
        with pytest.raises(pactree.PactInvalidInput):
            handle.read_search_field({**locator, "offset": 2}, max_bytes=16)
        for budget in (0, 16 * 1024 * 1024 + 1):
            with pytest.raises(pactree.PactInvalidInput):
                handle.read_search_field(locator, max_bytes=budget)
            with pytest.raises(pactree.PactInvalidInput):
                handle.hydrate_search_hits([], max_total_bytes=budget)
        with pytest.raises(pactree.PactInvalidInput):
            handle.hydrate_search_hits([locator], max_total_bytes=16)
        with pytest.raises(pactree.PactInvalidInput):
            handle.search_selector_eligibility("[")
        with pytest.raises(pactree.PactError, match="allow_expensive_selector"):
            handle.search_selector_eligibility("@history .text_content")
        fallback = handle.search_selector_eligibility(
            "@history .text_content", allow_expensive_selector=True,
        )
        assert fallback["execution_plan"] == "unsupported_for_snapshot"
        assert fallback["eligible_ordinals"] == []


def test_search_handle_is_pinned_until_refresh_and_rejects_closed_calls(search_file):
    tree, path, ids = search_file
    handle = pactree.open_handle(path)
    before = handle.search_source_page()
    tree.insert(TextContent(content="later"), Placement(-1, 0))
    tree.send()
    assert handle.search_source_page() == before
    handle.refresh()
    assert handle.search_source_page()["total_components"] == before["total_components"] + 1
    handle.close()
    locator = {"component_id": ids[0], "field": "content", "offset": 0}
    for operation in (
        lambda: handle.search_selector_eligibility("*"),
        lambda: handle.search_source_page(),
        lambda: handle.read_search_field(locator, 16),
        lambda: handle.hydrate_search_hits([], 16),
    ):
        with pytest.raises(pactree.PactError, match="closed"):
            operation()
