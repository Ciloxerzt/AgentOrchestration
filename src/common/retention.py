"""Retention Exception Registry — Governance metadata for data retention overrides.

Every exception requires an accountable owner, reason, expiration, and review date.
Expired exceptions fail governance validation. Reports group active exceptions by owner.
"""

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Dict, List, Optional
from uuid import uuid4


@dataclass
class RetentionException:
    """A retention exception with full governance metadata."""

    owner: str
    reason: str
    expiration: datetime
    review_date: datetime
    exception_id: str = field(default_factory=lambda: str(uuid4()))
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    dataset: Optional[str] = None
    artifact_category: Optional[str] = None

    def is_expired(self) -> bool:
        """Check whether this exception has passed its expiration."""
        return datetime.now(timezone.utc) > self.expiration

    def is_review_overdue(self) -> bool:
        """Check whether the scheduled review date has passed."""
        return datetime.now(timezone.utc) > self.review_date

    def to_dict(self) -> dict:
        return {
            "exception_id": self.exception_id,
            "owner": self.owner,
            "reason": self.reason,
            "expiration": self.expiration.isoformat(),
            "review_date": self.review_date.isoformat(),
            "created_at": self.created_at.isoformat(),
            "dataset": self.dataset,
            "artifact_category": self.artifact_category,
            "is_expired": self.is_expired(),
            "is_review_overdue": self.is_review_overdue(),
        }


class RetentionValidationError(ValueError):
    """Raised when a retention exception fails governance validation."""
    pass


class RetentionExceptionRegistry:
    """Registry of retention exceptions with governance validation and reporting."""

    def __init__(self):
        self._exceptions: Dict[str, RetentionException] = {}

    def register(
        self,
        owner: str,
        reason: str,
        expiration: datetime,
        review_date: datetime,
        dataset: Optional[str] = None,
        artifact_category: Optional[str] = None,
    ) -> RetentionException:
        """Register a new retention exception.

        Validates that required governance metadata is present before storing.
        """
        self._validate_metadata(owner, reason, expiration, review_date)

        exc = RetentionException(
            owner=owner,
            reason=reason,
            expiration=expiration,
            review_date=review_date,
            dataset=dataset,
            artifact_category=artifact_category,
        )
        self._exceptions[exc.exception_id] = exc
        return exc

    def get(self, exception_id: str) -> Optional[RetentionException]:
        return self._exceptions.get(exception_id)

    def remove(self, exception_id: str) -> bool:
        return self._exceptions.pop(exception_id, None) is not None

    def _validate_metadata(
        self,
        owner: str,
        reason: str,
        expiration: datetime,
        review_date: datetime,
    ) -> None:
        """Validate that exception metadata is complete and governance-compliant."""
        errors: List[str] = []

        if not owner or not owner.strip():
            errors.append("Owner is required and must be a non-empty string")

        if not reason or not reason.strip():
            errors.append("Reason is required and must be a non-empty string")

        if expiration <= datetime.now(timezone.utc):
            errors.append("Expiration must be in the future")

        if review_date <= datetime.now(timezone.utc):
            errors.append("Review date must be in the future")

        if review_date >= expiration:
            errors.append("Review date must be before expiration")

        if errors:
            raise RetentionValidationError(
                "Retention exception validation failed:\n" + "\n".join(f"  - {e}" for e in errors)
            )

    def validate_active(self, exception_id: str) -> bool:
        """Governance validation: returns True if the exception is still valid."""
        exc = self.get(exception_id)
        if exc is None:
            raise RetentionValidationError(f"Exception {exception_id} not found")
        if exc.is_expired():
            raise RetentionValidationError(
                f"Exception {exception_id} owned by {exc.owner} has expired "
                f"(expired at {exc.expiration.isoformat()})"
            )
        return True

    def active_exceptions(self) -> List[RetentionException]:
        """Return all exceptions that have not yet expired."""
        return [e for e in self._exceptions.values() if not e.is_expired()]

    def expired_exceptions(self) -> List[RetentionException]:
        """Return all exceptions that have passed their expiration."""
        return [e for e in self._exceptions.values() if e.is_expired()]

    def report_by_owner(self) -> Dict[str, List[RetentionException]]:
        """Return active exceptions grouped by owner."""
        report: Dict[str, List[RetentionException]] = {}
        for exc in self.active_exceptions():
            report.setdefault(exc.owner, []).append(exc)
        return report

    def count(self) -> int:
        return len(self._exceptions)

    def __len__(self) -> int:
        return self.count()