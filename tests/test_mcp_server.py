"""
Testes do servidor MCP do editor (`engine/mcp_server.py`).

Rodam pelo protocolo real, em memória: `initialize`, `list_tools` e `call_tool`
do próprio SDK do MCP, sem stub de transporte. É a prova de que a IDE enxerga as
mesmas ferramentas que o agente interno chama, com as mesmas respostas.
"""

import asyncio
import inspect
import json

import pytest

pytest.importorskip(
    "mcp.server.fastmcp",
    reason="pacote `mcp` ausente — rode `pip install -r requirements.txt`",
)

from mcp.shared.memory import create_connected_server_and_client_session  # noqa: E402

from engine import mcp_server  # noqa: E402
from engine import timeline_agent  # noqa: E402


def _alvo(func):
    return getattr(func, "__wrapped__", func)


def _sessao(acao):
    """Servidor e cliente reais: abre, inicializa, roda `acao`, devolve o resultado."""
    async def correr():
        async with create_connected_server_and_client_session(
            mcp_server.criar_servidor()
        ) as cliente:
            init = await cliente.initialize()
            resultado = acao(cliente, init)
            return await resultado if inspect.isawaitable(resultado) else resultado

    return asyncio.run(correr())


def _texto(resultado) -> str:
    return "".join(part.text for part in resultado.content if part.type == "text")


def test_o_mcp_exoe_as_mesmas_ferramentas_do_agente():
    ferramentas = _sessao(lambda cliente, init: cliente.list_tools())
    assert sorted(f.name for f in ferramentas.tools) == sorted(
        _alvo(f).__name__ for f in timeline_agent.TOOLS
    )


def test_toda_ferramenta_chega_com_a_descricao_da_docstring():
    ferramentas = _sessao(lambda cliente, init: cliente.list_tools()).tools
    assert len(ferramentas) == len(timeline_agent.TOOLS)
    for ferramenta in ferramentas:
        doc = _alvo(getattr(timeline_agent, ferramenta.name)).__doc__ or ""
        esperado = doc.strip().split("\n\n")[0].replace("\n", " ").strip()
        assert ferramenta.description == esperado, ferramenta.name
        assert len(esperado) > 20, f"{ferramenta.name} chegou sem descrição útil"


def test_o_servidor_se_identifica_e_entrega_as_instrucoes():
    init = _sessao(lambda cliente, init: init)
    assert init.serverInfo.name == mcp_server.NOME_SERVIDOR
    assert "não destrutivo" in (init.instructions or "")


def test_criar_projeto_pelo_mcp_passa_pelo_motor(loja):
    resultado = _sessao(
        lambda cliente, init: cliente.call_tool(
            "create_edit_project",
            {"name": "Pelo MCP", "width": 1080, "height": 1920, "fps": 30},
        )
    )
    assert not resultado.isError
    dados = json.loads(_texto(resultado))
    assert dados["ok"] is True
    assert loja.get(dados["project_id"])["name"] == "Pelo MCP"


def test_o_mcp_devolve_o_erro_do_motor_sem_explotar(loja):
    resultado = _sessao(
        lambda cliente, init: cliente.call_tool(
            "inspect_edit_project", {"project_id": "p_inexistente"}
        )
    )
    dados = json.loads(_texto(resultado))
    assert dados["ok"] is False
    assert "ID de projeto inválido" in dados["erro"]


def test_as_skills_do_repo_estao_acessiveis_pelo_mcp():
    async def correr():
        async with create_connected_server_and_client_session(
            mcp_server.criar_servidor()
        ) as cliente:
            await cliente.initialize()
            catalogo = await cliente.call_tool("list_editor_skills", {})
            carga = await cliente.call_tool("load_editor_skill", {"name": "shorts-pipeline"})
            return catalogo, carga

    catalogo, carga = asyncio.run(correr())
    assert "shorts-pipeline" in {i["name"] for i in json.loads(_texto(catalogo))["skills"]}
    corpo = _texto(carga)
    assert "## 1. Objetivo" in corpo and "## 10." in corpo


def test_main_check_lista_as_ferramentas_sem_subir_transporte(capsys):
    assert mcp_server.main(["--check"]) == 0
    saida = capsys.readouterr().out
    assert "21 ferramentas" in saida
    assert "validate_timeline" in saida


def test_entrada_que_nao_e_funcao_nao_vira_ferramenta():
    with pytest.raises(TypeError, match="não chamável"):
        mcp_server.criar_servidor(ferramentas=["validate_timeline"])
