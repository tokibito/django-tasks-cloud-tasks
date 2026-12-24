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


def create_oidc_auth_handler(audience):
    """
    Create OIDC authentication handler.

    Args:
        audience: Audience value for token verification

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

            return True, None

        except Exception as e:
            logger.error(f"OIDC token verification failed: {e}")
            return False, str(e)

    return auth_handler


def verify_cloud_tasks_oidc(audience=None, *, backend_alias="default"):
    """
    Decorator to verify the OIDC token Cloud Tasks sends with a request.

    Args:
        audience: Audience value for token verification. If None, retrieved
                  from the CLOUD_TASKS_OIDC_AUDIENCE Django setting, then
                  from the backend named by ``backend_alias``.
        backend_alias: Alias of the task backend whose OIDC options are used
                       when neither ``audience`` nor the setting is given.

    Without an explicit audience or setting, the token is verified whenever
    the backend has OIDC_SERVICE_ACCOUNT_EMAIL, against the backend's
    OIDC_AUDIENCE, as ExecuteTaskView does. If no audience is configured at
    all, the request is refused instead of running the view.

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
            if not aud:
                from django.conf import settings

                aud = getattr(settings, "CLOUD_TASKS_OIDC_AUDIENCE", None)

            if not aud:
                from django.tasks import task_backends

                backend = task_backends[backend_alias]
                if getattr(backend, "oidc_service_account_email", None):
                    aud = backend.oidc_audience

            if not aud:
                return JsonResponse(
                    {"error": "OIDC audience not configured"},
                    status=500,
                )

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
