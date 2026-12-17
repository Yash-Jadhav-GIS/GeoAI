"""Overpass mirror fallback: a failing public instance must not kill a query."""

import asyncio

import pytest

from geoagent.core.config import OVERPASS_BASE_URL, OVERPASS_FALLBACK_URLS
from geoagent.core.exceptions import OverpassError
from geoagent.services import overpass as overpass_mod


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"status {self.status_code}")

    def json(self):
        if not isinstance(self._payload, dict):
            raise ValueError("Expecting value: line 1 column 1")
        return self._payload


class FakeClient:
    """Returns HTML, then times out, then answers with JSON."""

    urls = []

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def get(self, url, **kwargs):
        self.urls.append(url)
        if len(self.urls) == 1:
            return FakeResponse("<!DOCTYPE html>broken mirror</html>")
        if len(self.urls) == 2:
            raise overpass_mod.httpx.TimeoutException("timeout")
        return FakeResponse({"elements": [{"id": 1}]})


@pytest.fixture(autouse=True)
def _no_backoff(monkeypatch):
    async def no_sleep(*args, **kwargs):
        return None

    monkeypatch.setattr(overpass_mod.asyncio, "sleep", no_sleep)


def test_rotates_mirrors_until_one_answers(monkeypatch):
    FakeClient.urls = []
    monkeypatch.setattr(overpass_mod.httpx, "AsyncClient", FakeClient)

    result = asyncio.run(
        overpass_mod.OverpassService().fetch_features("QUERY", max_retries=2)
    )

    assert result == {"elements": [{"id": 1}]}
    assert FakeClient.urls[0] == OVERPASS_BASE_URL
    assert len(set(FakeClient.urls)) == 3
    assert set(FakeClient.urls[1:]) <= set(OVERPASS_FALLBACK_URLS)


def test_all_mirrors_fail_raises_domain_error(monkeypatch):
    class DeadClient(FakeClient):
        urls = []

        async def get(self, url, **kwargs):
            self.urls.append(url)
            raise overpass_mod.httpx.TimeoutException("timeout")

    monkeypatch.setattr(overpass_mod.httpx, "AsyncClient", DeadClient)

    with pytest.raises(OverpassError, match="timed out"):
        asyncio.run(
            overpass_mod.OverpassService().fetch_features("QUERY", max_retries=2)
        )
