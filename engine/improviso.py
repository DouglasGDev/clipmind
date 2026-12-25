"""
Tempo de vídeo definido: quando o criador pede mais do que as falas ocupam, o episódio ganha
planos silenciosos. Antes de cada fala a câmera mostra o trabalho, os detalhes e as reações.

Os planos são inventados pelo LLM local, com a cena como contexto, e guardados ao lado do
episódio (`improviso.json`): produzir de novo repete os mesmos planos e o cache não gera nada
duas vezes. Sem LLM, um rodízio fixo feito da própria cena.
"""
from __future__ import annotations

import hashlib
import json
from math import ceil
from pathlib import Path
from typing import Callable

from engine import comfy, llm

PLANO_ALVO = 4.0  # segundos de um plano silencioso
PLANO_MINIMO = 2.0  # abaixo disso o movimento não tem tempo de acontecer
TIPOS = ("acao", "detalhe", "reacao", "objeto")


def quantos_planos(extra: float, maximo: float) -> tuple[int, float]:
    """Quantos planos cobrem `extra` segundos e quanto dura cada um (nunca acima de `maximo`)."""
    if extra < PLANO_MINIMO:
        return 0, 0.0
    quantos = max(1, round(extra / PLANO_ALVO), ceil(extra / (maximo - 0.2)))
    return quantos, extra / quantos


