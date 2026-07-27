"""Ferramentas locais — a parte de "controle do PC" do pesquisador.

Tools padrão (sempre ligadas):
  - save_note ........ appends em output/notas_<run>.md
  - write_report ..... grava o relatório final em output/
  - finish_research .. sinaliza o fim do loop

Tool opcional (ENABLE_SHELL_TOOL=true no .env):
  - run_shell ........ executa um comando no PC (use só em container/VM!)
"""
from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class LocalContext:
    """Estado mutável compartilhado entre as tools locais e o agente."""

    output_dir: Path
    run_id: str
    shell_enabled: bool = False
    shell_timeout_s: int = 30
    notes: list[tuple[str, str]] = field(default_factory=list)
    report_path: Path | None = None
    finished: bool = False
    finish_summary: str = ""
    jpg_generated: bool = False


# ---------------------------------------------------------------------------
# Schemas (formato tools da API OpenAI)
# ---------------------------------------------------------------------------
_SAVE_NOTE_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "save_note",
        "description": (
            "Salva um achado importante da pesquisa em um arquivo de notas "
            "local (Markdown). Use para registrar fatos, dados e URLs relevantes."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Título da nota."},
                "content": {
                    "type": "string",
                    "description": "Conteúdo da nota em Markdown (inclua a URL da fonte).",
                },
            },
            "required": ["title", "content"],
        },
    },
}

_WRITE_REPORT_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "write_report",
        "description": (
            "Grava o relatório final da pesquisa em Markdown no disco local. "
            "Chame UMA vez, quando a pesquisa estiver concluída."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "filename": {
                    "type": "string",
                    "description": "Nome do arquivo .md (ex.: relatorio_final.md).",
                },
                "markdown": {
                    "type": "string",
                    "description": "Relatório completo em Markdown, com fontes.",
                },
            },
            "required": ["filename", "markdown"],
        },
    },
}

_FINISH_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "finish_research",
        "description": (
            "Encerra o loop de pesquisa. Chame DEPOIS de write_report, "
            "com um resumo executivo das conclusões."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "summary": {
                    "type": "string",
                    "description": "Resumo executivo da pesquisa (3-5 frases).",
                }
            },
            "required": ["summary"],
        },
    },
}

_RUN_SHELL_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "run_shell",
        "description": (
            "Executa um comando de shell no PC local e retorna stdout/stderr "
            "(truncado). Use para inspeção leve: listar arquivos, ler textos, "
            "consultar dados locais. NÃO use para nada destrutivo."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "Comando a executar (bash)."}
            },
            "required": ["command"],
        },
    },
}

_GENERATE_JPG_SCRIPT_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "generate_jpg_script",
        "description": (
            "Gera um script Python que cria 15 slides JPG didáticos sobre um tema "
            "de concurso público. O script usa Pillow para criar imagens com título, "
            "tópico, texto explicativo e numeração. O script é salvo em output/ e "
            "executado automaticamente para produzir os JPGs."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "topic": {
                    "type": "string",
                    "description": "Título principal do tema (ex.: 'Noções de Documentação e Arquivo').",
                },
                "slides": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string", "description": "Título do slide."},
                            "content": {"type": "string", "description": "Conteúdo explicativo do slide."},
                            "highlight": {
                                "type": "string",
                                "description": "Frase-chave ou destaque (opcional).",
                            },
                        },
                        "required": ["title", "content"],
                    },
                    "description": "Lista de 15 slides com título e conteúdo.",
                },
                "filename": {
                    "type": "string",
                    "description": "Nome do script Python gerado (ex.: gerar_slides_aca.py).",
                },
            },
            "required": ["topic", "slides", "filename"],
        },
    },
}


def local_tool_schemas(enable_shell: bool) -> list[dict[str, Any]]:
    tools = [_SAVE_NOTE_SCHEMA, _WRITE_REPORT_SCHEMA, _FINISH_SCHEMA, _GENERATE_JPG_SCRIPT_SCHEMA]
    if enable_shell:
        tools.append(_RUN_SHELL_SCHEMA)
    return tools


# ---------------------------------------------------------------------------
# Execução
# ---------------------------------------------------------------------------
_SAFE_FILENAME = re.compile(r"[^A-Za-z0-9._-]+")


def _safe_output_path(output_dir: Path, filename: str) -> Path:
    name = _SAFE_FILENAME.sub("_", Path(filename).name) or "saida.md"
    if not name.endswith(".md"):
        name += ".md"
    path = (output_dir / name).resolve()
    if output_dir.resolve() not in path.parents:
        raise ValueError(f"Caminho fora do diretório de saída: {filename!r}")
    return path


