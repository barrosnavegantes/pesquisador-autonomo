"""Cliente MCP para o servidor remoto do EXA (https://mcp.exa.ai/mcp).

Conecta via transporte Streamable HTTP, lista as tools disponíveis
(web_search_exa, web_fetch_exa por padrão) e expõe os schemas no formato
de tools da API OpenAI, para o LLM poder chamá-las.
"""
from __future__ import annotations

from contextlib import AsyncExitStack
from typing import Any

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client


class ExaCreditsExhaustedError(RuntimeError):
    """O EXA respondeu erro de rate limit/créditos (429/402) — free tier acabou."""


class ExaConnectionError(RuntimeError):
    """Falha ao conectar/inicializar a sessão MCP do EXA."""


def _looks_like_credits_error(text: str) -> bool:
    low = text.lower()
    return any(
        s in low
        for s in (
            "429",
            "402",
            "rate limit",
            "too many requests",
            "insufficient",
            "credits",
            "quota",
            "payment required",
        )
    )


class ExaMCPClient:
    def __init__(self, url: str = "https://mcp.exa.ai/mcp", api_key: str = "") -> None:
        self._url = url
        self._headers = {"x-api-key": api_key} if api_key else {}
        self._stack = AsyncExitStack()
        self._session: ClientSession | None = None
        self.tools_schema: list[dict[str, Any]] = []

    # ------------------------------------------------------------------
    async def __aenter__(self) -> "ExaMCPClient":
        try:
            read, write, _ = await self._stack.enter_async_context(
                streamablehttp_client(self._url, headers=self._headers)
            )
            self._session = await self._stack.enter_async_context(ClientSession(read, write))
            await self._session.initialize()
            result = await self._session.list_tools()
            self.tools_schema = [
                {
                    "name": t.name,
                    "description": t.description or "",
                    "input_schema": t.inputSchema or {"type": "object", "properties": {}},
                }
                for t in result.tools
            ]
        except Exception as exc:  # transporte/http/auth
            await self._stack.aclose()
            raise ExaConnectionError(
                f"Não foi possível conectar ao MCP do EXA em {self._url}: {exc}"
            ) from exc
        return self

    async def __aexit__(self, *exc_info: Any) -> None:
        await self._stack.aclose()

    # ------------------------------------------------------------------
    def openai_tools(self) -> list[dict[str, Any]]:
        """Converte os schemas MCP para o formato 'tools' da API OpenAI."""
        return [
            {
                "type": "function",
                "function": {
                    "name": t["name"],
                    "description": t["description"],
                    "parameters": t["input_schema"],
                },
            }
            for t in self.tools_schema
        ]

    async def call(self, name: str, arguments: dict[str, Any]) -> str:
        """Executa uma tool no servidor MCP do EXA e devolve o texto."""
        assert self._session is not None, "Cliente MCP não inicializado (use 'async with')."
        result = await self._session.call_tool(name, arguments)
        text = "\n".join(
            getattr(block, "text", "") for block in (result.content or [])
        ).strip()
        if result.isError:
            if _looks_like_credits_error(text):
                raise ExaCreditsExhaustedError(text)
            raise RuntimeError(f"EXA MCP retornou erro na tool {name}: {text}")
        return text or "(resposta vazia do EXA)"
