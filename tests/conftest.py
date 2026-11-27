import json

import pytest


class FakeResponse:
    def __init__(self, status=200, payload=None, content=b"", headers=None):
        self.status_code = status
        self._payload = payload
        self.content = content
        self.headers = headers or {}

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


class FakeSession:
    """Sessao requests falsa: devolve respostas em sequencia e grava as chamadas."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def get(self, url, params=None, timeout=None):
        self.calls.append((url, dict(params or {})))
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def post(self, url, data=None, timeout=None):
        self.calls.append((url, dict(data or {})))
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


@pytest.fixture
def fake_session():
    return FakeSession


@pytest.fixture
def fake_response():
    return FakeResponse


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    # Nenhum teste toca ~/.music_recap.
    monkeypatch.setenv("MUSIC_RECAP_HOME", str(tmp_path / "home"))
    return tmp_path / "home"


def dumps(obj):
    return json.dumps(obj)


@pytest.fixture(autouse=True)
def no_rate_limit(monkeypatch):
    from music_recap import itunes

    monkeypatch.setattr(itunes.LIMITER, "min_interval", 0.0)


@pytest.fixture(autouse=True)
def no_keychain(monkeypatch):
    # Nenhum teste le credenciais reais do Last.fm.
    from music_recap import scrobble

    monkeypatch.setattr(scrobble, "_keychain_get", lambda account: None)
    monkeypatch.setattr(scrobble, "_keychain_set", lambda account, value: None)
