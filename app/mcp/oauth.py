"""Minimal single-user OAuth authorization server for the MCP endpoint.

See docs/designs/mcp-oauth-design.md. The app's login guard protects every
route here except PUBLIC_ENDPOINTS; logging in to the web app is the consent
step. Imports only the standard library and Flask, nothing from the recipe code.
"""

import base64
import hashlib
import hmac
import json
import secrets
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode, urlsplit

from flask import Blueprint, Flask, Response, abort, current_app, jsonify, redirect
from flask import render_template, request, session, url_for
from werkzeug.datastructures import MultiDict
from werkzeug.wrappers import Response as BaseResponse

bp = Blueprint("mcp_oauth", __name__)

# Called by the connector's servers, so they skip the app's login guard.
PUBLIC_ENDPOINTS = frozenset(
    f"mcp_oauth.{name}" for name in ("protected_resource", "authorization_server", "register", "token")
)

ARM_TTL = 10 * 60
CODE_TTL = 60
ACCESS_TTL = 60 * 60
REFRESH_TTL = 30 * 24 * 60 * 60
MAX_CLIENT_ID_LENGTH = 255
CSRF_SESSION_KEY = "mcp_oauth_csrf"


@dataclass(frozen=True)
class _Settings:
    get_db: Callable[[], sqlite3.Connection]
    redirect_uris: frozenset[str]
    issuer: str


@dataclass(frozen=True)
class AuthorizeRequest:
    client_id: str
    redirect_uri: str
    code_challenge: str
    state: str | None
    resource: str | None


def init_mcp_oauth(
    app: Flask, *, get_db: Callable[[], sqlite3.Connection], redirect_uris: list[str], issuer: str
) -> None:
    app.extensions["mcp_oauth"] = _Settings(get_db, frozenset(redirect_uris), issuer.rstrip("/"))
    app.register_blueprint(bp)


def oauth_enabled() -> bool:
    return "mcp_oauth" in current_app.extensions


def _settings() -> _Settings:
    settings: _Settings = current_app.extensions["mcp_oauth"]
    return settings


def _db() -> sqlite3.Connection:
    return _settings().get_db()


def _resource() -> str:
    return f"{_settings().issuer}/mcp"


def resource_metadata_url() -> str:
    return f"{_settings().issuer}/.well-known/oauth-protected-resource/mcp"


def _now() -> int:
    return int(time.time())


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _new_secret() -> str:
    return secrets.token_urlsafe(32)


def _store(kind: str, secret: str, ttl: int, client_id: str | None = None, data: Any = None) -> None:
    _db().execute(
        "INSERT INTO oauth_grants (kind, token_hash, client_id, expires_at, data) VALUES (?, ?, ?, ?, ?)",
        (kind, _hash(secret), client_id, _now() + ttl, json.dumps(data) if data is not None else None),
    )


def _consume(kind: str, secret: str) -> sqlite3.Row | None:
    """Atomically delete one unexpired row, so only one caller can ever use it."""
    rows = _db().execute(
        "DELETE FROM oauth_grants WHERE kind=? AND token_hash=? AND expires_at>? RETURNING client_id, data",
        (kind, _hash(secret), _now()),
    ).fetchall()
    _db().commit()
    return rows[0] if rows else None


def _prune_expired() -> None:
    _db().execute("DELETE FROM oauth_grants WHERE expires_at<=?", (_now(),))
    _db().commit()


def verify_access_token(token: str) -> bool:
    row = _db().execute(
        "SELECT 1 FROM oauth_grants WHERE kind='access' AND token_hash=? AND expires_at>?",
        (_hash(token), _now()),
    ).fetchone()
    return row is not None


def _arm_expires_at() -> int | None:
    row = _db().execute(
        "SELECT MAX(expires_at) FROM oauth_grants WHERE kind='arm' AND expires_at>?", (_now(),)
    ).fetchone()
    return row[0] if row else None


def _csrf_token() -> str:
    return str(session.setdefault(CSRF_SESSION_KEY, _new_secret()))


def _check_csrf() -> None:
    expected = session.get(CSRF_SESSION_KEY, "")
    sent = request.form.get("csrf_token", "")
    if not expected or not hmac.compare_digest(sent.encode(), expected.encode()):
        abort(403)


