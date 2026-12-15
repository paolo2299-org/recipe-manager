"""Tests for MCP OAuth: configuration, startup validation, storage and the OAuth server."""

import base64
import hashlib
import re
import sqlite3
import time
from html import unescape
from urllib.parse import parse_qs, urlsplit

import pytest

from app import create_app
from app.config import _split_list
from app.mcp import oauth

CLAUDE_CALLBACK = "https://claude.ai/api/mcp/auth_callback"
ISSUER = "https://recipes.example.com"


def _config(tmp_path, **overrides):
    config = {
        "TESTING": False,
        "IS_PRODUCTION": True,
        "SECRET_KEY": "oauth-test-secret",
        "AUTH_ENABLED": True,
        "AUTH_USERNAME": "chef",
        "AUTH_PASSWORD": "secret",
        "MCP_OAUTH_REDIRECT_URIS": [CLAUDE_CALLBACK],
        "MCP_OAUTH_ISSUER": ISSUER,
        "DATABASE_PATH": str(tmp_path / "oauth-test.db"),
    }
    config.update(overrides)
    return config


class TestConfigParsing:
    def test_redirect_list_is_split_stripped_and_empties_dropped(self):
        assert _split_list(" https://a.example/cb , ,https://b.example/cb,") == [
            "https://a.example/cb",
            "https://b.example/cb",
        ]

    def test_empty_redirect_list(self):
        assert _split_list("") == []


class TestStartupValidation:
    def test_valid_production_config_boots(self, tmp_path):
        create_app(_config(tmp_path))

    def test_unset_redirect_list_skips_validation(self, tmp_path):
        create_app(
            _config(tmp_path, MCP_OAUTH_REDIRECT_URIS=[], MCP_OAUTH_ISSUER="", AUTH_ENABLED=False)
        )

    def test_production_with_auth_off_fails(self, tmp_path):
        with pytest.raises(RuntimeError, match="AUTH_ENABLED"):
            create_app(_config(tmp_path, AUTH_ENABLED=False))

    def test_missing_issuer_fails(self, tmp_path):
        with pytest.raises(RuntimeError, match="MCP_OAUTH_ISSUER"):
            create_app(_config(tmp_path, MCP_OAUTH_ISSUER=""))

    def test_missing_issuer_fails_even_when_testing(self, tmp_path):
        with pytest.raises(RuntimeError, match="MCP_OAUTH_ISSUER"):
            create_app(_config(tmp_path, TESTING=True, MCP_OAUTH_ISSUER=""))

    def test_http_issuer_fails_in_production(self, tmp_path):
        with pytest.raises(RuntimeError, match="MCP_OAUTH_ISSUER"):
            create_app(_config(tmp_path, MCP_OAUTH_ISSUER="http://127.0.0.1:5055"))

    def test_non_https_redirect_uri_fails_in_production(self, tmp_path):
        with pytest.raises(RuntimeError, match="MCP_OAUTH_REDIRECT_URIS"):
            create_app(
                _config(tmp_path, MCP_OAUTH_REDIRECT_URIS=["http://127.0.0.1:5056/callback"])
            )

    def test_relative_redirect_uri_fails(self, tmp_path):
        with pytest.raises(RuntimeError, match="MCP_OAUTH_REDIRECT_URIS"):
            create_app(_config(tmp_path, IS_PRODUCTION=False, MCP_OAUTH_REDIRECT_URIS=["/callback"]))

    def test_loopback_http_accepted_in_development(self, tmp_path):
        create_app(
            _config(
                tmp_path,
                IS_PRODUCTION=False,
                MCP_OAUTH_ISSUER="http://127.0.0.1:5055",
                MCP_OAUTH_REDIRECT_URIS=["http://127.0.0.1:5056/callback"],
            )
        )

    @pytest.mark.parametrize(
        "uri", ["http://localhost:5056/callback", "http://192.168.1.2/callback"]
    )
    def test_other_http_hosts_refused_in_development(self, tmp_path, uri):
        with pytest.raises(RuntimeError, match="MCP_OAUTH_REDIRECT_URIS"):
            create_app(_config(tmp_path, IS_PRODUCTION=False, MCP_OAUTH_REDIRECT_URIS=[uri]))

    def test_testing_skips_production_only_checks(self, tmp_path):
        create_app(
            _config(
                tmp_path,
                TESTING=True,
                AUTH_ENABLED=False,
                MCP_OAUTH_ISSUER="http://127.0.0.1:5055",
            )
        )


