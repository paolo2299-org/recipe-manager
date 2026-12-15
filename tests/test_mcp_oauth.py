"""Tests for MCP OAuth configuration, startup validation and storage."""

import sqlite3

import pytest

from app import create_app
from app.config import _split_list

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
