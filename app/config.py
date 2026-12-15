"""Flask application configuration."""

import os


def _split_list(value: str) -> list[str]:
    """Split a comma-separated setting, stripping whitespace and dropping empties."""
    return [item.strip() for item in value.split(",") if item.strip()]


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-secret-key")
    MAX_CONTENT_LENGTH = 16 * 1024 * 1024  # 16 MB upload limit
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = os.environ.get("FLASK_ENV") == "production"
    DATABASE_PATH = os.environ.get("DATABASE_PATH", "data/recipes.db")
    IS_PRODUCTION = False
    AUTH_ENABLED = os.environ.get("AUTH_ENABLED", "true").lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    AUTH_USERNAME = os.environ.get("AUTH_USERNAME", "")
    AUTH_PASSWORD = os.environ.get("AUTH_PASSWORD", "")
    # Bearer token for the /mcp endpoint; the endpoint is disabled when unset.
    MCP_TOKEN = os.environ.get("MCP_TOKEN", "")
    # Exact OAuth redirect URIs for MCP connectors; OAuth is off when empty.
    MCP_OAUTH_REDIRECT_URIS = _split_list(os.environ.get("MCP_OAUTH_REDIRECT_URIS", ""))
    # Public base URL used to build every OAuth metadata URL.
    MCP_OAUTH_ISSUER = os.environ.get("MCP_OAUTH_ISSUER", "").rstrip("/")


class DevelopmentConfig(Config):
    DEBUG = True


class ProductionConfig(Config):
    IS_PRODUCTION = True
