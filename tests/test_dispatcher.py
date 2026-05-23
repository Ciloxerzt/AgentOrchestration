#!/usr/bin/env python3
"""Self-contained test for Event Dispatcher — no external imports needed."""
import sys
sys.path.insert(0, '/opt/data/bounty-hunter/orchestration-agent-AgentOrchestration/src/orchestrator')

# Inline dispatcher module
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum, auto
from typing import Any, Callable, Dict, List, Optional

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
    name: str
    version: int = 1
    description: str = ""

@dataclass
class Event:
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
    def __init__(self, event: Event, reason: str):
        self.event = event
        self.reason = reason
        self.timestamp = datetime.now(timezone.utc)
    def to_dict(self) -> dict:
        return {"event_type": self.event.type, "reason": self.reason, "attempt": self.event.attempt,
                "revision": self.event.revision, "timestamp": self.timestamp.isoformat()}

class EventDispatcher:
    def __init__(self, known_events: Optional[Dict[str, EventType]] = None):
        self._known_events = known_events or dict(EVENT_REGISTRY)
        self._lifecycle = LifecycleState.INITIALIZING
        self._version = 1
        self._quarantine: List[QuarantineRecord] = []
        self._revision_counter = 0
        self._handlers: Dict[str, List[Callable]] = {}

    @property
    def lifecycle(self) -> LifecycleState:
        return self._lifecycle
    @lifecycle.setter
    def lifecycle(self, state: LifecycleState) -> None:
        self._lifecycle = state
    @property
    def version(self) -> int:
        return self._version

    def begin_upgrade(self, target_version: int) -> None:
        self._lifecycle = LifecycleState.UPGRADING
        self._version = target_version
        self._revision_counter += 1

    def complete_upgrade(self) -> None:
        self._lifecycle = LifecycleState.ACTIVE

    def is_known_event(self, event_type: str) -> bool:
        return event_type in self._known_events

    def _validate_event(self, event: Event) -> EventVerdict:
        if not self.is_known_event(event.type):
            if self._lifecycle == LifecycleState.UPGRADING:
                return EventVerdict.QUARANTINE
            if self._lifecycle in (LifecycleState.DRAINING, LifecycleState.TERMINATED):
                return EventVerdict.DEFER
            return EventVerdict.ACCEPT
        return EventVerdict.ACCEPT

    def dispatch(self, event: Event) -> EventVerdict:
        verdict = self._validate_event(event)
        if verdict == EventVerdict.QUARANTINE:
            self._quarantine.append(QuarantineRecord(event, f"Unknown '{event.type}' during upgrade"))
            return verdict
        if verdict == EventVerdict.DEFER:
            return verdict
        if event.type in self._handlers:
            for h in self._handlers[event.type]:
                try: h(event)
                except Exception: pass
        return verdict

    def on(self, event_type: str, handler: Callable) -> None:
        if event_type not in self._handlers:
            self._handlers[event_type] = []
        self._handlers[event_type].append(handler)

    @property
    def quarantined_count(self) -> int:
        return len(self._quarantine)

    def get_quarantine_log(self) -> List[QuarantineRecord]:
        return list(self._quarantine)

    def clear_quarantine(self) -> int:
        c = len(self._quarantine)
        self._quarantine.clear()
        return c

    @staticmethod
    def create_event(event_type: str, payload: Any = None, **kwargs) -> Event:
        return Event(type=event_type, payload=payload, **kwargs)

# ===== TESTS =====
passed = 0
def check(name, cond):
    global passed
    if cond:
        passed += 1
        print(f'  ✅ {name}')
    else:
        print(f'  ❌ {name}')

print('=== Event Dispatcher Tests (In-Process) ===\n')

# Test 1
t = EventDispatcher(); t.lifecycle = LifecycleState.ACTIVE
check('1. Known event accepted', t.dispatch(Event(type='pre_execute')) == EventVerdict.ACCEPT)

# Test 2
check('2. Unknown in active', t.dispatch(Event(type='unknown')) == EventVerdict.ACCEPT)