def _no_store(response: Response, status: int = 200) -> Response:
    response.status_code = status
    response.headers["Cache-Control"] = "no-store"
    return response


@bp.app_context_processor
def _inject_enabled() -> dict[str, bool]:
    return {"mcp_oauth_enabled": oauth_enabled()}


# --- Metadata
@bp.route("/.well-known/oauth-protected-resource")
@bp.route("/.well-known/oauth-protected-resource/mcp")
def protected_resource() -> Response:
    return jsonify(resource=_resource(), authorization_servers=[_settings().issuer])


@bp.route("/.well-known/oauth-authorization-server")
def authorization_server() -> Response:
    issuer = _settings().issuer
    return jsonify(
        issuer=issuer,
        authorization_endpoint=f"{issuer}/authorize",
        token_endpoint=f"{issuer}/token",
        registration_endpoint=f"{issuer}/register",
        response_types_supported=["code"],
        grant_types_supported=["authorization_code", "refresh_token"],
        code_challenge_methods_supported=["S256"],
        token_endpoint_auth_methods_supported=["none"],
        authorization_response_iss_parameter_supported=True,
    )


# --- Registration (DCR, stores nothing)
@bp.route("/register", methods=["POST"])
def register() -> Response:
    body = request.get_json(silent=True)
    uris = body.get("redirect_uris") if isinstance(body, dict) else None
    if (
        not isinstance(body, dict)
        or not isinstance(uris, list)
        or not uris
        or not all(isinstance(uri, str) for uri in uris)
        or body.get("token_endpoint_auth_method", "none") != "none"
    ):
        return _no_store(jsonify(error="invalid_client_metadata"), 400)
    if not all(uri in _settings().redirect_uris for uri in uris):
        return _no_store(jsonify(error="invalid_redirect_uri"), 400)
    return _no_store(
        jsonify(
            client_id=secrets.token_urlsafe(16),
            client_id_issued_at=_now(),
            redirect_uris=uris,
            token_endpoint_auth_method="none",
            grant_types=["authorization_code", "refresh_token"],
            response_types=["code"],
        ),
        201,
    )


# --- Authorization
def _message(title: str, text: str, status: int) -> tuple[str, int]:
    return render_template("oauth_message.html", title=title, message=text), status


def _not_armed() -> tuple[str, int]:
    return _message(
        "No connection is expected",
        "No connection is expected. To connect an app, press Connect a new app "
        "on the Connections page first.",
        403,
    )


def _validate_authorize_request(args: MultiDict[str, str]) -> AuthorizeRequest | tuple[str, int]:
    def invalid(text: str) -> tuple[str, int]:
        return _message("Invalid sign-in request", text, 400)

    if args.get("response_type") != "code":
        return invalid("Only response_type=code is supported.")
    redirect_uri = args.get("redirect_uri", "")
    if redirect_uri not in _settings().redirect_uris:
        return invalid("The app's redirect address is not on this server's allowed list.")
    if not args.get("code_challenge") or args.get("code_challenge_method") != "S256":
        return invalid("A PKCE code_challenge with method S256 is required.")
    resource = args.get("resource")
    if resource is not None and resource != _resource():
        return invalid("The requested resource is not this server's MCP endpoint.")
    if _arm_expires_at() is None:
        return _not_armed()
    client_id = args.get("client_id", "")
    if not client_id or len(client_id) > MAX_CLIENT_ID_LENGTH:
        return invalid("A valid client_id is required.")
    return AuthorizeRequest(client_id, redirect_uri, args["code_challenge"], args.get("state"), resource)


def _redirect_to_client(req: AuthorizeRequest, **params: str) -> BaseResponse:
    if req.state is not None:
        params["state"] = req.state
    params["iss"] = _settings().issuer
    separator = "&" if "?" in req.redirect_uri else "?"
    return redirect(f"{req.redirect_uri}{separator}{urlencode(params)}")