async def execute_local_tool(name: str, args: dict[str, Any], ctx: LocalContext) -> str:
    ctx.output_dir.mkdir(parents=True, exist_ok=True)

    if name == "save_note":
        title = str(args.get("title", "sem título")).strip()
        content = str(args.get("content", "")).strip()
        ctx.notes.append((title, content))
        notes_file = ctx.output_dir / f"notas_{ctx.run_id}.md"
        with notes_file.open("a", encoding="utf-8") as fh:
            fh.write(f"\n## {title}\n\n{content}\n")
        return f"Nota salva em {notes_file.name} ({len(ctx.notes)} nota(s) nesta sessão)."

    if name == "write_report":
        path = _safe_output_path(ctx.output_dir, str(args.get("filename", "relatorio.md")))
        markdown = str(args.get("markdown", ""))
        path.write_text(markdown, encoding="utf-8")
        ctx.report_path = path
        return f"Relatório gravado em {path} ({len(markdown)} caracteres)."

    if name == "finish_research":
        ctx.finished = True
        ctx.finish_summary = str(args.get("summary", "")).strip()
        return "Pesquisa finalizada."

    if name == "run_shell":
        if not ctx.shell_enabled:
            return "ERRO: run_shell está desabilitado (ENABLE_SHELL_TOOL=false no .env)."
        return await _run_shell(str(args.get("command", "")), ctx.shell_timeout_s)

    if name == "generate_jpg_script":
        return await _generate_jpg_script(args, ctx)

    return f"ERRO: ferramenta local desconhecida: {name!r}"


async def _run_shell(command: str, timeout_s: int) -> str:
    if not command.strip():
        return "ERRO: comando vazio."
    try:
        proc = await asyncio.create_subprocess_shell(
            command,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout_s)
    except asyncio.TimeoutError:
        return f"ERRO: comando excedeu o timeout de {timeout_s}s e foi morto."
    except OSError as exc:
        return f"ERRO: falha ao executar comando no sistema: {exc}"
    text = out.decode("utf-8", errors="replace")
    if len(text) > 4000:
        text = text[:4000] + "\n...[saída truncada]"
    return f"(exit {proc.returncode})\n{text}" or f"(exit {proc.returncode}, sem saída)"


