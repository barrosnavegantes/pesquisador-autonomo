"""Configuração do pesquisador autônomo via variáveis de ambiente (.env)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
OUTPUT_DIR = BASE_DIR / "output"


class ConfigError(RuntimeError):
    """Configuração inválida ou incompleta."""


@dataclass(frozen=True)
class Settings:
    # --- LLM local/remoto (OpenAI-compatível; padrão = Ollama) ---
    llm_api_key: str
    llm_base_url: str
    llm_model: str
    llm_max_tokens: int
    llm_temperature: float

    # --- EXA (servidor MCP remoto) ---
    exa_api_key: str
    exa_mcp_url: str

    # --- Orçamento EXA (free tier = US$ 10/mês) ---
    exa_budget_usd: float

    # --- Limites do agente ---
    max_iterations: int
    reflection_interval: int
    max_tool_result_chars: int

    # --- Ferramentas locais (controle do PC) ---
    enable_shell_tool: bool
    shell_timeout_s: int

    output_dir: Path = OUTPUT_DIR


def _get_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "sim", "on"}


def load_settings(env_file: str | os.PathLike[str] | None = None) -> Settings:
    load_dotenv(env_file or BASE_DIR / ".env")

    try:
        budget = float(os.getenv("EXA_BUDGET_USD", "10.0"))
    except ValueError as exc:
        raise ConfigError(f"EXA_BUDGET_USD inválido: {os.getenv('EXA_BUDGET_USD')!r}") from exc

    return Settings(
        llm_api_key=os.getenv("LLM_API_KEY", "").strip() or "ollama",
        llm_base_url=os.getenv("LLM_BASE_URL", "http://127.0.0.1:11434/v1").strip(),
        llm_model=os.getenv("LLM_MODEL", "qwen3.5:4b").strip(),
        llm_max_tokens=int(os.getenv("LLM_MAX_TOKENS", "8192")),
        llm_temperature=float(os.getenv("LLM_TEMPERATURE", "0.7")),
        exa_api_key=os.getenv("EXA_API_KEY", "").strip(),
        exa_mcp_url=os.getenv("EXA_MCP_URL", "https://mcp.exa.ai/mcp").strip(),
        exa_budget_usd=budget,
        max_iterations=int(os.getenv("MAX_ITERATIONS", "25")),
        reflection_interval=int(os.getenv("REFLECTION_INTERVAL", "5")),
        max_tool_result_chars=int(os.getenv("MAX_TOOL_RESULT_CHARS", "12000")),
        enable_shell_tool=_get_bool("ENABLE_SHELL_TOOL", False),
        shell_timeout_s=int(os.getenv("SHELL_TIMEOUT_S", "30")),
    )


def require_api_keys(settings: Settings) -> None:
    """Falha rápido e com mensagem clara se a configuração obrigatória faltar."""
    if not settings.llm_api_key:
        raise ConfigError(
            "LLM_API_KEY ausente no .env. Se estiver usando Ollama local, "
            "defina LLM_API_KEY=ollama (ou qualquer valor não vazio)."
        )
    if not settings.llm_base_url:
        raise ConfigError("LLM_BASE_URL ausente no .env.")
    if not settings.llm_model:
        raise ConfigError("LLM_MODEL ausente no .env.")
