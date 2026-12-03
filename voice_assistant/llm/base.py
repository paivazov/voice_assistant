"""Abstract base class for LLM client backends."""

from __future__ import annotations

import abc
from typing import Iterator


class LLMClient(abc.ABC):
    """Interface every LLM backend must satisfy."""

    @abc.abstractmethod
    def chat_stream(self, messages: list[dict]) -> Iterator[str]:
        """Stream a chat completion token by token.

        Parameters
        ----------
        messages:
            OpenAI-style message list, e.g.:
            ``[{"role": "user", "content": "Hello!"}]``

        Yields
        ------
        str
            One text token (or a small chunk of tokens) at a time.
            The caller is responsible for assembling them into sentences.
        """