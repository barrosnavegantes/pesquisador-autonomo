#!/usr/bin/env python3
"""Ponto de entrada do pesquisador autonomo.

Uso real:
    python run.py "sua query de pesquisa"

Modo de teste (sem gastar API nenhuma):
    python run.py --mock "query de teste"
"""
from __future__ import annotations

import argparse
import asyncio
import dataclasses
import logging
import sys
from pathlib import Path

from pesquisador.agente import ResearchAgent
from pesquisador.budget import ExaBudget
from pesquisador.config import OUTPUT_DIR, ConfigError, load_settings, require_api_keys


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="pesquisador",
        description="Pesquisador autonomo: EXA (via MCP) + Ollama local.",
    )
    p.add_argument("query", nargs="?", help="Pergunta/tema da pesquisa")
    p.add_argument(
        "--mock",
        action="store_true",
        help="Roda o loop inteiro com LLM e EXA falsos (nao usa APIs nem creditos).",
    )
    p.add_argument("--budget", type=float, metavar="USD", help="Sobrescreve EXA_BUDGET_USD.")
    p.add_argument("--max-iterations", type=int, metavar="N", help="Sobrescreve MAX_ITERATIONS.")
    p.add_argument("--model", help="Sobrescreve LLM_MODEL (ex.: qwen3.5:4b).")
    return p.parse_args()


async def amain() -> int:
    args = parse_args()
    query = (args.query or "").strip() or input("Digite a query de pesquisa: ").strip()
    if not query:
        print("Query vazia. Abortando.", file=sys.stderr)
        return 2

    try:
        settings = load_settings()
    except ConfigError as exc:
        print(f"Erro de configuracao: {exc}", file=sys.stderr)
        return 2

    overrides: dict = {}
    if args.budget is not None:
        overrides["exa_budget_usd"] = args.budget
    if args.max_iterations is not None:
        overrides["max_iterations"] = args.max_iterations
    if args.model:
        overrides["llm_model"] = args.model
    if overrides:
        settings = dataclasses.replace(settings, **overrides)

    # No modo mock o orcamento vai para um arquivo separado, para nao
    # misturar gasto simulado com o gasto real dos creditos.
    state_file = OUTPUT_DIR / ("exa_budget_mock.json" if args.mock else "exa_budget.json")
    budget = ExaBudget.load(settings.exa_budget_usd, state_file)

    if args.mock:
        from pesquisador.mock import FakeExa, FakeLLM

        llm, exa = FakeLLM(), FakeExa()
        print("Modo mock: nenhuma API real sera chamada.")
    else:
        try:
            require_api_keys(settings)
        except ConfigError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        if not settings.exa_api_key:
            print(
                "EXA_API_KEY vazia: usando o plano free anonimo do MCP do EXA "
                "(rate limit apertado). Para producao, gere a chave em "
                "https://dashboard.exa.ai/api-keys"
            )
        from pesquisador.exa_mcp_client import ExaMCPClient
        from pesquisador.llm_client import OpenAICompatLLM

        llm = OpenAICompatLLM(
            api_key=settings.llm_api_key,
            base_url=settings.llm_base_url,
            model=settings.llm_model,
            max_tokens=settings.llm_max_tokens,
            temperature=settings.llm_temperature,
        )
        exa = ExaMCPClient(url=settings.exa_mcp_url, api_key=settings.exa_api_key)

    try:
        async with exa:
            if not args.mock:
                nomes = [t["name"] for t in exa.tools_schema]
                print(f"Conectado ao MCP do EXA. Tools disponiveis: {nomes}")
            agent = ResearchAgent(settings=settings, llm=llm, exa=exa, budget=budget)
            report: Path = await agent.run(query)
    except Exception as exc:
        print(f"\nFalha durante a execucao: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

    print("\n" + "=" * 60)
    print(f"Pesquisa encerrada. Relatorio: {report}")
    print(f"{budget.status_line()}")
    print("=" * 60)
    return 0


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(message)s",
        datefmt="%H:%M:%S",
    )
    try:
        raise SystemExit(asyncio.run(amain()))
    except KeyboardInterrupt:
        print("\nInterrompido pelo usuario.")
        raise SystemExit(130)


if __name__ == "__main__":
    main()
