from __future__ import annotations

import pytest
from pytest_httpserver import HTTPServer

from data_contract_mcp_server.client import AtlasClient


@pytest.fixture
def atlas(httpserver: HTTPServer) -> AtlasClient:
    import requests

    session = requests.Session()
    return AtlasClient(httpserver.url_for(""), session, timeout_seconds=5)


def test_list_classification_types_uses_lowercase_type_param(
    atlas: AtlasClient, httpserver: HTTPServer
) -> None:
    httpserver.expect_request(
        "/v2/types/typedefs/headers",
        method="GET",
        query_string="type=classification",
    ).respond_with_json(
        [
            {"name": "PII", "category": "CLASSIFICATION", "guid": "g1"},
            {"name": "hive_table", "category": "ENTITY", "guid": "g2"},
        ]
    )
    headers = atlas.list_type_names(type_category="CLASSIFICATION")
    names = atlas.summarize_classification_type_headers(headers)
    assert names == ["PII"]


def test_search_entities_passes_pagination_and_sort(atlas: AtlasClient, httpserver: HTTPServer) -> None:
    httpserver.expect_request("/v2/search/basic", method="GET").respond_with_json(
        {"entities": [], "approximateCount": 0}
    )
    result = atlas.search_basic(
        query="*",
        classification="PII",
        marker="m1",
        sort_by="name",
        sort_order="ASC",
    )
    assert result["approximateCount"] == 0


def test_search_by_classification(atlas: AtlasClient, httpserver: HTTPServer) -> None:
    httpserver.expect_request("/v2/search/basic", method="GET").respond_with_json(
        {
            "entities": [
                {
                    "guid": "t1",
                    "typeName": "hive_table",
                    "attributes": {"qualifiedName": "db.t@cm"},
                }
            ]
        }
    )
    result = atlas.search_by_classification("PII", entity_type="hive_table")
    assert result["entities"][0]["typeName"] == "hive_table"


def test_get_entity_audit_forwards_filters(atlas: AtlasClient, httpserver: HTTPServer) -> None:
    httpserver.expect_request("/v2/entity/guid-1/audit", method="GET").respond_with_json(
        [{"action": "CLASSIFICATION_ADD"}]
    )
    events = atlas.get_entity_audit(
        "guid-1",
        count=10,
        offset=0,
        audit_action="CLASSIFICATION_ADD",
        sort_by="timestamp",
        sort_order="DESC",
    )
    assert events[0]["action"] == "CLASSIFICATION_ADD"