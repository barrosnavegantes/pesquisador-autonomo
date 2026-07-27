#!/usr/bin/env python3
"""Setup do ambiente: venv, deps, modelo Ollama."""
import subprocess
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
VENV = BASE / ".venv"
PYTHON = VENV / "bin" / "python3"
PIP = VENV / "bin" / "pip"


def run(cmd, cwd=None):
    print(f"\n$ {' '.join(cmd)}")
    subprocess.check_call(cmd, cwd=cwd or BASE)


def main():
    if not VENV.exists():
        print("Criando virtual environment...")
        run([sys.executable, "-m", "venv", str(VENV)])

    print("Instalando dependencias...")
    run([str(PIP), "install", "-q", "-r", str(BASE / "requirements.txt")])

    print("Criando modelo Ollama (qwen3.5:4b-pesquisador)...")
    result = subprocess.run(
        ["ollama", "list"], capture_output=True, text=True
    )
    if "qwen3.5:4b" not in result.stdout:
        print("Baixando modelo base qwen3.5:4b...")
        run(["ollama", "pull", "qwen3.5:4b"])

    run(["ollama", "create", "qwen3.5:4b-pesquisador", "-f", str(BASE / "Modelfile")])

    print("\nPronto! Para rodar:")
    print(f"  source {VENV}/bin/activate")
    print('  python run.py "sua query"')


if __name__ == "__main__":
    main()