def test_schema_creates_oauth_grants_table(tmp_path):
    app = create_app(_config(tmp_path, TESTING=True))
    conn = sqlite3.connect(app.config["DATABASE_PATH"])
    try:
        columns = [row[1] for row in conn.execute("PRAGMA table_info(oauth_grants)")]
        indexes = [row[1] for row in conn.execute("PRAGMA index_list(oauth_grants)")]
    finally:
        conn.close()

    assert columns == ["kind", "token_hash", "client_id", "expires_at", "data"]
    assert "idx_oauth_grants_kind_expires" in indexes


# --- OAuth flow ---------------------------------------------------------------

OTHER_CALLBACK = "https://chatgpt.com/connector_platform_oauth_redirect"
RESOURCE = f"{ISSUER}/mcp"
VERIFIER = "v" * 64
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).rstrip(b"=").decode()


@pytest.fixture
def oauth_app(tmp_path):
    return create_app(
        _config(
            tmp_path,
            TESTING=True,
            IS_PRODUCTION=False,
            MCP_OAUTH_REDIRECT_URIS=[CLAUDE_CALLBACK, OTHER_CALLBACK],
        )
    )


@pytest.fixture
def oauth_client(oauth_app):
    return oauth_app.test_client()


@pytest.fixture
def clock(monkeypatch):
    """Lets a test move the OAuth module's clock forward."""
    state = {"now": int(time.time())}
    monkeypatch.setattr(oauth, "_now", lambda: state["now"])

    def advance(seconds):
        state["now"] += seconds

    return advance


def log_in(client):
    client.post("/login", data={"username": "chef", "password": "secret"})


def form_fields(response):
    html = response.get_data(as_text=True)
    return {k: unescape(v) for k, v in re.findall(r'name="([^"]+)" value="([^"]*)"', html)}


def csrf(client):
    return form_fields(client.get("/oauth/connections"))["csrf_token"]


def arm(client):
    log_in(client)
    assert client.post("/oauth/arm", data={"csrf_token": csrf(client)}).status_code == 302


def register(client, **overrides):
    body = {"client_name": "Test", "redirect_uris": [CLAUDE_CALLBACK], **overrides}
    return client.post("/register", json=body)


def authorize_params(client_id="client-1", **overrides):
    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": CLAUDE_CALLBACK,
        "code_challenge": CHALLENGE,
        "code_challenge_method": "S256",
        "state": "xyz",
        "resource": RESOURCE,
        **overrides,
    }
    return {k: v for k, v in params.items() if v is not None}


def decide(client, decision="allow", **overrides):
    """Open the consent page and submit it. Returns (response, redirect query)."""
    page = client.get("/authorize", query_string=authorize_params(**overrides))
    assert page.status_code == 200, page.get_data(as_text=True)
    response = client.post("/authorize", data={**form_fields(page), "decision": decision})
    query = {k: v[0] for k, v in parse_qs(urlsplit(response.headers.get("Location", "")).query).items()}
    return response, query


def get_code(client, **overrides):
    arm(client)
    response, query = decide(client, **overrides)
    assert response.status_code == 302
    return query["code"]


def exchange(client, code, **overrides):
    data = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": CLAUDE_CALLBACK,
        "client_id": "client-1",
        "code_verifier": VERIFIER,
        "resource": RESOURCE,
        **overrides,
    }
    return client.post("/token", data={k: v for k, v in data.items() if v is not None})


def refresh(client, refresh_token, client_id="client-1"):
    return client.post(
        "/token",
        data={"grant_type": "refresh_token", "refresh_token": refresh_token, "client_id": client_id},
    )


