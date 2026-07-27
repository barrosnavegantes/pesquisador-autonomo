"""Cliente LLM OpenAI-compatível + tipos neutros.

O agente trabalha com LLMReply/ToolCallRequest (tipos neutros deste módulo),
então qualquer endpoint OpenAI-compatível — como o Ollama local — pode ser
plugado sem mudar o loop.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from openai import AsyncOpenAI


@dataclass
class ToolCallRequest:
    """Uma chamada de ferramenta pedida pelo LLM."""

    id: str
    name: str
    arguments_json: str  # JSON em string, como vem da API (o agente faz o parse)


@dataclass
class LLMReply:
    """Resposta normalizada do LLM."""

    content: str | None = None
    tool_calls: list[ToolCallRequest] = field(default_factory=list)


class LLMClient(Protocol):
    async def chat(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None
    ) -> LLMReply: ...


class OpenAICompatLLM:
    """Cliente para endpoints OpenAI-compatíveis (padrão: Ollama local)."""

    def __init__(
        self,
        api_key: str = "ollama",
        model: str = "qwen3.5:4b",
        base_url: str = "http://127.0.0.1:11434/v1",
        max_tokens: int = 8192,
        temperature: float = 0.7,
    ) -> None:
        self._client = AsyncOpenAI(api_key=api_key, base_url=base_url)
        self.model = model
        self.max_tokens = max_tokens
        self.temperature = temperature

    async def chat(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None
    ) -> LLMReply:
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "max_tokens": self.max_tokens,
            "temperature": self.temperature,
        }
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"

        resp = await self._client.chat.completions.create(**kwargs)
        msg = resp.choices[0].message

        content = msg.content or getattr(msg, "reasoning_content", None)

        tool_calls = [
            ToolCallRequest(id=tc.id, name=tc.function.name, arguments_json=tc.function.arguments)
            for tc in (msg.tool_calls or [])
        ]
        return LLMReply(content=content, tool_calls=tool_calls)
