"""Tests for auth.py"""

import json
import logging
from unittest.mock import patch

from django.http import HttpResponse
from django.test import RequestFactory, override_settings

from django_tasks_cloud_tasks.auth import (
    create_oidc_auth_handler,
    verify_cloud_tasks_oidc,
)

GOOGLE_CLAIMS = {"iss": "https://accounts.google.com"}
SERVICE_ACCOUNT = "invoker@test-project.iam.gserviceaccount.com"


def cloud_tasks_options(**options):
    return {
        "default": {
            "BACKEND": "django_tasks_cloud_tasks.CloudTasksBackend",
            "QUEUES": ["default"],
            "OPTIONS": {
                "CLOUD_TASKS_PROJECT": "test-project",
                "CLOUD_TASKS_LOCATION": "us-central1",
                "TASK_HANDLER_HOST": "https://test.example.com",
                **options,
            },
        },
    }


def request_with_token(token=None):
    headers = {"HTTP_AUTHORIZATION": f"Bearer {token}"} if token else {}
    return RequestFactory().post(
        "/own-view/",
        data="{}",
        content_type="application/json",
        **headers,
    )


class TestOIDCAuthHandler:
    def test_verification_failure_is_logged_once(self, caplog, capsys):
        request = RequestFactory().post(
            "/cloudtasks/execute/",
            HTTP_AUTHORIZATION="Bearer bad-token",
        )

        with patch(
            "google.oauth2.id_token.verify_oauth2_token",
            side_effect=ValueError("Token expired"),
        ):
            handler = create_oidc_auth_handler("https://test.example.com")
            with caplog.at_level(logging.ERROR, logger="django_tasks_cloud_tasks"):
                is_valid, error_message = handler(request)

        assert is_valid is False
        assert error_message == "Token expired"
        assert [r.getMessage() for r in caplog.records] == [
            "OIDC token verification failed: Token expired"
        ]
        assert capsys.readouterr().err == ""


class TestVerifyCloudTasksOidc:
    def test_explicit_audience_verifies_token(self):
        calls = []

        @verify_cloud_tasks_oidc(audience="https://explicit.example.com")
        def view(request):
            calls.append(request)
            return HttpResponse("ok")

        with patch(
            "google.oauth2.id_token.verify_oauth2_token", return_value=GOOGLE_CLAIMS
        ) as verify:
            response = view(request_with_token("token"))

        assert response.status_code == 200
        assert response.content == b"ok"
        assert len(calls) == 1
        assert verify.call_args.kwargs["audience"] == "https://explicit.example.com"

    @override_settings(CLOUD_TASKS_OIDC_AUDIENCE="https://setting.example.com")
    def test_setting_is_used_without_explicit_audience(self):
        @verify_cloud_tasks_oidc()
        def view(request):
            return HttpResponse("ok")

        with patch(
            "google.oauth2.id_token.verify_oauth2_token", return_value=GOOGLE_CLAIMS
        ) as verify:
            response = view(request_with_token("token"))

        assert response.status_code == 200
        assert verify.call_args.kwargs["audience"] == "https://setting.example.com"

    @override_settings(
        TASKS=cloud_tasks_options(
            OIDC_SERVICE_ACCOUNT_EMAIL=SERVICE_ACCOUNT,
            OIDC_AUDIENCE="https://backend.example.com",
        )
    )
    def test_backend_oidc_audience_is_used_without_explicit_audience(self):
        @verify_cloud_tasks_oidc()
        def view(request):
            return HttpResponse("ok")

        with patch(
            "google.oauth2.id_token.verify_oauth2_token", return_value=GOOGLE_CLAIMS
        ) as verify:
            response = view(request_with_token("token"))

        assert response.status_code == 200
        assert verify.call_args.kwargs["audience"] == "https://backend.example.com"

    @override_settings(
        TASKS=cloud_tasks_options(OIDC_SERVICE_ACCOUNT_EMAIL=SERVICE_ACCOUNT)
    )
    def test_backend_audience_defaults_to_task_handler_host(self):
        @verify_cloud_tasks_oidc()
        def view(request):
            return HttpResponse("ok")

        with patch(
            "google.oauth2.id_token.verify_oauth2_token", return_value=GOOGLE_CLAIMS
        ) as verify:
            response = view(request_with_token("token"))

        assert response.status_code == 200
        assert verify.call_args.kwargs["audience"] == "https://test.example.com"

    @override_settings(
        TASKS=cloud_tasks_options(
            OIDC_SERVICE_ACCOUNT_EMAIL=SERVICE_ACCOUNT,
            OIDC_AUDIENCE="https://backend.example.com",
        )
    )
    def test_backend_oidc_rejects_request_without_token(self):
        calls = []

        @verify_cloud_tasks_oidc()
        def view(request):
            calls.append(request)
            return HttpResponse("ok")

        response = view(request_with_token())

        assert response.status_code == 401
        assert calls == []

    @override_settings(TASKS=cloud_tasks_options())
    def test_unconfigured_audience_refuses_request(self):
        calls = []

        @verify_cloud_tasks_oidc()
        def view(request):
            calls.append(request)
            return HttpResponse("ok")

        with patch(
            "django_tasks_cloud_tasks.detection.detect_default_service_account",
            return_value=None,
        ):
            response = view(request_with_token())

        assert response.status_code == 500
        assert json.loads(response.content) == {"error": "OIDC audience not configured"}
        assert calls == []

    @override_settings(
        TASKS={
            **cloud_tasks_options(),
            "cloud": cloud_tasks_options(
                OIDC_SERVICE_ACCOUNT_EMAIL=SERVICE_ACCOUNT,
                OIDC_AUDIENCE="https://cloud.example.com",
            )["default"],
        }
    )
    def test_backend_alias_selects_the_backend(self):
        @verify_cloud_tasks_oidc(backend_alias="cloud")
        def view(request):
            return HttpResponse("ok")

        with patch(
            "google.oauth2.id_token.verify_oauth2_token", return_value=GOOGLE_CLAIMS
        ) as verify:
            response = view(request_with_token("token"))

        assert response.status_code == 200
        assert verify.call_args.kwargs["audience"] == "https://cloud.example.com"
