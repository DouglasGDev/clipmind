"""
Laço de ferramentas do agente sobre o provedor de IA escolhido.

Uma função Python vira ferramenta do modelo em dois passos: `esquema()` lê a
assinatura e o bloco `Args:` da docstring e produz o JSON Schema que vai no
pedido; `rodar_turno()` conduz o diálogo — o modelo pede `tool_calls`, `chamar()`
executa, o resultado volta como `role="tool"` e segue até sair resposta em texto.

Nada aqui usa o SDK do LM Studio: ele não envia token e trava no parser de URL
desta máquina (ver `engine/llm.py`). Qualquer servidor OpenAI-compatível atende o
mesmo laço — LM Studio, Ollama ou um endpoint próprio.

O laço é assíncrono mas o transporte é bloqueante: cada ida ao modelo e cada
ferramenta rodam em thread, e enquanto o modelo pensa sai um evento `waiting` com
o tempo real decorrido, para a interface não parecer travada num modelo de 27B.
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import json
import logging
import os
import time
import typing
from typing import Any, Awaitable, Callable, Optional, Sequence

from engine import llm
from engine.ai_provedores import Provedor

logger = logging.getLogger("clipmind.ai_ferramentas")

# Doze rodadas de ferramenta é o teto de um turno: passa disso o modelo costuma
# estar repetindo a mesma edição, e cada rodada é GPU local.
TETO_RODADAS = int(os.getenv("CLIPMIND_TOOL_ROUNDS", "12"))

# Um turno completo são várias rodadas em VRAM; o padrão é generoso e o chamador
# pode apertar por provedor (CLIPMIND_TURN_TIMEOUT existia antes e continua aqui).
PRAZO_TURNO = float(os.getenv("CLIPMIND_TURN_TIMEOUT", "900"))

# De quanto em quanto tempo avisar "ainda esperando", em segundos.
RITMO_ESPERA = 3.0

_TIPOS = {str: "string", int: "integer", float: "number", bool: "boolean"}


class PrazoEsgotado(RuntimeError):
    """
    O turno estourou o prazo sem resposta final.

    O chamador traduz para o erro da sua interface — só o laço sabe quanto tempo
    foi; só o chamador sabe o que dizer ao usuário do seu produto.
    """

    def __init__(self, mensagem: str, resposta_parcial: str = ""):
        super().__init__(mensagem)
        self.resposta_parcial = resposta_parcial


# ------------------------------------------------------------------ esquema


def _tipo_de(anotacao: Any, default: Any) -> str:
    """
    O `type` JSON Schema de um parâmetro anotado.

    `Optional[float]` é `number` (o `None` só diz que pode faltar), e o mesmo vale
    para `Optional[list[str]]`, que é `array` — desempacotar o Union e esquecer de
    reolhar a origem é como um `alvos: list` virar string e o modelo escrever um
    objeto onde a ferramenta esperava uma lista. Sem anotação útil, cai no tipo do
    valor padrão — e na ausência dos dois, string, que é o que o modelo pode
    escrever sem medo.
    """
    origem = typing.get_origin(anotacao)
    if origem is typing.Union:
        opcoes = [t for t in typing.get_args(anotacao) if t is not type(None)]
        anotacao = opcoes[0] if len(opcoes) == 1 else str
        origem = typing.get_origin(anotacao)
    if isinstance(anotacao, type) and anotacao in _TIPOS:
        return _TIPOS[anotacao]
    if anotacao is list or origem is list:
        return "array"
    if anotacao is dict or origem is dict:
        return "object"
    return _TIPOS.get(type(default), "string")


def _descricao(fn: Callable) -> str:
    """O primeiro parágrafo da docstring: é o que o modelo lê para escolher a ferramenta."""
    doc = inspect.getdoc(fn) or ""
    paragrafo: list[str] = []
    for linha in doc.splitlines():
        if linha.strip().rstrip(":") in ("Args", "Returns", "Raises", "Yields", "Note"):
            break
        if not linha.strip():
            if paragrafo:
                break
            continue
        paragrafo.append(linha.strip())
    texto = " ".join(paragrafo).strip()
    return (texto or fn.__name__)[:600]


def _descricoes_args(doc: str) -> dict[str, str]:
    """
    O bloco `Args:` da docstring em {nome: descrição}.

    Aceita a forma `nome: texto` com continuação recuada na linha seguinte, que é
    como as ferramentas do editor estão escritas hoje.
    """
    linhas = doc.splitlines()
    try:
        inicio = next(i for i, l in enumerate(linhas) if l.strip().rstrip(":") == "Args")
    except StopIteration:
        return {}

    saida: dict[str, str] = {}
    atual = ""
    recuo = 0
    for linha in linhas[inicio + 1:]:
        if not linha.strip():
            continue
        indent = len(linha) - len(linha.lstrip())
        nome, _, resto = linha.strip().partition(":")
        eh_item = "_" in nome or nome.islower() and " " not in nome and resto
        if indent > recuo and atual and not eh_item:
            saida[atual] = f"{saida[atual]} {linha.strip()}".strip()
            continue
        if not resto:
            break
        recuo = indent
        atual = nome.strip()
        saida[atual] = resto.strip()
    return saida


def esquema(fn: Callable) -> dict:
    """A definição OpenAI-compatível de uma função Python virou ferramenta."""
    doc = inspect.getdoc(fn) or ""
    docs = _descricoes_args(doc)
    assinatura = inspect.signature(fn)
    propiedades: dict[str, dict] = {}
    obrigatorios: list[str] = []
    for nome, param in assinatura.parameters.items():
        item: dict[str, Any] = {
            "type": _tipo_de(param.annotation, param.default),
            "description": docs.get(nome) or nome,
        }
        if param.default is not inspect.Parameter.empty and param.default is not None:
            item["default"] = param.default
        if param.default is inspect.Parameter.empty:
            obrigatorios.append(nome)
        propiedades[nome] = item

    parametros: dict[str, Any] = {
        "type": "object",
        "properties": propiedades,
        "additionalProperties": False,
    }
    if obrigatorios:
        parametros["required"] = obrigatorios
    return {
        "type": "function",
        "function": {
            "name": fn.__name__,
            "description": _descricao(fn),
            "parameters": parametros,
        },
    }


def definicoes(fns: Sequence[Callable]) -> list[dict]:
    """As definições de um conjunto de ferramentas, na ordem dada."""
    return [esquema(fn) for fn in fns]


# ---------------------------------------------------------------- execução


def _erro(mensagem: str) -> str:
    return json.dumps({"ok": False, "erro": mensagem}, ensure_ascii=False)


def chamar(fns: Sequence[Callable], nome: str, argumentos: Any) -> str:
    """
    Executa a ferramenta pedida pelo modelo e devolve o texto do resultado.

    Todo caminho devolve JSON: ferramenta inexistente, argumento fora da
    assinatura e exceção do motor voltam como `{"ok": false, "erro": ...}` para o
    modelo se corrigir na rodada seguinte em vez de derrubar o turno.
    """
    alvo = next((fn for fn in fns if fn.__name__ == nome), None)
    nomes = sorted(fn.__name__ for fn in fns)
    if alvo is None:
        return _erro(
            f"A ferramenta {nome!r} não existe. Disponíveis: {', '.join(nomes)}."
        )
    if argumentos is None:
        argumentos = {}
    if not isinstance(argumentos, dict):
        return _erro(
            f"Os argumentos de {nome} precisam ser um objeto JSON; veio "
            f"{type(argumentos).__name__}."
        )
    aceitos = inspect.signature(alvo).parameters
    sobras = [k for k in argumentos if k not in aceitos]
    if sobras:
        return _erro(
            f"{nome} não aceita {', '.join(sorted(sobras))}. "
            f"Aceita: {', '.join(aceitos) or 'nenhum argumento'}."
        )
    try:
        return str(alvo(**argumentos))
    except TypeError as e:
        return _erro(f"{nome} recebeu argumentos errados: {e}")
    except Exception as e:  # o motor lança ProjectError, RenderError, OSError de disco
        logger.exception("a ferramenta %s quebrou", nome)
        return _erro(f"{nome} falhou ({type(e).__name__}): {e}")


def _argumentos_de(chamada: dict) -> Any:
    """
    O `arguments` do wire: um objeto, ou uma string JSON (servidores variam).

    `""` e `None` são "sem argumentos"; o resto que não é objeto passa como veio
    para `chamar()` dizer, na cara do modelo, que ferramenta espera um objeto JSON
    — engolir aqui viraria uma reclamação de argumento obrigatório faltando.
    """
    brutos = (chamada.get("function") or {}).get("arguments")
    if isinstance(brutos, dict):
        return brutos
    if isinstance(brutos, str):
        if not brutos.strip():
            return {}
        try:
            return json.loads(brutos)
        except json.JSONDecodeError:
            return brutos
    if brutos is None:
        return {}
    return brutos


# -------------------------------------------------------------------- turno


async def _emitir(
    on_event: Callable[[dict], Awaitable[None]], event: dict
) -> None:
    try:
        await on_event(event)
    except Exception:
        logger.exception("o handler de eventos falhou em %s", event.get("kind"))


async def _espera_ativa(
    on_event: Callable[[dict], Awaitable[None]], inicio: float, rodada: int
) -> None:
    """Avisa, a cada RITMO_ESPERA, quanto tempo o modelo está demorando de verdade."""
    while True:
        await asyncio.sleep(RITMO_ESPERA)
        await _emitir(
            on_event,
            {
                "kind": "waiting",
                "segundos": round(time.monotonic() - inicio),
                "rodada": rodada,
            },
        )


async def _ida_ao_modelo(
    mensagens: list[dict],
    modelo: str,
    temperatura: float,
    defs: Optional[list[dict]],
    prazo_restante: float,
    prov: Provedor,
    on_event: Callable[[dict], Awaitable[None]],
    inicio: float,
    rodada: int,
) -> dict:
    ritmo = asyncio.create_task(_espera_ativa(on_event, inicio, rodada))
    try:
        return await asyncio.to_thread(
            llm.completar,
            mensagens,
            modelo=modelo,
            temperatura=temperatura,
            ferramentas=defs,
            p=prov,
            timeout=prazo_restante,
        )
    finally:
        ritmo.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await ritmo


async def rodar_turno(
    *,
    historico: list[dict],
    fns: Sequence[Callable],
    on_event: Callable[[dict], Awaitable[None]],
    texto: str,
    contexto: str = "",
    modelo: str = "",
    temperatura: float = 0.3,
    teto_rodadas: int = TETO_RODADAS,
    prazo: float = PRAZO_TURNO,
    provedor: Optional[Provedor] = None,
) -> str:
    """
    Um turno completo: pede, executa, devolve o resultado, repete até haver resposta.

    `historico` é a conversa em formato OpenAI (system primeiro) e é mutado no
    lugar — quem chama guarda a lista por projeto e recupera no turno seguinte.
    Devolve o último texto do modelo; `''` quando ele só mexeu em ferramentas.

    Na última rodada as ferramentas somem do pedido: em vez de mais uma edição, o
    modelo é obrigado a resumir o que fez, e o usuário recebe uma resposta.
    """
    prov = llm.provedor(provedor)
    alvo = llm.escolher_modelo(modelo, prov)
    defs = definicoes(fns)
    historico.append({"role": "user", "content": (contexto + texto) if contexto else texto})

    inicio = time.monotonic()
    resposta = ""
    for rodada in range(1, teto_rodadas + 1):
        restante = prazo - (time.monotonic() - inicio)
        if restante <= 0:
            break
        ultima = rodada == teto_rodadas
        escolha = await _ida_ao_modelo(
            historico, alvo, temperatura, None if ultima else defs,
            restante, prov, on_event, inicio, rodada,
        )
        msg = escolha.get("message") or {}
        chamadas = [] if ultima else (msg.get("tool_calls") or [])
        texto_msg = llm._texto_da_mensagem(msg)

        historico.append({
            "role": "assistant",
            "content": msg.get("content") if texto_msg else None,
            **({"tool_calls": chamadas} if chamadas else {}),
        })
        if texto_msg:
            resposta = texto_msg
            await _emitir(on_event, {"kind": "text", "text": texto_msg})
        if not chamadas:
            return resposta

        for chamada in chamadas:
            nome = str((chamada.get("function") or {}).get("name") or "")
            argumentos = _argumentos_de(chamada)
            await _emitir(on_event, {"kind": "tool_call", "name": nome, "args": argumentos})
            resultado = await asyncio.to_thread(chamar, fns, nome, argumentos)
            await _emitir(on_event, {"kind": "tool_result", "name": nome, "result": resultado})
            historico.append({
                "role": "tool",
                "tool_call_id": str(chamada.get("id") or nome),
                "name": nome,
                "content": resultado,
            })

    raise PrazoEsgotado(
        f"O turno foi interrompido após {prazo:g}s sem concluir. "
        "O modelo pode estar carregando na VRAM ou preso repetindo ferramenta; "
        "tente um pedido menor ou aumente o prazo do provedor.",
        resposta,
    )