def connect(client):
    response = exchange(client, get_code(client))
    assert response.status_code == 200
    return response.get_json()


def call_mcp(client, access_token):
    init = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test"}},
    }
    return client.post("/mcp", json=init, headers={"Authorization": f"Bearer {access_token}"})


def access_valid(app, token):
    with app.test_request_context():
        return oauth.verify_access_token(token)


def all_rows(app):
    conn = sqlite3.connect(app.config["DATABASE_PATH"])
    try:
        return conn.execute("SELECT * FROM oauth_grants").fetchall()
    finally:
        conn.close()


class TestDisabled:
    def test_routes_404_without_redirect_list(self, client):
        assert client.get("/.well-known/oauth-authorization-server").status_code == 404
        assert client.post("/register", json={}).status_code == 404
        assert client.get("/oauth/connections").status_code == 404

    def test_nav_link_only_when_enabled(self, client, oauth_client):
        assert "Connections" not in client.get("/").get_data(as_text=True)
        log_in(oauth_client)
        assert "/oauth/connections" in oauth_client.get("/").get_data(as_text=True)


class TestMetadata:
    @pytest.mark.parametrize(
        "path", ["/.well-known/oauth-protected-resource", "/.well-known/oauth-protected-resource/mcp"]
    )
    def test_protected_resource(self, oauth_client, path):
        response = oauth_client.get(path, headers={"Host": "evil.example", "X-Forwarded-Host": "evil.example"})

        assert response.status_code == 200
        assert response.get_json() == {"resource": RESOURCE, "authorization_servers": [ISSUER]}

    def test_authorization_server(self, oauth_client):
        response = oauth_client.get(
            "/.well-known/oauth-authorization-server", headers={"X-Forwarded-Host": "evil.example"}
        )
        body = response.get_json()

        assert response.status_code == 200
        assert body["issuer"] == ISSUER
        assert body["authorization_endpoint"] == f"{ISSUER}/authorize"
        assert body["token_endpoint"] == f"{ISSUER}/token"
        assert body["registration_endpoint"] == f"{ISSUER}/register"
        assert body["code_challenge_methods_supported"] == ["S256"]
        assert body["token_endpoint_auth_methods_supported"] == ["none"]
        assert body["grant_types_supported"] == ["authorization_code", "refresh_token"]
        assert body["authorization_response_iss_parameter_supported"] is True
        assert "client_id_metadata_document_supported" not in body


class TestRegister:
    def test_accepts_listed_uris_and_stores_nothing(self, oauth_client, oauth_app):
        response = register(oauth_client, redirect_uris=[CLAUDE_CALLBACK, OTHER_CALLBACK])
        body = response.get_json()

        assert response.status_code == 201
        assert response.headers["Cache-Control"] == "no-store"
        assert body["client_id"]
        assert body["redirect_uris"] == [CLAUDE_CALLBACK, OTHER_CALLBACK]
        assert body["token_endpoint_auth_method"] == "none"
        assert body["grant_types"] == ["authorization_code", "refresh_token"]
        assert body["response_types"] == ["code"]
        assert isinstance(body["client_id_issued_at"], int)
        assert all_rows(oauth_app) == []

    def test_rejects_unlisted_uri(self, oauth_client):
        response = register(oauth_client, redirect_uris=[CLAUDE_CALLBACK, "https://evil.example/cb"])

        assert response.status_code == 400
        assert response.get_json() == {"error": "invalid_redirect_uri"}

    @pytest.mark.parametrize(
        "body",
        [
            None,
            {},
            {"redirect_uris": []},
            {"redirect_uris": CLAUDE_CALLBACK},
            {"redirect_uris": [1]},
            {"redirect_uris": [CLAUDE_CALLBACK], "token_endpoint_auth_method": "client_secret_post"},
        ],
    )
    def test_invalid_metadata(self, oauth_client, body):
        if body is None:
            response = oauth_client.post("/register", data="not json", content_type="application/json")
        else:
            response = oauth_client.post("/register", json=body)

        assert response.status_code == 400
        assert response.get_json() == {"error": "invalid_client_metadata"}
        assert response.headers["Cache-Control"] == "no-store"