@bp.route("/authorize", methods=["GET"])
def authorize() -> Response | tuple[str, int]:
    req = _validate_authorize_request(request.args)
    if not isinstance(req, AuthorizeRequest):
        return req
    host = urlsplit(req.redirect_uri).hostname
    page = render_template("oauth_consent.html", params=request.args, redirect_host=host, csrf_token=_csrf_token())
    return page, 200


@bp.route("/authorize", methods=["POST"])
def authorize_decision() -> BaseResponse | tuple[str, int]:
    _prune_expired()
    req = _validate_authorize_request(request.form)
    if not isinstance(req, AuthorizeRequest):
        return req
    _check_csrf()
    if request.form.get("decision") != "allow":
        return _redirect_to_client(req, error="access_denied")

    db = _db()
    if db.execute("DELETE FROM oauth_grants WHERE kind='arm' AND expires_at>?", (_now(),)).rowcount != 1:
        db.rollback()
        return _not_armed()
    code = _new_secret()
    data = {"challenge": req.code_challenge, "redirect_uri": req.redirect_uri, "resource": req.resource}
    _store("code", code, CODE_TTL, req.client_id, data)
    db.commit()
    return _redirect_to_client(req, code=code)


# --- Token
def _token_error(error: str) -> Response:
    return _no_store(jsonify(error=error), 400)


def _issue_tokens(client_id: str) -> Response:
    access, refresh = _new_secret(), _new_secret()
    _store("access", access, ACCESS_TTL, client_id)
    _store("refresh", refresh, REFRESH_TTL, client_id)
    _db().commit()
    return _no_store(
        jsonify(access_token=access, token_type="Bearer", expires_in=ACCESS_TTL, refresh_token=refresh)
    )


def _pkce_matches(verifier: str, challenge: str) -> bool:
    digest = hashlib.sha256(verifier.encode()).digest()
    expected = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
    return hmac.compare_digest(expected.encode(), challenge.encode())


@bp.route("/token", methods=["POST"])
def token() -> Response:
    _prune_expired()
    form = request.form
    grant_type = form.get("grant_type")
    required: tuple[str, ...]
    if grant_type == "authorization_code":
        required = ("code", "code_verifier", "redirect_uri", "client_id")
    elif grant_type == "refresh_token":
        required = ("refresh_token", "client_id")
    else:
        return _token_error("unsupported_grant_type")
    if not all(form.get(name) for name in required):
        return _token_error("invalid_request")
    if "resource" in form and form["resource"] != _resource():
        return _token_error("invalid_target")

    client_id = form["client_id"]
    if grant_type == "refresh_token":
        row = _consume("refresh", form["refresh_token"])
        if row is None or row["client_id"] != client_id:
            return _token_error("invalid_grant")
        return _issue_tokens(client_id)

    row = _consume("code", form["code"])
    if row is None or row["client_id"] != client_id:
        return _token_error("invalid_grant")
    data = json.loads(row["data"])
    if data["redirect_uri"] != form["redirect_uri"] or not _pkce_matches(
        form["code_verifier"], data["challenge"]
    ):
        return _token_error("invalid_grant")
    return _issue_tokens(client_id)


# --- Connections page
@bp.route("/oauth/connections")
def connections() -> str:
    count = _db().execute(
        "SELECT COUNT(*) FROM oauth_grants WHERE kind='refresh' AND expires_at>?", (_now(),)
    ).fetchone()[0]
    armed_until = _arm_expires_at()
    minutes_left = -(-(armed_until - _now()) // 60) if armed_until else None
    return render_template(
        "oauth_connections.html", connection_count=count, minutes_left=minutes_left, csrf_token=_csrf_token()
    )


@bp.route("/oauth/arm", methods=["POST"])
def arm() -> BaseResponse:
    _check_csrf()
    db = _db()
    db.execute("DELETE FROM oauth_grants WHERE kind='arm'")
    _store("arm", _new_secret(), ARM_TTL)
    db.commit()
    return redirect(url_for("mcp_oauth.connections"))


@bp.route("/oauth/revoke-all", methods=["POST"])
def revoke_all() -> BaseResponse:
    _check_csrf()
    db = _db()
    db.execute("DELETE FROM oauth_grants WHERE kind IN ('code', 'access', 'refresh')")
    db.commit()
    return redirect(url_for("mcp_oauth.connections"))
