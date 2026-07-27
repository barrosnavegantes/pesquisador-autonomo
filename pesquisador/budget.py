"""Rastreador de orçamento dos créditos do EXA.

Preços de referência (https://exa.ai/pricing, free tier = US$ 10/mês):
  - web_search_exa ......... US$ 7 / 1000 requisições (base, até 10 resultados)
                             + US$ 1 / 1000 por resultado acima de 10
  - web_fetch_exa .......... US$ 1 / 1000 páginas (1 página = 1 URL)

O gasto estimado é persistido em JSON para sobreviver entre execuções.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

COST_SEARCH_USD = 7.0 / 1000
COST_SEARCH_EXTRA_RESULT_USD = 1.0 / 1000
COST_FETCH_PER_PAGE_USD = 1.0 / 1000
HISTORY_LIMIT = 500

EXA_TOOLS = {"web_search_exa", "web_fetch_exa", "web_search_advanced_exa"}


class BudgetExhaustedError(RuntimeError):
    """O teto de orçamento configurado para o EXA acabou."""


def estimate_cost(tool: str, args: dict[str, Any]) -> float:
    """Estimativa conservadora do custo de uma chamada ao EXA, em USD."""
    if tool in {"web_search_exa", "web_search_advanced_exa"}:
        try:
            n = int(args.get("numResults") or args.get("num_results") or 5)
        except (ValueError, TypeError):
            n = 5
        extra = max(0, n - 10)
        return COST_SEARCH_USD + extra * COST_SEARCH_EXTRA_RESULT_USD
    if tool == "web_fetch_exa":
        urls = args.get("urls") or args.get("url") or []
        n_pages = len(urls) if isinstance(urls, list) else 1
        return max(1, n_pages) * COST_FETCH_PER_PAGE_USD
    return 0.0  # tool local: não gasta EXA


@dataclass
class ExaBudget:
    limit_usd: float
    state_file: Path
    spent_usd: float = 0.0
    searches: int = 0
    fetches: int = 0
    history: list[dict[str, Any]] = field(default_factory=list)

    # ------------------------------------------------------------------
    @classmethod
    def load(cls, limit_usd: float, state_file: Path) -> "ExaBudget":
        if state_file.exists():
            try:
                data = json.loads(state_file.read_text(encoding="utf-8"))
                return cls(
                    limit_usd=limit_usd,
                    state_file=state_file,
                    spent_usd=float(data.get("spent_usd", 0.0)),
                    searches=int(data.get("searches", 0)),
                    fetches=int(data.get("fetches", 0)),
                    history=list(data.get("history", []))[-HISTORY_LIMIT:],
                )
            except (json.JSONDecodeError, OSError, ValueError):
                pass  # estado corrompido: recomeça do zero
        return cls(limit_usd=limit_usd, state_file=state_file)

    # ------------------------------------------------------------------
    @property
    def remaining_usd(self) -> float:
        return max(0.0, self.limit_usd - self.spent_usd)

    @property
    def exhausted(self) -> bool:
        return self.remaining_usd < COST_FETCH_PER_PAGE_USD  # não paga nem 1 fetch

    def can_afford(self, tool: str, args: dict[str, Any]) -> bool:
        return estimate_cost(tool, args) <= self.remaining_usd

    def charge(self, tool: str, args: dict[str, Any]) -> float:
        """Debita o custo estimado da chamada. Levanta BudgetExhaustedError
        se o saldo estimado não for suficiente."""
        cost = estimate_cost(tool, args)
        if cost > self.remaining_usd:
            raise BudgetExhaustedError(
                f"Orçamento EXA insuficiente: chamada custaria ~US$ {cost:.4f} "
                f"mas restam ~US$ {self.remaining_usd:.4f} do teto de US$ {self.limit_usd:.2f}."
            )
        self.spent_usd += cost
        if tool in {"web_search_exa", "web_search_advanced_exa"}:
            self.searches += 1
        elif tool == "web_fetch_exa":
            self.fetches += 1
        self.history.append(
            {
                "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "tool": tool,
                "cost_usd": round(cost, 6),
                "args_resumo": str(args)[:200],
            }
        )
        self.history = self.history[-HISTORY_LIMIT:]
        self.save()
        return cost

    # ------------------------------------------------------------------
    def save(self) -> None:
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "limit_usd": self.limit_usd,
            "spent_usd": round(self.spent_usd, 6),
            "remaining_usd": round(self.remaining_usd, 6),
            "searches": self.searches,
            "fetches": self.fetches,
            "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "history": self.history,
        }
        self.state_file.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def status_line(self) -> str:
        return (
            f"EXA gasto ~US$ {self.spent_usd:.4f} / US$ {self.limit_usd:.2f} "
            f"(restam ~US$ {self.remaining_usd:.4f}) | "
            f"buscas: {self.searches} | fetches: {self.fetches}"
        )
