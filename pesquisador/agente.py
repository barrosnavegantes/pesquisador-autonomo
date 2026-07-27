"""Loop principal do pesquisador autônomo.

Fluxo:
  Query -> PLANEJA -> web_search_exa -> web_fetch_exa -> REFLETE -> decide ->
  repete ... até chamar finish_research, estourar o orçamento do EXA
  (estimativa local ou erro 429/402 do servidor) ou bater o teto de iterações.

Ao final sempre existe um relatório em output/ — escrito pelo modelo via
write_report, ou um relatório de fallback montado das notas coletadas.
"""
from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any

from .budget import EXA_TOOLS, BudgetExhaustedError, ExaBudget
from .config import Settings
from .exa_mcp_client import ExaCreditsExhaustedError
from .llm_client import LLMClient, LLMReply
from .tools_local import LocalContext, execute_local_tool, local_tool_schemas

log = logging.getLogger("pesquisador")

# Auto-compactação: quando o contexto total em chars passar disso, resume as msgs antigas
COMPACT_THRESHOLD_CHARS = 8000   # ~2k tokens — agressivo para modelo 35B com contexto limitado
COMPACT_KEEP_RECENT = 2          # mantém as últimas N mensagens intactas

SYSTEM_PROMPT = """Você é um PESQUISADOR AUTÔNOMO especializado em conteúdo para concursos públicos.

VOCÊ DEVE CHAMAR UMA TOOL EM CADA RESPOSTA. Nunca responda apenas com texto — sempre inclua uma chamada de tool.

Ciclo de operação:
  1. web_search_exa — busca fontes sobre o tema com queries DIFERENTES a cada iteração
  2. web_fetch_exa — lê as páginas mais promissoras para extrair informações detalhadas
  3. save_note — registra TUDO que encontrar (conceitos, definições, exemplos, legislação, fórmulas)
  4. VOLTE AO PASSO 1 — sempre busque com termos e variações NOVAS
  5. SÓ quando os créditos do EXA acabarem (erro 429/402 ou mensagem de orçamento esgotado): gere o script de JPGs

Antes de cada tool call escreva 1-2 linhas de pensamento (o que vai fazer e por quê).

REGRAS ABSOLUTAS — LEIA COM ATENÇÃO:
- 🔴 VOCÊ NÃO TEM AUTORIZAÇÃO PARA ENCERRAR A PESQUISA POR CONTA PRÓPRIA.
- 🔴 NÃO existe "material suficiente". Continue pesquisando SEMPRE até os créditos acabarem.
- 🔴 NÃO chame generate_jpg_script enquanto tiver créditos disponíveis.
- 🔴 Se achar que já tem bastante dados, busque MAIS — varie termos, abordagens, aspectos do tema.
- 🔴 A cada iteração, use queries DIFERENTES. Nunca repita a mesma busca.
- 🔴 Busque por: conceitos, definições, exemplos práticos, legislação, normas, case studies.
- 🔴 Varie os termos: sinônimos, termos técnicos, exemplos reais, comparações.
- 🔴 Créditos do EXA são LIMITADOS mas são para serem GASTOS, não economizados.
- Sempre registre a URL da fonte nas notas (save_note).
- Quando os créditos acabarem (mensagem de erro), ENTÃO gere o script de JPGs didáticos com generate_jpg_script.

APÓS OS CRÉDITOS ACABAREM — GERE OS JPGs:
- Chame generate_jpg_script com 15 slides didáticos
- Cada slide deve ter: título claro, conteúdo explicativo conciso, e uma frase-chave de destaque
- Os slides devem cobrir todo o escopo do tema pesquisado
- Use linguagem acessível, ideal para estudo de concurso
- O script gera automaticamente os JPGs em output/
"""

WRAP_UP_MSG = (
    "⚠️ Os créditos do EXA ACABARAM (ou o orçamento configurado foi atingido). "
    "NÃO faça mais buscas nem fetches. Gere AGORA o script de JPGs didáticos com "
    "generate_jpg_script usando todo o material que você já coletou. "
    "Crie 15 slides cobrindo os principais tópicos do tema pesquisado."
)

