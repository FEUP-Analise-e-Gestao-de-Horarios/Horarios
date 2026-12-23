"""Integration tests for response compression (``GZipMiddleware``).

API responses are gzip-compressed when the client says it accepts gzip, and
sent as plain JSON otherwise. The export endpoint is used because its payload
is the largest one the API returns.
"""

import gzip
import json

import pytest
from django.test import Client

from tests.integration._export_seed import seed_reference_data, seed_session, uid
from tests.integration.conftest import ExportDBs


@pytest.fixture
def export_url(export_dbs: ExportDBs) -> str:
    """The export URL of a project with one session moved from 08:30 to 10:00."""
    for db, start_time in ((export_dbs.initial, 830), (export_dbs.general, 1000)):
        seed_reference_data(db)
        seed_session(db, session_id=uid(100), start_time=start_time, original_block_id=uid(200))
    return f"/api/projects/{export_dbs.project_id}/export/"


def _moved_sessions(body: dict) -> list[list[str]]:
    return [step["session_ids"] for step in body["data"]["modification_steps"]]


@pytest.mark.parametrize("accept_encoding", ["gzip", "gzip, deflate, br"])
def test_response_is_gzipped_for_a_client_that_accepts_gzip(
    auth_client: Client,
    export_url: str,
    accept_encoding: str,
) -> None:
    plain = auth_client.get(export_url)
    compressed = auth_client.get(export_url, headers={"accept-encoding": accept_encoding})

    assert compressed.status_code == 200
    assert compressed["Content-Encoding"] == "gzip"
    assert len(compressed.content) < len(plain.content)
    # Decompressing gives the same payload the plain request returns.
    body = json.loads(gzip.decompress(compressed.content))
    assert _moved_sessions(body) == [[uid(100).hex]]
    assert body["data"] == plain.json()["data"]


@pytest.mark.parametrize("accept_encoding", [None, "identity", "br"])
def test_response_is_plain_for_a_client_that_does_not_accept_gzip(
    auth_client: Client,
    export_url: str,
    accept_encoding: str | None,
) -> None:
    headers = {} if accept_encoding is None else {"accept-encoding": accept_encoding}

    response = auth_client.get(export_url, headers=headers)

    assert response.status_code == 200
    assert not response.has_header("Content-Encoding")
    assert _moved_sessions(json.loads(response.content)) == [[uid(100).hex]]
