"""
Testes do registro de provedores de IA.

Estado em `tmp_path` e ambiente isolado por teste: a escolha gravada por um teste
não pode decidir o provedor de outro, e o token — sempre falso aqui — nunca pode
aparecer no arquivo de estado.
"""

import json

import pytest

from engine import ai_provedores as ai
from engine.ai_provedores import Provedor, ProvedorError

VARIAVEIS = (
    "CLIPMIND_AI_STATE",
    "CLIPMIND_AI_PROVIDER",
    "CLIPMIND_LLM_BASE_URL",
    "CLIPMIND_LLM_MODEL",
    "CLIPMIND_MODEL",
    "CLIPMIND_LLM_TIMEOUT",
    "CLIPMIND_LLM_API_KEY",
)


@pytest.fixture(autouse=True)
def estado_isolado(tmp_path, monkeypatch):
    monkeypatch.setenv("CLIPMIND_AI_STATE", str(tmp_path / "state" / "ai.json"))
    for nome in VARIAVEIS:
        if nome != "CLIPMIND_AI_STATE":
            monkeypatch.delenv(nome, raising=False)
    return tmp_path / "state" / "ai.json"


# ---------------------------------------------------------------- presets


def test_os_cinco_provedores_prontos_existem():
    assert {
        "lmstudio", "lmstudio-cli", "ollama", "openrouter", "opencode"
    } <= set(ai.ids_possiveis())


def test_sem_nada_salvo_o_ativo_e_o_lmstudio_na_1234():
    prov = ai.ativo()
    assert prov.id == "lmstudio"
    assert prov.base_url == "http://127.0.0.1:1234/v1"
    assert prov.local is True


def test_arquivo_de_estado_ausente_nao_quebra_nada():
    assert not ai.arquivo_estado().exists()
    assert len(ai.listar()) >= 4


def test_opencode_e_comando_sem_token_e_sem_base_url():
    prov = ai.listar()["opencode"]
    assert prov.tipo == "cli"
    assert prov.comando == ("opencode", "run")
    assert prov.modelos_cmd == ("opencode", "models")
    assert prov.base_url == ""
    assert prov.exige_token is False


def test_url_base_descarta_a_barra_final():
    assert Provedor(id="x", nome="x", base_url="http://h:1/v1/").url_base == "http://h:1/v1"


def test_lmstudio_cli_fala_com_o_estudio_sem_o_servidor_http():
    """
    O `lms chat` responde sem token; o servidor HTTP da 1234 exige.

    Enquanto o token não está no ambiente, esta é a única porta para o modelo
    local real — por isso o preset existe e o comando carrega os tokens de argv.
    """
    prov = ai.listar()["lmstudio-cli"]
    assert prov.tipo == "cli"
    assert prov.comando == (
        "lms", "chat", "{modelo}", "--reasoning", "off", "-p", "{prompt}",
    )
    assert prov.modelos_cmd == ("lms", "ls")
    assert prov.base_url == ""
    assert prov.exige_token is False


# -------------------------------------------------------------- escolha


def test_definir_ativo_persiste_para_a_proxima_leitura():
    ai.definir_ativo("ollama")
    assert ai.arquivo_estado().is_file()
    assert ai.ativo().id == "ollama"


def test_escolher_provedor_inexistente_diz_quais_existem():
    with pytest.raises(ProvedorError) as erro:
        ai.definir_ativo("claudef")
    texto = str(erro.value)
    assert "claudef" in texto
    for pid in ("lmstudio", "ollama", "opencode"):
        assert pid in texto


def test_modelo_fica_guardado_por_provedor():
    ai.definir_ativo("lmstudio", modelo="qwen/qwen3.8-27b")
    ai.definir_ativo("ollama", modelo="llama3")
    todos = ai.listar()
    assert todos["lmstudio"].modelo == "qwen/qwen3.8-27b"
    assert todos["ollama"].modelo == "llama3"
    assert ai.ativo().id == "ollama"


def test_trocar_so_o_provedor_nao_apaga_o_modelo_salvo():
    ai.definir_ativo("lmstudio", modelo="qwen/qwen3.8-27b")
    ai.definir_ativo("ollama")
    assert ai.listar()["lmstudio"].modelo == "qwen/qwen3.8-27b"


def test_variavel_de_ambiente_escolhe_por_cima_do_arquivo(monkeypatch):
    ai.definir_ativo("lmstudio")
    monkeypatch.setenv("CLIPMIND_AI_PROVIDER", "openrouter")
    assert ai.ativo().id == "openrouter"


def test_provedor_inexistente_na_variavel_de_ambiente_aponta_a_variavel(monkeypatch):
    monkeypatch.setenv("CLIPMIND_AI_PROVIDER", "nao-existe")
    with pytest.raises(ProvedorError) as erro:
        ai.ativo()
    assert "CLIPMIND_AI_PROVIDER" in str(erro.value)


