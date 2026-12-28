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


# o tradutor pequeno erra bicho (medido em 2026-12-26: "jabuti" virou pombo e "galo" sumiu)
_BICHOS_PT = dict(par.split("=") for par in (
    "abelha=bee arara=macaw bode=goat boi=ox burro=donkey cabra=goat cachorra=dog cachorro=dog "
    "capivara=capybara caracol=snail caranguejo=crab cavalo=horse cobra=snake coelha=rabbit "
    "coelho=rabbit coruja=owl elefante=elephant esquilo=squirrel flamingo=flamingo formiga=ant "
    "galinha=hen galo=rooster ganso=goose garça=heron gata=cat gato=cat gavião=hawk girafa=giraffe "
    "jabuti=tortoise jacaré=alligator javali=boar lagarto=lizard leoa=lioness leão=lion lobo=wolf "
    "lontra=otter macaco=monkey morcego=bat onça=jaguar ovelha=sheep papagaio=parrot pato=duck "
    "pavão=peacock peixe=fish pinguim=penguin pombo=pigeon porco=pig preguiça=sloth quati=coati "
    "raposa=fox rato=mouse sagui=marmoset sapo=frog tamanduá=anteater tartaruga=turtle tatu=armadillo "
    "texugo=badger tigre=tiger tucano=toucan urso=bear urubu=vulture vaca=cow veado=deer"
).split())
_GENTE_PT = frozenset("homem mulher menino menina pessoa garoto garota criança bebê".split())


def bicho_principal(texto: str) -> tuple[str, str]:
    """O bicho que o personagem É (nas primeiras palavras), em português e em inglês."""
    for palavra in re.findall(r"[^\W\d_]+", (texto or "").lower())[:4]:
        if palavra in _GENTE_PT:  # "um menino com um gato": o gato não é o personagem
            break
        if palavra in _BICHOS_PT:
            return palavra, _BICHOS_PT[palavra]
    return "", ""


def personagem_para_ingles(texto: str, avisar: Callable[[str], None] = lambda _t: None) -> str:
    """A aparência em inglês, sem deixar o tradutor trocar o bicho."""
    palavra, bicho = bicho_principal(texto)
    if not palavra or not parece_portugues(texto):
        return para_ingles([texto], avisar)[0]
    tem = re.compile(rf"\b{bicho}\b", re.IGNORECASE)
    pronto = _ler_cache().get(_chave(texto))
    if pronto and tem.search(pronto):  # já saiu certo antes: mesma frase, mesmos quadros
        return pronto
    trocado = re.sub(rf"\b{palavra}\b", bicho, texto, count=1, flags=re.IGNORECASE)
    ingles = para_ingles([trocado], avisar)[0]
    return ingles if tem.search(ingles) else f"a {bicho}: {ingles}"
