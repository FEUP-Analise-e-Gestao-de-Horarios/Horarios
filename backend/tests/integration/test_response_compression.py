"""Integration tests for response compression (``GZipMiddleware``).

API responses are gzip-compressed when the client says it accepts gzip, and
sent as plain JSON otherwise. The export endpoint is used because its payload
is the largest one the API returns.
"""

import gzip
import json

from django.test import Client

from tests.integration._export_seed import seed_reference_data, seed_session, uid


def _seed_move(export_dbs) -> None:
    """Seed one session moved from 08:30 to 10:00, so the export is not empty."""
    for db, start_time in ((export_dbs.initial, 830), (export_dbs.general, 1000)):
        seed_reference_data(db)
        seed_session(db, session_id=uid(100), start_time=start_time, original_block_id=uid(200))


def test_response_is_gzipped_when_the_client_accepts_it(auth_client: Client, export_dbs) -> None:
    _seed_move(export_dbs)
    url = f"/api/projects/{export_dbs.project_id}/export/"

    plain = auth_client.post(url)
    compressed = auth_client.post(url, headers={"accept-encoding": "gzip"})

    assert compressed.status_code == 200
    assert compressed["Content-Encoding"] == "gzip"
    assert len(compressed.content) < len(plain.content)
    # Decompressing gives the same payload the plain request returns.
    body = json.loads(gzip.decompress(compressed.content))
    assert body["data"] == plain.json()["data"]


def test_response_is_plain_when_the_client_does_not_accept_gzip(
    auth_client: Client,
    export_dbs,
) -> None:
    _seed_move(export_dbs)

    response = auth_client.post(f"/api/projects/{export_dbs.project_id}/export/")

    assert response.status_code == 200
    assert not response.has_header("Content-Encoding")
    assert len(response.json()["data"]["modification_steps"]) == 1