class TestAuthorize:
    def test_logged_out_owner_is_sent_to_login(self, oauth_client):
        response = oauth_client.get("/authorize", query_string=authorize_params())

        assert response.status_code == 302
        location = urlsplit(response.headers["Location"])
        assert location.path == "/login"
        assert parse_qs(location.query)["next"][0].startswith("/authorize?")

    def test_connections_page_requires_login(self, oauth_client):
        response = oauth_client.get("/oauth/connections")

        assert response.status_code == 302
        assert urlsplit(response.headers["Location"]).path == "/login"

    def test_not_armed_shows_message_without_arm_button(self, oauth_client):
        log_in(oauth_client)
        response = oauth_client.get("/authorize", query_string=authorize_params())
        html = response.get_data(as_text=True)

        assert response.status_code == 403
        assert "No connection is expected" in html
        assert "/oauth/arm" not in html

    def test_unknown_redirect_uri_is_never_redirected_to(self, oauth_client):
        arm(oauth_client)
        response = oauth_client.get(
            "/authorize", query_string=authorize_params(redirect_uri="https://evil.example/cb")
        )

        assert response.status_code == 400
        assert "Location" not in response.headers

    @pytest.mark.parametrize(
        "overrides",
        [
            {"code_challenge": None},
            {"code_challenge_method": "plain"},
            {"code_challenge_method": None},
            {"resource": "https://evil.example/mcp"},
            {"response_type": "token"},
            {"client_id": ""},
            {"client_id": "x" * 256},
        ],
    )
    def test_invalid_requests_are_refused(self, oauth_client, overrides):
        arm(oauth_client)
        response = oauth_client.get("/authorize", query_string=authorize_params(**overrides))

        assert response.status_code == 400
        assert "Location" not in response.headers

    def test_consent_page_shows_redirect_host(self, oauth_client):
        arm(oauth_client)
        response = oauth_client.get("/authorize", query_string=authorize_params())

        assert response.status_code == 200
        assert "claude.ai" in response.get_data(as_text=True)

    def test_allow_without_csrf_token_is_rejected(self, oauth_client):
        arm(oauth_client)
        response = oauth_client.post("/authorize", data={**authorize_params(), "decision": "allow"})

        assert response.status_code == 403

    def test_allow_redirects_with_code_state_and_iss(self, oauth_client):
        arm(oauth_client)
        response, query = decide(oauth_client)

        assert response.headers["Location"].startswith(CLAUDE_CALLBACK + "?")
        assert query["code"]
        assert query["state"] == "xyz"
        assert query["iss"] == ISSUER

    def test_allow_consumes_the_arm(self, oauth_client):
        arm(oauth_client)
        page = oauth_client.get("/authorize", query_string=authorize_params())
        form = {**form_fields(page), "decision": "allow"}

        assert oauth_client.post("/authorize", data=form).status_code == 302
        second = oauth_client.post("/authorize", data=form)
        assert second.status_code == 403
        assert "No connection is expected" in second.get_data(as_text=True)

    def test_racing_allow_cannot_reuse_a_consumed_arm(self, oauth_client, monkeypatch):
        arm(oauth_client)
        page = oauth_client.get("/authorize", query_string=authorize_params())
        form = {**form_fields(page), "decision": "allow"}
        assert oauth_client.post("/authorize", data=form).status_code == 302

        # A concurrent request that passed validation before the arm was consumed.
        monkeypatch.setattr(oauth, "_arm_expires_at", lambda: oauth._now() + 60)
        response = oauth_client.post("/authorize", data=form)
        assert response.status_code == 403
        assert "Location" not in response.headers

    def test_deny_redirects_with_access_denied(self, oauth_client):
        arm(oauth_client)
        response, query = decide(oauth_client, decision="deny")

        assert response.status_code == 302
        assert query == {"error": "access_denied", "state": "xyz", "iss": ISSUER}

    def test_expired_arm_is_refused(self, oauth_client, clock):
        arm(oauth_client)
        clock(oauth.ARM_TTL + 1)

        response = oauth_client.get("/authorize", query_string=authorize_params())
        assert response.status_code == 403

    def test_post_after_arm_expired_shows_not_armed(self, oauth_client, clock):
        arm(oauth_client)
        page = oauth_client.get("/authorize", query_string=authorize_params())
        clock(oauth.ARM_TTL + 1)

        response = oauth_client.post("/authorize", data={**form_fields(page), "decision": "allow"})
        assert response.status_code == 403
        assert "No connection is expected" in response.get_data(as_text=True)


