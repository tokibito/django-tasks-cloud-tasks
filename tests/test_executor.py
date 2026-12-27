"""Tests for executor.py"""

import logging

import pytest
from django.test import override_settings

from django_tasks_cloud_tasks.backends import CloudTasksBackend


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


class SubclassedCloudTasksBackend(CloudTasksBackend):
    """A project's backend subclass; the task signals name it as sender."""


SIGNAL_BACKEND_OPTIONS = {
    "QUEUES": ["default"],
    "OPTIONS": {
        "CLOUD_TASKS_PROJECT": "test-project",
        "CLOUD_TASKS_LOCATION": "us-central1",
        "TASK_HANDLER_HOST": "https://test.example.com",
    },
}


@pytest.mark.django_db
class TestTaskSignals:
    def execute(self, task, args, payload_backend="default"):
        from django_tasks_cloud_tasks.executor import execute_task_from_payload

        payload = {
            "task_id": "signal-task-id",
            "task_path": task.module_path,
            "args": args,
            "kwargs": {},
            "queue_name": "default",
            "backend": payload_backend,
            "priority": 0,
            "takes_context": False,
            "enqueued_at": "2024-01-01T00:00:00+00:00",
        }
        return execute_task_from_payload(payload, "worker-1")

    @override_settings(
        TASKS={
            "default": {
                "BACKEND": "tests.test_executor.SubclassedCloudTasksBackend",
                **SIGNAL_BACKEND_OPTIONS,
            },
        }
    )
    @pytest.mark.parametrize(
        "task_name, args, expected_success",
        [
            ("add_numbers", [2, 3], True),
            ("failing_task", [], False),
        ],
    )
    def test_sent_with_the_configured_backend_class(
        self, task_name, args, expected_success
    ):
        from django.tasks.signals import task_finished, task_started

        from tests import tasks

        received = []
        base_received = []

        def receiver(signal, **kwargs):
            received.append((signal, kwargs["sender"]))

        def base_receiver(signal, **kwargs):
            base_received.append((signal, kwargs["sender"]))

        task_started.connect(
            receiver, sender=SubclassedCloudTasksBackend, dispatch_uid="subclass"
        )
        task_finished.connect(
            receiver, sender=SubclassedCloudTasksBackend, dispatch_uid="subclass"
        )
        task_started.connect(
            base_receiver, sender=CloudTasksBackend, dispatch_uid="base-sender"
        )
        task_finished.connect(
            base_receiver, sender=CloudTasksBackend, dispatch_uid="base-sender"
        )
        try:
            _, success = self.execute(getattr(tasks, task_name), args)
        finally:
            task_started.disconnect(dispatch_uid="subclass")
            task_finished.disconnect(dispatch_uid="subclass")
            task_started.disconnect(dispatch_uid="base-sender")
            task_finished.disconnect(dispatch_uid="base-sender")

        assert success is expected_success
        assert received == [
            (task_started, SubclassedCloudTasksBackend),
            (task_finished, SubclassedCloudTasksBackend),
        ]
        assert base_received == []

    @override_settings(
        TASKS={
            "default": {
                "BACKEND": "django_tasks_cloud_tasks.CloudTasksBackend",
                **SIGNAL_BACKEND_OPTIONS,
            },
        }
    )
    @pytest.mark.parametrize("payload_backend", ["default", "removed"])
    def test_fall_back_to_cloud_tasks_backend_when_the_alias_is_gone(
        self, payload_backend
    ):
        from django.tasks.signals import task_finished, task_started

        from tests.tasks import add_numbers

        received = []

        def receiver(signal, **kwargs):
            received.append((signal, kwargs["sender"]))

        task_started.connect(
            receiver, sender=CloudTasksBackend, dispatch_uid="fallback-sender"
        )
        task_finished.connect(
            receiver, sender=CloudTasksBackend, dispatch_uid="fallback-sender"
        )
        try:
            _, success = self.execute(
                add_numbers, [2, 3], payload_backend=payload_backend
            )
        finally:
            task_started.disconnect(dispatch_uid="fallback-sender")
            task_finished.disconnect(dispatch_uid="fallback-sender")

        assert success is True
        assert received == [
            (task_started, CloudTasksBackend),
            (task_finished, CloudTasksBackend),
        ]