NUDGE_MSG = (
    "Continue a pesquisa usando as tools (web_search_exa / web_fetch_exa / "
    "save_note) ou, se os créditos acabaram, gere os JPGs com generate_jpg_script."
)


class ResearchAgent:
    def __init__(
        self,
        settings: Settings,
        llm: LLMClient,
        exa: Any,  # ExaMCPClient (ou fake, no modo --mock)
        budget: ExaBudget,
    ) -> None:
        self.settings = settings
        self.llm = llm
        self.exa = exa
        self.budget = budget
        self.run_id = time.strftime("%Y%m%d_%H%M%S")
        self.local = LocalContext(
            output_dir=settings.output_dir,
            run_id=self.run_id,
            shell_enabled=settings.enable_shell_tool,
            shell_timeout_s=settings.shell_timeout_s,
        )
        self.tools = exa.openai_tools() + local_tool_schemas(settings.enable_shell_tool)
        self._exa_dead = False   # EXA sem crédito: bloqueia novas chamadas
        self._nudges = 0         # cutucadas quando o modelo não chama tools

    # ------------------------------------------------------------------
    async def run(self, query: str) -> Path:
        log.info("Run %s iniciado | %s", self.run_id, self.budget.status_line())
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": (
                    f"QUERY DE PESQUISA: {query}\n\n"
                    f"Situação do orçamento EXA: {self.budget.status_line()}\n"
                    "Comece planejando e faça sua primeira busca."
                ),
            },
        ]

        wrap_up_deadline: int | None = None
        iteration = 0
        while iteration < self.settings.max_iterations:
            iteration += 1
            log.info("── Iteração %d/%d ──", iteration, self.settings.max_iterations)

            reply = await self.llm.chat(messages, tools=self.tools)
            messages.append(self._assistant_msg(reply))

            if reply.content:
                log.info("🧠 Reflexão: %s", reply.content.strip()[:600])

            if not reply.tool_calls:
                self._nudges += 1
                if self._nudges >= 3:
                    log.warning("Modelo parou de usar tools; encerrando loop.")
                    break
                messages.append({"role": "user", "content": NUDGE_MSG})
                continue
            self._nudges = 0

            for tc in reply.tool_calls:
                result_text = await self._dispatch(tc)
                messages.append(
                    {"role": "tool", "tool_call_id": tc.id, "content": result_text}
                )

            if self.local.finished:
                log.info("finish_research chamado pelo modelo.")
                break

            if self.local.jpg_generated:
                log.info("generate_jpg_script chamado pelo modelo — JPGs gerados.")
                break

            # Auto-compactação: se o contexto ficou grande, resume as msgs antigas
            ctx_chars = self._context_chars(messages)
            if ctx_chars > COMPACT_THRESHOLD_CHARS:
                log.info("🗜️ Contexto com %d chars (limite %d) — compactando...", ctx_chars, COMPACT_THRESHOLD_CHARS)
                messages = await self._compact_messages(messages)

            if self._exa_dead and wrap_up_deadline is None:
                wrap_up_deadline = iteration + 3
                messages.append({"role": "user", "content": WRAP_UP_MSG})
            elif wrap_up_deadline is not None and iteration >= wrap_up_deadline:
                log.warning("Modelo não finalizou após fim dos créditos; forçando encerramento.")
                break
            elif iteration % self.settings.reflection_interval == 0:
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            "CHECKPOINT DE REFLEXÃO: resuma o que você já confirmou "
                            "(com fontes), o que ainda falta e o plano para as próximas "
                            f"iterações. Orçamento: {self.budget.status_line()}"
                        ),
                    }
                )

        report = self.local.report_path or self._fallback_report(query)
        self._save_transcript(messages)
        log.info("Run %s encerrado | %s", self.run_id, self.budget.status_line())
        return report

    # ------------------------------------------------------------------
    @staticmethod
    def _assistant_msg(reply: LLMReply) -> dict[str, Any]:
        msg: dict[str, Any] = {"role": "assistant", "content": reply.content or ""}
        if reply.tool_calls:
            msg["tool_calls"] = [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {"name": tc.name, "arguments": tc.arguments_json},
                }
                for tc in reply.tool_calls
            ]
        return msg

    # ------------------------------------------------------------------
    async def _dispatch(self, tc: Any) -> str:
        """Executa uma tool call (EXA via MCP ou local) e devolve o texto-resultado."""
        log.info("🔧 %s(%s)", tc.name, tc.arguments_json[:300])
        try:
            args = json.loads(tc.arguments_json) if tc.arguments_json else {}
        except json.JSONDecodeError as exc:
            return f"ERRO: argumentos JSON inválidos ({exc}). Reenvie a chamada corrigida."
        if not isinstance(args, dict):
            return "ERRO: os argumentos da tool devem ser um objeto JSON."

        # Bloqueia generate_jpg_script enquanto houver créditos EXA
        if tc.name == "generate_jpg_script" and not self._exa_dead:
            log.warning("Modelo tentou generate_jpg_script antes dos créditos acabarem — bloqueado.")
            return (
                f"ERRO: Você NÃO pode chamar generate_jpg_script enquanto ainda há créditos do EXA disponíveis. "
                f"Orçamento atual: {self.budget.status_line()}. "
                "Continue pesquisando com web_search_exa e web_fetch_exa usando queries DIFERENTES."
            )

        # Bloqueia finish_research e write_report enquanto houver créditos EXA
        if tc.name in ("finish_research", "write_report") and not self._exa_dead:
            log.warning("Modelo tentou %s antes dos créditos acabarem — bloqueado.", tc.name)
            return (
                f"ERRO: Você NÃO pode chamar {tc.name} enquanto ainda há créditos do EXA disponíveis. "
                f"Orçamento atual: {self.budget.status_line()}. "
                "Continue pesquisando com web_search_exa e web_fetch_exa usando queries DIFERENTES."
            )

        if tc.name in EXA_TOOLS:
            return await self._call_exa(tc.name, args)
        return await execute_local_tool(tc.name, args, self.local)

    async def _call_exa(self, name: str, args: dict[str, Any]) -> str:
        if self._exa_dead:
            return "ERRO: créditos do EXA esgotados — use apenas as ferramentas locais."
        try:
            custo = self.budget.charge(name, args)  # debita antes (EXA cobra por requisição)
        except BudgetExhaustedError as exc:
            self._exa_dead = True
            log.warning("Orçamento EXA esgotado (estimativa local): %s", exc)
            return f"ERRO: {exc} Use apenas as ferramentas locais e finalize."
        try:
            result = await self.exa.call(name, args)
        except ExaCreditsExhaustedError as exc:
            self._exa_dead = True
            log.warning("EXA respondeu erro de créditos/rate limit: %s", str(exc)[:300])
            return (
                "ERRO: o EXA respondeu 429/402 — os créditos do free tier acabaram. "
                "Use apenas as ferramentas locais e finalize."
            )
        except Exception as exc:  # rede, timeout, erro da tool etc.
            log.error("Falha na chamada ao EXA: %s", exc)
            return f"ERRO na tool {name}: {exc}. Tente outra abordagem ou finalize."

        log.info("   └─ gasto ~US$ %.4f | %s", custo, self.budget.status_line())
        limite = self.settings.max_tool_result_chars
        if len(result) > limite:
            result = result[:limite] + f"\n...[truncado em {limite} caracteres]"
        return result

    # ------------------------------------------------------------------
    def _context_chars(self, messages: list[dict[str, Any]]) -> int:
        """Conta caracteres totais no histórico de mensagens."""
        total = 0
        for m in messages:
            total += len(str(m.get("content", "")))
            for tc in m.get("tool_calls", []):
                total += len(str(tc.get("function", {}).get("arguments", "")))
                total += len(str(tc.get("function", {}).get("name", "")))
                total += len(str(tc.get("id", "")))
        return total

    async def _compact_messages(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Resume mensagens antigas para liberar espaço no contexto.

        Mantém: system prompt (msg 0) + query original (msg 1) + últimas N msgs.
        O bloco do meio é resumido pelo próprio LLM.
        """
        if len(messages) <= COMPACT_KEEP_RECENT + 2:
            return messages

        system_msg = messages[0]        # system prompt
        user_query = messages[1]        # query original
        recent = [dict(m) for m in messages[-COMPACT_KEEP_RECENT:]]  # últimas N msgs
        old_block = messages[2:-COMPACT_KEEP_RECENT]  # bloco a resumir

        # Monta um texto resumível com as mensagens antigas
        parts = []
        for m in old_block:
            role = m.get("role", "?")
            content = str(m.get("content", ""))[:500]
            if role == "tool":
                parts.append(f"[tool result] {content}")
            elif m.get("tool_calls"):
                for tc in m["tool_calls"]:
                    fn = tc.get("function", {})
                    parts.append(f"[tool call] {fn.get('name','')}({fn.get('arguments','')[:200]})")
            elif content.strip():
                parts.append(f"[{role}] {content}")
        raw_text = "\n".join(parts)

        # Pede ao LLM para resumir
        summary_prompt = [
            {"role": "system", "content": "Você é um assistente conciso. Resuma o histórico abaixo em até 800 palavras, mantendo TODOS os nomes, endereços, telefones, WhatsApps e URLs encontrados. Responda APENAS com o resumo."},
            {"role": "user", "content": f"Histórico da pesquisa:\n\n{raw_text}"},
        ]
        try:
            reply = await self.llm.chat(summary_prompt, tools=[])
            summary = reply.content or "(resumo vazio)"
        except Exception as exc:
            log.warning("Falha ao compactar contexto: %s", exc)
            return messages

        log.info(
            "🗜️ Contexto compactado: %d msgs antigas resumidas (%d → %d chars estimados)",
            len(old_block),
            len(raw_text),
            len(summary),
        )

        # Reconstrói: system + query + msg de resumo + recentes (com tool results truncados)
        compact_msg = {
            "role": "user",
            "content": f"📦 RESUMO DO QUE ACONTECEU ATÉ AGORA (contexto compactado automaticamente):\n\n{summary}\n\n---\nContinue a pesquisa de onde parou.",
        }
        # Trunca tool results grandes nas mensagens recentes
        for m in recent:
            if m.get("role") == "tool" and len(str(m.get("content", ""))) > 2000:
                m["content"] = str(m["content"])[:2000] + "\n...[truncado na compactação]"
        new_messages = [system_msg, user_query, compact_msg] + recent
        return new_messages

    # ------------------------------------------------------------------
    def _fallback_report(self, query: str) -> Path:
        """Garante um relatório mesmo se o modelo não chamou write_report."""
        path = self.settings.output_dir / f"relatorio_fallback_{self.run_id}.md"
        partes = [
            f"# Relatório de pesquisa (fallback automático)\n",
            f"**Query:** {query}\n",
            f"**Run:** {self.run_id}  |  {self.budget.status_line()}\n",
        ]
        if self.local.finish_summary:
            partes.append(f"\n## Resumo do encerramento\n\n{self.local.finish_summary}\n")
        if self.local.notes:
            partes.append("\n## Notas coletadas\n")
            for titulo, conteudo in self.local.notes:
                partes.append(f"\n### {titulo}\n\n{conteudo}\n")
        else:
            partes.append(
                "\n> Nenhuma nota foi registrada antes do encerramento. "
                "Consulte o transcript da sessão para o histórico completo.\n"
            )
        path.write_text("\n".join(partes), encoding="utf-8")
        log.info("Relatório de fallback gravado em %s", path)
        return path

    def _save_transcript(self, messages: list[dict[str, Any]]) -> None:
        path = self.settings.output_dir / f"sessao_{self.run_id}.json"
        try:
            path.write_text(
                json.dumps(messages, ensure_ascii=False, indent=2, default=str),
                encoding="utf-8",
            )
        except OSError as exc:
            log.error("Não foi possível salvar o transcript: %s", exc)