async def _generate_jpg_script(args: dict[str, Any], ctx: LocalContext) -> str:
    """Gera um script Python que cria 15 slides JPG didáticos e o executa."""
    if not ctx.shell_enabled:
        return (
            "ERRO: generate_jpg_script requer ENABLE_SHELL_TOOL=true no .env "
            "(esta tool executa 'python3 <script>' via shell)."
        )
    import json as _json

    topic = str(args.get("topic", "Tema de Concurso")).strip()
    slides = args.get("slides", [])
    filename = str(args.get("filename", "gerar_slides_aca.py")).strip()

    if not slides:
        return "ERRO: a lista de slides está vazia. Forneça pelo menos 1 slide."

    safe_name = _SAFE_FILENAME.sub("_", filename)
    if not safe_name.endswith(".py"):
        safe_name += ".py"
    script_path = (ctx.output_dir / safe_name).resolve()

    slides_json = _json.dumps(slides, ensure_ascii=False, indent=2)

    script_content = f'''#!/usr/bin/env python3
"""Gerador de slides JPG didáticos — {topic}
Gerado automaticamente pelo Pesquisador Autônomo.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:
    import subprocess, sys
    subprocess.check_call([sys.executable, "-m", "pip", "install", "Pillow"])
    from PIL import Image, ImageDraw, ImageFont


SLIDES_DATA = {slides_json}

OUTPUT_DIR = Path(__file__).parent
WIDTH, HEIGHT = 1920, 1080

BG_COLOR = (15, 23, 42)
TITLE_COLOR = (56, 189, 248)
TEXT_COLOR = (226, 232, 240)
HIGHLIGHT_COLOR = (250, 204, 21)
ACCENT_COLOR = (99, 102, 241)
BORDER_COLOR = (71, 85, 105)


def get_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    candidates_bold = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
    ]
    candidates = candidates_bold if bold else [c.replace("-Bold", "") for c in candidates_bold]
    for path in candidates:
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    try:
        return ImageFont.truetype("DejaVuSans.ttf" if not bold else "DejaVuSans-Bold.ttf", size)
    except OSError:
        return ImageFont.load_default()


def draw_rounded_rect(draw: ImageDraw.ImageDraw, xy, radius, fill):
    x0, y0, x1, y1 = xy
    draw.rectangle([x0 + radius, y0, x1 - radius, y1], fill=fill)
    draw.rectangle([x0, y0 + radius, x1, y1 - radius], fill=fill)
    draw.pieslice([x0, y0, x0 + 2 * radius, y0 + 2 * radius], 180, 270, fill=fill)
    draw.pieslice([x1 - 2 * radius, y0, x1, y0 + 2 * radius], 270, 360, fill=fill)
    draw.pieslice([x0, y1 - 2 * radius, x0 + 2 * radius, y1], 90, 180, fill=fill)
    draw.pieslice([x1 - 2 * radius, y1 - 2 * radius, x1, y1], 0, 90, fill=fill)


def wrap_text(text: str, font: ImageFont.FreeTypeFont, max_width: int) -> list[str]:
    words = text.split()
    lines = []
    current_line = ""
    for word in words:
        test = f"{{current_line}} {{word}}".strip()
        bbox = font.getbbox(test)
        if bbox[2] - bbox[0] <= max_width:
            current_line = test
        else:
            if current_line:
                lines.append(current_line)
            current_line = word
    if current_line:
        lines.append(current_line)
    return lines


def create_slide(slide_data: dict, index: int, total: int) -> Image.Image:
    img = Image.new("RGB", (WIDTH, HEIGHT), BG_COLOR)
    draw = ImageDraw.Draw(img)

    draw.rectangle([0, 0, WIDTH, 4], fill=ACCENT_COLOR)
    draw.rectangle([0, HEIGHT - 4, WIDTH, HEIGHT], fill=ACCENT_COLOR)

    draw_rounded_rect(draw, [60, 40, WIDTH - 60, 140], 15, (30, 41, 59))
    font_topic = get_font(28, bold=True)
    draw.text((90, 70), "{topic}", font=font_topic, fill=TITLE_COLOR)

    font_num = get_font(24)
    num_text = f"{{index}} / {{total}}"
    num_bbox = font_num.getbbox(num_text)
    num_w = num_bbox[2] - num_bbox[0]
    draw.text((WIDTH - 90 - num_w, 80), num_text, font=font_num, fill=BORDER_COLOR)

    title = slide_data.get("title", f"Slide {{index}}")
    font_title = get_font(52, bold=True)
    draw.text((100, 180), title, font=font_title, fill=TEXT_COLOR)

    draw.line([100, 250, WIDTH - 100, 250], fill=ACCENT_COLOR, width=3)

    content = slide_data.get("content", "")
    font_content = get_font(34)
    content_lines = wrap_text(content, font_content, WIDTH - 240)
    y_pos = 290
    for line in content_lines[:12]:
        draw.text((120, y_pos), line, font=font_content, fill=TEXT_COLOR)
        y_pos += 50

    highlight = slide_data.get("highlight", "")
    if highlight:
        draw_rounded_rect(draw, [80, HEIGHT - 180, WIDTH - 80, HEIGHT - 80], 12, (30, 41, 59))
        font_hl = get_font(30, bold=True)
        hl_lines = wrap_text(highlight, font_hl, WIDTH - 220)
        hl_y = HEIGHT - 160
        for hl_line in hl_lines[:2]:
            draw.text((110, hl_y), hl_line, font=font_hl, fill=HIGHLIGHT_COLOR)
            hl_y += 42

    return img


def main():
    print(f"Gerando {{len(SLIDES_DATA)}} slides JPG sobre: {topic}")
    for i, slide in enumerate(SLIDES_DATA, 1):
        img = create_slide(slide, i, len(SLIDES_DATA))
        out_path = OUTPUT_DIR / f"slide_{{i:02d}}.jpg"
        img.save(out_path, "JPEG", quality=92)
        print(f"  [{{i:2d}}/{{len(SLIDES_DATA)}}] {{out_path.name}}")
    print(f"\\nPronto! {{len(SLIDES_DATA)}} slides salvos em {{OUTPUT_DIR}}")


if __name__ == "__main__":
    main()
'''

    script_path.write_text(script_content, encoding="utf-8")

    result = await _run_shell(f"python3 {script_path}", 120)
    ctx.jpg_generated = True

    if "Pronto!" in result or "slides salvos" in result:
        return (
            f"Script gerado e executado com sucesso!\n"
            f"Script: {script_path}\n"
            f"Slides gerados em: {ctx.output_dir}\n"
            f"Resultado:\n{result}"
        )
    return (
        f"Script salvo em {script_path}, mas houve erro na execução:\n{result}\n"
        f"Execute manualmente: python3 {script_path}"
    )
