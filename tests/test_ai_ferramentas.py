"""
Testes do laço de ferramentas (`ai_ferramentas`) que os dois agentes compartilham.

O turno de conversa com o modelo é a única parte do editor que traduz Python para
JSON Schema e volta para `role="tool"`: se esse contrato falha, o modelo não tem
como editar a timeline. É daqui que saem as definições, a execução tolerante a
erro, o teto de rodadas e o prazo do turno — o que os testes de cada agente
(`test_timeline_agent`, `test_api`) exercitam só de passagem.

O servidor é o OpenAI-compatível de loopback do conftest, então roda o pedido HTTP
de verdade, com o roster e o `tools` que sobem na fio.
"""

import asyncio
import json
import time
from typing import Optional

import pytest

from conftest import ServidorLLM, apontar_provedor, chamada_de, porta_livre, resposta_de

from engine import ai_ferramentas
from engine import llm


def _roda(coro):
    """Cada teste abre o próprio event loop; não dependemos de plugin asyncio."""
    return asyncio.run(coro)


async def _nada(evento: dict) -> None:
    return None


# ------------------------------------------------------------------- esquema


def _ferramenta(project_id: str, duracao: float = 1.5, marcado: bool = False,
                opcional: Optional[str] = None, alvos: Optional[list[str]] = None,
                mapa: Optional[dict] = None) -> str:
    """
    Uma ferramenta de exemplo para o esquema.

    Args:
        project_id: o projeto alvo da edição
        duracao: quantos segundos
            de material, com continuação recuada
        marcado: ligar ou não a faixa
    """
    return json.dumps({"ok": True, "project_id": project_id})


def _sem_argumento() -> str:
    """Ferramenta que não pede nada."""
    return json.dumps({"ok": True})


def test_esquema_traduz_as_anotacoes_em_json_schema():
    parametros = ai_ferramentas.esquema(_ferramenta)["function"]["parameters"]

    assert parametros["additionalProperties"] is False
    tipos = {n: p["type"] for n, p in parametros["properties"].items()}
    assert tipos == {
        "project_id": "string",
        "duracao": "number",
        "marcado": "boolean",
        "opcional": "string",
        "alvos": "array",
        "mapa": "object",
    }
    # só quem não tem padrão é obrigatório: o modelo pode omitir o resto
    assert parametros["required"] == ["project_id"]


def test_esquema_aproveita_a_docstring_para_descrever_o_que_o_modelo_ve():
    definicao = ai_ferramentas.esquema(_ferramenta)
    parametros = definicao["function"]["parameters"]["properties"]

    # o primeiro parágrafo, não o resto do texto
    assert definicao["function"]["name"] == "_ferramenta"
    assert definicao["function"]["description"] == "Uma ferramenta de exemplo para o esquema."
    assert parametros["project_id"]["description"] == "o projeto alvo da edição"
    # a linha recuada depois do item entra na descrição dele
    assert parametros["duracao"]["description"] == (
        "quantos segundos de material, com continuação recuada"
    )
    # sem bloco Args o nome faz as vezes de descrição, e nada é inventado
    assert parametros["mapa"]["description"] == "mapa"


def test_esquema_de_funcao_sem_parametros_nao_inventa_obrigatorios():
    parametros = ai_ferramentas.esquema(_sem_argumento)["function"]["parameters"]

    assert parametros["properties"] == {}
    assert "required" not in parametros


def test_definicoes_preservam_a_ordem_e_um_item_por_ferramenta():
    defs = ai_ferramentas.definicoes([_ferramenta, _sem_argumento])

    assert [d["function"]["name"] for d in defs] == ["_ferramenta", "_sem_argumento"]


# ----------------------------------------------------------------- execução


def test_chamar_recusa_ferramenta_inexistente_sem_quebrar_o_turno():
    devolvido = json.loads(ai_ferramentas.chamar([_ferramenta], "apaga_tudo", {}))

    assert devolvido["ok"] is False
    assert "apaga_tudo" in devolvido["erro"]
    assert "_ferramenta" in devolvido["erro"], "o modelo precisa da lista do que existe"


def test_chamar_recusa_argumento_fora_da_assinatura():
    bruto = ai_ferramentas.chamar([_ferramenta], "_ferramenta", {"project_id": "p", "force": True})
    devolvido = json.loads(bruto)

    assert devolvido["ok"] is False
    assert "force" in devolvido["erro"] and "project_id" in devolvido["erro"]


def test_chamar_transforma_excecao_do_motor_em_resultado_legivel():
    def explode(project_id: str) -> str:
        """Ferramenta que falha dentro do motor."""
        raise RuntimeError("mídia ausente")

    devolvido = json.loads(ai_ferramentas.chamar([explode], "explode", {"project_id": "p"}))

    assert devolvido["ok"] is False
    assert "RuntimeError" in devolvido["erro"] and "mídia ausente" in devolvido["erro"]