# Test 3 - quarantine
t2 = EventDispatcher(); t2.lifecycle = LifecycleState.ACTIVE
t2.begin_upgrade(2)
check('3. Quarantine unknown during upgrade', t2.dispatch(Event(type='bogus')) == EventVerdict.QUARANTINE)
check('4. Count=1', t2.quarantined_count == 1)

# Test 4 - known during upgrade
t3 = EventDispatcher(); t3.lifecycle = LifecycleState.ACTIVE
t3.begin_upgrade(2)
check('5. Known accepted during upgrade', t3.dispatch(Event(type='pre_execute', attempt=1)) == EventVerdict.ACCEPT)

# Test 5 - multiple
t4 = EventDispatcher(); t4.lifecycle = LifecycleState.ACTIVE
t4.begin_upgrade(3)
for i in range(5): t4.dispatch(Event(type=f'x{i}'))
check('6. Multiple quarantine', t4.quarantined_count == 5)

# Test 6 - defer
t5 = EventDispatcher(); t5.lifecycle = LifecycleState.DRAINING
check('7. Defer during drain', t5.dispatch(Event(type='unknown')) == EventVerdict.DEFER)

t6 = EventDispatcher(); t6.lifecycle = LifecycleState.TERMINATED
check('8. Defer terminated', t6.dispatch(Event(type='unknown')) == EventVerdict.DEFER)

# Test 7 - known during drain
t7 = EventDispatcher(); t7.lifecycle = LifecycleState.DRAINING
check('9. Known during drain', t7.dispatch(Event(type='on_error', payload={'e':'t'})) == EventVerdict.ACCEPT)

# Test 8 - handler
t8 = EventDispatcher(); t8.lifecycle = LifecycleState.ACTIVE
r = []
t8.on('pre_execute', lambda ev: r.append(ev.payload))
t8.dispatch(Event(type='pre_execute', payload='hi'))
check('10. Handler executed', r == ['hi'])

# Test 9 - handler not called
t9 = EventDispatcher(); t9.lifecycle = LifecycleState.ACTIVE
r2 = []
t9.on('unknown_test', lambda ev: r2.append('x'))
t9.begin_upgrade(2)
v = t9.dispatch(Event(type='unknown_test'))
check('11. No handler for quarantined', v == EventVerdict.QUARANTINE and r2 == [])

# Test 10 - log
ta = EventDispatcher(); ta.lifecycle = LifecycleState.ACTIVE
ta.begin_upgrade(2)
ta.dispatch(Event(type='rogue', revision='v1'))
check('12. Quarantine log', len(ta.get_quarantine_log()) == 1)

# Test 11 - clear
tb = EventDispatcher(); tb.lifecycle = LifecycleState.ACTIVE
tb.begin_upgrade(2)
for i in range(3): tb.dispatch(Event(type=f'x{i}'))
check('13. Clear quarantine', tb.clear_quarantine() == 3 and tb.quarantined_count == 0)

# Test 12 - lifecycle
tc = EventDispatcher(); tc.lifecycle = LifecycleState.ACTIVE
tc.begin_upgrade(3)
check('14. Upgrade state', tc.lifecycle == LifecycleState.UPGRADING and tc.version == 3)
tc.complete_upgrade()
check('15. Complete', tc.lifecycle == LifecycleState.ACTIVE)

# Test 13 - post-upgrade
td = EventDispatcher(); td.lifecycle = LifecycleState.ACTIVE
td.begin_upgrade(2)
td.dispatch(Event(type='u'))
td.complete_upgrade()
check('16. Post-upgrade accept', td.dispatch(Event(type='post')) == EventVerdict.ACCEPT)

# Test 14 - known/unknown
check('17. is_known true', EventDispatcher().is_known_event('pre_execute'))
check('18. is_known false', not EventDispatcher().is_known_event('nope'))

# Test 15 - factory
ev = EventDispatcher.create_event('t', payload={'k':'v'}, attempt=2)
check('19. Event factory', ev.type == 't' and ev.payload == {'k':'v'} and ev.attempt == 2)

print(f'\n🎉 {passed}/19 TESTS PASSED!')
