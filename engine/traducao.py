"""
Descrições em português → inglês, para o gerador de imagem e vídeo.

Os modelos de imagem entendem português mal (medido em 2026-12-24: "uma coruja" saiu um
gavião), então a tela aceita português e o pedido vai em inglês. Quem traduz é o Qwen3 4B
que o gerador já carrega: sem download a mais e sem disputar a placa com outro servidor.
Cada texto é traduzido uma vez e fica em cache.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Callable

from engine import comfy
from engine import comfy_grafos as grafos

RAIZ = Path(__file__).resolve().parents[1]
ARQUIVO_CACHE = RAIZ / "state" / "traducoes.json"
# Palavras que só existem em português; "a", "no" e "e" ficam de fora por serem inglês também.
_PALAVRAS_PT = frozenset("de com uma um que para dos das da em na seu sua os está".split())
_ACENTOS = re.compile(r"[áàâãéêíóôõúç]", re.IGNORECASE)


def parece_portugues(texto: str) -> bool:
    if _ACENTOS.search(texto or ""):
        return True
    return bool(_PALAVRAS_PT & set(re.findall(r"[a-z]+", (texto or "").lower())))


def _chave(texto: str) -> str:
    return hashlib.sha256(texto.encode("utf-8")).hexdigest()[:24]


def _ler_cache() -> dict:
    try:
        return json.loads(ARQUIVO_CACHE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def para_ingles(
    textos: list[str], avisar: Callable[[str], None] = lambda _t: None, contexto: str = "",
) -> list[str]:
    """
    A lista na mesma ordem, com o que estava em português já em inglês.

    `contexto` diz quem são os personagens: sem ele, "o texugo" virou "navalha" e "a coruja",
    "corvo" (medido em 2026-12-24).
    """
    cache = _ler_cache()
    faltam = list(dict.fromkeys(
        t for t in textos if t and parece_portugues(t) and _chave(contexto + t) not in cache
    ))
    if faltam:
        avisar(f"traduzindo {len(faltam)} descrição(ões) para o inglês")
        try:
            comfy.subir(avisar)
            for texto in faltam:
                saidas = comfy.executar(grafos.grafo_traducao(texto, contexto), timeout=600.0)
                novo = " ".join(str(saidas["mostra"]["text"][0]).split()).strip('"')
                if not novo:
                    raise comfy.ComfyError("a tradução veio vazia")
                cache[_chave(contexto + texto)] = novo
        except comfy.Cancelado:
            raise
        except (comfy.ComfyError, KeyError, IndexError) as e:
            avisar(f"não consegui traduzir ({e}); o texto vai em português")
        ARQUIVO_CACHE.parent.mkdir(parents=True, exist_ok=True)
        ARQUIVO_CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")
    return [cache.get(_chave(contexto + t), t) if t else t for t in textos]
