"""Remote service and callback interface definitions for KYUCampusGrade.

Mirrors the assignment Java RMI interfaces (`GradeService` and `StudentListener`)
as Python ABCs with explicit parameter contracts and declared exceptions.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Dict, Optional


class StudentListener(ABC):
    """Remote callback interface implemented by student clients."""

    @abstractmethod
    def markPublished(self, unit_code: str) -> None:
        """Receive notification that marks for `unit_code` have been published."""


class GradeService(ABC):
    """Remote grading service interface hosted by the KYUCampusGrade server."""

    @abstractmethod
    def submitMark(
        self,
        student_id: str,
        unit_code: str,
        mark: int,
        request_id: Optional[str] = None,
        lecturer_id: str = "LEC001",
    ) -> Dict[str, Any]:
        """Submit or update a mark in [0, 100].

        Raises:
            InvalidMarkError: If `mark` is not an int in [0, 100] or IDs are empty.
            UnauthorizedError: If `lecturer_id` is not permitted to submit marks.
        """

    @abstractmethod
    def getMark(self, student_id: str, unit_code: str) -> int:
        """Retrieve the stored mark for `(student_id, unit_code)`.

        Raises:
            StudentNotFoundError: If no mark exists for `(student_id, unit_code)`.
        """

    @abstractmethod
    def publishMarks(self, unit_code: str) -> int:
        """Publish marks for `unit_code` and dispatch notifications asynchronously.

        Returns:
            Count of active subscribed listeners scheduled for notification.
        """

    @abstractmethod
    def subscribe(
        self,
        student_id: str,
        listener: Any,
        unit_code: str = "*",
        lease_seconds: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Register a `StudentListener` remote reference with a lease duration."""

    @abstractmethod
    def unsubscribe(self, student_id: str, unit_code: str = "*") -> bool:
        """Remove a student's subscription(s)."""
