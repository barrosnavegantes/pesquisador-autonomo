#!/usr/bin/env python3
"""Pesquisador Autônomo — ACA: Noções de Documentação e Arquivo.

Fluxo:
  1. Lê o arquivo analise-documentacao-arquivo-aca.md como contexto base
  2. Usa o modelo Ornith via Ollama para pesquisar o tema no EXA
  3. Pesquisa até os créditos do EXA esgotarem
  4. Gera automaticamente 15 slides JPG didáticos do tema

Uso:
    python run_aca.py
    python run_aca.py --budget 5.0
    python run_aca.py --mock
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

BASE_DIR = Path(__file__).resolve().parent
ANALISE_FILE = Path(
    os.getenv("ACA_ANALISE_FILE", str(BASE_DIR.parent.parent.parent / "analise-documentacao-arquivo-aca.md"))
)


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="pesquisador-aca",
        description="Pesquisador autônomo ACA: pesquisa EXA + Ollama + geração de JPGs didáticos.",
    )
    p.add_argument(
        "--query",
        help="Query de pesquisa adicional (opcional — o contexto do arquivo ACA é incluído automaticamente).",
    )
    p.add_argument(
        "--mock",
        action="store_true",
        help="Roda o loop inteiro com LLM e EXA falsos (nao usa APIs nem creditos).",
    )
    p.add_argument("--budget", type=float, metavar="USD", help="Sobrescreve EXA_BUDGET_USD.")
    p.add_argument("--max-iterations", type=int, metavar="N", help="Sobrescreve MAX_ITERATIONS.")
    p.add_argument("--model", help="Sobrescreve LLM_MODEL.")
    return p.parse_args()


def load_analise_context() -> str:
    """Lê o arquivo de análise ACA e retorna como contexto."""
    if ANALISE_FILE.exists():
        return ANALISE_FILE.read_text(encoding="utf-8")
    # Tenta caminho alternativo (se run_aca.py estiver na raiz do projeto)
    alt_path = BASE_DIR / "analise-documentacao-arquivo-aca.md"
    if alt_path.exists():
        return alt_path.read_text(encoding="utf-8")
    print(f"AVISO: Arquivo de análise não encontrado em {ANALISE_FILE}", file=sys.stderr)
    return ""


async def amain() -> int:
    args = parse_args()

    analise_context = load_analise_context()

    base_query = (
        "Noções de Documentação e Arquivo para o concurso de Agente Censitário Administrativo (ACA). "
        "Pesquise conceitos, fluxo documental, organização e arquivamento, ciclo documental, "
        "conservação e segurança, documentos digitais, e legislação arquivística relevante. "
        "Foque em conteúdo prático para provas de concurso público."
    )

    if args.query:
        query = f"{base_query}\n\nFoco adicional: {args.query}"
    else:
        query = base_query

    if analise_context:
        query = (
            f"CONTEXTO DO EDITAL (Análise ACA — Noções de Documentação e Arquivo):\n"
            f"---\n{analise_context}\n---\n\n"
            f"QUERY DE PESQUISA:\n{query}"
        )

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

    # Habilita shell para execução do script de JPGs
    if not settings.enable_shell_tool:
        logging.getLogger("run_aca").warning(
            "ENABLE_SHELL_TOOL=false no .env, mas o run_aca.py o ativou "
            "para gerar os JPGs via shell. Defina como true se quiser suprimir este aviso."
        )
        settings = dataclasses.replace(settings, enable_shell_tool=True)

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

    print("=" * 60)
    print("PESQUISADOR AUTÔNOMO — ACA")
    print(f"Modelo: {settings.llm_model}")
    print(f"Orçamento EXA: US$ {settings.exa_budget_usd:.2f}")
    print(f"Max iterações: {settings.max_iterations}")
    print(f"Shell tool: {'HABILITADA' if settings.enable_shell_tool else 'desabilitada'}")
    print("=" * 60)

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
    print(f"Pesquisa encerrada. Relatório: {report}")
    print(f"{budget.status_line()}")

    # Verifica se os JPGs foram gerados
    jpg_files = list(OUTPUT_DIR.glob("slide_*.jpg"))
    if jpg_files:
        print(f"\nSlides JPG gerados ({len(jpg_files)}):")
        for f in sorted(jpg_files):
            print(f"  - {f.name}")

    script_files = list(OUTPUT_DIR.glob("gerar_slides*.py"))
    if script_files:
        print(f"\nScript(s) de geração:")
        for f in script_files:
            print(f"  - {f}")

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
