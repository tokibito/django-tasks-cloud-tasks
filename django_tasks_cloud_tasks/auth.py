"""Cloud Tasks OIDC authentication."""

import functools
import logging

from django.http import JsonResponse

logger = logging.getLogger("django_tasks_cloud_tasks")

# Google OIDC token issuers
GOOGLE_ISSUERS = [
    "https://accounts.google.com",
    "accounts.google.com",
]


def create_oidc_auth_handler(audience, service_account_email=None):
    """
    Create OIDC authentication handler.

    Besides the token's signature, audience and issuer, the handler checks
    that the token was issued to ``service_account_email`` and that its
    ``email_verified`` claim is true. Without an expected service account
    there is no email to compare the token with, so every request is refused.

    Args:
        audience: Audience value for token verification
        service_account_email: Email address of the service account Cloud
            Tasks signs the token as; the token's ``email`` claim must equal
            it and ``email_verified`` must be true

    Returns:
        Authentication handler function
    """
    from google.auth.transport import requests as google_requests
    from google.oauth2 import id_token

    def auth_handler(request):
        """
        Verify OIDC token in request.

        Returns:
            (bool, Optional[str]): (verification success flag, error message)
        """
        if not service_account_email:
            logger.error("OIDC service account email is not configured")
            return False, "OIDC service account not configured"

        auth_header = request.headers.get("Authorization", "")

        if not auth_header.startswith("Bearer "):
            return False, "Missing or invalid Authorization header"

        token = auth_header[7:]

        try:
            claims = id_token.verify_oauth2_token(
                token,
                google_requests.Request(),
                audience=audience,
            )

            # Verify issuer
            if claims.get("iss") not in GOOGLE_ISSUERS:
                return False, f"Invalid issuer: {claims.get('iss')}"

            # Verify the token was issued to the expected service account
            email = claims.get("email")
            if email != service_account_email:
                logger.warning(
                    "OIDC token was issued to %s, expected %s",
                    email,
                    service_account_email,
                )
                return False, "Token was not issued to the expected service account"

            if claims.get("email_verified") is not True:
                logger.warning(
                    "OIDC token for %s does not have a verified email",
                    email,
                )
                return False, "Token email is not verified"

            return True, None

        except Exception as e:
            logger.error(f"OIDC token verification failed: {e}")
            return False, str(e)

    return auth_handler


def verify_cloud_tasks_oidc(audience=None, service_account_email=None):
    """
    Decorator to verify Cloud Tasks OIDC token.

    Args:
        audience: Audience value for token verification.
                  If None, retrieved from Django settings.
        service_account_email: Email address the token must have been issued
                  to. If None, the default backend's
                  OIDC_SERVICE_ACCOUNT_EMAIL.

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

            account = service_account_email
            if account is None:
                from django.tasks import task_backends

                account = getattr(
                    task_backends["default"], "oidc_service_account_email", None
                )

            auth_handler = create_oidc_auth_handler(aud, account)
            is_valid, error_message = auth_handler(request)

            if not is_valid:
                return JsonResponse(
                    {"error": "Unauthorized", "detail": error_message},
                    status=401,
                )

            return view_func(request, *args, **kwargs)

        return wrapper

    return decorator
