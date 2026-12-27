"""Pick a provider by name."""

from collections.abc import Callable

from linewatch.agent.claude import ClaudeProvider
from linewatch.agent.mock import MockProvider
from linewatch.agent.provider import Provider


def provider_factory(name: str) -> Callable[[], Provider]:
    providers: dict[str, Callable[[], Provider]] = {
        "mock": MockProvider,
        "anthropic": ClaudeProvider,
    }
    return providers[name]
