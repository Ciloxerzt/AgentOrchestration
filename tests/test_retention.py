"""Tests for the Retention Exception Registry (governance metadata)."""

import pytest
from datetime import datetime, timedelta, timezone

from src.common.retention import (
    RetentionException,
    RetentionExceptionRegistry,
    RetentionValidationError,
)


class TestRetentionException:
    def test_creation(self):
        now = datetime.now(timezone.utc)
        exc = RetentionException(
            owner="alice@example.com",
            reason="Active investigation in progress",
            expiration=now + timedelta(days=30),
            review_date=now + timedelta(days=14),
        )
        assert exc.owner == "alice@example.com"
        assert exc.exception_id is not None
        assert len(exc.exception_id) > 0

    def test_is_expired(self):
        exc = RetentionException(
            owner="alice@example.com",
            reason="Temporary retention",
            expiration=datetime.now(timezone.utc) - timedelta(hours=1),
            review_date=datetime.now(timezone.utc) - timedelta(days=1),
        )
        assert exc.is_expired() is True

    def test_not_expired(self):
        exc = RetentionException(
            owner="alice@example.com",
            reason="Active investigation",
            expiration=datetime.now(timezone.utc) + timedelta(days=30),
            review_date=datetime.now(timezone.utc) + timedelta(days=14),
        )
        assert exc.is_expired() is False

    def test_to_dict(self):
        now = datetime.now(timezone.utc)
        exc = RetentionException(
            owner="bob@example.com",
            reason="Legal hold",
            expiration=now + timedelta(days=90),
            review_date=now + timedelta(days=30),
            dataset="customer-pii",
        )
        d = exc.to_dict()
        assert d["owner"] == "bob@example.com"
        assert d["dataset"] == "customer-pii"
        assert "is_expired" in d
        assert "is_review_overdue" in d


class TestRetentionExceptionRegistry:
    def setup_method(self):
        self.registry = RetentionExceptionRegistry()
        self.now = datetime.now(timezone.utc)

    def test_register_valid(self):
        exc = self.registry.register(
            owner="alice@example.com",
            reason="Active security investigation",
            expiration=self.now + timedelta(days=30),
            review_date=self.now + timedelta(days=14),
            dataset="audit-logs",
        )
        assert exc.owner == "alice@example.com"
        assert self.registry.count() == 1

    def test_register_missing_owner(self):
        with pytest.raises(RetentionValidationError) as exc_info:
            self.registry.register(
                owner="",
                reason="No owner",
                expiration=self.now + timedelta(days=7),
                review_date=self.now + timedelta(days=1),
            )
        assert "Owner is required" in str(exc_info.value)

    def test_register_missing_reason(self):
        with pytest.raises(RetentionValidationError) as exc_info:
            self.registry.register(
                owner="alice@example.com",
                reason="",
                expiration=self.now + timedelta(days=7),
                review_date=self.now + timedelta(days=1),
            )
        assert "Reason is required" in str(exc_info.value)

    def test_register_expired_expiration(self):
        with pytest.raises(RetentionValidationError) as exc_info:
            self.registry.register(
                owner="alice@example.com",
                reason="Already expired",
                expiration=self.now - timedelta(hours=1),
                review_date=self.now + timedelta(days=1),
            )
        assert "Expiration must be in the future" in str(exc_info.value)

    def test_register_review_after_expiration(self):
        with pytest.raises(RetentionValidationError) as exc_info:
            self.registry.register(
                owner="alice@example.com",
                reason="Review too late",
                expiration=self.now + timedelta(days=7),
                review_date=self.now + timedelta(days=14),
            )
        assert "Review date must be before expiration" in str(exc_info.value)

    def test_get_and_remove(self):
        exc = self.registry.register(
            owner="bob@example.com",
            reason="Legal hold",
            expiration=self.now + timedelta(days=90),
            review_date=self.now + timedelta(days=30),
        )
        assert self.registry.get(exc.exception_id) is exc
        assert self.registry.remove(exc.exception_id) is True
        assert self.registry.get(exc.exception_id) is None

    def test_validate_active_success(self):
        exc = self.registry.register(
            owner="carol@example.com",
            reason="Compliance review",
            expiration=self.now + timedelta(days=60),
            review_date=self.now + timedelta(days=21),
        )
        assert self.registry.validate_active(exc.exception_id) is True

    def test_validate_active_expired(self):
        exc = self.registry.register(
            owner="carol@example.com",
            reason="Should expire",
            expiration=self.now + timedelta(seconds=1),
            review_date=self.now + timedelta(seconds=0),
        )
        import time
        time.sleep(1.1)
        with pytest.raises(RetentionValidationError) as exc_info:
            self.registry.validate_active(exc.exception_id)
        assert "has expired" in str(exc_info.value)

    def test_active_exceptions(self):
        self.registry.register(
            owner="alice@example.com",
            reason="Active exception",
            expiration=self.now + timedelta(days=30),
            review_date=self.now + timedelta(days=14),
        )
        assert len(self.registry.active_exceptions()) == 1
        assert len(self.registry.expired_exceptions()) == 0

    def test_report_by_owner(self):
        self.registry.register(
            owner="alice@example.com",
            reason="Investigation 1",
            expiration=self.now + timedelta(days=30),
            review_date=self.now + timedelta(days=14),
        )
        self.registry.register(
            owner="alice@example.com",
            reason="Investigation 2",
            expiration=self.now + timedelta(days=60),
            review_date=self.now + timedelta(days=30),
        )
        self.registry.register(
            owner="bob@example.com",
            reason="Legal hold",
            expiration=self.now + timedelta(days=90),
            review_date=self.now + timedelta(days=21),
        )
        report = self.registry.report_by_owner()
        assert len(report["alice@example.com"]) == 2
        assert len(report["bob@example.com"]) == 1

    def test_report_excludes_expired(self):
        self.registry.register(
            owner="alice@example.com",
            reason="Will expire",
            expiration=self.now + timedelta(seconds=1),
            review_date=self.now + timedelta(seconds=0),
        )
        import time
        time.sleep(1.1)
        report = self.registry.report_by_owner()
        assert "alice@example.com" not in report

    def test_register_with_dataset_and_category(self):
        exc = self.registry.register(
            owner="dave@example.com",
            reason="Artifact hold",
            expiration=self.now + timedelta(days=14),
            review_date=self.now + timedelta(days=7),
            dataset="user-uploads",
            artifact_category="images",
        )
        assert exc.dataset == "user-uploads"
        assert exc.artifact_category == "images"

    def test_register_multiple_then_count(self):
        for i in range(10):
            self.registry.register(
                owner=f"user{i}@example.com",
                reason=f"Reason {i}",
                expiration=self.now + timedelta(days=30),
                review_date=self.now + timedelta(days=14),
            )
        assert self.registry.count() == 10
        assert len(self.registry) == 10