class TestCodeGrant:
    def test_success(self, oauth_client):
        response = exchange(oauth_client, get_code(oauth_client))
        body = response.get_json()

        assert response.status_code == 200
        assert response.headers["Cache-Control"] == "no-store"
        assert body["token_type"] == "Bearer"
        assert body["expires_in"] == 3600
        assert body["access_token"] and body["refresh_token"]
        assert "scope" not in body

    def test_code_reuse_fails(self, oauth_client):
        code = get_code(oauth_client)
        assert exchange(oauth_client, code).status_code == 200

        response = exchange(oauth_client, code)
        assert response.status_code == 400
        assert response.get_json() == {"error": "invalid_grant"}

    def test_expired_code_fails(self, oauth_client, clock):
        code = get_code(oauth_client)
        clock(oauth.CODE_TTL + 1)

        assert exchange(oauth_client, code).get_json() == {"error": "invalid_grant"}

    @pytest.mark.parametrize(
        "overrides",
        [{"code_verifier": "w" * 64}, {"redirect_uri": OTHER_CALLBACK}, {"client_id": "client-2"}],
    )
    def test_mismatches_fail(self, oauth_client, overrides):
        response = exchange(oauth_client, get_code(oauth_client), **overrides)

        assert response.status_code == 400
        assert response.get_json() == {"error": "invalid_grant"}

    def test_resource_is_optional(self, oauth_client):
        assert exchange(oauth_client, get_code(oauth_client), resource=None).status_code == 200


class TestRefreshGrant:
    def test_rotation(self, oauth_client, oauth_app):
        tokens = connect(oauth_client)
        response = refresh(oauth_client, tokens["refresh_token"])
        new = response.get_json()

        assert response.status_code == 200
        assert response.headers["Cache-Control"] == "no-store"
        assert new["refresh_token"] != tokens["refresh_token"]
        assert access_valid(oauth_app, new["access_token"])
        assert refresh(oauth_client, new["refresh_token"]).status_code == 200

    def test_reused_refresh_token_fails(self, oauth_client):
        tokens = connect(oauth_client)
        refresh(oauth_client, tokens["refresh_token"])

        assert refresh(oauth_client, tokens["refresh_token"]).get_json() == {"error": "invalid_grant"}

    def test_wrong_client_id_fails(self, oauth_client):
        tokens = connect(oauth_client)

        response = refresh(oauth_client, tokens["refresh_token"], client_id="client-2")
        assert response.get_json() == {"error": "invalid_grant"}

    def test_expired_refresh_token_fails(self, oauth_client, clock):
        tokens = connect(oauth_client)
        clock(oauth.REFRESH_TTL + 1)

        assert refresh(oauth_client, tokens["refresh_token"]).get_json() == {"error": "invalid_grant"}


class TestTokenContract:
    @pytest.mark.parametrize(
        "data, error",
        [
            ({}, "unsupported_grant_type"),
            ({"grant_type": "password"}, "unsupported_grant_type"),
            ({"grant_type": "authorization_code", "code": "c"}, "invalid_request"),
            ({"grant_type": "refresh_token", "client_id": "client-1"}, "invalid_request"),
            ({"grant_type": "refresh_token", "refresh_token": "r"}, "invalid_request"),
            (
                {"grant_type": "refresh_token", "refresh_token": "r", "client_id": "c", "resource": "https://x/mcp"},
                "invalid_target",
            ),
        ],
    )
    def test_errors(self, oauth_client, data, error):
        response = oauth_client.post("/token", data=data)

        assert response.status_code == 400
        assert response.get_json() == {"error": error}
        assert response.headers["Cache-Control"] == "no-store"

    def test_json_body_is_not_accepted(self, oauth_client):
        response = oauth_client.post("/token", json={"grant_type": "refresh_token"})

        assert response.get_json() == {"error": "unsupported_grant_type"}