def repartir(quantos: int, falas_por_cena: list[int]) -> list[list[int]]:
    """
    Por cena, quantos planos entram antes de cada fala; a última vaga é o fim da cena.

    Primeiro a abertura das cenas, depois o caminho até as outras falas e por fim o fecho; com
    menos planos que vagas, eles se espalham pelo episódio inteiro.
    """
    vagas = [[0] * (falas + 1) for falas in falas_por_cena]
    aberturas = [(c, 0) for c in range(len(falas_por_cena))]
    meios = [(c, f) for c, falas in enumerate(falas_por_cena) for f in range(1, falas)]
    fechos = [(c, falas) for c, falas in enumerate(falas_por_cena)]
    faltam = quantos
    while faltam > 0:
        for grupo in (aberturas, meios, fechos):
            if not grupo or faltam <= 0:
                continue
            vezes = min(faltam, len(grupo))
            for i in range(vezes):
                cena, vaga = grupo[i * len(grupo) // vezes]
                vagas[cena][vaga] += 1
            faltam -= vezes
    return vagas


def rodizio(cena: dict, quantos: int) -> list[dict]:
    """Sem LLM: trabalho, mãos, reação e um canto do lugar, em rodízio."""
    gente = cena.get("personagens") or []
    poses = cena.get("poses") or {}
    acao = (cena.get("acao") or cena.get("visual") or "").strip().rstrip(".")
    planos = []
    for i in range(quantos):
        tipo = ("acao", "detalhe", "reacao", "objeto")[i % 4] if gente else "objeto"
        if tipo == "objeto":
            planos.append({
                "tipo": tipo, "poses": {}, "movimento": "",
                "o_que": "the tools and objects resting on the counter, seen up close",
            })
            continue
        quem = [gente[i // 4 % len(gente)]] if tipo == "reacao" else list(gente)
        planos.append({
            "tipo": tipo,
            "poses": {q: poses[q] for q in quem if poses.get(q)} or {
                q: "going on with what they were doing" for q in quem
            },
            "o_que": acao, "movimento": "",
        })
    return planos


_SISTEMA = """Você dirige uma série animada. O criador pediu um vídeo mais longo do que as falas:
invente planos SEM FALA que prolongam a cena até a próxima fala, mostrando mais detalhes.
Regras:
- Responda com exatamente a quantidade pedida, na ordem em que acontecem, todos diferentes.
- `tipo`: `acao` (alguém fazendo algo), `detalhe` (a câmera perto do que as mãos fazem),
  `reacao` (um personagem reage calado) ou `objeto` (um objeto ou canto do lugar, sem ninguém).
- `fazendo`: o que cada personagem visível faz neste plano, em INGLÊS, começando pelo verbo
  em -ing, coisa pequena e concreta, sem sair do lugar. Lista vazia em `objeto`.
- `o_que`: em INGLÊS, uma frase do que o plano mostra; em `objeto`, o objeto e o que há em volta.
- `movimento`: em INGLÊS, como isso se mexe, numa frase.
- Nos textos em inglês nunca escreva nome nem espécie dos personagens: use her ou him.
- Siga a ação e o lugar da cena; nada de personagem novo, texto na tela, explosão ou troca de
  roupa.
Responda SÓ com JSON neste formato (`quem` é o id do personagem):
{"planos": [{"tipo": "acao", "fazendo": [{"quem": "ID", "o_que": "wiping the scissors with a
cloth"}], "o_que": "her hands clean the scissors before the next cut", "movimento": "the cloth
slides along the blades"}]}"""


def _esquema(ids: list[str], quantos: int) -> dict:
    texto = {"type": "string"}

    def objeto(campos: dict) -> dict:
        return {"type": "object", "properties": campos, "required": list(campos),
                "additionalProperties": False}

    fazendo = objeto({"quem": {"type": "string", "enum": ids or [""]}, "o_que": texto})
    plano = objeto({
        "tipo": {"type": "string", "enum": list(TIPOS)},
        "fazendo": {"type": "array", "maxItems": 3, "items": fazendo},
        "o_que": texto,
        "movimento": texto,
    })
    return objeto({"planos": {"type": "array", "minItems": quantos, "maxItems": quantos,
                              "items": plano}})


def _limpo(plano: dict, ids: list[str]) -> dict | None:
    """O plano do LLM no formato do motor; `None` quando não dá para filmar."""
    if not isinstance(plano, dict) or plano.get("tipo") not in TIPOS:
        return None
    o_que = " ".join(str(plano.get("o_que") or "").split())
    if not o_que:
        return None
    fazendo = plano.get("fazendo") or []
    if isinstance(fazendo, dict):  # sem schema (LM Studio pelo CLI) o modelo às vezes resume
        fazendo = [{"quem": q, "o_que": t} for q, t in fazendo.items()]
    poses = {
        f["quem"]: " ".join(str(f.get("o_que") or "").split())
        for f in fazendo
        if isinstance(f, dict) and f.get("quem") in ids and f.get("o_que")
    }
    if plano["tipo"] != "objeto" and not poses:
        return None
    return {"tipo": plano["tipo"], "poses": {} if plano["tipo"] == "objeto" else poses,
            "o_que": o_que, "movimento": " ".join(str(plano.get("movimento") or "").split())}


def _inventar(cena: dict, quantos: int, ja: list[dict], modelo: str, provedor) -> list[dict]:
    ids = list(cena.get("personagens") or [])
    pedido = [
        f"Lugar: {cena.get('lugar') or 'o mesmo das outras cenas'}",
        f"O que aparece: {cena.get('visual') or ''}",
        f"Ação da cena: {cena.get('acao') or ''}",
        "Personagens visíveis: " + ("; ".join(
            f"{i} = {cena['aparencias'].get(i, i)}" for i in ids
        ) or "ninguém"),
        "Falas da cena: " + " / ".join(cena.get("falas") or []),
    ]
    if ja:
        pedido.append("Já existem, não repita: " + " | ".join(p["o_que"] for p in ja))
    pedido.append(f"Invente {quantos} plano(s) sem fala.")
    bruto = llm.chat_json(
        system=_SISTEMA, user="\n".join(pedido), modelo=modelo, temperatura=0.8,
        schema=_esquema(ids, quantos), nome_schema="planos", p=provedor,
    )
    itens = bruto.get("planos") if isinstance(bruto, dict) else None
    return [limpo for p in itens or [] if (limpo := _limpo(p, ids))][:quantos]


def _chave(cena: dict) -> str:
    partes = [cena.get(c) for c in ("lugar", "visual", "acao", "poses", "personagens", "falas")]
    return hashlib.sha256(json.dumps(partes, ensure_ascii=False).encode("utf-8")).hexdigest()[:24]


def planos_silenciosos(
    cenas: list[dict], quantos: list[int], arquivo: Path,
    avisar: Callable[[str], None] = lambda _t: None, modelo: str = "",
) -> list[list[dict]]:
    """
    Os planos sem fala de cada cena, `quantos[i]` para a cena i.

    O que já foi inventado fica em `arquivo`: pedir menos tempo usa o começo da lista, pedir
    mais só inventa o que falta.
    """
    try:
        guardado = json.loads(arquivo.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        guardado = {}
    faltam = [
        i for i, (cena, n) in enumerate(zip(cenas, quantos))
        if len(guardado.get(_chave(cena), [])) < n
    ]
    if faltam:
        avisar(f"inventando os planos sem fala de {len(faltam)} cena(s)")
        try:
            if comfy.no_ar():
                comfy.liberar()  # o LLM precisa da placa mais que o gerador parado
            provedor = llm.com_formato_garantido()
            with llm.sem_ocupar_a_placa(provedor):
                for i in faltam:
                    lista = list(guardado.get(_chave(cenas[i]), []))
                    antes = len(lista)
                    for _tentativa in range(2):  # o que veio fora do formato é pedido de novo
                        comfy.conferir_cancelamento()
                        if len(lista) >= quantos[i]:
                            break
                        lista += _inventar(
                            cenas[i], quantos[i] - len(lista), lista, modelo, provedor
                        )
                    if len(lista) > antes:  # fecha e grava, para repetir igual depois
                        guardado[_chave(cenas[i])] = lista + rodizio(cenas[i], quantos[i] - len(lista))
        except comfy.Cancelado:
            raise
        except Exception as e:  # sem LLM o episódio ainda precisa sair no tempo pedido
            avisar(f"o LLM local não respondeu ({e}); uso o rodízio de planos da própria cena")
        arquivo.parent.mkdir(parents=True, exist_ok=True)
        arquivo.write_text(json.dumps(guardado, ensure_ascii=False, indent=2), encoding="utf-8")
    saida = []
    for cena, n in zip(cenas, quantos):
        planos = guardado.get(_chave(cena), [])[:n]
        saida.append(planos + rodizio(cena, n - len(planos)))
    return saida
