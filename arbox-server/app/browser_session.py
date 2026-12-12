"""A host-only browser session derived from the existing owner credential.

Cloudflare/GitHub still protects the outer site. Its headers never grant API
access: only an existing owner key or this signed session can do that.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from urllib.parse import urlsplit

from fastapi import APIRouter, Header, HTTPException, Request, Response

router = APIRouter(prefix='/api/browser-session')
COOKIE = '__Host-arbox_session'
LIFETIME = 90 * 24 * 3600


def signature(key, value):
    return hmac.new(key.encode(), ('browser-session:' + value).encode(), hashlib.sha256).hexdigest()


def cookie_valid(request):
    if not request.app.state.settings.api_key:
        return False
    token = request.cookies.get(COOKIE, '')
    if len(token) > 250:
        return False
    try:
        expiry, nonce, signed = token.split('.')
        expires = int(expiry)
    except (ValueError, TypeError):
        return False
    if not (len(nonce) == 32 and time.time() < expires <= time.time() + LIFETIME + 60):
        return False
    return hmac.compare_digest(signed, signature(request.app.state.settings.api_key, expiry + '.' + nonce))


def same_origin(request):
    """Cookie credentials never authorize a cross-origin mutation."""
    origin = request.headers.get('Origin', '')
    try:
        parsed = urlsplit(origin)
        public = urlsplit(request.app.state.settings.browser_url or '')
    except ValueError:
        return False
    scheme = public.scheme if public.netloc == request.headers.get('Host') else request.url.scheme
    return (parsed.scheme == scheme and parsed.scheme in ('http', 'https') and not parsed.username and not parsed.password
            and parsed.netloc == request.headers.get('Host') and not parsed.path
            and not parsed.query and not parsed.fragment)


def authorized(request, key):
    expected = request.app.state.settings.api_key or ''
    if key:
        return bool(expected and hmac.compare_digest(key.encode(), expected.encode()))
    return bool(cookie_valid(request) and (request.method in ('GET', 'HEAD', 'OPTIONS') or same_origin(request)))


@router.get('')
async def status(request: Request, response: Response, x_api_key: str | None = Header(None)):
    response.headers['Cache-Control'] = 'no-store'
    return {'authenticated': authorized(request, x_api_key)}


@router.post('')
async def connect(request: Request, response: Response, x_api_key: str | None = Header(None)):
    if not authorized(request, x_api_key):
        raise HTTPException(401, 'נדרשת התחברות למכשיר הזה')
    value = str(int(time.time()) + LIFETIME) + '.' + secrets.token_hex(16)
    token = value + '.' + signature(request.app.state.settings.api_key, value)
    response.set_cookie(COOKIE, token, max_age=LIFETIME, secure=True, httponly=True, samesite='lax', path='/')
    response.headers['Cache-Control'] = 'no-store'
    return {'authenticated': True}


@router.delete('')
async def disconnect(request: Request, response: Response, x_api_key: str | None = Header(None)):
    if not authorized(request, x_api_key):
        raise HTTPException(401, 'נדרשת התחברות למכשיר הזה')
    response.delete_cookie(COOKIE, secure=True, httponly=True, samesite='lax', path='/')
    response.headers['Cache-Control'] = 'no-store'
    return {'authenticated': False}