class TestConnectionsPage:
    def test_arm_and_revoke_require_csrf(self, oauth_client):
        log_in(oauth_client)

        assert oauth_client.post("/oauth/arm").status_code == 403
        assert oauth_client.post("/oauth/arm", data={"csrf_token": "wrong"}).status_code == 403
        assert oauth_client.post("/oauth/revoke-all").status_code == 403

    def test_count_matches_unexpired_refresh_rows(self, oauth_client, clock):
        connect(oauth_client)
        connect(oauth_client)

        def count():
            html = oauth_client.get("/oauth/connections").get_data(as_text=True)
            return int(re.search(r'data-testid="connection-count">(\d+)<', html).group(1))

        assert count() == 2
        clock(oauth.REFRESH_TTL + 1)
        assert count() == 0

    def test_page_shows_armed_state(self, oauth_client):
        log_in(oauth_client)
        assert "Ready for a new connection" not in oauth_client.get("/oauth/connections").get_data(as_text=True)

        arm(oauth_client)
        assert "Ready for a new connection" in oauth_client.get("/oauth/connections").get_data(as_text=True)

    def test_revoke_all(self, oauth_client, oauth_app):
        tokens = connect(oauth_client)
        assert access_valid(oauth_app, tokens["access_token"])

        response = oauth_client.post("/oauth/revoke-all", data={"csrf_token": csrf(oauth_client)})

        assert response.status_code == 302
        assert not access_valid(oauth_app, tokens["access_token"])
        assert refresh(oauth_client, tokens["refresh_token"]).get_json() == {"error": "invalid_grant"}


def test_full_dcr_flow(oauth_client, oauth_app):
    client_id = register(oauth_client).get_json()["client_id"]
    arm(oauth_client)
    _, query = decide(oauth_client, client_id=client_id)
    tokens = exchange(oauth_client, query["code"], client_id=client_id).get_json()

    response = call_mcp(oauth_app.test_client(), tokens["access_token"])
    assert response.status_code == 200
    assert response.get_json()["result"]["protocolVersion"] == "2025-06-18"
    assert call_mcp(oauth_app.test_client(), "unknown-token").status_code == 401


def test_mcp_rejects_expired_or_revoked_access_token(oauth_client, oauth_app, clock):
    tokens = connect(oauth_client)
    mcp = oauth_app.test_client()
    assert call_mcp(mcp, tokens["access_token"]).status_code == 200

    oauth_client.post("/oauth/revoke-all", data={"csrf_token": csrf(oauth_client)})
    response = call_mcp(mcp, tokens["access_token"])
    assert response.status_code == 401
    assert f'resource_metadata="{ISSUER}/.well-known/oauth-protected-resource/mcp"' in (
        response.headers["WWW-Authenticate"]
    )

    fresh = connect(oauth_client)
    clock(oauth.ACCESS_TTL + 1)
    assert call_mcp(mcp, fresh["access_token"]).status_code == 401


def test_expired_access_token_is_invalid(oauth_client, oauth_app, clock):
    tokens = connect(oauth_client)
    clock(oauth.ACCESS_TTL + 1)

    assert not access_valid(oauth_app, tokens["access_token"])


def test_database_holds_no_raw_codes_or_tokens(oauth_client, oauth_app):
    arm(oauth_client)
    _, query = decide(oauth_client)
    code_rows = repr(all_rows(oauth_app))
    tokens = exchange(oauth_client, query["code"]).get_json()
    token_rows = repr(all_rows(oauth_app))

    assert query["code"] not in code_rows
    assert tokens["access_token"] not in token_rows
    assert tokens["refresh_token"] not in token_rows
