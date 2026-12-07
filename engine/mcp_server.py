"""
Servidor MCP do ClipMind — as ferramentas do editor para qualquer IDE.

Cursor, Codex, Claude Code e OpenCode falam Model Context Protocol. Este módulo
não reimplementa nada: registra as funções de ``timeline_agent.TOOLS``, o mesmo
conjunto que o agente interno chama e que a suíte do contrato exercita. O que a
IDE invoca é exatamente o que a interface web invoca.

    python -m engine.mcp_server

Transporte stdio: o cliente abre o processo e fala pelo pipe. Nenhum dado de
mídia passa por aqui além dos caminhos que o próprio editor já lê.
"""

from __future__ import annotations

import argparse
import asyncio
import inspect
import sys
from typing import Optional

try:
    from mcp.server.fastmcp import FastMCP
except ModuleNotFoundError as erro:  # o pacote é opcional até o `pip install -r`
    print(
        "[mcp] ERRO: falta o pacote `mcp` para servir as ferramentas. "
        "Rode `pip install -r requirements.txt`.",
        file=sys.stderr,
    )
    raise SystemExit(2) from erro

from engine import timeline_agent

NOME_SERVIDOR = "clipmind"

INSTRUCOES = (
    "ClipMind: editor de vídeo não destrutivo com timeline multi-faixa "
    "(v1/a1/t1/s1), análise de conteúdo por FFmpeg e render Remotion. As "
    "ferramentas operam o mesmo motor da interface web. Antes de editar, "
    "inspect_edit_project e validate_timeline; operação destrutiva exige "
    "confirm=True. list_editor_skills e load_editor_skill devolvem o catálogo de "
    "procedimentos (corte, cor, áudio, legenda, QC de entrega)."
)


def _descricao(func) -> str:
    """Primeiro parágrafo da docstring — o que o modelo lê para escolher a ferramenta."""
    doc = (inspect.getdoc(func) or "").strip()
    return doc.split("\n\n")[0].replace("\n", " ").strip() or func.__name__


def _alvo(func):
    return getattr(func, "__wrapped__", func)


def criar_servidor(ferramentas=None) -> FastMCP:
    """FastMCP com as ferramentas reais do agente de timeline registradas."""
    servidor = FastMCP(NOME_SERVIDOR, instructions=INSTRUCOES)
    for func in ferramentas if ferramentas is not None else timeline_agent.TOOLS:
        alvo = _alvo(func)
        if not callable(alvo):
            raise TypeError(f"ferramenta não chamável: {func!r}")
        nome = alvo.__name__
        servidor.tool(name=nome, description=_descricao(alvo))(alvo)
    return servidor


def _nomes(servidor: FastMCP) -> list[str]:
    async def coletar() -> list[str]:
        return [ferramenta.name for ferramenta in await servidor.list_tools()]

    return asyncio.run(coletar())


def nomes_registrados(ferramentas=None) -> list[str]:
    return _nomes(criar_servidor(ferramentas))


def _parser(argv: Optional[list[str]] = None) -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m engine.mcp_server",
        description="Serve as ferramentas do ClipMind por MCP (stdio) para IDEs.",
    )
    p.add_argument("--check", action="store_true", help="lista o que seria exposto e sai")
    return p


def main(argv: Optional[list[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    args = _parser(argv).parse_args(argv)
    servidor = criar_servidor()
    nomes = _nomes(servidor)
    if args.check:
        print(f"[mcp] {len(nomes)} ferramentas: {', '.join(sorted(nomes))}")
        return 0
    print(f"[mcp] {len(nomes)} ferramentas em stdio (Ctrl+C para sair)", file=sys.stderr)
    servidor.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
