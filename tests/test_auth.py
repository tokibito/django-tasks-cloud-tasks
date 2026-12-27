"""Tests for auth.py"""

import json
import logging
import time
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from django.test import RequestFactory

CERTS_URL = "https://www.googleapis.com/oauth2/v1/certs"
AUDIENCE = "https://test.example.com"


class TestOIDCAuthHandler:
    def test_verification_failure_is_logged_once(self, caplog, capsys):
        from django_tasks_cloud_tasks.auth import create_oidc_auth_handler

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


class FakeResponse:
    def __init__(self, status=200, data=b"{}", headers=None):
        self.status = status
        self.data = data
        self.headers = headers or {}


class FakeTransport:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def __call__(self, url, method="GET", *args, **kwargs):
        self.calls.append((url, method))
        if callable(self.response):
            return self.response(url, method, *args, **kwargs)
        return self.response


@pytest.fixture(scope="module")
def signing_key():
    """An RSA key and a self-signed certificate for signing test tokens."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "test")])
    now = datetime.now(UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    return {
        "kid": "test-key",
        "certificate": certificate.public_bytes(serialization.Encoding.PEM).decode(),
        "private_key": key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ).decode(),
    }


def google_token(signing_key, audience=AUDIENCE):
    from google.auth import crypt, jwt

    signer = crypt.RSASigner.from_string(signing_key["private_key"])
    now = int(time.time())
    payload = {
        "iss": "https://accounts.google.com",
        "aud": audience,
        "iat": now,
        "exp": now + 3600,
    }
    return jwt.encode(signer, payload, key_id=signing_key["kid"]).decode()


def certs_response(signing_key, cache_control="public, max-age=3600"):
    data = json.dumps({signing_key["kid"]: signing_key["certificate"]}).encode()
    headers = {"Cache-Control": cache_control} if cache_control else {}
    return FakeResponse(data=data, headers=headers)


def bearer_request(token):
    return RequestFactory().post(
        "/cloudtasks/execute/", HTTP_AUTHORIZATION=f"Bearer {token}"
    )


@pytest.fixture
def certificate_transport(monkeypatch, signing_key):
    from django_tasks_cloud_tasks import auth

    transport = FakeTransport(certs_response(signing_key))
    requests_created = []

    def make_request():
        requests_created.append(transport)
        return transport

    monkeypatch.setattr(auth, "_certificate_request", None, raising=False)
    monkeypatch.setattr("google.auth.transport.requests.Request", make_request)
    return transport, requests_created


class TestOIDCCertificateCaching:
    def test_verification_downloads_the_certificates_once(
        self, signing_key, certificate_transport
    ):
        from django_tasks_cloud_tasks import auth

        transport, requests_created = certificate_transport
        first = auth.create_oidc_auth_handler(AUDIENCE)
        second = auth.create_oidc_auth_handler("https://other.example.com")

        assert first(bearer_request(google_token(signing_key))) == (True, None)
        assert second(
            bearer_request(
                google_token(signing_key, audience="https://other.example.com")
            )
        ) == (True, None)

        assert len(requests_created) == 1
        assert transport.calls == [(CERTS_URL, "GET")]

    def test_certificates_are_downloaded_again_after_max_age(
        self, monkeypatch, signing_key, certificate_transport
    ):
        from django_tasks_cloud_tasks import auth

        transport, _ = certificate_transport
        transport.response = certs_response(signing_key, "public, max-age=300")
        now = [1000.0]
        monkeypatch.setattr(auth, "monotonic", lambda: now[0], raising=False)

        handler = auth.create_oidc_auth_handler(AUDIENCE)
        request = bearer_request(google_token(signing_key))

        assert handler(request) == (True, None)
        now[0] += 299
        assert handler(request) == (True, None)
        assert len(transport.calls) == 1
        now[0] += 2
        assert handler(request) == (True, None)
        assert len(transport.calls) == 2

    def test_certificates_are_fetched_each_time_without_max_age(
        self, signing_key, certificate_transport
    ):
        from django_tasks_cloud_tasks import auth

        transport, _ = certificate_transport
        transport.response = certs_response(signing_key, cache_control=None)

        handler = auth.create_oidc_auth_handler(AUDIENCE)
        request = bearer_request(google_token(signing_key))

        assert handler(request) == (True, None)
        assert handler(request) == (True, None)
        assert len(transport.calls) == 2

    def test_a_bad_token_is_still_rejected_from_the_cache(
        self, signing_key, certificate_transport
    ):
        from django_tasks_cloud_tasks import auth

        transport, _ = certificate_transport
        handler = auth.create_oidc_auth_handler(AUDIENCE)
        token = google_token(signing_key)

        assert handler(bearer_request(token)) == (True, None)
        tampered = token[:-4] + ("AAAA" if not token.endswith("AAAA") else "BBBB")
        assert handler(bearer_request(tampered))[0] is False
        wrong_audience = google_token(signing_key, audience="https://other.example.com")
        assert handler(bearer_request(wrong_audience))[0] is False
        assert len(transport.calls) == 1


class TestCertificateRequest:
    @pytest.mark.parametrize(
        "cache_control",
        [
            "public, max-age=60",
            "max-age=60, must-revalidate",
            'public, max-age="60"',
            "Max-Age=60",
        ],
    )
    def test_reuses_a_get_response_for_its_max_age(self, monkeypatch, cache_control):
        from django_tasks_cloud_tasks.auth import _CertificateRequest

        now = [500.0]
        monkeypatch.setattr("django_tasks_cloud_tasks.auth.monotonic", lambda: now[0])

        transport = FakeTransport(
            FakeResponse(headers={"cache-control": cache_control})
        )
        request = _CertificateRequest(transport)

        first = request(CERTS_URL)
        now[0] += 59
        assert request(CERTS_URL) is first
        assert len(transport.calls) == 1
        now[0] += 1
        assert request(CERTS_URL) is first
        assert len(transport.calls) == 2

    @pytest.mark.parametrize(
        "headers",
        [
            {},
            {"Cache-Control": "public"},
            {"Cache-Control": "public, max-age=0"},
            {"Cache-Control": "no-store, max-age=600"},
            {"Cache-Control": "no-cache, max-age=600"},
            {"Cache-Control": "max-age=soon"},
        ],
    )
    def test_a_response_without_a_usable_max_age_is_not_cached(self, headers):
        from django_tasks_cloud_tasks.auth import _CertificateRequest

        transport = FakeTransport(FakeResponse(headers=headers))
        request = _CertificateRequest(transport)

        request(CERTS_URL)
        request(CERTS_URL)

        assert len(transport.calls) == 2

    def test_a_failed_response_is_not_cached(self):
        from django_tasks_cloud_tasks.auth import _CertificateRequest

        transport = FakeTransport(
            FakeResponse(status=503, headers={"Cache-Control": "max-age=600"})
        )
        request = _CertificateRequest(transport)

        request(CERTS_URL)
        request(CERTS_URL)

        assert len(transport.calls) == 2

    def test_caches_each_url_separately(self):
        from django_tasks_cloud_tasks.auth import _CertificateRequest

        responses = {
            "https://a.example/certs": FakeResponse(
                data=b"a", headers={"Cache-Control": "max-age=600"}
            ),
            "https://b.example/certs": FakeResponse(
                data=b"b", headers={"Cache-Control": "max-age=600"}
            ),
        }
        transport = FakeTransport(lambda url, method, *args, **kwargs: responses[url])
        request = _CertificateRequest(transport)

        assert request("https://a.example/certs").data == b"a"
        assert request("https://b.example/certs").data == b"b"
        assert request("https://a.example/certs").data == b"a"
        assert transport.calls == [
            ("https://a.example/certs", "GET"),
            ("https://b.example/certs", "GET"),
        ]

    def test_a_request_other_than_get_is_not_cached(self):
        from django_tasks_cloud_tasks.auth import _CertificateRequest

        transport = FakeTransport(
            FakeResponse(headers={"Cache-Control": "max-age=600"})
        )
        request = _CertificateRequest(transport)

        request(CERTS_URL, method="POST", body=b"{}")
        request(CERTS_URL, method="POST", body=b"{}")

        assert transport.calls == [(CERTS_URL, "POST"), (CERTS_URL, "POST")]
