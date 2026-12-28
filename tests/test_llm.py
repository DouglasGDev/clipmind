"""O modelo local de texto: como é carregado na placa."""
import json
from types import SimpleNamespace

import pytest

from engine import instalar, llm


def _lms(chamadas, tamanho_gb):
    def rodar(comando, **_kwargs):
        chamadas.append(comando)
        lista = [{"modelKey": "qwen/grande", "sizeBytes": tamanho_gb * 2**30}]
        return SimpleNamespace(stdout=json.dumps(lista), stderr="")

    return rodar


def test_modelo_maior_que_a_placa_e_dividido(monkeypatch):
    chamadas: list[list[str]] = []
    monkeypatch.setattr(instalar, "melhor_placa", lambda: SimpleNamespace(vram=16.0))
    monkeypatch.setattr(llm.subprocess, "run", _lms(chamadas, 16.5))
    llm._carregar_na_medida("lms", "qwen/grande")
    carga = chamadas[-1]
    assert carga[1] == "load" and carga[carga.index("--gpu") + 1] == "0.58"


def test_modelo_que_cabe_vai_inteiro_com_contexto_grande(monkeypatch):
    chamadas: list[list[str]] = []
    monkeypatch.setattr(instalar, "melhor_placa", lambda: SimpleNamespace(vram=16.0))
    monkeypatch.setattr(llm.subprocess, "run", _lms(chamadas, 8.0))
    llm._carregar_na_medida("lms", "qwen/grande")
    carga = chamadas[-1]
    assert carga[carga.index("--gpu") + 1] == "max"
    assert carga[carga.index("--context-length") + 1] == "16384"


def test_opencode_recebe_o_pedido_em_anexo_e_nao_edita_nada(monkeypatch):
    from engine import ai_provedores

    visto: list[list[str]] = []

    def executar(argv, _limite):
        visto.append(argv)
        anexo = argv[argv.index("-f") + 1]
        assert "PEDIDO LONGO" in open(anexo, encoding="utf-8").read()
        return "> plan · modelo\n{\"ok\": true}\n"

    monkeypatch.setattr(llm, "_executar", executar)
    p = ai_provedores.listar()["opencode"]
    assert llm._texto_do_cli(p, "PEDIDO LONGO " * 2000, "openrouter/openrouter/free") == '{"ok": true}'
    argv = visto[0]
    assert argv[argv.index("--agent") + 1] == "plan" and "PEDIDO" not in " ".join(argv)
    assert not llm.na_maquina(p)

    monkeypatch.setattr(llm, "_executar", lambda *_a: "Error: This API key has expired.")
    with pytest.raises(llm.LlError, match="expired"):
        llm._texto_do_cli(p, "oi", "")
