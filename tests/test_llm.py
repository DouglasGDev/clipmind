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


# ------------------------------------------------- quem escreve os roteiros


@pytest.fixture
def opencode(monkeypatch):
    from engine import ai_provedores

    monkeypatch.setattr(llm, "_descansando", {})
    monkeypatch.setattr(llm.shutil, "which", lambda nome: f"C:/{nome}")
    monkeypatch.setattr(llm, "list_models", lambda _p: [
        "opencode/claude-opus-5-6", "opencode/big-pickle", "opencode/flint-v1.1-free",
        "openrouter/qualquer:free",
    ])
    return ai_provedores.listar()


def test_redator_so_usa_modelo_gratis_mesmo_com_o_local_ativo(monkeypatch, opencode):
    monkeypatch.setattr(llm.ai_provedores, "ativo", lambda: opencode["lmstudio"])
    assert [p.modelo for p in llm.redatores()] == [*llm.GRATIS, "opencode/flint-v1.1-free"]


def test_redator_respeita_a_nuvem_escolhida_e_vive_sem_o_opencode(monkeypatch, opencode):
    monkeypatch.setattr(llm.ai_provedores, "ativo", lambda: opencode["openrouter"])
    assert llm.redatores() == [opencode["openrouter"]]
    monkeypatch.setattr(llm.ai_provedores, "ativo", lambda: opencode["ollama"])
    monkeypatch.setattr(llm.shutil, "which", lambda _nome: None)
    assert llm.redatores() == [opencode["ollama"]]


def test_modelo_que_falhou_descansa(monkeypatch, opencode):
    monkeypatch.setattr(llm.ai_provedores, "ativo", lambda: opencode["opencode"])
    llm.descansar(llm.redatores()[0])
    assert llm.redatores()[0].modelo == llm.GRATIS[1]


def test_modelo_gratis_roda_sem_a_conta_do_criador(monkeypatch):
    from engine import ai_provedores

    visto = []
    monkeypatch.setattr(llm, "_executar", lambda _a, _l, ambiente=None: visto.append(ambiente) or "{}")
    p = ai_provedores.listar()["opencode"]
    llm._texto_do_cli(p, "oi", "opencode/big-pickle")
    llm._texto_do_cli(p, "oi", "openrouter/pago")
    assert "opencode-gratis" in visto[0]["XDG_DATA_HOME"] and visto[1] is None


def test_reserva_local_acha_modelo_de_nome_sem_barra(monkeypatch):
    saida = json.dumps([{"modelKey": "qwen/grande", "sizeBytes": 9}, {"modelKey": "gemma-4", "sizeBytes": 2}])
    monkeypatch.setattr(llm.shutil, "which", lambda nome: nome)
    monkeypatch.setattr(llm.subprocess, "run", lambda *_a, **_k: SimpleNamespace(stdout=saida, stderr=""))
    monkeypatch.setattr(llm, "com_formato_garantido", lambda p: p)
    reserva = llm.reserva_local()
    assert (reserva.id, reserva.modelo) == ("lmstudio-cli", "gemma-4")


def test_prazo_estourado_mata_tambem_o_filho_da_cli(tmp_path):
    """O filho herda a saída: vivo, ele segurava a espera muito além do prazo."""
    import sys
    import time

    filho = "import time; time.sleep(20)"
    pai = tmp_path / "pai.py"
    pai.write_text(f"import subprocess, sys\nsubprocess.run([sys.executable, '-c', {filho!r}])\n")
    inicio = time.monotonic()
    with pytest.raises(llm.LlError, match="não respondeu"):
        llm._executar([sys.executable, str(pai)], 1.5)
    assert time.monotonic() - inicio < 12
