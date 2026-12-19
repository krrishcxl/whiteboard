"""Sign in with Google, or any other OpenID Connect provider.

Uses the authorization code flow with PKCE. The ID token comes straight from the
provider's token endpoint over TLS, which OpenID Connect Core 3.1.3.7 accepts in
place of checking its signature; issuer, audience, expiry and nonce are checked here.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import time
from dataclasses import dataclass
from typing import Any, Optional
from urllib.parse import urlencode, urlsplit

import httpx
import jwt

from . import config

STATE_COOKIE = "wb_oauth"
STATE_SECONDS = 600
_STATE_AUDIENCE = "oauth-state"


class OIDCError(Exception):
    """Sign-in failed; the message is for the server log, not the visitor."""


@dataclass(frozen=True)
class Provider:
    id: str
    name: str
    issuer: str
    client_id: str
    client_secret: str


@dataclass(frozen=True)
class Identity:
    issuer: str
    subject: str
    email: Optional[str]   # only if the provider has verified it
    domain: Optional[str]  # the organisation that controls the account
    name: str


def _providers() -> dict[str, Provider]:
    found = [
        Provider("google", "Google", "https://accounts.google.com", config.GOOGLE_CLIENT_ID, config.GOOGLE_CLIENT_SECRET),
        Provider("sso", config.OIDC_NAME, config.OIDC_ISSUER, config.OIDC_CLIENT_ID, config.OIDC_CLIENT_SECRET),
    ]
    return {p.id: p for p in found if p.issuer and p.client_id and p.client_secret}


PROVIDERS = _providers()
_metadata: dict[str, tuple[float, dict[str, Any]]] = {}


def _check_url(url: Any) -> str:
    parts = urlsplit(url if isinstance(url, str) else "")
    if parts.scheme != "https" and parts.hostname not in ("localhost", "127.0.0.1"):
        raise OIDCError(f"Refusing an endpoint that is not https: {url!r}")
    return url


async def _discover(provider: Provider, http: httpx.AsyncClient) -> dict[str, Any]:
    cached = _metadata.get(provider.id)
    if cached and cached[0] > time.monotonic():
        return cached[1]
    res = await http.get(_check_url(provider.issuer.rstrip("/") + "/.well-known/openid-configuration"))
    res.raise_for_status()
    data = res.json()
    if data.get("issuer") != provider.issuer:
        raise OIDCError(f"{provider.issuer} describes itself as {data.get('issuer')!r}")
    for key in ("authorization_endpoint", "token_endpoint"):
        _check_url(data.get(key))
    _metadata[provider.id] = (time.monotonic() + 3600, data)
    return data


async def begin(provider: Provider, redirect_uri: str, board: str, link_user: Optional[str]) -> tuple[str, str]:
    """Return (address to send the browser to, value for the state cookie)."""
    state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
    try:
        async with httpx.AsyncClient(timeout=10) as http:
            endpoint = (await _discover(provider, http))["authorization_endpoint"]
    except (httpx.HTTPError, ValueError) as exc:
        raise OIDCError(f"Could not reach {provider.name}: {exc!r}")
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    query = urlencode({
        "response_type": "code", "client_id": provider.client_id, "redirect_uri": redirect_uri,
        "scope": "openid email profile", "state": state, "nonce": nonce,
        "code_challenge": challenge, "code_challenge_method": "S256", "prompt": "select_account",
    })
    cookie = jwt.encode({
        "aud": _STATE_AUDIENCE, "exp": int(time.time()) + STATE_SECONDS, "provider": provider.id, "state": state,
        "nonce": nonce, "verifier": verifier, "redirect_uri": redirect_uri, "board": board, "link": link_user,
    }, config.SECRET_KEY, algorithm=config.ALGORITHM)
    return endpoint + ("&" if "?" in endpoint else "?") + query, cookie


def read_state(cookie: Optional[str], provider: Provider, state: str) -> Optional[dict[str, Any]]:
    """The details saved by begin(), if this reply belongs to this browser."""
    try:
        saved = jwt.decode(cookie or "", config.SECRET_KEY, algorithms=[config.ALGORITHM], audience=_STATE_AUDIENCE)
    except jwt.InvalidTokenError:
        return None
    if saved["provider"] != provider.id or not hmac.compare_digest(saved["state"].encode(), state.encode()):
        return None
    return saved


async def finish(provider: Provider, code: str, saved: dict[str, Any]) -> Identity:
    try:
        async with httpx.AsyncClient(timeout=10) as http:
            res = await http.post((await _discover(provider, http))["token_endpoint"], data={
                "grant_type": "authorization_code", "code": code, "redirect_uri": saved["redirect_uri"],
                "client_id": provider.client_id, "client_secret": provider.client_secret,
                "code_verifier": saved["verifier"],
            })
        if res.status_code != 200:
            raise OIDCError(f"{provider.name} refused the code (HTTP {res.status_code})")
        claims = jwt.decode(
            res.json()["id_token"],
            # With the signature off, PyJWT turns these checks off too unless asked
            options={
                "verify_signature": False, "verify_exp": True, "verify_aud": True, "verify_iss": True,
                "require": ["exp", "iss", "aud", "sub"],
            },
            audience=provider.client_id, issuer=provider.issuer, leeway=60,
        )
    except (httpx.HTTPError, ValueError, KeyError, TypeError, jwt.InvalidTokenError) as exc:
        raise OIDCError(f"Sign-in with {provider.name} failed: {exc!r}")
    if not hmac.compare_digest(str(claims.get("nonce", "")).encode(), saved["nonce"].encode()):
        raise OIDCError("The ID token is for a different sign-in attempt")
    if claims.get("azp", provider.client_id) != provider.client_id:
        raise OIDCError("The ID token is for a different app")

    email = claims.get("email")
    email = email.strip().lower() if isinstance(email, str) and claims.get("email_verified") is True else None
    domain = email.rpartition("@")[2] if email else None
    if provider.id == "google" and domain != "gmail.com":
        # Anyone can make a Google account with a work address; hd proves the organisation runs it
        domain = str(claims["hd"]).lower() if claims.get("hd") else None
    return Identity(provider.issuer, str(claims["sub"]), email, domain, str(claims.get("name") or ""))
