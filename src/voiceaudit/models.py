"""Core data types shared by every part of the audit pipeline."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class Speaker(str, Enum):
    AGENT = "agent"
    CUSTOMER = "customer"


class Severity(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


@dataclass(frozen=True)
class Turn:
    index: int
    speaker: Speaker
    text: str
    
    event: str | None = None


@dataclass(frozen=True)
class Call:
    call_id: str
    local_hour: int  
    turns: tuple[Turn, ...]

    def __post_init__(self) -> None:
        if not self.call_id:
            raise ValueError("call_id must be non-empty")
        if not 0 <= self.local_hour <= 23:
            raise ValueError(f"local_hour out of range: {self.local_hour}")
        for expected, turn in enumerate(self.turns):
            if turn.index != expected:
                raise ValueError(
                    f"turn indices must be contiguous from 0; "
                    f"expected {expected}, got {turn.index}"
                )

    def to_dict(self) -> dict:
        return {
            "call_id": self.call_id,
            "local_hour": self.local_hour,
            "turns": [
                {
                    "index": t.index,
                    "speaker": t.speaker.value,
                    "text": t.text,
                    "event": t.event,
                }
                for t in self.turns
            ],
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Call":
        turns = tuple(
            Turn(
                index=t["index"],
                speaker=Speaker(t["speaker"]),
                text=t["text"],
                event=t.get("event"),
            )
            for t in d["turns"]
        )
        return cls(call_id=d["call_id"], local_hour=d["local_hour"], turns=turns)


@dataclass(frozen=True)
class Violation:
    rule_id: str
    call_id: str
    turn_index: int | None 
    severity: Severity
    evidence: str
    tier: int  

@dataclass(frozen=True)
class Verdict:
    call_id: str
    violations: tuple[Violation, ...] = ()

    @property
    def passed(self) -> bool:
        return not self.violations