def test_chamar_aceita_argumentos_ausentes_como_objeto_vazio():
    assert json.loads(ai_ferramentas.chamar([_sem_argumento], "_sem_argumento", None)) == {"ok": True}


def test_chamar_recusa_argumentos_que_nao_sao_objeto():
    bruto = ai_ferramentas.chamar([_ferramenta], "_ferramenta", "isso não é objeto")

    assert json.loads(bruto)["ok"] is False


@pytest.mark.parametrize(
    "bruto,esperado",
    [
        ({"project_id": "p"}, {"project_id": "p"}),
        ('{"project_id": "p"}', {"project_id": "p"}),
        ("", {}),
        ("{{{ json quebrado", "{{{ json quebrado"),
        (None, {}),
        ([1, 2], [1, 2]),
    ],
)
def test_argumentos_de_aceita_os_dois_formatos_que_os_servidores_enviam(bruto, esperado):
    chamada = {"function": {"name": "x", "arguments": bruto}}

    assert ai_ferramentas._argumentos_de(chamada) == esperado


def test_argumentos_de_sem_bloco_function_devolve_objeto_vazio():
    assert ai_ferramentas._argumentos_de({}) == {}


# -------------------------------------------------------------------- turno


def test_turno_envia_as_definicoes_e_a_escolha_automatica(monkeypatch):
    with ServidorLLM([resposta_de("pronto")]) as srv:
        apontar_provedor(monkeypatch, srv.base_url)
        _roda(ai_ferramentas.rodar_turno(
            historico=[{"role": "system", "content": "s"}], fns=[_ferramenta],
            on_event=_nada, texto="mexe aí",
        ))

    pedido = srv.pedidos[0]["json"]
    assert pedido["model"] == "qwen-3.5-27b"
    assert pedido["tool_choice"] == "auto"
    assert [d["function"]["name"] for d in pedido["tools"]] == ["_ferramenta"]
    assert [m["role"] for m in pedido["messages"]] == ["system", "user"]


def test_turno_muta_o_historico_no_lugar_e_devolve_o_texto(monkeypatch):
    historico = [{"role": "system", "content": "s"}]
    with ServidorLLM([resposta_de("pronto")]) as srv:
        apontar_provedor(monkeypatch, srv.base_url)
        resposta = _roda(ai_ferramentas.rodar_turno(
            historico=historico, fns=[], on_event=_nada, texto="oi",
            contexto="(projeto x)\n\n",
        ))

    assert resposta == "pronto"
    assert historico[1] == {"role": "user", "content": "(projeto x)\n\noi"}
    assert historico[2] == {"role": "assistant", "content": "pronto"}
    assert srv.pedidos[0]["json"]["messages"][-1]["content"] == "(projeto x)\n\noi"


def test_a_ultima_rodada_tira_as_ferramentas_para_forcar_um_resumo(monkeypatch):
    """Teto de rodadas é GPU local repetida: a última ida tem de vir sem `tools`."""
    rodadas = [
        resposta_de(chamadas=(chamada_de("_ferramenta", {"project_id": "p"}),)),
        resposta_de(chamadas=(chamada_de("_ferramenta", {"project_id": "p"}),)),
        resposta_de("resumo do que fiz"),
    ]
    with ServidorLLM(rodadas) as srv:
        apontar_provedor(monkeypatch, srv.base_url)
        resposta = _roda(ai_ferramentas.rodar_turno(
            historico=[], fns=[_ferramenta], on_event=_nada, texto="faz", teto_rodadas=3,
        ))

    assert ["tools" in p["json"] for p in srv.pedidos] == [True, True, False]
    assert resposta == "resumo do que fiz"


def test_o_texto_que_vem_junto_da_ferramenta_nao_se_perde(monkeypatch):
    eventos: list[dict] = []

    async def coletar(evento: dict) -> None:
        eventos.append(evento)

    rodadas = [
        resposta_de("vou mexer", chamadas=(chamada_de("_ferramenta", {"project_id": "p"}),)),
        resposta_de("mexi"),
    ]
    with ServidorLLM(rodadas) as srv:
        apontar_provedor(monkeypatch, srv.base_url)
        resposta = _roda(ai_ferramentas.rodar_turno(
            historico=[], fns=[_ferramenta], on_event=coletar, texto="faz",
        ))

    assert resposta == "mexi"
    assert [e["kind"] for e in eventos] == ["text", "tool_call", "tool_result", "text"]
    assert eventos[0]["text"] == "vou mexer"
    assert eventos[1]["args"] == {"project_id": "p"}
    assert json.loads(eventos[2]["result"]) == {"ok": True, "project_id": "p"}
    # a resposta da ferramenta entra na conversa com o id que o modelo deu
    ferramenta = [m for m in srv.pedidos[1]["json"]["messages"] if m["role"] == "tool"][0]
    assert ferramenta["tool_call_id"] == "call_1"
    assert json.loads(ferramenta["content"]) == {"ok": True, "project_id": "p"}


