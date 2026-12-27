"""Cloud Tasks OIDC authentication."""

import functools
import logging
import threading
from time import monotonic

from django.http import JsonResponse

logger = logging.getLogger("django_tasks_cloud_tasks")

# Google OIDC token issuers
GOOGLE_ISSUERS = [
    "https://accounts.google.com",
    "accounts.google.com",
]


class _CertificateRequest:
    """
    Request object for id_token.verify_oauth2_token() that caches the
    signing certificates it downloads.

    google-auth fetches Google's certificates from a fixed URL on every
    verification, through the request object it is given. This adapter makes
    that request through one session and keeps the response for as long as
    the max-age of its Cache-Control header allows, so a warm process neither
    downloads the certificates nor opens a connection for each token. A
    response that is not a 200, or that has no max-age, is not kept.
    """

    def __init__(self, request):
        self._request = request
        self._lock = threading.Lock()
        self._responses = {}

    def __call__(self, url, method="GET", *args, **kwargs):
        if method != "GET":
            return self._request(url, method, *args, **kwargs)

        with self._lock:
            now = monotonic()
            cached = self._responses.get(url)
            if cached is not None and now < cached[1]:
                return cached[0]
            self._responses.pop(url, None)

            response = self._request(url, method, *args, **kwargs)
            max_age = _cache_control_max_age(response)
            if response.status == 200 and max_age > 0:
                self._responses[url] = (response, now + max_age)
            return response


def _cache_control_max_age(response):
    """
    Return the max-age of a response's Cache-Control header in seconds, or 0
    when the header is missing, has no max-age, or forbids storing it.
    """
    headers = getattr(response, "headers", None) or {}
    for name, value in headers.items():
        if name.lower() != "cache-control":
            continue
        directives = {}
        for directive in str(value).split(","):
            key, _, argument = directive.strip().partition("=")
            directives[key.strip().lower()] = argument.strip().strip('"')
        if "no-store" in directives or "no-cache" in directives:
            return 0
        try:
            return int(directives.get("max-age", ""))
        except ValueError:
            return 0
    return 0


_certificate_request = None
_certificate_request_lock = threading.Lock()


def _get_certificate_request():
    """
    Return the request object that OIDC verification shares in this process.

    One session and one certificate cache are kept for the life of the
    process, across handlers and audiences.
    """
    global _certificate_request
    if _certificate_request is None:
        with _certificate_request_lock:
            if _certificate_request is None:
                from google.auth.transport import requests as google_requests

                _certificate_request = _CertificateRequest(google_requests.Request())
    return _certificate_request


def create_oidc_auth_handler(audience):
    """
    Create OIDC authentication handler.

    Args:
        audience: Audience value for token verification

    Returns:
        Authentication handler function
    """
    from google.oauth2 import id_token

    def auth_handler(request):
        """
        Verify OIDC token in request.

        Returns:
            (bool, Optional[str]): (verification success flag, error message)
        """
        auth_header = request.headers.get("Authorization", "")

        if not auth_header.startswith("Bearer "):
            return False, "Missing or invalid Authorization header"

        token = auth_header[7:]

        try:
            claims = id_token.verify_oauth2_token(
                token,
                _get_certificate_request(),
                audience=audience,
            )

            # Verify issuer
            if claims.get("iss") not in GOOGLE_ISSUERS:
                return False, f"Invalid issuer: {claims.get('iss')}"

            return True, None

        except Exception as e:
            logger.error(f"OIDC token verification failed: {e}")
            return False, str(e)

    return auth_handler


def verify_cloud_tasks_oidc(audience=None):
    """
    Decorator to verify Cloud Tasks OIDC token.

    Args:
        audience: Audience value for token verification.
                  If None, retrieved from Django settings.

    Usage:
        @verify_cloud_tasks_oidc(audience="https://your-app.run.app")
        def execute_task(request):
            ...
    """

    def decorator(view_func):
        @functools.wraps(view_func)
        def wrapper(request, *args, **kwargs):
            # Determine audience
            aud = audience
            if aud is None:
                from django.conf import settings

                aud = getattr(settings, "CLOUD_TASKS_OIDC_AUDIENCE", None)

            if aud is None:
                # Skip verification if audience is not configured
                return view_func(request, *args, **kwargs)

            auth_handler = create_oidc_auth_handler(aud)
            is_valid, error_message = auth_handler(request)

            if not is_valid:
                return JsonResponse(
                    {"error": "Unauthorized", "detail": error_message},
                    status=401,
                )

            return view_func(request, *args, **kwargs)

        return wrapper

    return decorator
