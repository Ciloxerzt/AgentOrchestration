"""Event Dispatcher — Quarantine unknown event types during rolling version upgrades."""

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum, auto
from typing import Any, Callable, Dict, List, Optional, Set

logger = logging.getLogger(__name__)


class LifecycleState(Enum):
    INITIALIZING = auto()
    ACTIVE = auto()
    UPGRADING = auto()
    DRAINING = auto()
    TERMINATED = auto()


class EventVerdict(Enum):
    ACCEPT = "accept"
    QUARANTINE = "quarantine"
    DEFER = "defer"


@dataclass
class EventType:
    """Registered event type with version tracking."""

    name: str
    version: int = 1
    description: str = ""


@dataclass
class Event:
    """Event envelope with lifecycle metadata."""

    type: str
    payload: Any = None
    attempt: int = 1
    revision: str = ""
    timestamp: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    source_version: str = ""


EVENT_REGISTRY: Dict[str, EventType] = {
    "pre_execute": EventType("pre_execute", 1, "Fired before task execution"),
    "post_execute": EventType("post_execute", 1, "Fired after task execution"),
    "on_error": EventType("on_error", 1, "Fired on task execution error"),
    "on_complete": EventType("on_complete", 1, "Fired on task completion"),
}


class QuarantineRecord:
    """Record of a quarantined event for audit."""

    def __init__(self, event: Event, reason: str):
        self.event = event
        self.reason = reason
        self.timestamp = datetime.now(timezone.utc)

    def to_dict(self) -> dict:
        return {
            "event_type": self.event.type,
            "reason": self.reason,
            "attempt": self.event.attempt,
            "revision": self.event.revision,
            "timestamp": self.timestamp.isoformat(),
        }


class EventDispatcher:
    """Event dispatcher with rolling version upgrade guards.

    During rolling upgrades, unknown or policy-violating event types
    are quarantined rather than accepted, preserving workflow state integrity.
    """

    def __init__(self, known_events: Optional[Dict[str, EventType]] = None):
        self._known_events = known_events or dict(EVENT_REGISTRY)
        self._lifecycle = LifecycleState.INITIALIZING
        self._version = 1
        self._quarantine: List[QuarantineRecord] = []
        self._revision_counter = 0
        self._handlers: Dict[str, List[Callable]] = {}

    # ---- Lifecycle Management ----

    @property
    def lifecycle(self) -> LifecycleState:
        return self._lifecycle

    @lifecycle.setter
    def lifecycle(self, state: LifecycleState) -> None:
        logger.info(f"Event dispatcher lifecycle: {self._lifecycle.name} -> {state.name}")
        self._lifecycle = state

    @property
    def version(self) -> int:
        return self._version

    def begin_upgrade(self, target_version: int) -> None:
        """Begin rolling version upgrade."""
        self._lifecycle = LifecycleState.UPGRADING
        self._version = target_version
        self._revision_counter += 1
        logger.info(f"Rolling upgrade begun: v{self._version} (revision {self._revision_counter})")

    def complete_upgrade(self) -> None:
        """Complete rolling version upgrade and return to active."""
        self._lifecycle = LifecycleState.ACTIVE
        logger.info("Rolling upgrade complete, dispatcher active")

    # ---- Event Validation ----

    def is_known_event(self, event_type: str) -> bool:
        return event_type in self._known_events

    def _validate_event(self, event: Event) -> EventVerdict:
        """Validate an event against current lifecycle and known types.

        Returns ACCEPT, QUARANTINE, or DEFER.
        """
        if not self.is_known_event(event.type):
            if self._lifecycle == LifecycleState.UPGRADING:
                logger.warning(
                    f"Unknown event type '{event.type}' quarantined "
                    f"during rolling upgrade (attempt {event.attempt})"
                )
                return EventVerdict.QUARANTINE

            if self._lifecycle in (LifecycleState.DRAINING, LifecycleState.TERMINATED):
                logger.info(
                    f"Unknown event type '{event.type}' deferred "
                    f"during {self._lifecycle.name}"
                )
                return EventVerdict.DEFER

            logger.info(f"Unknown event type '{event.type}' accepted in active state")
            return EventVerdict.ACCEPT

        known = self._known_events[event.type]

        # Check version compatibility during upgrades
        if self._lifecycle == LifecycleState.UPGRADING and event.attempt < 1:
            logger.warning(
                f"Event '{event.type}' (attempt {event.attempt}) "
                f"has invalid attempt count during upgrade"
            )
            return EventVerdict.QUARANTINE

        return EventVerdict.ACCEPT

    # ---- Dispatch ----

    def dispatch(self, event: Event) -> EventVerdict:
        """Dispatch an event through lifecycle validation and handlers.

        Returns the verdict: ACCEPT, QUARANTINE, or DEFER.
        """
        verdict = self._validate_event(event)

        if verdict == EventVerdict.QUARANTINE:
            record = QuarantineRecord(
                event,
                f"Unknown type '{event.type}' during rolling upgrade (revision {self._revision_counter})",
            )
            self._quarantine.append(record)
            logger.warning(f"Event quarantined: {event.type} (revision {event.revision})")
            return verdict

        if verdict == EventVerdict.DEFER:
            logger.info(f"Event deferred: {event.type} (lifecycle={self._lifecycle.name})")
            return verdict

        # ACCEPT — run handlers
        if event.type in self._handlers:
            for handler in self._handlers[event.type]:
                try:
                    handler(event)
                except Exception as e:
                    logger.error(f"Handler failed for {event.type}: {e}")

        return verdict

    # ---- Handler Registration ----

    def on(self, event_type: str, handler: Callable) -> None:
        """Register a handler for an event type."""
        if event_type not in self._handlers:
            self._handlers[event_type] = []
        self._handlers[event_type].append(handler)

    # ---- Quarantine Reports ----

    @property
    def quarantined_count(self) -> int:
        return len(self._quarantine)

    def get_quarantine_log(self) -> List[QuarantineRecord]:
        return list(self._quarantine)

    def clear_quarantine(self) -> int:
        count = len(self._quarantine)
        self._quarantine.clear()
        return count

    def quarantine_report(self) -> List[dict]:
        return [q.to_dict() for q in self._quarantine]

    # ---- Event Factory ----

    @staticmethod
    def create_event(event_type: str, payload: Any = None, **kwargs) -> Event:
        return Event(type=event_type, payload=payload, **kwargs)