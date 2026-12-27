"""Tests for backends.py"""

from unittest.mock import MagicMock, patch

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.test import override_settings


class TestCloudTasksBackendInit:
    def test_raises_error_when_project_id_not_configured(self):
        from django_tasks_cloud_tasks.backends import CloudTasksBackend

        with patch(
            "django_tasks_cloud_tasks.detection.detect_gcp_project", return_value=None
        ):
            with patch(
                "django_tasks_cloud_tasks.detection.detect_gcp_location",
                return_value="us-central1",
            ):
                with patch(
                    "django_tasks_cloud_tasks.detection.detect_task_handler_host",
                    return_value="https://test.example.com",
                ):
                    with patch(
                        "django_tasks_cloud_tasks.detection.detect_default_service_account",
                        return_value=None,
                    ):
                        with pytest.raises(ImproperlyConfigured) as exc_info:
                            CloudTasksBackend("default", {"OPTIONS": {}})
                        assert "CLOUD_TASKS_PROJECT is required" in str(exc_info.value)

    def test_raises_error_when_location_not_configured(self):
        from django_tasks_cloud_tasks.backends import CloudTasksBackend

        with patch(
            "django_tasks_cloud_tasks.detection.detect_gcp_project",
            return_value="my-project",
        ):
            with patch(
                "django_tasks_cloud_tasks.detection.detect_gcp_location",
                return_value=None,
            ):
                with patch(
                    "django_tasks_cloud_tasks.detection.detect_task_handler_host",
                    return_value="https://test.example.com",
                ):
                    with patch(
                        "django_tasks_cloud_tasks.detection.detect_default_service_account",
                        return_value=None,
                    ):
                        with pytest.raises(ImproperlyConfigured) as exc_info:
                            CloudTasksBackend("default", {"OPTIONS": {}})
                        assert "CLOUD_TASKS_LOCATION is required" in str(exc_info.value)

    def test_raises_error_when_service_url_not_configured(self):
        from django_tasks_cloud_tasks.backends import CloudTasksBackend

        with patch(
            "django_tasks_cloud_tasks.detection.detect_gcp_project",
            return_value="my-project",
        ):
            with patch(
                "django_tasks_cloud_tasks.detection.detect_gcp_location",
                return_value="us-central1",
            ):
                with patch(
                    "django_tasks_cloud_tasks.detection.detect_task_handler_host",
                    return_value=None,
                ):
                    with patch(
                        "django_tasks_cloud_tasks.detection.detect_default_service_account",
                        return_value=None,
                    ):
                        with pytest.raises(ImproperlyConfigured) as exc_info:
                            CloudTasksBackend("default", {"OPTIONS": {}})
                        assert "TASK_HANDLER_HOST is required" in str(exc_info.value)

    def test_initializes_with_valid_options(self):
        from django_tasks_cloud_tasks.backends import CloudTasksBackend

        with patch(
            "django_tasks_cloud_tasks.detection.detect_default_service_account",
            return_value=None,
        ):
            backend = CloudTasksBackend(
                "default",
                {
                    "QUEUES": ["default"],
                    "OPTIONS": {
                        "CLOUD_TASKS_PROJECT": "my-project",
                        "CLOUD_TASKS_LOCATION": "asia-northeast1",
                        "TASK_HANDLER_HOST": "https://my-app.run.app",
                    },
                },
            )

            assert backend.project_id == "my-project"
            assert backend.location == "asia-northeast1"
            assert backend.task_handler_host == "https://my-app.run.app"
            assert backend.supports_defer is True
            assert backend.supports_async_task is True
            assert backend.supports_get_result is False
            assert backend.supports_priority is False


@pytest.mark.django_db
class TestCloudTasksBackendEnqueue:
    @override_settings(
        TASKS={
            "default": {
                "BACKEND": "django_tasks_cloud_tasks.CloudTasksBackend",
                "QUEUES": ["default"],
                "OPTIONS": {
                    "CLOUD_TASKS_PROJECT": "test-project",
                    "CLOUD_TASKS_LOCATION": "us-central1",
                    "TASK_HANDLER_HOST": "https://test.example.com",
                },
            },
        }
    )
    @patch("google.cloud.tasks_v2.CloudTasksClient")
    def test_enqueue_task(self, mock_client_class):
        from django.tasks.base import TaskResultStatus

        from tests.tasks import add_numbers

        mock_client = MagicMock()
        mock_client_class.return_value = mock_client

        result = add_numbers.enqueue(1, 2)

        assert result.status == TaskResultStatus.READY
        assert result.args == [1, 2]
        assert result.kwargs == {}
        mock_client.create_task.assert_called_once()

    @override_settings(
        TASKS={
            "default": {
                "BACKEND": "django_tasks_cloud_tasks.CloudTasksBackend",
                "QUEUES": ["default"],
                "OPTIONS": {
                    "CLOUD_TASKS_PROJECT": "test-project",
                    "CLOUD_TASKS_LOCATION": "us-central1",
                    "TASK_HANDLER_HOST": "https://test.example.com",
                },
            },
        }
    )
    @patch("google.cloud.tasks_v2.CloudTasksClient")
    def test_enqueue_task_with_kwargs(self, mock_client_class):
        from django.tasks.base import TaskResultStatus

        from tests.tasks import message_task

        mock_client = MagicMock()
        mock_client_class.return_value = mock_client

        result = message_task.enqueue("hello", count=3)

        assert result.status == TaskResultStatus.READY
        assert result.args == ["hello"]
        assert result.kwargs == {"count": 3}
        mock_client.create_task.assert_called_once()


