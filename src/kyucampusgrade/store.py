"""Thread-safe marks store with validation, authorization, and request deduplication."""

from __future__ import annotations

import threading
import time
from typing import Dict, Iterable, List, Optional, Set, Tuple

from .models import (
    InvalidMarkError,
    MarkRecord,
    StudentNotFoundError,
    SubmissionReceipt,
    UnauthorizedError,
)


class MarksStore:
    """In-memory thread-safe store for KYUCampusGrade marks and deduplicated requests."""

    def __init__(
        self,
        authorized_lecturers: Optional[Iterable[str]] = None,
        request_ttl_seconds: float = 3600.0,
    ) -> None:
        self._lock = threading.RLock()
        self._marks: Dict[Tuple[str, str], MarkRecord] = {}
        self._submitted_count: int = 0
        self._processed_requests: Dict[str, Tuple[float, SubmissionReceipt]] = {}
        self._published_units: Set[str] = set()
        self._authorized_lecturers: Optional[Set[str]] = (
            set(authorized_lecturers) if authorized_lecturers is not None else None
        )
        self._request_ttl_seconds = request_ttl_seconds

    def _is_authorized_lecturer(self, lecturer_id: str) -> bool:
        if not lecturer_id or not isinstance(lecturer_id, str):
            return False
        if self._authorized_lecturers is not None:
            return lecturer_id in self._authorized_lecturers
        return lecturer_id.upper().startswith("LEC")

    def _prune_old_requests(self, now: float) -> None:
        cutoff = now - self._request_ttl_seconds
        expired = [
            req_id
            for req_id, (seen_at, _) in self._processed_requests.items()
            if seen_at < cutoff
        ]
        for req_id in expired:
            del self._processed_requests[req_id]

    def submit_mark(
        self,
        student_id: str,
        unit_code: str,
        mark: int,
        request_id: Optional[str] = None,
        lecturer_id: str = "LEC001",
    ) -> SubmissionReceipt:
        """Validate and record a mark, deduplicating retries via `request_id`."""
        if not self._is_authorized_lecturer(lecturer_id):
            raise UnauthorizedError(
                f"Lecturer '{lecturer_id}' is not authorized to submit marks."
            )
        if not isinstance(student_id, str) or not student_id.strip():
            raise InvalidMarkError("student_id must be a non-empty string.")
        if not isinstance(unit_code, str) or not unit_code.strip():
            raise InvalidMarkError("unit_code must be a non-empty string.")
        if isinstance(mark, bool) or not isinstance(mark, int) or not (0 <= mark <= 100):
            raise InvalidMarkError(
                f"Invalid mark {mark!r}: must be an integer between 0 and 100."
            )

        sid = student_id.strip()
        unit = unit_code.strip()
        now = time.time()

        with self._lock:
            self._prune_old_requests(now)
            if request_id and request_id in self._processed_requests:
                _, cached_receipt = self._processed_requests[request_id]
                return SubmissionReceipt(
                    request_id=cached_receipt.request_id,
                    student_id=cached_receipt.student_id,
                    unit_code=cached_receipt.unit_code,
                    mark=cached_receipt.mark,
                    applied=False,
                    deduplicated=True,
                    submitted_count=cached_receipt.submitted_count,
                )

            was_published = unit in self._published_units
            self._marks[(sid, unit)] = MarkRecord(
                student_id=sid,
                unit_code=unit,
                mark=mark,
                lecturer_id=lecturer_id,
                updated_at=now,
                published=was_published,
            )
            self._submitted_count += 1
            receipt = SubmissionReceipt(
                request_id=request_id or "",
                student_id=sid,
                unit_code=unit,
                mark=mark,
                applied=True,
                deduplicated=False,
                submitted_count=self._submitted_count,
            )
            if request_id:
                self._processed_requests[request_id] = (now, receipt)
            return receipt

    def get_mark(self, student_id: str, unit_code: str) -> int:
        """Return stored integer mark for `(student_id, unit_code)`."""
        if not isinstance(student_id, str) or not student_id.strip():
            raise StudentNotFoundError("Unknown student: empty student_id.")
        if not isinstance(unit_code, str) or not unit_code.strip():
            raise StudentNotFoundError("Unknown unit: empty unit_code.")
        key = (student_id.strip(), unit_code.strip())
        with self._lock:
            record = self._marks.get(key)
            if record is None:
                raise StudentNotFoundError(
                    f"No mark found for student '{key[0]}' in unit '{key[1]}'."
                )
            return record.mark

    def mark_unit_published(self, unit_code: str) -> int:
        """Mark all existing entries in `unit_code` as published; return record count."""
        if not isinstance(unit_code, str) or not unit_code.strip():
            raise InvalidMarkError("unit_code must be a non-empty string.")
        unit = unit_code.strip()
        count = 0
        with self._lock:
            self._published_units.add(unit)
            for key, record in list(self._marks.items()):
                if key[1] == unit:
                    self._marks[key] = MarkRecord(
                        student_id=record.student_id,
                        unit_code=record.unit_code,
                        mark=record.mark,
                        lecturer_id=record.lecturer_id,
                        updated_at=record.updated_at,
                        published=True,
                    )
                    count += 1
        return count

    @property
    def submitted_count(self) -> int:
        """Return total applied mark submissions."""
        with self._lock:
            return self._submitted_count

    def list_unit_marks(self, unit_code: str) -> List[MarkRecord]:
        """Return a snapshot list of MarkRecord entries for a unit."""
        unit = unit_code.strip()
        with self._lock:
            return [rec for (_, u), rec in self._marks.items() if u == unit]
