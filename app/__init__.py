"""Flask application factory."""

import os
from urllib.parse import urlsplit

from dotenv import load_dotenv
from flask import Flask
from werkzeug.middleware.proxy_fix import ProxyFix

load_dotenv()


def validate_secret_key_config(app: Flask) -> None:
    if not app.config.get("IS_PRODUCTION") or app.config.get("TESTING"):
        return

    secret_key = app.config.get("SECRET_KEY", "")
    if not secret_key or secret_key == "dev-secret-key":
        raise RuntimeError(
            "Production requires SECRET_KEY to be set to a non-default value."
        )


def validate_auth_config(app: Flask) -> None:
    if not app.config.get("AUTH_ENABLED") or app.config.get("TESTING"):
        return

    missing = [
        key
        for key in ("AUTH_USERNAME", "AUTH_PASSWORD")
        if not app.config.get(key)
    ]
    if missing:
        joined = ", ".join(missing)
        raise RuntimeError(
            f"Auth is enabled, but these settings are missing: {joined}"
        )


MIN_MCP_TOKEN_LENGTH = 32


def validate_mcp_config(app: Flask) -> None:
    if app.config.get("TESTING"):
        return

    token = app.config.get("MCP_TOKEN", "")
    if token and len(token) < MIN_MCP_TOKEN_LENGTH:
        raise RuntimeError(
            f"MCP_TOKEN must be at least {MIN_MCP_TOKEN_LENGTH} characters."
        )


def _oauth_url_allowed(url: str, *, production: bool) -> bool:
    """https anywhere; http only for 127.0.0.1 outside production."""
    parts = urlsplit(url)
    if not parts.hostname:
        return False
    if parts.scheme == "https":
        return True
    return parts.scheme == "http" and not production and parts.hostname == "127.0.0.1"


def validate_mcp_oauth_config(app: Flask) -> None:
    redirect_uris = app.config.get("MCP_OAUTH_REDIRECT_URIS") or []
    if not redirect_uris:
        return

    production = bool(app.config.get("IS_PRODUCTION")) and not app.config.get("TESTING")
    if production and not app.config.get("AUTH_ENABLED"):
        raise RuntimeError(
            "MCP_OAUTH_REDIRECT_URIS is set, so production requires AUTH_ENABLED=true."
        )

    issuer = app.config.get("MCP_OAUTH_ISSUER", "")
    if not issuer:
        raise RuntimeError("MCP_OAUTH_REDIRECT_URIS is set, but MCP_OAUTH_ISSUER is missing.")
    if not _oauth_url_allowed(issuer, production=production):
        raise RuntimeError(
            "MCP_OAUTH_ISSUER must be an https:// URL "
            "(http://127.0.0.1 is allowed outside production)."
        )

    for uri in redirect_uris:
        if not _oauth_url_allowed(uri, production=production):
            raise RuntimeError(
                "MCP_OAUTH_REDIRECT_URIS entries must be absolute https:// URLs "
                f"(http://127.0.0.1 is allowed outside production): {uri!r}"
            )


def create_app(test_config: dict[str, object] | None = None) -> Flask:
    app = Flask(__name__)
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)  # type: ignore[method-assign]

    env = os.environ.get("FLASK_ENV", "development")
    if env == "production":
        app.config.from_object("app.config.ProductionConfig")
    else:
        app.config.from_object("app.config.DevelopmentConfig")

    if test_config:
        app.config.update(test_config)

    validate_secret_key_config(app)
    validate_auth_config(app)
    validate_mcp_config(app)
    validate_mcp_oauth_config(app)

    from app.storage.db import init_db
    init_db(app)

    from app.routes.auth import bp as auth_bp
    from app.routes.mcp import bp as mcp_bp
    from app.routes.recipes import bp
    app.register_blueprint(auth_bp)
    app.register_blueprint(mcp_bp)
    app.register_blueprint(bp)

    redirect_uris = app.config.get("MCP_OAUTH_REDIRECT_URIS") or []
    if redirect_uris:
        from app.mcp.oauth import init_mcp_oauth
        from app.storage.db import get_db

        init_mcp_oauth(
            app,
            get_db=get_db,
            redirect_uris=list(redirect_uris),
            issuer=app.config["MCP_OAUTH_ISSUER"],
        )

    return app
