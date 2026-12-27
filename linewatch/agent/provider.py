"""What the runner needs from a model. The mock and Claude both implement this."""

from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_schema: dict[str, Any]
    strict: bool = False


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class ToolAnswer:
    call: ToolCall
    content: dict[str, Any]
    is_error: bool = False


@dataclass
class Turn:
    """One reply from the model: the tools it wants to call, and what the reply cost."""

    calls: list[ToolCall] = field(default_factory=list)
    cost_usd: float = 0.0
    stopped: str = ""  # why the model cannot go on, if it cannot


class Provider(Protocol):
    """Holds the conversation for one ticket."""

    name: str
    model: str

    async def start(self, first_message: dict[str, Any], tools: list[ToolSpec]) -> Turn: ...

    async def reply(self, answers: list[ToolAnswer]) -> Turn: ...
