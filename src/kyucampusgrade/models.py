"""Serializable data models, event types, and declared exceptions."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import Enum
from typing import Any, Dict

import Pyro5.api


class EventType(str, Enum):
    """Notification event categories emitted by KYUCampusGrade."""

    MARKS_PUBLISHED = "MARKS_PUBLISHED"
    MARK_UPDATED = "MARK_UPDATED"
    SUBSCRIPTION_EXPIRED = "SUBSCRIPTION_EXPIRED"


class RemoteServiceError(Exception):
    """Base error raised for service-level remote failures."""


class InvalidMarkError(ValueError):
    """Raised when a submitted mark is outside the valid [0, 100] range or malformed."""


class StudentNotFoundError(KeyError):
    """Raised when no mark exists for the requested (student_id, unit_code)."""


class UnauthorizedError(PermissionError):
    """Raised when a caller is not authorized to perform a grading operation."""


@dataclass(frozen=True)
class MarkRecord:
    """Serializable mark entry stored per student and unit."""

    student_id: str
    unit_code: str
    mark: int
    lecturer_id: str
    updated_at: float
    published: bool = False


@dataclass(frozen=True)
class SubmissionReceipt:
    """Serializable acknowledgement returned by submitMark."""

    request_id: str
    student_id: str
    unit_code: str
    mark: int
    applied: bool
    deduplicated: bool
    submitted_count: int


@dataclass(frozen=True)
class GradeEvent:
    """Serializable notification payload pushed to StudentListener callbacks."""

    event_type: str
    unit_code: str
    timestamp: float
    message: str = ""


_SERIALIZABLE_TYPES = (
    MarkRecord,
    SubmissionReceipt,
    GradeEvent,
)

_EXCEPTION_TYPES = (
    InvalidMarkError,
    StudentNotFoundError,
    UnauthorizedError,
    RemoteServiceError,
)


def _dataclass_to_dict(obj: Any) -> Dict[str, Any]:
    data = asdict(obj)
    data["__class__"] = f"{obj.__class__.__module__}.{obj.__class__.__name__}"
    return data


def _make_dataclass_from_dict(cls: Any):
    def _from_dict(classname: str, data: Dict[str, Any]) -> Any:
        fields = {k: v for k, v in data.items() if k != "__class__"}
        return cls(**fields)

    return _from_dict


def _exc_to_dict(exc: Exception) -> Dict[str, Any]:
    return {
        "__class__": f"{exc.__class__.__module__}.{exc.__class__.__name__}",
        "args": list(exc.args),
    }


def _make_exc_from_dict(cls: Any):
    def _from_dict(classname: str, data: Dict[str, Any]) -> Exception:
        return cls(*data.get("args", ()))

    return _from_dict


_SERIALIZERS_REGISTERED = False


def register_serializers() -> None:
    """Register custom serializable classes and exceptions with Pyro5/Serpent."""
    global _SERIALIZERS_REGISTERED
    if _SERIALIZERS_REGISTERED:
        return
    for cls in _SERIALIZABLE_TYPES:
        class_name = f"{cls.__module__}.{cls.__name__}"
        Pyro5.api.register_class_to_dict(cls, _dataclass_to_dict)
        Pyro5.api.register_dict_to_class(class_name, _make_dataclass_from_dict(cls))
    for exc_cls in _EXCEPTION_TYPES:
        class_name = f"{exc_cls.__module__}.{exc_cls.__name__}"
        Pyro5.api.register_class_to_dict(exc_cls, _exc_to_dict)
        Pyro5.api.register_dict_to_class(class_name, _make_exc_from_dict(exc_cls))
    _SERIALIZERS_REGISTERED = True