@pytest.mark.django_db
class TestCloudTasksBackendClient:
    def backend(self):
        from django_tasks_cloud_tasks.backends import CloudTasksBackend

        with patch(
            "django_tasks_cloud_tasks.detection.detect_default_service_account",
            return_value=None,
        ):
            return CloudTasksBackend(
                "default",
                {
                    "QUEUES": ["default"],
                    "OPTIONS": {
                        "CLOUD_TASKS_PROJECT": "test-project",
                        "CLOUD_TASKS_LOCATION": "us-central1",
                        "TASK_HANDLER_HOST": "https://test.example.com",
                    },
                },
            )

    @patch("google.cloud.tasks_v2.CloudTasksClient")
    def test_client_is_created_once_and_reused(self, mock_client_class):
        from tests.tasks import add_numbers

        backend = self.backend()
        mock_client_class.assert_not_called()

        backend.enqueue(add_numbers, [1, 2], {})
        backend.enqueue(add_numbers, [3, 4], {})

        mock_client_class.assert_called_once_with()
        assert mock_client_class.return_value.create_task.call_count == 2

    @patch("google.cloud.tasks_v2.CloudTasksClient")
    def test_close_closes_the_channel_and_drops_the_client(self, mock_client_class):
        from tests.tasks import add_numbers

        first, second = MagicMock(), MagicMock()
        mock_client_class.side_effect = [first, second]
        backend = self.backend()

        backend.enqueue(add_numbers, [1, 2], {})
        backend.close()
        backend.enqueue(add_numbers, [3, 4], {})

        first.transport.close.assert_called_once_with()
        assert backend.client is second

    def test_close_without_a_client_does_nothing(self):
        self.backend().close()

    def test_emulator_host_gets_a_plaintext_client_without_credentials(self, caplog):
        import logging

        import grpc

        backend = self.backend()
        with patch.dict("os.environ", {"CLOUD_TASKS_EMULATOR_HOST": "localhost:8123"}):
            with patch(
                "grpc.insecure_channel", return_value=MagicMock(spec=grpc.Channel)
            ) as insecure_channel:
                with patch(
                    "google.auth.default", side_effect=AssertionError("no credentials")
                ):
                    with caplog.at_level(
                        logging.INFO, logger="django_tasks_cloud_tasks"
                    ):
                        client = backend.client

        insecure_channel.assert_called_once_with("localhost:8123")
        assert client.transport.grpc_channel is insecure_channel.return_value
        assert "Using the Cloud Tasks emulator at localhost:8123" in caplog.text

    @patch("google.cloud.tasks_v2.CloudTasksClient")
    def test_without_emulator_host_the_default_client_is_used(self, mock_client_class):
        backend = self.backend()
        with patch.dict("os.environ", {}, clear=True):
            assert backend.client is mock_client_class.return_value

        mock_client_class.assert_called_once_with()


@pytest.mark.django_db
class TestCloudTasksTaskName:
    parent = "projects/test-project/locations/us-central1/queues/default"

    def backend(self, mock_client):
        from django_tasks_cloud_tasks.backends import CloudTasksBackend

        mock_client.queue_path.return_value = self.parent
        with patch(
            "django_tasks_cloud_tasks.detection.detect_default_service_account",
            return_value=None,
        ):
            return CloudTasksBackend(
                "default",
                {
                    "QUEUES": ["default"],
                    "OPTIONS": {
                        "CLOUD_TASKS_PROJECT": "test-project",
                        "CLOUD_TASKS_LOCATION": "us-central1",
                        "TASK_HANDLER_HOST": "https://test.example.com",
                    },
                },
            )

    @patch("google.cloud.tasks_v2.CloudTasksClient")
    def test_enqueue_names_the_task_after_its_task_id(self, mock_client_class):
        import json

        from tests.tasks import add_numbers

        mock_client = mock_client_class.return_value
        backend = self.backend(mock_client)

        result = backend.enqueue(add_numbers, [1, 2], {})

        _, kwargs = mock_client.create_task.call_args
        assert kwargs["parent"] == self.parent
        assert kwargs["task"]["name"] == f"{self.parent}/tasks/{result.id}"
        payload = json.loads(kwargs["task"]["http_request"]["body"])
        assert payload["task_id"] == result.id
        assert kwargs["task"]["name"].rsplit("/", 1)[-1] == payload["task_id"]

    @patch("google.cloud.tasks_v2.CloudTasksClient")
    def test_enqueue_logs_the_task_name(self, mock_client_class, caplog):
        import logging

        from tests.tasks import add_numbers

        mock_client = mock_client_class.return_value
        backend = self.backend(mock_client)

        with caplog.at_level(logging.INFO, logger="django_tasks_cloud_tasks"):
            result = backend.enqueue(add_numbers, [1, 2], {})

        [record] = caplog.records
        assert record.levelno == logging.INFO
        assert record.getMessage() == (
            f"Task enqueued: id={result.id} path={add_numbers.module_path} "
            f"queue=default name={self.parent}/tasks/{result.id}"
        )
