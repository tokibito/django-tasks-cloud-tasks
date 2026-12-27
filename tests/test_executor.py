"""Tests for executor.py"""

import logging

import pytest
from django.test import override_settings


@pytest.mark.django_db
class TestExecuteTaskFromPayload:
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
    def test_execute_task_successfully(self):
        from django.tasks.base import TaskResultStatus

        from django_tasks_cloud_tasks.executor import execute_task_from_payload
        from tests.tasks import add_numbers

        payload = {
            "task_id": "test-task-id-123",
            "task_path": f"{add_numbers.module_path}",
            "args": [5, 3],
            "kwargs": {},
            "queue_name": "default",
            "backend": "default",
            "priority": 0,
            "takes_context": False,
            "enqueued_at": "2024-01-01T00:00:00+00:00",
        }

        task_result, success = execute_task_from_payload(payload, "worker-123")

        assert success is True
        assert task_result.status == TaskResultStatus.SUCCESSFUL
        assert task_result.return_value == 8
        assert task_result.id == "test-task-id-123"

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
    def test_execute_task_with_failure(self):
        from django.tasks.base import TaskResultStatus

        from django_tasks_cloud_tasks.executor import execute_task_from_payload
        from tests.tasks import failing_task

        payload = {
            "task_id": "test-task-id-456",
            "task_path": f"{failing_task.module_path}",
            "args": [],
            "kwargs": {},
            "queue_name": "default",
            "backend": "default",
            "priority": 0,
            "takes_context": False,
            "enqueued_at": "2024-01-01T00:00:00+00:00",
        }

        task_result, success = execute_task_from_payload(payload, "worker-456")

        assert success is False
        assert task_result.status == TaskResultStatus.FAILED
        assert len(task_result.errors) == 1
        assert "ValueError" in task_result.errors[0].exception_class_path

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
    def test_execute_task_with_context(self):
        from django.tasks.base import TaskResultStatus

        from django_tasks_cloud_tasks.executor import execute_task_from_payload
        from tests.tasks import task_with_context

        payload = {
            "task_id": "test-task-id-789",
            "task_path": f"{task_with_context.module_path}",
            "args": ["Hello"],
            "kwargs": {},
            "queue_name": "default",
            "backend": "default",
            "priority": 0,
            "takes_context": True,
            "enqueued_at": "2024-01-01T00:00:00+00:00",
        }

        task_result, success = execute_task_from_payload(payload, "worker-789")

        assert success is True
        assert task_result.status == TaskResultStatus.SUCCESSFUL
        assert "test-task-id-789" in task_result.return_value
        assert "Hello" in task_result.return_value


@pytest.mark.django_db
class TestTaskThatCannotBeStarted:
    def payload(self, task_path):
        return {
            "task_id": "unresolvable-task",
            "task_path": task_path,
            "args": [1],
            "kwargs": {},
            "queue_name": "default",
            "backend": "default",
            "priority": 0,
            "takes_context": False,
            "enqueued_at": "2024-01-01T00:00:00+00:00",
        }

    @pytest.mark.parametrize(
        "task_path, error_class",
        [
            ("tests.no_such_module.some_task", "builtins.ModuleNotFoundError"),
            ("tests.tasks.no_such_task", "builtins.ImportError"),
            ("json.dumps", "builtins.TypeError"),
        ],
    )
    def test_reported_as_failed(self, task_path, error_class, caplog):
        from django.tasks.base import TaskResultStatus
        from django.tasks.signals import task_finished, task_started

        from django_tasks_cloud_tasks.executor import execute_task_from_payload

        received = []

        def receiver(signal, **kwargs):
            received.append(signal)

        task_started.connect(receiver, dispatch_uid="cannot-start")
        task_finished.connect(receiver, dispatch_uid="cannot-start")
        try:
            with caplog.at_level(logging.ERROR, logger="django_tasks_cloud_tasks"):
                task_result, success = execute_task_from_payload(
                    self.payload(task_path),
                    "worker-1",
                    {
                        "X-CloudTasks-QueueName": "default",
                        "X-CloudTasks-TaskName": "4385939532263547437",
                        "X-CloudTasks-TaskRetryCount": "2",
                    },
                )
        finally:
            task_started.disconnect(dispatch_uid="cannot-start")
            task_finished.disconnect(dispatch_uid="cannot-start")

        assert success is False
        assert task_result.task is None
        assert task_result.status == TaskResultStatus.FAILED
        assert task_result.id == "unresolvable-task"
        assert [e.exception_class_path for e in task_result.errors] == [error_class]
        assert received == []

        [record] = caplog.records
        message = record.getMessage()
        assert record.levelno == logging.ERROR
        assert record.exc_info is not None
        assert message.startswith("Task could not be started:")
        assert "id=unresolvable-task" in message
        assert f"path={task_path}" in message
        assert f"error={error_class}" in message
        assert "queue=default" in message
        assert "cloud_task=4385939532263547437" in message
        assert "retry_count=2" in message


@pytest.mark.django_db
class TestTaskAttempt:
    @pytest.fixture(autouse=True)
    def tasks_settings(self, settings):
        settings.TASKS = {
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

    def payload(self):
        from tests.tasks import task_reporting_attempt

        return {
            "task_id": "attempt-task",
            "task_path": task_reporting_attempt.module_path,
            "args": [],
            "kwargs": {},
            "queue_name": "default",
            "backend": "default",
            "priority": 0,
            "takes_context": True,
            "enqueued_at": "2024-01-01T00:00:00+00:00",
        }

    def test_first_attempt_without_cloud_tasks_headers(self):
        from django_tasks_cloud_tasks.executor import execute_task_from_payload

        task_result, success = execute_task_from_payload(self.payload(), "worker-1")

        assert success is True
        assert task_result.attempts == 1
        assert task_result.return_value == {"attempt": 1, "worker_ids": ["worker-1"]}

    @pytest.mark.parametrize(
        "retry_count, attempt",
        [("0", 1), ("1", 2), ("4", 5)],
    )
    def test_attempt_is_retry_count_plus_one(self, retry_count, attempt):
        from django_tasks_cloud_tasks.executor import execute_task_from_payload

        task_result, success = execute_task_from_payload(
            self.payload(),
            "worker-1",
            {"X-CloudTasks-TaskRetryCount": retry_count},
        )

        assert success is True
        assert task_result.attempts == attempt
        assert task_result.return_value == {
            "attempt": attempt,
            "worker_ids": ["unknown"] * (attempt - 1) + ["worker-1"],
        }

    @pytest.mark.parametrize("value", ["", "-1", "two", "2.5"])
    def test_malformed_retry_count_is_the_first_attempt(self, value):
        from django_tasks_cloud_tasks.executor import execute_task_from_payload

        task_result, success = execute_task_from_payload(
            self.payload(),
            "worker-1",
            {"X-CloudTasks-TaskRetryCount": value},
        )

        assert success is True
        assert task_result.attempts == 1
        assert task_result.return_value == {"attempt": 1, "worker_ids": ["worker-1"]}

    def test_task_that_cannot_be_started_keeps_the_attempt_count(self):
        from django.tasks.base import TaskResultStatus

        from django_tasks_cloud_tasks.executor import execute_task_from_payload

        payload = self.payload()
        payload["task_path"] = "tests.tasks.no_such_task"

        task_result, success = execute_task_from_payload(
            payload,
            "worker-1",
            {"X-CloudTasks-TaskRetryCount": "2"},
        )

        assert success is False
        assert task_result.status == TaskResultStatus.FAILED
        assert task_result.attempts == 3
        assert task_result.worker_ids == ["unknown", "unknown", "worker-1"]
