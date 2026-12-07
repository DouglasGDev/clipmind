"""
Instala as skills do repositório nas pastas que os agentes leem.

``./skills`` é a fonte versionada, mas nenhum agente externo lê essa pasta:
Claude Code e OpenCode descobrem skills em ``.claude/skills``, Codex e Cursor
em ``.agents/skills``. Sem a cópia instalada, o catálogo inteiro fica visível
só para o agente interno do editor.

O instalador escreve apenas nas pastas cujo nome existe em ``./skills``. As
skills oficiais do Remotion, que moram nos mesmos diretórios e vêm de
``npx remotion skills add``, são contadas como ``estranhas`` e nunca tocadas.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Optional

RAIZ = Path(__file__).resolve().parents[1]
FONTE = "skills"
ALVOS = (".claude/skills", ".agents/skills")

ESTADOS_PENDENTES = ("ausente", "divergente", "extra")


class InstalacaoError(RuntimeError):
    """Fonte ausente ou skill local sem SKILL.md — nada é escrito."""


def _console_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")


def nomes_locais(raiz: Path = RAIZ) -> list[str]:
    """Pastas de ./skills que têm um SKILL.md — as que o instalador espelha."""
    fonte = Path(raiz) / FONTE
    if not fonte.is_dir():
        raise InstalacaoError(f"fonte de skills ausente: {fonte}")
    return sorted(
        pasta.name for pasta in fonte.iterdir()
        if pasta.is_dir() and (pasta / "SKILL.md").is_file()
    )


def _arquivos(pasta: Path) -> dict[str, bytes]:
    if not pasta.is_dir():
        return {}
    saida: dict[str, bytes] = {}
    for arquivo in pasta.rglob("*"):
        if arquivo.is_file():
            relativo = arquivo.relative_to(pasta).as_posix()
            saida[relativo] = arquivo.read_bytes()
    return saida


def _estado_uma(fonte: Path, alvo: Path) -> tuple[str, int]:
    original = _arquivos(fonte)
    if not original:
        raise InstalacaoError(f"skill sem arquivos em {fonte}")
    espelho = _arquivos(alvo)
    if not espelho:
        return "ausente", len(original)
    for nome, dados in original.items():
        if nome not in espelho:
            return "ausente", len(original)
        if espelho[nome] != dados:
            return "divergente", len(original)
    if set(espelho) - set(original):
        return "extra", len(original)
    return "ok", len(original)


def _estranhas(alvo: Path, nomes: list[str]) -> list[str]:
    if not alvo.is_dir():
        return []
    return sorted(
        pasta.name for pasta in alvo.iterdir()
        if pasta.is_dir() and pasta.name not in nomes and (pasta / "SKILL.md").is_file()
    )


def verificar(raiz: Path = RAIZ) -> dict:
    """Estado de cada (skill, alvo): ok, ausente, divergente ou extra."""
    raiz = Path(raiz)
    nomes = nomes_locais(raiz)
    itens = []
    estranhas = {}
    for alvo in ALVOS:
        pasta_alvo = raiz / alvo
        estranhas[alvo] = _estranhas(pasta_alvo, nomes)
        for nome in nomes:
            estado, arquivos = _estado_uma(raiz / FONTE / nome, pasta_alvo / nome)
            itens.append({"skill": nome, "alvo": alvo, "estado": estado, "arquivos": arquivos})
    pendentes = [
        f"{item['alvo']}/{item['skill']}" for item in itens
        if item["estado"] in ESTADOS_PENDENTES
    ]
    return {
        "ok": not pendentes,
        "skills": len(nomes),
        "alvos": list(ALVOS),
        "itens": itens,
        "pendentes": pendentes,
        "estranhas": estranhas,
    }


def instalar(raiz: Path = RAIZ) -> dict:
    """Espelha ./skills em cada alvo e devolve a verificação feita depois de escrever."""
    raiz = Path(raiz)
    nomes = nomes_locais(raiz)
    copiados = 0
    removidos = 0
    for alvo in ALVOS:
        pasta_alvo = raiz / alvo
        for nome in nomes:
            fonte = raiz / FONTE / nome
            destino = pasta_alvo / nome
            original = _arquivos(fonte)
            espelho = _arquivos(destino)
            for relativo, dados in original.items():
                arquivo = destino / relativo
                if espelho.get(relativo) == dados:
                    continue
                arquivo.parent.mkdir(parents=True, exist_ok=True)
                arquivo.write_bytes(dados)
                copiados += 1
            for relativo in set(espelho) - set(original):
                (destino / relativo).unlink()
                removidos += 1
    resultado = verificar(raiz)
    resultado["copiados"] = copiados
    resultado["removidos"] = removidos
    return resultado


def _parser(argv: Optional[list[str]] = None) -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m engine.skills_install",
        description="Espelha ./skills em .claude/skills e .agents/skills, onde os agentes leem.",
    )
    p.add_argument("--check", action="store_true", help="só mede a divergência, não escreve")
    p.add_argument("--raiz", default=str(RAIZ), help="repositório (padrão: a raiz deste pacote)")
    p.add_argument("--json", action="store_true", help="imprime o relatório em JSON")
    return p


def main(argv: Optional[list[str]] = None) -> int:
    _console_utf8()
    args = _parser(argv).parse_args(argv)
    try:
        resultado = verificar(args.raiz) if args.check else instalar(args.raiz)
    except InstalacaoError as e:
        print(f"[skills] ERRO: {e}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(resultado, ensure_ascii=False, indent=2))
    else:
        for item in resultado["pendentes"]:
            print(f"[skills] pendente: {item}")
        oficiais = ", ".join(
            f"{alvo}: {len(nome)}" for alvo, nome in resultado["estranhas"].items()
        )
        print(
            f"[skills] {resultado['skills']} locais em {' e '.join(resultado['alvos'])}; "
            f"oficiais preservadas ({oficiais})"
        )
        if not args.check:
            print(f"[skills] {resultado['copiados']} arquivo(s) copiado(s), "
                  f"{resultado['removidos']} obsoleto(s) removido(s)")
        print("[skills] OK" if resultado["ok"] else f"[skills] {len(resultado['pendentes'])} pasta(s) fora do ar")
    return 0 if resultado["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
