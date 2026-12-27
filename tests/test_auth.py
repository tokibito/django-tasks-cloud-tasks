"""Tests for auth.py"""

import logging
from unittest.mock import patch

import pytest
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
        "/cloudtasks/execute/",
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
            handler = create_oidc_auth_handler(
                "https://test.example.com", SERVICE_ACCOUNT
            )
            with caplog.at_level(logging.ERROR, logger="django_tasks_cloud_tasks"):
                is_valid, error_message = handler(request)

        assert is_valid is False
        assert error_message == "Token expired"
        assert [r.getMessage() for r in caplog.records] == [
            "OIDC token verification failed: Token expired"
        ]
        assert capsys.readouterr().err == ""

    def test_token_issued_to_the_expected_service_account_is_accepted(self):
        handler = create_oidc_auth_handler("https://test.example.com", SERVICE_ACCOUNT)
        claims = {**GOOGLE_CLAIMS, "email": SERVICE_ACCOUNT, "email_verified": True}

        with patch("google.oauth2.id_token.verify_oauth2_token", return_value=claims):
            is_valid, error_message = handler(request_with_token("token"))

        assert is_valid is True
        assert error_message is None

    def test_token_issued_to_another_service_account_is_refused(self, caplog):
        handler = create_oidc_auth_handler("https://test.example.com", SERVICE_ACCOUNT)
        claims = {
            **GOOGLE_CLAIMS,
            "email": "other@test-project.iam.gserviceaccount.com",
            "email_verified": True,
        }

        with patch("google.oauth2.id_token.verify_oauth2_token", return_value=claims):
            with caplog.at_level(logging.WARNING, logger="django_tasks_cloud_tasks"):
                is_valid, error_message = handler(request_with_token("token"))

        assert is_valid is False
        assert error_message == "Token was not issued to the expected service account"
        [record] = [r for r in caplog.records if r.name == "django_tasks_cloud_tasks"]
        assert record.levelno == logging.WARNING
        assert "other@test-project.iam.gserviceaccount.com" in record.getMessage()

    @pytest.mark.parametrize("email_verified", [False, None, "true"])
    def test_token_with_unverified_email_is_refused(self, email_verified, caplog):
        handler = create_oidc_auth_handler("https://test.example.com", SERVICE_ACCOUNT)
        claims = {**GOOGLE_CLAIMS, "email": SERVICE_ACCOUNT}
        if email_verified is not None:
            claims["email_verified"] = email_verified

        with patch("google.oauth2.id_token.verify_oauth2_token", return_value=claims):
            with caplog.at_level(logging.WARNING, logger="django_tasks_cloud_tasks"):
                is_valid, error_message = handler(request_with_token("token"))

        assert is_valid is False
        assert error_message == "Token email is not verified"
        [record] = [r for r in caplog.records if r.name == "django_tasks_cloud_tasks"]
        assert record.levelno == logging.WARNING
        assert SERVICE_ACCOUNT in record.getMessage()

    def test_handler_without_an_expected_account_refuses_every_token(self, caplog):
        handler = create_oidc_auth_handler("https://test.example.com")
        claims = {**GOOGLE_CLAIMS, "email": SERVICE_ACCOUNT, "email_verified": True}

        with patch(
            "google.oauth2.id_token.verify_oauth2_token", return_value=claims
        ) as verify:
            with caplog.at_level(logging.ERROR, logger="django_tasks_cloud_tasks"):
                is_valid, error_message = handler(request_with_token("token"))

        assert is_valid is False
        assert error_message == "OIDC service account not configured"
        verify.assert_not_called()
        [record] = [r for r in caplog.records if r.name == "django_tasks_cloud_tasks"]
        assert record.levelno == logging.ERROR


class TestVerifyCloudTasksOidc:
    def test_explicit_service_account_is_checked(self):
        calls = []

        @verify_cloud_tasks_oidc(
            audience="https://explicit.example.com",
            service_account_email=SERVICE_ACCOUNT,
        )
        def view(request):
            calls.append(request)
            return HttpResponse("ok")

        claims = {**GOOGLE_CLAIMS, "email": SERVICE_ACCOUNT, "email_verified": True}
        with patch(
            "google.oauth2.id_token.verify_oauth2_token", return_value=claims
        ) as verify:
            response = view(request_with_token("token"))

        assert response.status_code == 200
        assert len(calls) == 1
        assert verify.call_args.kwargs["audience"] == "https://explicit.example.com"

        other = {
            **GOOGLE_CLAIMS,
            "email": "other@test-project.iam.gserviceaccount.com",
            "email_verified": True,
        }
        with patch("google.oauth2.id_token.verify_oauth2_token", return_value=other):
            response = view(request_with_token("token"))

        assert response.status_code == 401
        assert len(calls) == 1

    @override_settings(
        TASKS=cloud_tasks_options(OIDC_SERVICE_ACCOUNT_EMAIL=SERVICE_ACCOUNT),
        CLOUD_TASKS_OIDC_AUDIENCE="https://setting.example.com",
    )
    def test_backend_service_account_is_checked(self):
        calls = []

        @verify_cloud_tasks_oidc()
        def view(request):
            calls.append(request)
            return HttpResponse("ok")

        other = {
            **GOOGLE_CLAIMS,
            "email": "other@test-project.iam.gserviceaccount.com",
            "email_verified": True,
        }
        with patch("google.oauth2.id_token.verify_oauth2_token", return_value=other):
            response = view(request_with_token("token"))

        assert response.status_code == 401
        assert calls == []

        claims = {**GOOGLE_CLAIMS, "email": SERVICE_ACCOUNT, "email_verified": True}
        with patch(
            "google.oauth2.id_token.verify_oauth2_token", return_value=claims
        ) as verify:
            response = view(request_with_token("token"))

        assert response.status_code == 200
        assert len(calls) == 1
        assert verify.call_args.kwargs["audience"] == "https://setting.example.com"
