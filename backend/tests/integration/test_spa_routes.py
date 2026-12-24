"""Integration tests for the exporter page routes in ``src.config.urls``.

React Router owns the exporter pages, but a deep link or a browser refresh asks
Django for the same path, so each page needs a route that serves the single-page
app's ``index.html``. That file is the frontend build output and is absent under
tests, so a stand-in is placed on the template path.
"""

from pathlib import Path

import pytest
from django.test import Client
from pytest_django import Settings

SHELL = "<!doctype html><title>AGH</title><div id='root'></div>"


@pytest.fixture
def spa_shell(settings: Settings, tmp_path: Path) -> str:
    """Serve a stand-in ``index.html`` in place of the frontend build output."""
    (tmp_path / "index.html").write_text(SHELL)
    settings.TEMPLATES = [{**settings.TEMPLATES[0], "DIRS": [tmp_path]}]
    return SHELL


@pytest.mark.parametrize(
    "path",
    [
        pytest.param("/projects/7/export", id="export"),
        pytest.param(
            "/projects/7/export/session?exportSession=abc&exportSessionChange=added",
            id="export-session-context",
        ),
    ],
)
def test_exporter_page_serves_the_single_page_app(spa_shell: str, path: str) -> None:
    response = Client().get(path)

    assert response.status_code == 200
    assert response.content.decode() == spa_shell