def test_as_variaveis_de_servidor_sobrescrevem_o_provedor_ativo(monkeypatch):
    ai.definir_ativo("lmstudio", modelo="qwen/qwen3.8-27b")
    monkeypatch.setenv("CLIPMIND_LLM_BASE_URL", "http://192.168.0.9:1234/v1")
    monkeypatch.setenv("CLIPMIND_LLM_MODEL", "outro/modelo")
    monkeypatch.setenv("CLIPMIND_LLM_TIMEOUT", "42")
    prov = ai.ativo()
    assert prov.url_base == "http://192.168.0.9:1234/v1"
    assert prov.modelo == "outro/modelo"
    assert prov.timeout == 42.0
    # o arquivo continua com a escolha anterior: ambiente vale para o processo
    assert ai.listar()["lmstudio"].modelo == "qwen/qwen3.8-27b"


def test_o_nome_historico_clipmind_model_tambem_aponta_o_modelo(monkeypatch):
    monkeypatch.setenv("CLIPMIND_MODEL", "qwen/qwen3.8-27b")
    assert ai.ativo().modelo == "qwen/qwen3.8-27b"


def test_timeout_sem_numero_volta_ao_padrao_e_avisa(monkeypatch, caplog):
    monkeypatch.setenv("CLIPMIND_LLM_TIMEOUT", "logo")
    with caplog.at_level("WARNING", logger="clipmind.ai_provedores"):
        assert ai.ativo().timeout == ai.TIMEOUT_PADRAO
    assert any("logo" in r.getMessage() for r in caplog.records)


# ------------------------------------------------------------ o segredo


def test_o_valor_do_token_nunca_vai_para_o_arquivo(monkeypatch):
    monkeypatch.setenv("CLIPMIND_LLM_API_KEY", "sk-falso-marcador-de-teste")
    ai.definir_ativo("lmstudio", modelo="qwen/qwen3.8-27b")
    ai.definir_personalizado(
        "lab", nome="Laboratório", base_url="http://10.0.0.5:1234/v1",
        api_key_env="CLIPMIND_LLM_API_KEY",
    )
    texto = ai.arquivo_estado().read_text(encoding="utf-8")
    assert "sk-falso-marcador-de-teste" not in texto
    assert "sk-falso-marcador-de-teste" not in json.dumps(ai.resumo())


def test_o_token_e_lido_do_ambiente_no_momento_do_uso(monkeypatch):
    prov = ai.listar()["lmstudio"]
    assert prov.api_key == ""
    monkeypatch.setenv("CLIPMIND_LLM_API_KEY", "sk-falso-marcador-de-teste")
    assert prov.api_key == "sk-falso-marcador-de-teste"
    assert ai.listar()["lmstudio"].api_key == "sk-falso-marcador-de-teste"


def test_quem_nao_nomeia_variavel_nao_tem_token():
    prov = ai.listar()["ollama"]
    assert prov.api_key_env == ""
    assert prov.api_key == ""


# ------------------------------------------------------- provedor próprio


def test_cadastra_e_usa_um_servidor_proprio():
    ai.definir_personalizado(
        "sala",
        nome="LM Studio da sala",
        base_url="http://192.168.0.20:1234/v1",
        api_key_env=ai.TOKEN_LLM,
        modelo="qwen/qwen3.8-27b",
    )
    assert ai.definir_ativo("sala").url_base == "http://192.168.0.20:1234/v1"
    assert ai.listar()["sala"].nome == "LM Studio da sala"
    assert ai.listar()["sala"].api_key_env == ai.TOKEN_LLM


def test_recadastrar_sem_um_campo_mantem_o_que_ja_estava():
    ai.definir_personalizado("sala", nome="Sala", base_url="http://a:1/v1",
                             api_key_env="CHAVE_SALA")
    ai.definir_personalizado("sala", nome="Sala nova")
    prov = ai.listar()["sala"]
    assert prov.nome == "Sala nova"
    assert prov.base_url == "http://a:1/v1"
    assert prov.api_key_env == "CHAVE_SALA"


def test_provedor_proprio_precisa_de_endereco_ou_comando():
    with pytest.raises(ProvedorError) as erro:
        ai.definir_personalizado("vazio", nome="Sem nada")
    assert "--base-url" in str(erro.value)


def test_endereco_sem_esquema_e_recusado():
    with pytest.raises(ProvedorError) as erro:
        ai.definir_personalizado("ruim", base_url="192.168.0.20:1234/v1")
    assert "http://" in str(erro.value)


def test_id_com_caractere_proibido_e_recusado():
    with pytest.raises(ProvedorError):
        ai.definir_personalizado("../escapar", base_url="http://a:1/v1")


def test_nao_se_sobrepose_a_um_provedor_pronto():
    with pytest.raises(ProvedorError) as erro:
        ai.definir_personalizado("ollama", base_url="http://a:1/v1")
    assert "--usar ollama" in str(erro.value)


def test_gravar_nao_deixa_arquivo_temporario_e_sai_json_valido():
    ai.definir_ativo("ollama", modelo="llama3")
    assert not ai.arquivo_estado().with_suffix(".json.tmp").exists()
    dados = json.loads(ai.arquivo_estado().read_text(encoding="utf-8"))
    assert dados["ativo"] == "ollama"
    assert ai.arquivo_estado().read_text(encoding="utf-8").endswith("\n")


