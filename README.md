# Pesquisador Autônomo

Agente de pesquisa que controla o PC para investigar um tema sozinho:
recebe uma query, planeja, busca na web via MCP do EXA, lê as páginas,
reflete sobre o que encontrou, registra notas locais e repete o ciclo —
até concluir a pesquisa ou acabarem os créditos do free tier do EXA.
No final, grava um relatório em Markdown no disco.

## Fluxo

```text
(Query)
   │
   ▼
┌─────────────────────────────────────────────────────────────┐
│  LLM local: Ollama (qwen3.5:4b)                            │
│                                                             │
│  PLANEJA -> REFLETE -> chama tools -> observa -> repete    │
└──────────┬───────────────────────────────┬──────────────────┘
           │                               │
           ▼                               ▼
┌─────────────────────┐         ┌─────────────────────────────┐
│  EXA (servidor MCP) │         │  Tools locais (o "PC")      │
│  web_search_exa     │         │  save_note / write_report / │
│  web_fetch_exa      │         │  finish_research / run_shell│
└──────────┬──────────┘         └──────────────┬──────────────┘
           │                                   │
           ▼                                   ▼
   ExaBudget (estimativa de             output/*.md, notas,
   gasto + corte no 429/402)            transcript JSON
```

## Requisitos

- Python 3.10+ (testado em 3.14)
- Ollama instalado e ativo em `http://127.0.0.1:11434`
- Modelo `qwen3.5:4b` disponível no Ollama
- Chave do EXA: https://dashboard.exa.ai/api-keys (opcional — sem ela o
  MCP do EXA roda no plano free anônimo, com rate limit mais apertado)

 
> 💡 **Modelo alternativo (Ornith-35B):** Para usar o modelo mais pesado
> `hf.co/unsloth/Ornith-1.0-35B-GGUF:UD-Q4_K_M`, altere `LLM_MODEL` no `.env` e
> troque a linha `FROM` no `Modelfile` para o modelo Ornith antes de rodar
> `python3 setup_env.py`.
 

## Setup

```bash
cd pesquisador-autonomo
python3 -m venv .venv
source .venv/bin/activate          # no Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
ollama serve
ollama pull qwen3.5:4b
```

## Uso

```bash
# pesquisa real
python run.py "sua query de pesquisa"

# sem query como argumento, ele pergunta interativamente
python run.py

# modo de teste: NÃO chama nenhuma API (LLM e EXA falsos, loop completo)
python run.py --mock "query de teste"

# flags úteis
python run.py --budget 1.00 "query"        # limita o gasto estimado do EXA a US$ 1
python run.py --max-iterations 10 "query"  # limita o número de ciclos
python run.py --model qwen3.5:4b "query"
```

> ### Rodar o fluxo ACA (Agente Censitário Administrativo)
> 
> ```bash
> # pesquisa completa + geração de slides JPG
> python run_aca.py
> 
> # com orçamento customizado
> python run_aca.py --budget 5.0
> 
> # modo de teste (sem APIs)
> python run_aca.py --mock
> ```
> 
> O `run_aca.py` carrega opcionalmente um arquivo externo `analise-documentacao-arquivo-aca.md`
> como contexto extra e, ao final da pesquisa, gera 15 slides JPG didáticos em `output/`.
> Requer `ENABLE_SHELL_TOOL=true` no `.env` para executar o script de geração dos JPGs.

Artefatos gerados em `output/`:

| Arquivo | Conteúdo |
|---|---|
| `relatorio*.md` | Relatório final escrito pelo modelo (ou fallback automático) |
| `notas_<run>.md` | Notas salvas via `save_note` durante a pesquisa |
| `sessao_<run>.json` | Transcript completo da conversa (debug/auditoria) |
| `exa_budget.json` | Estado do orçamento EXA (persiste entre execuções) |

## Como funciona o orçamento do EXA

O free tier do EXA dá ~US$ 10/mês de créditos. Custos de referência:

| Tool | Custo estimado |
|---|---|
| `web_search_exa` | US$ 0,007 por busca (até 10 resultados) |
| `web_fetch_exa` | US$ 0,001 por URL lida |

O `ExaBudget` (`pesquisador/budget.py`):

1. Estima e debita o custo de cada chamada antes de executá-la;
2. Persiste o gasto em `output/exa_budget.json` (sobrevive entre runs);
3. Quando o saldo estimado não paga a próxima chamada, bloqueia novas
   buscas e manda o agente escrever o relatório com o que já coletou;
4. Se o EXA responder 429/402 (créditos/rate limit acabaram de verdade),
   segue o mesmo caminho de encerramento gracioso.

