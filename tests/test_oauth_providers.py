"""Tests for entra:// and oauth2:// token references."""

import httpx
import pytest

from dedalo import secret_providers as providers, secrets

CLIENT_SECRET = "s3cr3t-client-value"
TENANT = "11111111-2222-3333-4444-555555555555"
REF = f"entra://{TENANT}/app-id-1?secret=entra-app"


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(secrets, "DIR", tmp_path / "secrets")
    monkeypatch.setattr(secrets, "KEY_FILE", tmp_path / "master.key")
    for var in ("DEDALO_MASTER_KEY", "DEDALO_MASTER_KEY_FILE", "DEDALO_SECRETS_CACHE_TTL"):
        monkeypatch.delenv(var, raising=False)
    providers.clear_cache()
    providers._ref_locks.clear()
    secrets.set("entra-app", CLIENT_SECRET)
    yield
    providers.clear_cache()


class Calls:
    def __init__(self, status=200, body=None):
        self.status = status
        self.body = body if body is not None else {"access_token": "tok-1", "expires_in": 3599}
        self.calls = []

    def __call__(self, url, **kw):
        self.calls.append((url, kw))
        return httpx.Response(self.status, json=self.body, request=httpx.Request("POST", url))


def test_entra_happy_path(monkeypatch):
    fake = Calls()
    monkeypatch.setattr(httpx, "post", fake)
    assert providers.resolve(REF) == "tok-1"
    url, kw = fake.calls[0]
    assert url == f"https://login.microsoftonline.com/{TENANT}/oauth2/v2.0/token"
    assert kw["data"] == {
        "grant_type": "client_credentials", "client_id": "app-id-1",
        "client_secret": CLIENT_SECRET, "scope": "https://graph.microsoft.com/.default",
    }


def test_entra_scope_authority_and_encoding(monkeypatch):
    fake = Calls()
    monkeypatch.setattr(httpx, "post", fake)
    ref = "entra://contoso.com/app?secret=entra-app&authority=login.microsoftonline.us&scope=https%3A%2F%2Fapi.loganalytics.io%2F.default"
    providers.resolve(ref)
    url, kw = fake.calls[0]
    assert url == "https://login.microsoftonline.us/contoso.com/oauth2/v2.0/token"
    assert kw["data"]["scope"] == "https://api.loganalytics.io/.default"


def test_token_cached_and_refreshed(monkeypatch):
    fake = Calls()
    monkeypatch.setattr(httpx, "post", fake)
    clock = [1000.0]
    monkeypatch.setattr(providers.time, "monotonic", lambda: clock[0])
    assert providers.resolve(REF) == "tok-1"
    clock[0] += 3000  # expires_in 3599 - 300 margin = 3299
    assert providers.resolve(REF) == "tok-1"
    assert len(fake.calls) == 1
    clock[0] += 400
    fake.body = {"access_token": "tok-2", "expires_in": 3599}
    assert providers.resolve(REF) == "tok-2"
    assert len(fake.calls) == 2


def test_token_cached_even_with_cache_disabled(monkeypatch):
    monkeypatch.setenv("DEDALO_SECRETS_CACHE_TTL", "0")
    fake = Calls()
    monkeypatch.setattr(httpx, "post", fake)
    providers.resolve(REF)
    providers.resolve(REF)
    assert len(fake.calls) == 1


def test_ttl_rules():
    assert providers._token_ttl(3600) == 3300
    assert providers._token_ttl(120) == 60
    assert providers._token_ttl(None) == 3000


def test_oauth2_with_audience(monkeypatch):
    fake = Calls()
    monkeypatch.setattr(httpx, "post", fake)
    ref = "oauth2://tenant.auth0.com/oauth/token?client_id=abc&secret=entra-app&audience=https://api.example.com&scope=read"
    assert providers.resolve(ref) == "tok-1"
    url, kw = fake.calls[0]
    assert url == "https://tenant.auth0.com/oauth/token"
    assert kw["data"]["audience"] == "https://api.example.com"
    assert kw["data"]["scope"] == "read"
    assert kw["data"]["client_secret"] == CLIENT_SECRET


@pytest.mark.parametrize("ref", [
    "entra://bad tenant/app?secret=entra-app",
    "entra://../app?secret=entra-app",
    f"entra://{TENANT}/app?secret=entra-app&authority=evil.com/x",
    f"entra://{TENANT}/app?secret=entra-app&authority=localhost:8080",
    f"entra://{TENANT}/app?secret=entra-app&authority=http://evil.com",
    f"entra://{TENANT}?secret=entra-app",
    "oauth2://host/path?secret=entra-app",
])
def test_invalid_references_rejected(ref, monkeypatch):
    fake = Calls()
    monkeypatch.setattr(httpx, "post", fake)
    if not providers.is_reference(ref):
        return
    with pytest.raises(providers.ProviderError):
        providers.resolve(ref)
    assert not fake.calls


def test_missing_client_secret(monkeypatch):
    monkeypatch.setattr(httpx, "post", Calls())
    with pytest.raises(providers.ProviderError, match="does not exist"):
        providers.resolve(f"entra://{TENANT}/app?secret=nope")
    with pytest.raises(providers.ProviderError, match="secret="):
        providers.resolve(f"entra://{TENANT}/app")


def test_recursion_rejected(monkeypatch):
    monkeypatch.setattr(httpx, "post", Calls())
    secrets.set("loop", f"entra://{TENANT}/app?secret=loop")
    secrets.set("other", "oauth2://h.example/t?client_id=a&secret=entra-app")
    secrets.set("chain", f"entra://{TENANT}/app?secret=other")
    for name in ("loop", "chain"):
        with pytest.raises(secrets.SecretError, match="cannot itself"):
            secrets.get(name)


def test_error_surfaced_without_secrets(monkeypatch):
    body = {"error": "invalid_client",
            "error_description": "AADSTS7000215: Invalid client secret provided.\r\nTrace ID: x"}
    monkeypatch.setattr(httpx, "post", Calls(401, body))
    with pytest.raises(providers.ProviderError) as ei:
        providers.resolve(REF)
    msg = str(ei.value)
    assert "401" in msg and "invalid_client" in msg and "AADSTS7000215" in msg
    assert CLIENT_SECRET not in msg and "Trace ID" not in msg


def test_network_error_generic(monkeypatch):
    def boom(url, **kw):
        raise httpx.ConnectError(f"failed for {kw['data']['client_secret']}")

    monkeypatch.setattr(httpx, "post", boom)
    with pytest.raises(providers.ProviderError) as ei:
        providers.resolve(REF)
    assert CLIENT_SECRET not in str(ei.value)


def test_secrets_get_end_to_end_and_kind(monkeypatch):
    monkeypatch.setattr(httpx, "post", Calls())
    secrets.set("graph-token", REF)
    assert secrets.get("graph-token") == "tok-1"
    assert secrets.kind("graph-token") == "entra"
    secrets.set("auth0", "oauth2://h.example/t?client_id=a&secret=entra-app")
    assert secrets.kind("auth0") == "oauth2"
    assert secrets.kind("entra-app") == "local"


def test_client_secret_can_be_a_reference(monkeypatch):
    monkeypatch.setenv("MY_CLIENT_SECRET", "from-env-ref")
    secrets.set("ref-secret", "env://MY_CLIENT_SECRET")
    fake = Calls()
    monkeypatch.setattr(httpx, "post", fake)
    providers.resolve(f"entra://{TENANT}/app?secret=ref-secret")
    assert fake.calls[0][1]["data"]["client_secret"] == "from-env-ref"