def test_estado_corrompido_usa_os_padroes_e_avisa(tmp_path, caplog, monkeypatch):
    caminho = tmp_path / "state" / "ai.json"
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_text("{ isto não é json", encoding="utf-8")
    monkeypatch.setenv("CLIPMIND_AI_STATE", str(caminho))
    with caplog.at_level("WARNING", logger="clipmind.ai_provedores"):
        assert ai.ativo().id == "lmstudio"
    assert any("ilegível" in r.getMessage() for r in caplog.records)


# ---------------------------------------------------------------- resumo


def test_resumo_marca_o_ativo_e_mostra_a_presenca_do_token():
    linhas = {l["id"]: l for l in ai.resumo()}
    assert linhas["lmstudio"]["ativo"] is True
    assert linhas["ollama"]["ativo"] is False
    assert linhas["lmstudio"]["api_key_env"] == ai.TOKEN_LLM
    assert linhas["lmstudio"]["token_definido"] is False


# ------------------------------------------------------------------ CLI


def test_cli_lista_os_provedores_e_aponta_o_ativo(capsys):
    assert ai.main([]) == 0
    saida = capsys.readouterr().out
    assert "lmstudio" in saida
    assert "opencode" in saida
    assert "*" in saida


def test_cli_usar_confirma_provedor_e_modelo(capsys):
    assert ai.main(["--usar", "lmstudio", "--modelo", "qwen/qwen3.8-27b"]) == 0
    saida = capsys.readouterr().out
    assert "lmstudio" in saida and "qwen/qwen3.8-27b" in saida
    assert ai.ativo().modelo == "qwen/qwen3.8-27b"


def test_cli_provedor_inexistente_sai_dois_e_escreve_no_stderr(capsys):
    assert ai.main(["--usar", "inexistente"]) == 2
    captura = capsys.readouterr()
    assert captura.out == ""
    assert "inexistente" in captura.err


def test_cli_json_devolve_todos_os_provedores(capsys):
    assert ai.main(["--json"]) == 0
    dados = json.loads(capsys.readouterr().out)
    assert dados["ativo"] == "lmstudio"
    assert {p["id"] for p in dados["provedores"]} >= {"lmstudio", "ollama", "openrouter", "opencode"}


def test_cli_novo_cadastra_um_servidor_proprio(capsys):
    assert ai.main([
        "--novo", "sala", "--nome", "Sala", "--base-url", "http://10.0.0.9:1234/v1",
    ]) == 0
    assert ai.listar()["sala"].url_base == "http://10.0.0.9:1234/v1"
    assert "sala" in capsys.readouterr().out


def test_cli_recusa_base_url_sem_esquema(capsys):
    assert ai.main(["--novo", "sala", "--base-url", "10.0.0.9:1234"]) == 2
    assert "ERRO" in capsys.readouterr().err


# ------------------------------------------------------------------- prazo


def test_o_prazo_fica_por_provedor_e_sobrevive_a_outra_leitura():
    ai.definir_ativo("lmstudio", timeout=1800)
    assert ai.listar()["lmstudio"].timeout == 1800.0
    assert ai.resumo()[0]["timeout"] == 1800.0
    assert ai.listar()["ollama"].timeout == ai.TIMEOUT_PADRAO


def test_um_prazo_que_nao_e_numero_e_recusado_sem_silencio():
    """'10min' virar o padrão em silêncio faria o usuário achar que ajustou o prazo."""
    with pytest.raises(ai.ProvedorError) as erro:
        ai.definir_ativo("lmstudio", timeout="10min")
    assert "segundos" in str(erro.value)

    with pytest.raises(ai.ProvedorError) as erro:
        ai.definir_ativo("lmstudio", timeout="0")
    assert "positivo" in str(erro.value)
    assert ai.listar()["lmstudio"].timeout == ai.TIMEOUT_PADRAO


def test_o_prazo_nao_grava_quem_nao_pediu():
    ai.definir_ativo("lmstudio", modelo="qwen/qwen3.8-27b")
    assert "timeout" not in (ai._estado().get("ajustes") or {}).get("lmstudio", {})


def test_cli_registra_provedor_cli_com_prazo(capsys):
    assert ai.main([
        "--novo", "studio2", "--comando", "opencode", "run", "--timeout", "1200",
    ]) == 0
    prov = ai.listar()["studio2"]
    assert prov.comando == ("opencode", "run")
    assert prov.tipo == "cli"
    assert prov.timeout == 1200.0
    assert "studio2" in capsys.readouterr().out


def test_cli_usar_com_prazo_confirma_o_valor(capsys):
    assert ai.main(["--usar", "ollama", "--timeout", "300"]) == 0
    assert ai.ativo().id == "ollama"
    assert ai.ativo().timeout == 300.0
    assert "300" in capsys.readouterr().out