Ou seja: o agente pesquisa até acabar os créditos, e mesmo assim entrega
um relatório. Ajuste o teto com `EXA_BUDGET_USD` no `.env`.

## Controle do PC (tools locais)

| Tool | Padrão | O que faz |
|---|---|---|
| `save_note` | Sim | Appends em `output/notas_<run>.md` |
| `write_report` | Sim | Grava o relatório final (path sanitizado, só dentro de `output/`) |
| `finish_research` | Sim | Encerra o loop com resumo executivo |
| `generate_jpg_script` | Sim* | Gera script Python + 15 slides JPG didáticos (executa `python3 <script>` via shell) |
| `run_shell` | Não | Executa comandos bash no PC (timeout configurável) |

> * `generate_jpg_script` requer `ENABLE_SHELL_TOOL=true` no `.env`, pois
> executa um script Python via shell. Se desabilitado, a ferramenta retorna
> erro com instruções.

Para ligar a execução de shell (run_shell + generate_jpg_script):
`ENABLE_SHELL_TOOL=true` no `.env`.
Só ligue em ambiente descartável (container/VM/Colab). Um LLM com
acesso a shell pode executar comandos destrutivos.

Novas tools locais: adicione o schema em `local_tool_schemas()` e a execução
em `execute_local_tool()` (`pesquisador/tools_local.py`).

## Rodando no Google Colab

```python
# célula 1 — setup
!git clone <seu-repo> pesquisador-autonomo   # ou faça upload da pasta
%cd pesquisador-autonomo
!pip install -q -r requirements.txt

# célula 2 — ambiente
import os
os.environ["LLM_API_KEY"] = "ollama"
os.environ["LLM_BASE_URL"] = "http://127.0.0.1:11434/v1"
os.environ["LLM_MODEL"] = "qwen3.5:4b"
os.environ["EXA_API_KEY"] = ""               # opcional

# célula 3 — rodar
!python run.py "sua query de pesquisa"
# o relatório fica em output/ — baixe pelo painel de arquivos
```

## Estrutura

```text
pesquisador-autonomo/
├── run.py                      # CLI genérica (real / --mock / flags)
├── run_aca.py                  # CLI especializada ACA + geração de JPGs
├── setup_env.py                # Setup automático (venv + deps + modelo Ollama)
├── Modelfile                   # Parâmetros do modelo Ollama
├── pesquisador/
│   ├── config.py               # Settings via .env (Ollama + EXA + limites)
│   ├── llm_client.py           # Cliente OpenAI-compatível (Ollama)
│   ├── exa_mcp_client.py       # Cliente MCP do EXA (streamable HTTP)
│   ├── budget.py               # ExaBudget: estimativa + corte de crédito
│   ├── tools_local.py          # Tools de controle do PC + gerador JPG
│   ├── agente.py               # Loop agentico (plan->search->fetch->reflete)
│   └── mock.py                 # LLM/EXA falsos p/ testar sem gastar nada
├── .env.example
├── .gitignore
├── LICENSE
├── requirements.txt
└── output/                     # relatórios, notas, transcripts, orçamento, JPGs
```

## Troubleshooting

- `LLM_BASE_URL ausente` ou `LLM_MODEL ausente` -> ajuste o `.env`.
- `Connection refused` em `127.0.0.1:11434` -> suba o Ollama com `ollama serve`.
- `model not found` -> rode `ollama pull qwen3.5:4b`.
- Relatório saiu truncado / erro de JSON em `write_report` -> aumente `LLM_MAX_TOKENS`.
- 429 do EXA logo no início -> plano anônimo está rate-limited; gere uma
  `EXA_API_KEY` em https://dashboard.exa.ai/api-keys.
- `DELETE https://mcp.exa.ai/mcp 405` ao encerrar -> o servidor não
  implementa encerramento de sessão; é inofensivo.
- Trocar de modelo -> use qualquer modelo disponível no seu Ollama e sobrescreva
  com `python run.py --model <modelo> "query"`.

## Próximos passos (roadmap)

- `generate_jpg_script` retorna "ERRO: requer ENABLE_SHELL_TOOL=true" -> 
  a tool executa um script Python via shell; ligue `ENABLE_SHELL_TOOL=true` no `.env`.
- `ExaCreditsExhaustedError` / orçamento EXA estourou -> o agente automaticamente
  gera os JPGs com o material coletado (ou escreve relatório de fallback).
 

- [ ] Mais tools de PC: leitura de arquivos locais, screenshots, browser
- [ ] Memória entre pesquisas (índice das notas anteriores)
- [ ] Modo multi-query em lote (fila de temas)
- [ ] Consolidação automática de notas -> base de conhecimento
- [ ] Interface Telegram/Discord para mandar queries remotamente