def test_um_turno_devora_o_prazo_na_ferramenta_e_avisa_com_o_que_havia(monkeypatch):
    """
    O prazo pode estourar dentro de uma ferramenta (render, FFmpeg), não só na ida
    ao modelo: o laço tem de parar e devolver o texto já dito em vez de fingir fim.
    """
    def dorme() -> str:
        """Ferramenta lenta de propósito."""
        time.sleep(0.6)
        return json.dumps({"ok": True})

    rodadas = [
        resposta_de("andamento", chamadas=(chamada_de("dorme", {}),)),
        resposta_de("fim"),
    ]
    with ServidorLLM(rodadas) as srv:
        apontar_provedor(monkeypatch, srv.base_url)
        with pytest.raises(ai_ferramentas.PrazoEsgotado) as erro:
            _roda(ai_ferramentas.rodar_turno(
                historico=[], fns=[dorme], on_event=_nada, texto="demora", prazo=0.5,
            ))

    assert "0.5s" in str(erro.value), "prazo fracionário tem de aparecer inteiro"
    assert erro.value.resposta_parcial == "andamento"
    assert len(srv.pedidos) == 1, "com o prazo gasto a rodada seguinte nem começa"


def test_enquanto_o_modelo_pensa_sai_um_aviso_com_o_tempo_medido(monkeypatch):
    """
    Um 27B na VRAM leva dezenas de segundos. Sem o batimento a página parece
    travada; o evento traz o tempo real, não um percentual inventado.
    """
    eventos: list[dict] = []

    async def coletar(evento: dict) -> None:
        eventos.append(evento)

    monkeypatch.setattr(ai_ferramentas, "RITMO_ESPERA", 0.05)
    with ServidorLLM([resposta_de("oi")], demora=0.25) as srv:
        apontar_provedor(monkeypatch, srv.base_url)
        _roda(ai_ferramentas.rodar_turno(
            historico=[], fns=[], on_event=coletar, texto="ola",
        ))

    esperas = [e for e in eventos if e["kind"] == "waiting"]
    assert len(esperas) >= 2, "o batimento precisa se repetir durante a espera"
    assert all(e["rodada"] == 1 and isinstance(e["segundos"], int) for e in esperas)
    assert [e["kind"] for e in eventos if e["kind"] != "waiting"] == ["text"]
    _roda(asyncio.sleep(0.15))
    assert len([e for e in eventos if e["kind"] == "waiting"]) == len(esperas), (
        "o batimento morre com a ida, sem deixar tarefa solta no loop"
    )


def test_um_handler_de_eventos_que_quebra_nao_derruba_o_turno(monkeypatch):
    vistas: list[dict] = []

    async def estoura(evento: dict) -> None:
        vistas.append(evento)
        raise ValueError("interface com bug")

    with ServidorLLM([resposta_de("oi")]) as srv:
        apontar_provedor(monkeypatch, srv.base_url)
        resposta = _roda(ai_ferramentas.rodar_turno(
            historico=[], fns=[], on_event=estoura, texto="ola",
        ))

    assert resposta == "oi"
    assert [e["kind"] for e in vistas] == ["text"]


def test_servidor_fora_do_ar_sobe_LlError_e_nao_gira_para_sempre(monkeypatch):
    apontar_provedor(monkeypatch, f"http://127.0.0.1:{porta_livre()}/v1")

    with pytest.raises(llm.LlError) as erro:
        _roda(ai_ferramentas.rodar_turno(
            historico=[], fns=[], on_event=_nada, texto="ola",
        ))
    assert "inacessível" in str(erro.value).lower()


def test_modelo_apontado_fora_da_lista_recusa_antes_de_gastar_gpu(monkeypatch):
    with ServidorLLM([resposta_de("oi")], modelos=("qwen-3.5-27b",)) as srv:
        apontar_provedor(monkeypatch, srv.base_url)
        with pytest.raises(llm.LlError) as erro:
            _roda(ai_ferramentas.rodar_turno(
                historico=[], fns=[], on_event=_nada, texto="ola", modelo="llama-de-mentira",
            ))

    assert "qwen-3.5-27b" in str(erro.value)
    assert srv.pedidos == [], "a recusa acontece antes de qualquer pedido de geração"
