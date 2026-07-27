"""Modo de teste (--mock): LLM e EXA falsos, sem gastar API nenhuma.

O FakeLLM segue um roteiro fixo baseado na quantidade de resultados de tools
já presentes na conversa: busca -> fetch -> nota -> relatório -> finish.
Serve para validar o loop, o orçamento e a escrita de arquivos de ponta a ponta.
"""
from __future__ import annotations

import json
from typing import Any

from .llm_client import LLMReply, ToolCallRequest

_FAKE_EXA_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "web_search_exa",
            "description": "[MOCK] Search the web for any topic.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search query."},
                    "numResults": {"type": "number", "description": "Nº de resultados."},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "web_fetch_exa",
            "description": "[MOCK] Read a webpage's full content as clean markdown.",
            "parameters": {
                "type": "object",
                "properties": {
                    "urls": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "URLs para ler.",
                    },
                    "maxCharacters": {"type": "number"},
                },
                "required": ["urls"],
            },
        },
    },
]


class FakeExa:
    """Simula o ExaMCPClient (mesma interface usada pelo agente)."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.tools_schema: list[dict[str, Any]] = [
            {"name": t["function"]["name"], "description": t["function"]["description"], "input_schema": t["function"]["parameters"]}
            for t in _FAKE_EXA_TOOLS
        ]

    async def __aenter__(self) -> "FakeExa":
        return self

    async def __aexit__(self, *exc_info: Any) -> None:
        return None

    def openai_tools(self) -> list[dict[str, Any]]:
        return _FAKE_EXA_TOOLS

    async def call(self, name: str, arguments: dict[str, Any]) -> str:
        self.calls.append((name, arguments))
        if name == "web_search_exa":
            return (
                f"# Resultados simulados para: {arguments.get('query', '')}\n\n"
                "1. **Estudo de exemplo sobre o tema** — https://exemplo.com/artigo-a\n"
                "   Resumo simulado do primeiro resultado.\n"
                "2. **Análise aprofundada (simulada)** — https://exemplo.com/artigo-b\n"
                "   Resumo simulado do segundo resultado.\n"
                "3. **Fonte oficial fictícia** — https://exemplo.com/fonte-c\n"
                "   Resumo simulado do terceiro resultado."
            )
        if name == "web_fetch_exa":
            urls = arguments.get("urls") or []
            return "\n".join(
                f"## Conteúdo simulado de {u}\nTexto fictício da página {u}.\n" for u in urls
            )
        return f"[MOCK] tool desconhecida: {name}"


class FakeLLM:
    """Roteirista: decide a próxima tool conforme o nº de tool results na conversa."""

    def __init__(self) -> None:
        self._counter = 0

    def _tc(self, name: str, args: dict[str, Any]) -> ToolCallRequest:
        self._counter += 1
        return ToolCallRequest(
            id=f"call_mock_{self._counter}",
            name=name,
            arguments_json=json.dumps(args, ensure_ascii=False),
        )

    @staticmethod
    def _query(messages: list[dict[str, Any]]) -> str:
        if len(messages) > 1 and isinstance(messages[1].get("content"), str):
            primeira = messages[1]["content"]
            if "QUERY DE PESQUISA:" in primeira:
                return primeira.split("QUERY DE PESQUISA:", 1)[1].split("\n", 1)[0].strip()
        return "tema de teste"


    async def chat(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None
    ) -> LLMReply:
        n_results = sum(1 for m in messages if m.get("role") == "tool")
        query = self._query(messages)

        has_jpg_tool = tools is not None and any(
            t.get("function", {}).get("name") == "generate_jpg_script" for t in tools
        )

        if n_results == 0:
            return LLMReply(
                content=f"Reflexão inicial: preciso mapear o terreno sobre '{query}'. "
                        "Vou começar com uma busca ampla.",
                tool_calls=[self._tc("web_search_exa", {"query": query, "numResults": 3})],
            )
        if n_results == 1:
            return LLMReply(
                content="A busca retornou 3 fontes. Vou ler as duas mais promissoras.",
                tool_calls=[
                    self._tc(
                        "web_fetch_exa",
                        {"urls": ["https://exemplo.com/artigo-a", "https://exemplo.com/artigo-b"]},
                    )
                ],
            )
        if n_results == 2:
            return LLMReply(
                content="Li as páginas. Achado principal registrado a seguir.",
                tool_calls=[
                    self._tc(
                        "save_note",
                        {
                            "title": "Achado simulado",
                            "content": "Fato fictício extraído das páginas. "
                                       "Fonte: https://exemplo.com/artigo-a",
                        },
                    )
                ],
            )
        if n_results == 3:
            return LLMReply(
                content="Tenho material suficiente. Escrevendo o relatório final.",
                tool_calls=[
                    self._tc(
                        "write_report",
                        {
                            "filename": "relatorio_mock.md",
                            "markdown": (
                                f"# Relatório (MOCK) — {query}\n\n"
                                "Este relatório foi gerado em modo de teste, sem APIs reais.\n\n"
                                "## Achados\n\n- Fato simulado (fonte: https://exemplo.com/artigo-a)\n\n"
                                "## Conclusão\n\nO loop agentico funcionou de ponta a ponta."
                            ),
                        },
                    )
                ],
            )
        if n_results == 4 and has_jpg_tool:
            return LLMReply(
                content="Relatório gravado. Agora vou gerar os slides JPG didáticos.",
                tool_calls=[
                    self._tc(
                        "generate_jpg_script",
                        {
                            "topic": query,
                            "slides": [
                                {"title": "Slide Mock 1", "content": "Conteúdo simulado.", "highlight": "Destaque simulado."}
                            ],
                        },
                    )
                ],
            )
        return LLMReply(
            content="Relatório gravado. Encerrando a pesquisa.",
            tool_calls=[
                self._tc(
                    "finish_research",
                    {"summary": "Pesquisa simulada concluída: loop, orçamento e "
                                "ferramentas locais validados."},
                )
            ],
        )
