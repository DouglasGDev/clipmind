"""
Testes do pipeline de criação (prompt → roteiro → voz → project.json → render).

Três camadas:
- Pura: validação de roteiro, agrupamento de legenda, SRT e nome de saída.
- Real: fala sintetizada pelo Piper instalado e timeline montada pelo motor. Se
  a voz não estiver no disco o teste é pulado com motivo explícito — nunca
  aprovado em falso.
- Protocolo: o cliente LLM conversa com um servidor OpenAI-compatível de verdade
  na loopback, que confere URL, header de autenticação e corpo da requisição.
"""

import dataclasses
import contextvars
import io
import json
import os
import subprocess
import sys
import wave
from pathlib import Path

import pytest
from PIL import Image

from conftest import ServidorLLM
from engine import llm
from engine import pipeline as pl
from engine.ai_provedores import Provedor
from engine.editor_project import (
    ProjectError,
    ProjectStore,
    add_clip,
    clip_duration,
    templates_de_fundo,
    validate_project,
)
from engine.visual_ia import VisualError

VOZ_LOCAL = pl.DIR_VOZES / f"{pl.VOZ_PADRAO}.onnx"
try:
    import piper_tts  # noqa: F401

    PIPER_OK = VOZ_LOCAL.is_file()
except ImportError:
    PIPER_OK = False

requires_voz = pytest.mark.skipif(
    not PIPER_OK,
    reason=f"voz Piper {pl.VOZ_PADRAO} ausente em {pl.DIR_VOZES} (ou piper-tts não instalado)",
)

ROTEIRO = {
    "titulo": "3 truques de foco",
    "cenas": [
        {
            "texto_tela": "Você perde 2h por dia",
            "narracao": "Você sentou para estudar e saiu duas horas depois sem nada feito?",
        },
        {"texto_tela": "Dois minutos", "narracao": "Comece com uma tarefa de dois minutos."},
        {"texto_tela": "Salva o vídeo", "narracao": "Guarda isto antes da próxima sessão."},
    ],
}


# ------------------------------------------------------------------ roteiro


def test_validar_roteiro_aceita_o_contrato():
    ok = pl.validar_roteiro(ROTEIRO, segundos=30)
    assert ok["titulo"] == "3 truques de foco"
    assert len(ok["cenas"]) == 3
    assert ok["estimado"] > 0


def test_validar_roteiro_limpa_markdown_da_fala():
    bruto = {
        "titulo": "Título",
        "cenas": [{"texto_tela": "Card", "narracao": "**fala forte** e _clara_\n\n com quebras"}],
    }
    cena = pl.validar_roteiro(bruto, 30)["cenas"][0]
    assert cena["narracao"] == "fala forte e clara com quebras"


@pytest.mark.parametrize(
    "bruto, trecho",
    [
        (["cenas"], "deveria ser um objeto"),
        ({"titulo": "", "cenas": [{"texto_tela": "a", "narracao": "b"}]}, "Título inválido"),
        ({"titulo": "T", "cenas": []}, "1 a 24 cenas"),
        ({"titulo": "T", "cenas": [{"texto_tela": "", "narracao": "b"}]}, "texto_tela"),
        ({"titulo": "T", "cenas": [{"texto_tela": "a", "narracao": ""}]}, "narracao"),
        ({"titulo": "T", "cenas": ["fala"]}, "não é um objeto"),
    ],
)
def test_validar_roteiro_recusa(bruto, trecho):
    with pytest.raises(pl.PipelineError) as erro:
        pl.validar_roteiro(bruto, 30)
    assert trecho in str(erro.value)


def test_validar_roteiro_barra_estouro_do_limite_de_shorts():
    cena = {"texto_tela": "Card", "narracao": " ".join(["palavra"] * 40)}
    bruto = {"titulo": "T", "cenas": [dict(cena) for _ in range(20)]}
    with pytest.raises(pl.PipelineError) as erro:
        pl.validar_roteiro(bruto, 300)
    assert "limite de Shorts" in str(erro.value)


def _roteiro_com_palavras(total: int) -> dict:
    cenas = []
    restantes = total
    while restantes > 0:
        n = min(25, restantes)
        cenas.append({"texto_tela": "Card", "narracao": " ".join(["palavra"] * n)})
        restantes -= n
    return {"titulo": "T", "cenas": cenas}


def test_orcamento_de_fala_corta_em_175_s_nao_em_180():
    """A margem de 5 s existe porque o timing real vem do áudio gerado, não da estimativa."""
    ok = pl.validar_roteiro(_roteiro_com_palavras(507), 170)
    assert ok["estimado"] <= pl.LIMITE_SHORTS - 5

    with pytest.raises(pl.PipelineError):
        pl.validar_roteiro(_roteiro_com_palavras(508), 170)


def test_validar_roteiro_barra_o_roteiro_muito_acima_do_pedido():
    """37 s de fala num vídeo pedido de 20 s não é o vídeo pedido — o gate pega antes do TTS."""
    with pytest.raises(pl.PipelineError) as erro:
        pl.validar_roteiro(_roteiro_com_palavras(107), 20)
    assert "estoura o alvo de 20s" in str(erro.value)
    assert "107 palavras" in str(erro.value)


def test_validar_roteiro_com_a_tolerancia_de_meio():
    """86 palavras ≈ 29,7 s: dentro de 1,5× do alvo de 20 s, então passa."""
    ok = pl.validar_roteiro(_roteiro_com_palavras(86), 20)
    assert ok["estimado"] <= 20 * pl.ORCAMENTO_TOLERANCIA


def test_o_orcamento_de_palavras_vai_para_a_peca_do_criador(monkeypatch):
    """Modelo não conta segundos; ele obedece a um teto de palavras escrito no pedido."""
    chamado: dict = {}

    def fake_chat_json(**kwargs):
        chamado.update(kwargs)
        return ROTEIRO

    monkeypatch.setattr(llm, "chat_json", fake_chat_json)
    pl.gerar_roteiro("tema qualquer", segundos=20)
    assert "20 segundos" in chamado["user"]
    assert "58 palavras" in chamado["user"]


def test_o_sistema_nao_promete_um_calculo_que_o_pipeline_nao_faz():
    """A regra de fala aponta para o teto da peça; o número vem do alvo, não do sistema."""
    assert "orçamento de palavras" in pl.SISTEMA_ROTEIRO
    assert "2,9 palavras por segundo" not in pl.SISTEMA_ROTEIRO


def test_gerar_roteiro_usa_o_llm_e_valida_o_resultado(monkeypatch):
    chamado: dict = {}

    def fake_chat_json(**kwargs):
        chamado.update(kwargs)
        return ROTEIRO

    monkeypatch.setattr(llm, "chat_json", fake_chat_json)
    roteiro = pl.gerar_roteiro("3 dicas de foco", segundos=45)

    assert roteiro["cenas"][0]["texto_tela"] == "Você perde 2h por dia"
    assert chamado["system"] == pl.SISTEMA_ROTEIRO
    assert "3 dicas de foco" in chamado["user"]
    assert "45 segundos" in chamado["user"]


def test_gerar_roteiro_pede_a_estrutura_como_schema(monkeypatch):
    """O contrato do roteiro vai como JSON Schema, não só como pedido no prompt."""
    chamado: dict = {}

    def fake(**kwargs):
        chamado.update(kwargs)
        return ROTEIRO

    monkeypatch.setattr(llm, "chat_json", fake)
    pl.gerar_roteiro("tema qualquer")

    assert chamado["schema"] is pl.ESQUEMA_ROTEIRO
    assert chamado["nome_schema"] == "roteiro"


def test_o_esquema_do_roteiro_nao_autoriza_o_que_o_validador_recusa():
    """Schema e `validar_roteiro` descrevem a mesma estrutura um pelo outro."""
    raiz = pl.ESQUEMA_ROTEIRO
    cena = raiz["properties"]["cenas"]["items"]
    assert set(raiz["properties"]) == {"titulo", "cenas"}
    assert set(cena["properties"]) == {"texto_tela", "narracao", "visual"}
    assert "visual" in cena["required"], "sem a âncora o modelo não é obrigado a escrever uma"
    assert 1 <= raiz["properties"]["cenas"]["minItems"]
    assert raiz["properties"]["cenas"]["maxItems"] <= 24

    for no in (raiz, cena):
        assert no["additionalProperties"] is False, "schema solto aceita chave que o validador joga fora"
        assert set(no["required"]) <= set(no["properties"])

    assert pl.validar_roteiro(ROTEIRO, 30)["titulo"] == "3 truques de foco"


def test_o_esquema_serializa_para_o_payload_do_openai(monkeypatch):
    """Nada de objeto Python exótico: o corpo inteiro tem que virar JSON."""
    json.dumps({"response_format": {"type": "json_schema", "json_schema": {
        "name": "roteiro", "strict": True, "schema": pl.ESQUEMA_ROTEIRO}}})


def test_gerar_roteiro_exige_prompt(monkeypatch):
    monkeypatch.setattr(llm, "chat_json", lambda **k: ROTEIRO)
    with pytest.raises(pl.PipelineError):
        pl.gerar_roteiro("   ")


def test_gerar_roteiro_propaga_a_falha_do_servidor(monkeypatch):
    def boom(**kwargs):
        raise llm.LlError("Servidor LLM inacessível em http://127.0.0.1:1234/v1")

    monkeypatch.setattr(llm, "chat_json", boom)
    with pytest.raises(llm.LlError) as erro:
        pl.gerar_roteiro("dicas", 30)
    assert "inacessível" in str(erro.value)


# ------------------------------------------------- roteiro pronto do criador


def test_roteiro_de_texto_corta_paragrafo_em_cenas_sem_o_llm(monkeypatch):
    """O texto do criador vira cena; ninguém escreve nada por cima dele."""
    monkeypatch.setattr(llm, "chat_json", lambda **k: pytest.fail("o LLM foi chamado"))
    texto = (
        "Você sentou para estudar e saiu duas horas depois.\n"
        "\n"
        "Comece com uma tarefa de dois minutos.\n"
        "\n"
        "Guarda isto antes da próxima sessão."
    )
    roteiro = pl.roteiro_de_texto(texto, segundos=30)
    assert [c["narracao"] for c in roteiro["cenas"]] == [
        "Você sentou para estudar e saiu duas horas depois.",
        "Comece com uma tarefa de dois minutos.",
        "Guarda isto antes da próxima sessão.",
    ]
    assert roteiro["titulo"] == "Você sentou para estudar e saiu duas horas depois."


def test_roteiro_de_texto_tira_o_titulo_da_primeira_linha():
    texto = "# Três motivos para o sol\n\nFala da primeira cena.\n\nFala da segunda."
    roteiro = pl.roteiro_de_texto(texto, segundos=30)
    assert roteiro["titulo"] == "Três motivos para o sol"
    assert [c["narracao"] for c in roteiro["cenas"]] == ["Fala da primeira cena.", "Fala da segunda."]


def test_roteiro_de_texto_separa_item_numerado_e_tira_o_marcador():
    texto = "1. Primeiro motivo.\n2. Segundo motivo.\n3. Terceiro motivo."
    roteiro = pl.roteiro_de_texto(texto, segundos=30)
    assert [c["narracao"] for c in roteiro["cenas"]] == [
        "Primeiro motivo.",
        "Segundo motivo.",
        "Terceiro motivo.",
    ]


def test_roteiro_de_texto_em_um_paragrafo_so_vira_frase_por_cena():
    roteiro = pl.roteiro_de_texto("Um. Dois. Três.", segundos=30)
    assert [c["narracao"] for c in roteiro["cenas"]] == ["Um.", "Dois.", "Três."]


def test_a_linha_visual_vira_o_pedido_da_gpu_e_nao_vai_para_a_fala():
    """`Visual:` é anotação do criador: o locutor não lê o pedido de imagem."""
    texto = (
        "# A raposa\n\n"
        "Visual: an orange red fox crossing a pine forest at dawn\n"
        "A raposa atravessa a floresta ainda no escuro.\n\n"
        "Visual: an orange red fox listening to a bird in the pine forest\n"
        "Ela para e levanta o focinho."
    )
    roteiro = pl.roteiro_de_texto(texto, segundos=30)
    assert [c["narracao"] for c in roteiro["cenas"]] == [
        "A raposa atravessa a floresta ainda no escuro.",
        "Ela para e levanta o focinho.",
    ]
    assert [c["visual"] for c in roteiro["cenas"]] == [
        "an orange red fox crossing a pine forest at dawn",
        "an orange red fox listening to a bird in the pine forest",
    ]
    assert roteiro["cenas"][0]["texto_tela"] == "A raposa atravessa a floresta ainda no escuro."


def test_a_linha_visual_de_um_bloco_ancora_as_cenas_cortadas_dele():
    """Um bloco sem marcador vira uma cena por frase; a âncora do bloco vale para todas."""
    roteiro = pl.roteiro_de_texto(
        "Visual: an orange red fox with a white chest\nUm. Dois. Três.", segundos=30
    )
    assert [c["visual"] for c in roteiro["cenas"]] == [
        "an orange red fox with a white chest",
    ] * 3


def test_o_visual_de_mais_e_recusado_com_o_numero_medido():
    cena = {"texto_tela": "Card", "narracao": "Fala curta.", "visual": "word " * 90}
    with pytest.raises(pl.PipelineError, match=r"visual com \d+ caracteres"):
        pl.validar_roteiro({"titulo": "T", "cenas": [cena] * 3}, 30)


def test_sem_visual_a_cena_nao_ganha_a_chave():
    """Roteiro antigo continua válido: a chave só existe quando alguém escreveu uma."""
    roteiro = pl.validar_roteiro(
        {"titulo": "T", "cenas": [{"texto_tela": "a", "narracao": "b"}]}, 30
    )
    assert "visual" not in roteiro["cenas"][0]


def test_roteiro_de_texto_corta_o_card_na_palavra_e_nao_no_meio():
    fala = "Uma frase longa que passa bem dos sessenta caracteres e continua até estourar o card."
    card = pl.roteiro_de_texto(fala, segundos=30)["cenas"][0]["texto_tela"]
    assert len(fala) > pl.CARTAO_MAX, "a frase precisa estourar o card para haver corte"
    assert len(card) <= pl.CARTAO_MAX
    assert fala.startswith(card)
    assert fala[len(card)] == " ", "o card parou no meio de uma palavra"


def test_roteiro_de_texto_recusa_o_que_nao_cabe_no_alvo_com_o_numero_medido():
    texto = "\n\n".join(
        f"Cena {i} com uma frase longa demais para caber no orçamento de fala pedido."
        for i in range(20)
    )
    with pytest.raises(pl.PipelineError, match="estoura o alvo"):
        pl.roteiro_de_texto(texto, segundos=10)


def test_roteiro_de_texto_recusa_o_texto_vazio():
    with pytest.raises(pl.PipelineError, match="Não há roteiro"):
        pl.roteiro_de_texto("   ")


def test_roteiro_de_texto_aceita_o_json_do_contrato():
    roteiro = pl.roteiro_de_texto(json.dumps(ROTEIRO), segundos=30)
    assert roteiro["titulo"] == ROTEIRO["titulo"]
    assert len(roteiro["cenas"]) == 3


def test_roteiro_de_texto_recusa_o_json_quebrado():
    with pytest.raises(pl.PipelineError, match="JSON válido"):
        pl.roteiro_de_texto('{"titulo": "x", "cenas": [', segundos=30)


def test_ler_roteiro_le_o_arquivo_em_utf8(tmp_path):
    arquivo = tmp_path / "roteiro.txt"
    arquivo.write_text("Três motivos.\n\nOutro motivo.", encoding="utf-8")
    assert pl.ler_roteiro(str(arquivo)) == "Três motivos.\n\nOutro motivo."


def test_ler_roteiro_le_o_stdin_quando_a_fonte_e_um_traco(monkeypatch):
    monkeypatch.setattr(sys.stdin, "read", lambda: "do terminal")
    assert pl.ler_roteiro("-") == "do terminal"


def test_ler_roteiro_aponta_o_arquivo_que_nao_existe(tmp_path):
    with pytest.raises(pl.PipelineError, match="Não achei o arquivo"):
        pl.ler_roteiro(str(tmp_path / "ausente.txt"))


def test_executar_com_roteiro_pronto_nao_pede_ao_llm(tmp_path, monkeypatch):
    monkeypatch.setattr(pl, "gerar_roteiro", lambda *a, **k: pytest.fail("o LLM foi chamado"))
    monkeypatch.setattr(
        pl,
        "gerar_midias",
        lambda roteiro, pasta, **kwargs: {
            "cenas": [
                {"texto_tela": c["texto_tela"], "wav": str(pasta / f"cena{i}.wav")}
                for i, c in enumerate(roteiro["cenas"], 1)
            ],
            "srt": pasta / "legenda.srt",
            "cues": len(roteiro["cenas"]),
        },
    )
    monkeypatch.setattr(pl, "montar_timeline", lambda *a, **k: 12.0)
    loja = ProjectStore(root=tmp_path / "projects")
    texto = "Primeiro motivo.\n\nSegundo motivo."

    resumo = pl.executar("", store=loja, render=False, roteiro_texto=texto)

    assert resumo["titulo"] == "Primeiro motivo."
    assert resumo["cenas"] == 2
    assert resumo["fundo"] == pl.tema_do_prompt(texto)
    doc = json.loads(Path(resumo["project_json"]).read_text(encoding="utf-8"))
    assert doc["name"] == "Primeiro motivo."


def test_parser_aceita_roteiro_de_arquivo_e_prompt_opcional():
    args = pl._parser().parse_args(["--roteiro", "roteiro.txt"])
    assert args.roteiro == "roteiro.txt"
    assert args.prompt == ""
    args = pl._parser().parse_args(["uma ideia"])
    assert args.prompt == "uma ideia"
    assert args.roteiro == ""


def test_main_le_o_roteiro_do_arquivo_e_passa_para_o_pipeline(monkeypatch, tmp_path):
    capturado: dict = {}

    def falso_executar(prompt, **kwargs):
        capturado.update(kwargs)
        capturado["prompt"] = prompt
        return {"ok": True}

    monkeypatch.setattr(pl, "executar", falso_executar)
    arquivo = tmp_path / "roteiro.txt"
    arquivo.write_text("Primeiro motivo.", encoding="utf-8")

    assert pl.main(["--roteiro", str(arquivo), "--sem-render", "--json"]) == 0
    assert capturado["prompt"] == ""
    assert capturado["roteiro_texto"] == "Primeiro motivo."


# ----------------------------------------------------------------- legendas


def _palavras(texto: str, passo: float = 0.3) -> list[dict]:
    out = []
    for i, palavra in enumerate(texto.split()):
        inicio = round(i * passo, 3)
        out.append({"texto": palavra, "inicio": inicio, "fim": round(inicio + passo, 3)})
    return out


def test_agrupar_legendas_limita_chars_e_quebra_na_pontuacao():
    cues = pl.agrupar_legendas(_palavras("um dois três quatro cinco. seis sete"))
    assert [c["texto"] for c in cues] == ["um dois três quatro cinco", "seis sete"]
    assert all(len(c["texto"]) <= 26 for c in cues)
    assert cues[0]["inicio"] == 0.0
    assert cues[1]["inicio"] == cues[0]["fim"]


def test_agrupar_legendas_fecha_a_frase_no_ponto():
    """Cabe tudo em uma tela (17 chars, 0,9 s); o que separa é a pontuação."""
    cues = pl.agrupar_legendas(_palavras("sim agora. depois", passo=0.3))
    assert [c["texto"] for c in cues] == ["sim agora", "depois"]
    assert cues[1]["inicio"] == cues[0]["fim"]


def test_agrupar_legendas_corta_por_tamanho_mesmo_dentro_do_tempo():
    """Três palavras longas cabem no tempo de 1,7 s; o que separa é o limite de 26 caracteres."""
    cues = pl.agrupar_legendas(
        _palavras("internacionalmente responsabilidade extraordinário", passo=0.3)
    )
    assert [c["texto"] for c in cues] == [
        "internacionalmente",
        "responsabilidade",
        "extraordinário",
    ]
    assert all(len(c["texto"]) <= 26 for c in cues)


def test_agrupar_legendas_duracao_minima_de_leitura():
    cues = pl.agrupar_legendas([{"texto": "só", "inicio": 1.0, "fim": 1.05}])
    assert len(cues) == 1
    assert round(cues[0]["fim"] - cues[0]["inicio"], 3) == 0.45


def test_agrupar_legendas_o_piso_nao_invade_a_tela_seguinte():
    """Frase curta + a próxima palavra aos 0,05 s: o piso de 0,45 s não pode sobrepor cues."""
    cues = pl.agrupar_legendas([
        {"texto": "ai.", "inicio": 0.0, "fim": 0.05},
        {"texto": "agora", "inicio": 0.05, "fim": 0.4},
        {"texto": "vem", "inicio": 0.4, "fim": 0.75},
    ])
    assert [c["texto"] for c in cues] == ["ai", "agora vem"]
    assert cues[0]["fim"] == cues[1]["inicio"]
    assert all(a["fim"] <= b["inicio"] for a, b in zip(cues, cues[1:]))


def test_agrupar_legendas_a_ultima_tela_mantem_o_piso():
    """Sem tela depois, nada corta o piso: a frase curta continua legível até 0,45 s."""
    cues = pl.agrupar_legendas([
        {"texto": "uma", "inicio": 0.0, "fim": 0.3},
        {"texto": "coisa.", "inicio": 0.3, "fim": 0.6},
        {"texto": "fim", "inicio": 1.4, "fim": 1.45},
    ])
    assert [c["texto"] for c in cues] == ["uma coisa", "fim"]
    assert cues[0]["fim"] == 0.6
    assert round(cues[1]["fim"] - cues[1]["inicio"], 3) == 0.45


def test_agrupar_legendas_o_piso_sobrevive_a_cada_voz_do_pipeline():
    """Invariante do arquivo final: nenhuma cue começa antes da anterior terminar."""
    casos = [
        _palavras("você esquece o que lê. o cérebro não guarda tudo", passo=0.31),
        _palavras("sim. n", passo=0.05),
        _palavras("a. b. c. d. e", passo=0.04),
    ]
    for palavras in casos:
        cues = pl.agrupar_legendas(palavras)
        assert all(c["fim"] > c["inicio"] for c in cues)
        assert all(a["fim"] <= b["inicio"] for a, b in zip(cues, cues[1:]))


def test_agrupar_legendas_corta_por_tempo_mesmo_sem_pontuacao():
    cues = pl.agrupar_legendas(_palavras("uma duas três quatro cinco seis sete oito", passo=0.45))
    assert len(cues) >= 2
    assert all(c["fim"] - c["inicio"] <= 1.75 for c in cues)


def test_agrupar_legendas_ignora_palavra_so_de_puntuacao():
    assert pl.agrupar_legendas([{"texto": "…", "inicio": 0.0, "fim": 0.4}]) == []


@pytest.mark.parametrize(
    "segundos, esperado",
    [
        (0.0, "00:00:00,000"),
        (1.5, "00:00:01,500"),
        (62.075, "00:01:02,075"),
        (3661.001, "01:01:01,001"),
        (-2.0, "00:00:00,000"),
    ],
)
def test_tempo_srt(segundos, esperado):
    assert pl._tempo_srt(segundos) == esperado


def test_escrever_srt_produz_blocos_numerados_em_ordem(tmp_path):
    cues = pl.agrupar_legendas(_palavras("uma frase aqui. outra depois"))
    destino = tmp_path / "midia" / "legenda.srt"
    pl.escrever_srt(cues, destino)
    conteudo = destino.read_text(encoding="utf-8")

    blocos = [b for b in conteudo.strip().split("\n\n") if b]
    assert len(blocos) == len(cues) == 2
    assert [b.splitlines()[0] for b in blocos] == ["1", "2"]
    timestamps = [b.splitlines()[1] for b in blocos]
    assert all("-->" in t for t in timestamps)
    assert timestamps == sorted(timestamps)
    assert blocos[0].splitlines()[2] == "uma frase aqui"


# --------------------------------------------------------------------- voz


@requires_voz
def test_sintetizar_grava_wav_real_e_alinha_as_palavras(tmp_path):
    fala = pl.sintetizar("Você perde duas horas por dia.", tmp_path / "n.wav")

    assert fala["path"].is_file()
    with wave.open(str(fala["path"]), "rb") as wav:
        assert wav.getnframes() > 0
        assert abs(fala["duracao"] - wav.getnframes() / wav.getframerate()) < 0.01

    palavras = fala["palavras"]
    assert [p["texto"] for p in palavras] == "Você perde duas horas por dia.".split()
    assert palavras[0]["inicio"] >= 0
    for anterior, seguinte in zip(palavras, palavras[1:]):
        assert anterior["fim"] <= seguinte["inicio"] + 1e-3
    assert palavras[-1]["fim"] <= fala["duracao"] + 0.05


@requires_voz
def test_gerar_midias_grava_um_wav_por_cena_e_a_legenda(tmp_path):
    roteiro = {"titulo": "Midia", "cenas": ROTEIRO["cenas"][:2]}
    midia = pl.gerar_midias(roteiro, tmp_path / "midia")

    assert len(midia["cenas"]) == 2
    assert midia["total"] > 0
    assert midia["cues"] >= 2
    assert midia["srt"] == tmp_path / "midia" / "legenda.srt"
    assert midia["srt"].is_file()
    for cena in midia["cenas"]:
        assert Path(cena["wav"]).is_file()
        assert Path(cena["wav"]).stat().st_size > 1000


# ---------------------------------------------------------------- timeline


@requires_voz
def test_montar_timeline_encadeia_voz_titulos_e_legenda(tmp_path):
    loja = ProjectStore(root=tmp_path / "projects")
    roteiro = {"titulo": ROTEIRO["titulo"], "cenas": ROTEIRO["cenas"][:2]}
    projeto = loja.create("Short de teste", 1080, 1920, 30)
    pid = projeto["id"]
    midia = pl.gerar_midias(roteiro, loja.project_dir(pid) / "midia")

    duracao = pl.montar_timeline(loja, pid, midia["cenas"], midia["srt"])
    vivo = loja.get(pid)
    faixas = {t["id"]: t["clips"] for t in vivo["tracks"]}

    assert duracao > 0
    assert len(faixas["a1"]) == len(faixas["t1"]) == 2
    assert len(faixas["s1"]) == 1

    # Narração e título ocupam exatamente o mesmo intervalo, cena a cena.
    for audio, titulo in zip(faixas["a1"], faixas["t1"]):
        assert float(titulo["start"]) == float(audio["start"])
        assert clip_duration(titulo) == pytest.approx(clip_duration(audio), abs=0.01)
        assert titulo["text"]["x"] == pl.TITULO_X
        assert titulo["text"]["y"] == pl.TITULO_Y
        assert titulo["text"]["position"] == "personalizado"

    # Nada do texto cai fora da zona segura do Shorts: laterais a partir de 48
    # px e topo a partir de 288 px, deixando o card inteiro acima dos 672 px
    # finais cobertos pela interface do app (1920 - 672 = 1248).
    assert pl.TITULO_X >= 48
    assert 288 <= pl.TITULO_Y <= 1248 - pl.FONTE_TITULO

    # Encadeamento contínuo: nem buraco nem sobreposição entre cenas.
    for anterior, seguinte in zip(faixas["a1"], faixas["a1"][1:]):
        assert float(anterior["start"]) + clip_duration(anterior) == pytest.approx(
            float(seguinte["start"]), abs=0.002
        )

    legenda = faixas["s1"][0]
    assert Path(legenda["source"]).is_file()
    assert legenda["subtitle"]["position"] == pl.LEGENDA_POSICAO == "inferior"
    # na borda da zona segura de base: em "centro" a legenda caía em y≈960, em cima do
    # rosto do personagem que o modelo desenha no meio do quadro
    assert legenda["subtitle"]["margin_v"] == pl.LEGENDA_MARGIN_V == 672
    assert legenda["subtitle"]["font_size"] == pl.FONTE_LEGENDA
    assert [p for p in validate_project(vivo, check_media=True) if p["severity"] == "error"] == []


def test_o_card_queimado_cabe_na_faixa_livre_e_avisa_o_numero_cortado() -> None:
    """A 88 px, mais de 32 caracteres desce sobre a legenda e cobre o personagem."""
    linhas: list[str] = []
    pl.definir_ouvinte(linhas.append)
    try:
        queimado = pl._card_queimado("Você sentou para estudar e saiu duas horas depois.", 1)
        inteiro = pl._card_queimado("Corte às sete", 2)
    finally:
        pl.definir_ouvinte(None)
    assert queimado == "Você sentou para estudar e saiu"
    assert len(queimado) <= pl.CARTAO_QUEIMADO
    assert inteiro == "Corte às sete"
    assert len(linhas) == 1 and "de 50 caracteres" in linhas[0], linhas


def test_montar_timeline_queima_o_card_curto_e_guarda_a_fala_inteira(tmp_path):
    """O roteiro não perde a frase: o corte é só no desenho do título."""
    loja = ProjectStore(root=tmp_path / "projects")
    projeto = loja.create("Short de teste", 1080, 1920, 30)
    pid = projeto["id"]
    midia = pl.gerar_midias(ROTEIRO, loja.project_dir(pid) / "midia")
    midia["cenas"][0]["texto_tela"] = "Você sentou para estudar e saiu duas horas depois."
    pl.montar_timeline(loja, pid, midia["cenas"], midia["srt"])
    faixas = {t["id"]: t["clips"] for t in loja.get(pid)["tracks"]}
    assert faixas["t1"][0]["text"]["content"] == "Você sentou para estudar e saiu"
    assert midia["cenas"][0]["texto_tela"] == "Você sentou para estudar e saiu duas horas depois."


@requires_voz
def test_montar_timeline_e_um_unico_passo_de_undo(tmp_path):
    loja = ProjectStore(root=tmp_path / "projects")
    projeto = loja.create("Undo do pipeline", 1080, 1920, 30)
    pid = projeto["id"]
    midia = pl.gerar_midias(
        {"titulo": "t", "cenas": [ROTEIRO["cenas"][1]]}, loja.project_dir(pid)
    )
    pl.montar_timeline(loja, pid, midia["cenas"], midia["srt"])

    depois = loja.undo(pid)
    assert all(not t["clips"] for t in depois["tracks"])


def test_montar_timeline_propaga_erro_do_motor(tmp_path):
    loja = ProjectStore(root=tmp_path / "projects")
    projeto = loja.create("Sem mídia", 1080, 1920, 30)
    with pytest.raises(ProjectError):
        pl.montar_timeline(
            loja,
            projeto["id"],
            [{"texto_tela": "x", "wav": str(tmp_path / "nao-existe.wav")}],
            tmp_path / "legenda.srt",
        )


# -------------------------------------------------------------------- visuais


def _wav_silencioso(destino: Path, segundos: float) -> Path:
    """Fala muda só para o motor medir duração sem gastar a voz do Piper."""
    taxa = 22050
    with wave.open(str(destino), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(taxa)
        wav.writeframes(b"\x00\x00" * int(taxa * segundos))
    return destino


def _projeto_com_fala(tmp_path, duracoes: list[float]):
    """Loja com uma fala encadeada em a1 por cena, como `montar_timeline` deixa."""
    loja = ProjectStore(root=tmp_path / "projects")
    pid = loja.create("Visual de teste", 1080, 1920, 30)["id"]
    pasta = tmp_path / "midia"
    pasta.mkdir(parents=True, exist_ok=True)
    with loja.edit(pid, "falas") as vivo:
        for i, segundos in enumerate(duracoes, 1):
            add_clip(vivo, track_id="a1", source=str(_wav_silencioso(pasta / f"cena{i}.wav", segundos)))
    return loja, pid, pasta


ROTEIRO_VISUAL = {
    "titulo": "Truques de foco",
    "cenas": [
        {"texto_tela": "Você perde 2h por dia", "narracao": "Você sentou para estudar e nada feito?"},
        {"texto_tela": "Dois minutos", "narracao": "Comece com uma tarefa de dois minutos."},
    ],
}


def _mp4_falso(destino: Path, segundos: float) -> Path:
    """Clipe real e curto: o motor recusa mídia que o ffprobe não lê."""
    png = destino.with_suffix(".png")
    Image.new("RGB", (64, 96), (34, 68, 102)).save(png)
    return pl.vi.animar_imagem(png, destino, segundos)


def _duracao_real(mp4: Path) -> float:
    """O que o ffprobe lê no arquivo, não o que a timeline pediu."""
    medido = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(mp4)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=True,
    )
    return float(medido.stdout.strip())


def test_montar_visuais_cobre_a_fala_de_cada_cena_sem_refazer_a_conta(tmp_path):
    """
    O clipe entra em v1 com o tempo da fala que já está montada em a1: nem soma
    própria de duração, nem começo fixo. O prompt de cada cena leva o título. A fala
    de 4,91 s não cabe em quadros inteiros — o contêiner nunca pode ficar mais curto
    que ela, senão o motor recusa o `out_point`.
    """
    loja, pid, pasta = _projeto_com_fala(tmp_path, [1.5, 4.91])
    pedidos: list[tuple[str, Path, float]] = []

    def gerador_falso(prompt, destino, segundos, semente=None):
        pedidos.append((prompt, Path(destino), segundos))
        return _mp4_falso(destino, segundos)

    assert pl.montar_visuais(loja, pid, pasta, ROTEIRO_VISUAL, gerador=gerador_falso) == 2
    assert [p[0] for p in pedidos] == [
        "Truques de foco: Você sentou para estudar e nada feito?",
        "Truques de foco: Comece com uma tarefa de dois minutos.",
    ]

    faixas = {t["id"]: t["clips"] for t in loja.get(pid)["tracks"]}
    assert len(faixas["v1"]) == 2
    for fala, clipe, (_, mp4, segundos) in zip(faixas["a1"], faixas["v1"], pedidos):
        assert float(clipe["start"]) == pytest.approx(float(fala["start"]))
        assert _duracao_real(mp4) >= clip_duration(clipe) - 1e-6
        assert _duracao_real(mp4) - clip_duration(clipe) < 1 / 30
        assert segundos == pytest.approx(clip_duration(fala))
        assert Path(clipe["source"]) == mp4.resolve()


def test_a_semente_do_roteiro_e_do_titulo_e_nao_muda_entre_processos() -> None:
    """`hash()` sala por processo; o run precisa repetir a mesma cena no mesmo roteiro."""
    a = pl.semente_do_roteiro({"titulo": "Corte às sete"})
    b = pl.semente_do_roteiro({"titulo": " corte ÀS sete "})
    assert a == b
    assert isinstance(a, int) and 0 <= a < 2**32
    assert pl.semente_do_roteiro({"titulo": "Outro título"}) != a


def test_montar_visuais_passa_a_mesma_semente_para_todas_as_cenas(tmp_path):
    """Semente por cena era ruído diferente e o personagem trocava de traço."""
    loja, pid, pasta = _projeto_com_fala(tmp_path, [1.0, 1.0])
    sementes: list[int] = []

    def gerador_falso(prompt, destino, segundos, semente=None):
        sementes.append(semente)
        return _mp4_falso(destino, segundos)

    pl.montar_visuais(loja, pid, pasta, ROTEIRO_VISUAL, gerador=gerador_falso)
    assert sementes == [pl.semente_do_roteiro(ROTEIRO_VISUAL)] * 2


def test_montar_visuais_a_ancora_vai_para_a_gpu_e_a_fala_fica_na_voz(tmp_path):
    """Com `visual` escrito, a prosa em português não vai para o modelo: vai a âncora."""
    loja, pid, pasta = _projeto_com_fala(tmp_path, [1.0, 1.0])
    roteiro = json.loads(json.dumps(ROTEIRO_VISUAL))
    roteiro["cenas"][0]["visual"] = "an orange red fox crossing a pine forest at dawn"
    pedidos: list[str] = []

    def gerador_falso(prompt, destino, segundos, semente=None):
        pedidos.append(prompt)
        return _mp4_falso(destino, segundos)

    pl.montar_visuais(loja, pid, pasta, roteiro, gerador=gerador_falso)
    assert pedidos[0] == "an orange red fox crossing a pine forest at dawn"
    assert pedidos[1] == "Truques de foco: Comece com uma tarefa de dois minutos."


def test_montar_visuais_avisa_quando_falta_a_ancora(tmp_path):
    """A cena sem âncora vai em português para um modelo que só lê inglês: tem que avisar."""
    loja, pid, pasta = _projeto_com_fala(tmp_path, [1.0, 1.0])
    linhas: list[str] = []
    pl.definir_ouvinte(linhas.append)
    try:
        pl.montar_visuais(
            loja, pid, pasta, ROTEIRO_VISUAL, modo="imagem",
            gerador=lambda p, d, s, **kw: _mp4_falso(d, s),
        )
    finally:
        pl.definir_ouvinte(None)
    aviso = [l for l in linhas if "sem âncora" in l]
    assert len(aviso) == 1, linhas
    assert "2 de 2" in aviso[0]


def test_montar_visuais_cada_modo_aponta_para_a_sua_porta(tmp_path, monkeypatch):
    """`ia` é o vídeo gerado; `imagem` é imagem + push-in. Sem GPU aqui."""
    assert set(pl.GERADORES_VISUAL) == {"ia", "imagem"}
    loja, pid, pasta = _projeto_com_fala(tmp_path, [1.0])
    roteiro = {"titulo": ROTEIRO_VISUAL["titulo"], "cenas": ROTEIRO_VISUAL["cenas"][:1]}
    chamadas: list[tuple] = []
    push_in_real = pl.vi.animar_imagem

    def gerar_imagem_falso(prompt, destino, **kwargs):
        chamadas.append(("imagem", Path(destino)))
        Image.new("RGB", (64, 96), (34, 68, 102)).save(destino)
        return Path(destino)

    def animar_falso(png, destino, segundos, **kwargs):
        chamadas.append(("push-in", Path(png), Path(destino), segundos))
        return push_in_real(png, destino, segundos)

    monkeypatch.setattr(pl.vi, "gerar_imagem", gerar_imagem_falso)
    monkeypatch.setattr(pl.vi, "animar_imagem", animar_falso)

    assert pl.montar_visuais(loja, pid, pasta, roteiro, modo="imagem") == 1

    assert [c[0] for c in chamadas] == ["imagem", "push-in"]
    assert chamadas[0][1] == pasta / "visual_01.png"
    assert chamadas[1][2] == pasta / "visual_01.mp4"
    assert chamadas[1][3] == pytest.approx(1.0)


def test_montar_visuais_modo_inexistente_diz_o_que_existe(tmp_path):
    loja, pid, pasta = _projeto_com_fala(tmp_path, [1.0])
    with pytest.raises(pl.PipelineError, match="use ia ou imagem"):
        pl.montar_visuais(loja, pid, pasta, ROTEIRO_VISUAL, modo="3d")


def test_montar_visuais_sem_fala_para_a_cena_recusa_antes_da_gpu(tmp_path, monkeypatch):
    """A fala manda no tempo: sem clipe de cena na timeline não há o que animar."""
    loja, pid, pasta = _projeto_com_fala(tmp_path, [1.5])
    monkeypatch.setattr(
        pl, "_visuais_ia",
        lambda *a, **k: pytest.fail("a GPU foi chamada sem fala na timeline"),
    )
    with pytest.raises(pl.PipelineError, match="1 clipes de fala para 2 cenas"):
        pl.montar_visuais(loja, pid, pasta, ROTEIRO_VISUAL)


def test_montar_visuais_sem_gpu_deixa_a_faixa_de_video_vazia(tmp_path):
    """Sem GPU o erro sobe com a mensagem do que falta e nada fica na timeline."""
    loja, pid, pasta = _projeto_com_fala(tmp_path, [1.5])

    def gerador_sem_gpu(prompt, destino, segundos, semente=None, ancora=None):
        raise VisualError("Não achei a GPU AMD via torch-directml; a imagem precisa dela.")

    roteiro = {"titulo": ROTEIRO_VISUAL["titulo"], "cenas": ROTEIRO_VISUAL["cenas"][:1]}
    with pytest.raises(VisualError, match="GPU AMD"):
        pl.montar_visuais(loja, pid, pasta, roteiro, gerador=gerador_sem_gpu)

    faixas = {t["id"]: t["clips"] for t in loja.get(pid)["tracks"]}
    assert faixas["v1"] == []
    assert len(faixas["a1"]) == 1


@pytest.mark.parametrize("modo, esperado", [("", 0), ("video", 2)])
def test_executar_so_pede_a_visual_quando_o_criador_escolheu(
    monkeypatch, tmp_path, modo: str, esperado: int
):
    """`visual` vazio não toca a GPU; escolhido, o resumo traz a contagem."""
    monkeypatch.setattr(pl, "gerar_roteiro", lambda *a, **k: pytest.fail("o LLM foi chamado"))
    monkeypatch.setattr(
        pl,
        "gerar_midias",
        lambda roteiro, pasta, **kwargs: {
            "cenas": [
                {"texto_tela": c["texto_tela"], "wav": str(pasta / f"cena{i}.wav")}
                for i, c in enumerate(roteiro["cenas"], 1)
            ],
            "srt": pasta / "legenda.srt",
            "cues": len(roteiro["cenas"]),
        },
    )
    monkeypatch.setattr(pl, "montar_timeline", lambda *a, **k: 12.0)
    chamadas: list[dict] = []

    def falso_visuais(store, project_id, pasta, roteiro, escolhe="", **kwargs):
        chamadas.append({"roteiro": roteiro, "modo": escolhe})
        return len(roteiro["cenas"])

    monkeypatch.setattr(pl, "montar_visuais", falso_visuais)
    loja = ProjectStore(root=tmp_path / "projects")

    resumo = pl.executar(
        "", store=loja, render=False, visual=modo,
        roteiro_texto="Primeiro motivo.\n\nSegundo motivo.",
    )

    assert resumo["visuais"] == esperado
    assert resumo["controle_visual"] is None, (
        "o visual foi falso e não deixou clipe em disco: medir é pulado, não inventado"
    )
    assert len(chamadas) == (1 if modo else 0)
    if modo:
        assert chamadas[0]["modo"] == "ia", "`video` é o nome antigo do vídeo por IA"


def _quadros_que_se_mexem(pasta: Path, n: int = 16) -> list[Path]:
    """A barra anda um passo por quadro: movimento real com a paleta do desenho fixa."""
    from PIL import ImageDraw

    pasta.mkdir(parents=True, exist_ok=True)
    caminhos = []
    for i in range(1, n + 1):
        quadro = Image.new("RGB", (160, 224), (24, 48, 96))
        ImageDraw.Draw(quadro).rectangle([0, i * 12, 160, i * 12 + 18], fill=(226, 120, 40))
        png = pasta / f"{i:04d}.png"
        quadro.save(png)
        caminhos.append(png)
    return caminhos


def _mp4_dos_quadros(pasta: Path, destino: Path) -> Path:
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-framerate", "8", "-i", str(pasta / "%04d.png"),
         "-c:v", "libx264", "-pix_fmt", "yuv420p", str(destino)],
        check=True,
    )
    return destino


def test_controlar_visuais_mede_os_clipes_entregues_e_devolve_o_veredito(tmp_path):
    """As réguas correm no MP4 que a GPU montou, na ordem das cenas."""
    for i in (1, 2):
        _quadros_que_se_mexem(tmp_path / f"q{i}")
        _mp4_dos_quadros(tmp_path / f"q{i}", tmp_path / f"visual_{i:02d}.mp4")
    linhas: list[str] = []
    pl.definir_ouvinte(linhas.append)
    try:
        relatorio = pl.controlar_visuais(tmp_path, 2)
    finally:
        pl.definir_ouvinte(None)
    assert [c["nome"] for c in relatorio["cenas"]] == ["visual_01.mp4", "visual_02.mp4"]
    assert relatorio["aprovado"], relatorio["avisos"]
    assert all(c["movimento"] > pl.qv.MOVIMENTO_PISO for c in relatorio["cenas"])
    assert len(relatorio["padrao"]["pares"]) == 1
    assert [l for l in linhas if l.startswith("controle visual segurou")]


def test_controlar_visuais_no_video_por_ia_mede_o_plano_cru_e_sem_teto(tmp_path, monkeypatch):
    """O `visual_NN.mp4` da cena tem cortes; o que se mede é cada `bruto_NN.mp4`."""
    _quadros_que_se_mexem(tmp_path / "q")
    _mp4_dos_quadros(tmp_path / "q", tmp_path / "bruto_01.mp4")
    _mp4_dos_quadros(tmp_path / "q", tmp_path / "visual_01.mp4")
    tetos: list = []
    medir = pl.qv.medir
    monkeypatch.setattr(
        pl.qv, "medir", lambda clipes, teto=0.0: tetos.append(teto) or medir(clipes, teto=teto)
    )

    relatorio = pl.controlar_visuais(tmp_path, 1, "video")

    assert [c["nome"] for c in relatorio["cenas"]] == ["bruto_01.mp4"]
    assert tetos == [None]


def test_controlar_visuais_avisa_por_nome_de_arquivo_quando_a_cena_congela(tmp_path):
    """O aviso diz qual arquivo refazer — num run de minutos, adivinhar custa caro."""
    png = tmp_path / "parado.png"
    Image.new("RGB", (160, 224), (24, 48, 96)).save(png)
    pl.vi.animar_imagem(png, tmp_path / "visual_01.mp4", 2.0)
    linhas: list[str] = []
    pl.definir_ouvinte(linhas.append)
    try:
        relatorio = pl.controlar_visuais(tmp_path, 1)
    finally:
        pl.definir_ouvinte(None)
    assert not relatorio["aprovado"]
    assert "visual_01.mp4" in relatorio["avisos"][0]
    assert any("quadro congelado" in l for l in linhas), linhas


def test_controlar_visuais_pula_sem_clipe_em_disco_e_nao_inventa_numero(tmp_path):
    assert pl.controlar_visuais(tmp_path, 3) is None


def test_a_regra_do_contra_plano_esta_no_prompt_do_roteirista():
    """
    Um sujeito por quadro foi medido, não é palpite: a regra tem que sobreviver à
    próxima edição do prompt, senão o LLM volta a meter os dois na mesma cena.
    """
    assert "UM personagem só" in pl.SISTEMA_ROTEIRO
    assert "contra-plano" in pl.SISTEMA_ROTEIRO
    assert "looking just past the left edge of the frame" in pl.SISTEMA_ROTEIRO


# ------------------------------------------------------------- fundo do short

IDEIAS = [
    "3 truques de foco no estudo",
    "por que você esquece o que leu",
    "receita de pão de queijo rápido",
    "erros de quem começa a correr",
    "como organizar a mesa de trabalho",
    "o que fazer no primeiro dia em Tóquio",
    "dicas para dormir melhor",
    "quanto custa morar sozinho",
    "história do café no Brasil",
]


def test_tema_do_prompt_e_estavel_e_espalha_as_paletas():
    nomes = templates_de_fundo()
    assert {pl.tema_do_prompt(i) for i in IDEIAS} <= set(nomes)
    assert pl.tema_do_prompt("dicas de foco") == pl.tema_do_prompt("dicas de foco")
    assert len({pl.tema_do_prompt(i) for i in IDEIAS}) > 1, "a ideia não deveria mudar nada"


def test_tema_do_prompt_nao_depende_do_processo():
    """
    A escolha tem de ser a mesma em toda execução: o `hash()` embutido do CPython
    é salgado por processo, então trocar hashlib por ele manteria este teste verde
    dentro de um processo e quebraria o pipeline entre execuções.
    """
    raiz = Path(pl.__file__).resolve().parents[1]
    codigo = "from engine.pipeline import tema_do_prompt; print(tema_do_prompt(input()))"
    saidas = set()
    for semente in ("0", "1", "99"):
        ambiente = dict(os.environ, PYTHONHASHSEED=semente)
        processo = subprocess.run(
            [sys.executable, "-c", codigo],
            input="dicas de foco\n",
            capture_output=True,
            text=True,
            encoding="utf-8",
            cwd=str(raiz),
            env=ambiente,
            timeout=120,
        )
        assert processo.returncode == 0, processo.stderr
        saidas.add(processo.stdout.strip())
    assert len(saidas) == 1, saidas


def test_aplicar_fundo_grava_a_paleta_no_project_json(tmp_path):
    loja = ProjectStore(root=tmp_path / "projects")
    projeto = loja.create("Fundo", 1080, 1920, 30)
    pid = projeto["id"]

    assert pl.aplicar_fundo(loja, pid, "aurora") == "aurora"
    doc = json.loads((loja.project_dir(pid) / "project.json").read_text(encoding="utf-8"))
    assert doc["settings"]["background"] == {"template": "aurora"}


def test_aplicar_fundo_none_devolve_preto_e_limpa_a_chave(tmp_path):
    loja = ProjectStore(root=tmp_path / "projects")
    pid = loja.create("Sem fundo", 1080, 1920, 30)["id"]
    pl.aplicar_fundo(loja, pid, "brasa")

    assert pl.aplicar_fundo(loja, pid, "none") is None
    doc = json.loads((loja.project_dir(pid) / "project.json").read_text(encoding="utf-8"))
    assert "background" not in doc["settings"]


def test_aplicar_fundo_nao_grava_paleta_inexistente(tmp_path):
    loja = ProjectStore(root=tmp_path / "projects")
    pid = loja.create("Fundo inválido", 1080, 1920, 30)["id"]
    arquivo = loja.project_dir(pid) / "project.json"
    antes = arquivo.read_text(encoding="utf-8")

    with pytest.raises(ProjectError, match="Template de fundo desconhecido"):
        pl.aplicar_fundo(loja, pid, "neon")
    assert arquivo.read_text(encoding="utf-8") == antes


def test_executar_escolhe_o_fundo_pelo_prompt(tmp_path, monkeypatch):
    monkeypatch.setattr(pl, "gerar_roteiro", lambda prompt, **kwargs: ROTEIRO)
    monkeypatch.setattr(
        pl,
        "gerar_midias",
        lambda roteiro, pasta, **kwargs: {
            "cenas": [{"texto_tela": "t", "wav": str(pasta / "cena1.wav")}],
            "srt": pasta / "legenda.srt",
            "cues": 3,
        },
    )
    monkeypatch.setattr(pl, "montar_timeline", lambda *args, **kwargs: 33.4)
    monkeypatch.setattr(pl, "renderizar", lambda *args, **kwargs: tmp_path / "saida.mp4")
    loja = ProjectStore(root=tmp_path / "projects")

    resumo = pl.executar("dicas para dormir melhor", store=loja, render=False)

    assert resumo["fundo"] == pl.tema_do_prompt("dicas para dormir melhor")
    doc = json.loads((Path(resumo["project_json"])).read_text(encoding="utf-8"))
    assert doc["settings"]["background"] == {"template": resumo["fundo"]}


def test_executar_o_tema_pedido_vence_o_do_prompt(tmp_path, monkeypatch):
    monkeypatch.setattr(pl, "gerar_roteiro", lambda prompt, **kwargs: ROTEIRO)
    monkeypatch.setattr(
        pl,
        "gerar_midias",
        lambda roteiro, pasta, **kwargs: {
            "cenas": [{"texto_tela": "t", "wav": str(pasta / "cena1.wav")}],
            "srt": pasta / "legenda.srt",
            "cues": 1,
        },
    )
    monkeypatch.setattr(pl, "montar_timeline", lambda *args, **kwargs: 10.0)
    loja = ProjectStore(root=tmp_path / "projects")

    resumo = pl.executar("qualquer ideia", store=loja, render=False, tema="brasa")
    assert resumo["fundo"] == "brasa"
    assert resumo["saida"] is None


# ------------------------------------------------------------------ render


def test_nome_saida_igual_ao_script_do_nucleo():
    assert pl._nome_saida("Short do pipeline ClipMind", "shorts") == "Short-do-pipeline-ClipMind_shorts.mp4"
    assert pl._nome_saida("Meu Short", "youtube-1080") == "Meu-Short_youtube-1080.mp4"


def _projeto_fake(tmp_path, monkeypatch, nome="Meu Short") -> Path:
    (tmp_path / "node_modules").mkdir(exist_ok=True)
    pasta = tmp_path / "projects" / "p_teste"
    pasta.mkdir(parents=True, exist_ok=True)
    arquivo = pasta / "project.json"
    arquivo.write_text(json.dumps({"name": nome}), encoding="utf-8")
    monkeypatch.setattr(pl, "RAIZ", tmp_path)
    # O master dos testes é um stub de bytes; a conferência dele é exerciseda à parte.
    monkeypatch.setattr(
        pl.delivery, "conferir_video", lambda arquivo, **kwargs: {"erros": [], "video": {}, "audio": {}}
    )
    return arquivo


def test_renderizar_avisa_antes_de_chamar_o_npm(tmp_path, monkeypatch):
    monkeypatch.setattr(pl, "RAIZ", tmp_path)
    with pytest.raises(pl.PipelineError) as erro:
        pl.renderizar(tmp_path / "project.json")
    assert "npm install" in str(erro.value)


def test_renderizar_exige_o_project_json(tmp_path, monkeypatch):
    _projeto_fake(tmp_path, monkeypatch)
    with pytest.raises(pl.PipelineError) as erro:
        pl.renderizar(tmp_path / "projects" / "ausente.json")
    assert "Projeto não existe" in str(erro.value)


def test_renderizar_monta_a_linha_do_nucleo_remotio(tmp_path, monkeypatch):
    """O que o pipeline chama é exatamente `npm run render:project <json> --format <id> <saida>`."""
    arquivo = _projeto_fake(tmp_path, monkeypatch)
    vistos: dict = {}

    class Resulto:
        returncode = 0

    def rodar(args, cwd):
        vistos["args"] = args
        vistos["cwd"] = cwd
        destino = Path(args[-1])
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_bytes(b"mp4")
        return Resulto()

    monkeypatch.setattr(pl.subprocess, "run", rodar)
    saida = pl.renderizar(arquivo, formato="youtube-1080", normalizar=False)

    assert vistos["cwd"] == str(tmp_path)
    assert vistos["args"][1:4] == ["run", "render:project", "--"]
    assert vistos["args"][4:] == [
        str(arquivo),
        "--format",
        "youtube-1080",
        str(tmp_path / "output" / "Meu-Short_youtube-1080.novo.mp4"),
    ]
    assert saida.name == "Meu-Short_youtube-1080.mp4"


def test_renderizar_normaliza_o_loudness_depois_do_render(tmp_path, monkeypatch):
    """Entrega = render + −14 LUFS: a normalização roda no arquivo que o núcleo produziu."""
    arquivo = _projeto_fake(tmp_path, monkeypatch)

    class Resulto:
        returncode = 0

    def rodar(args, cwd):
        Path(args[-1]).parent.mkdir(parents=True, exist_ok=True)
        Path(args[-1]).write_bytes(b"mp4")
        return Resulto()

    monkeypatch.setattr(pl.subprocess, "run", rodar)
    chamados: list = []

    def fake_normalizar(entrada, **kwargs):
        chamados.append(Path(entrada))
        return {
            "antes": {"lufs": -21.6},
            "depois": {"lufs": -14.0, "true_peak_dbtp": -1.2},
            "offset": 7.6,
            "saida": str(entrada),
        }

    monkeypatch.setattr(pl.delivery, "normalizar", fake_normalizar)
    saida = pl.renderizar(arquivo, formato="shorts")

    assert saida.name == "Meu-Short_shorts.mp4"
    assert chamados == [saida.with_name("Meu-Short_shorts.novo.mp4")]


def test_renderizar_nao_perde_o_render_quando_a_entrega_falha(tmp_path, monkeypatch):
    arquivo = _projeto_fake(tmp_path, monkeypatch)

    class Resulto:
        returncode = 0

    def rodar(args, cwd):
        Path(args[-1]).parent.mkdir(parents=True, exist_ok=True)
        Path(args[-1]).write_bytes(b"mp4")
        return Resulto()

    monkeypatch.setattr(pl.subprocess, "run", rodar)

    def recusar(entrada, **kwargs):
        raise pl.delivery.EntregaError("FFmpeg não está no PATH")

    monkeypatch.setattr(pl.delivery, "normalizar", recusar)
    with pytest.raises(pl.PipelineError) as erro:
        pl.renderizar(arquivo)
    assert "Render pronto, mas a entrega falhou" in str(erro.value)
    assert (tmp_path / "output" / "Meu-Short_shorts.mp4").is_file()


def test_renderizar_usa_a_saida_pedida_e_nao_o_nome_calculado(tmp_path, monkeypatch):
    arquivo = _projeto_fake(tmp_path, monkeypatch)
    alvo = tmp_path / "entrega" / "custom.mp4"
    chamado: dict = {}

    class Resulto:
        returncode = 0

    def rodar(args, cwd):
        chamado["args"] = args
        Path(args[-1]).parent.mkdir(parents=True, exist_ok=True)
        Path(args[-1]).write_bytes(b"x")
        return Resulto()

    monkeypatch.setattr(pl.subprocess, "run", rodar)
    assert pl.renderizar(arquivo, formato="shorts", saida=alvo, normalizar=False) == alvo
    assert chamado["args"][-1] == str(alvo.with_name("custom.novo.mp4"))
    assert alvo.read_bytes() == b"x"


def test_video_novo_nao_se_perde_quando_o_anterior_esta_aberto(tmp_path, monkeypatch):
    """No Windows, o episódio no player trava a substituição do arquivo."""
    antigo, novo = tmp_path / "ep.mp4", tmp_path / "ep.novo.mp4"
    antigo.write_bytes(b"antigo")
    (tmp_path / "ep_v2.mp4").write_bytes(b"de uma vez anterior")
    novo.write_bytes(b"novo")
    trocar = pl.os.replace

    def preso(origem, destino):
        if Path(destino) == antigo:
            raise PermissionError("em uso")
        trocar(origem, destino)

    monkeypatch.setattr(pl.os, "replace", preso)
    publicado = pl._publicar(novo, antigo, tentativas=2, espera=0)

    assert publicado.name == "ep_v3.mp4"
    assert publicado.read_bytes() == b"novo"
    assert antigo.read_bytes() == b"antigo"


def test_renderizar_detecta_render_que_nao_gerou_arquivo(tmp_path, monkeypatch):
    arquivo = _projeto_fake(tmp_path, monkeypatch, nome="Nada")

    class Resulto:
        returncode = 0

    monkeypatch.setattr(pl.subprocess, "run", lambda args, cwd: Resulto())
    with pytest.raises(pl.PipelineError) as erro:
        pl.renderizar(arquivo)
    assert "não criou" in str(erro.value)


def test_renderizar_reporta_codigo_de_falha_do_npm(tmp_path, monkeypatch):
    arquivo = _projeto_fake(tmp_path, monkeypatch, nome="Falho")

    class Resulto:
        returncode = 1

    monkeypatch.setattr(pl.subprocess, "run", lambda args, cwd: Resulto())
    with pytest.raises(pl.PipelineError) as erro:
        pl.renderizar(arquivo)
    assert "código 1" in str(erro.value)


def test_renderizar_recusa_master_fora_do_padrao_de_upload(tmp_path, monkeypatch):
    """Faixa de cores errada não é detalhe: o transcode do YouTube estoura o quadro."""
    arquivo = _projeto_fake(tmp_path, monkeypatch, nome="Estourado")

    class Resulto:
        returncode = 0

    def rodar(args, cwd):
        Path(args[-1]).parent.mkdir(parents=True, exist_ok=True)
        Path(args[-1]).write_bytes(b"mp4")
        return Resulto()

    monkeypatch.setattr(pl.subprocess, "run", rodar)
    monkeypatch.setattr(
        pl.delivery,
        "conferir_video",
        lambda arquivo, **kwargs: {
            "erros": ["Faixa de cores pc; o YouTube pede faixa limitada (tv)."],
            "video": {},
            "audio": {},
        },
    )
    normalizado: list = []
    monkeypatch.setattr(pl.delivery, "normalizar", lambda entrada, **k: normalizado.append(entrada))

    with pytest.raises(pl.PipelineError) as erro:
        pl.renderizar(arquivo)
    assert "faixa limitada" in str(erro.value)
    assert normalizado == []  # para antes de gastar as passadas de loudnorm


def test_renderizar_reporta_a_falha_da_conferencia_de_etiquetas(tmp_path, monkeypatch):
    arquivo = _projeto_fake(tmp_path, monkeypatch, nome="Sem FFprobe")

    class Resulto:
        returncode = 0

    def rodar(args, cwd):
        Path(args[-1]).parent.mkdir(parents=True, exist_ok=True)
        Path(args[-1]).write_bytes(b"mp4")
        return Resulto()

    monkeypatch.setattr(pl.subprocess, "run", rodar)

    def sem_ffprobe(arquivo, **kwargs):
        raise pl.delivery.EntregaError("FFprobe não está no PATH.")

    monkeypatch.setattr(pl.delivery, "conferir_video", sem_ffprobe)
    with pytest.raises(pl.PipelineError) as erro:
        pl.renderizar(arquivo)
    assert "não pôde ser conferido" in str(erro.value)


# -------------------------------------------------------------------- CLI


def test_parser_expoe_as_etapas():
    args = pl._parser().parse_args(
        ["dicas de foco", "--segundos", "60", "--voz", "pt_BR-cadu-medium", "--sem-render"]
    )
    assert args.prompt == "dicas de foco"
    assert args.segundos == 60.0
    assert args.voz == "pt_BR-cadu-medium"
    assert args.sem_render is True
    assert args.formato == "shorts"


def test_parser_assume_quarenta_segundos_e_render_ligado():
    args = pl._parser().parse_args(["uma ideia"])
    assert args.segundos == 40.0
    assert args.sem_render is False
    assert args.json is False
    assert args.tema == ""


def test_parser_passa_o_tema_do_fundo():
    args = pl._parser().parse_args(["uma ideia", "--tema", "brasa"])
    assert args.tema == "brasa"


def test_parser_visual_so_e_escolhido_quando_a_flag_aparece(tmp_path, monkeypatch):
    """Sem a flag o fundo fica na paleta; `--visual` sozinho é o que a máquina tem."""
    monkeypatch.setenv("CLIPMIND_COMFYUI_DIR", str(tmp_path / "sem-comfy"))
    assert pl._parser().parse_args(["uma ideia"]).visual == ""
    assert pl._parser().parse_args(["uma ideia", "--visual"]).visual == "imagem"
    assert pl._parser().parse_args(["uma ideia", "--visual", "imagem"]).visual == "imagem"
    with pytest.raises(SystemExit):
        pl._parser().parse_args(["uma ideia", "--visual", "3d"])

    (tmp_path / "comfy").mkdir()
    (tmp_path / "comfy" / "main.py").write_text("", encoding="utf-8")
    monkeypatch.setenv("CLIPMIND_COMFYUI_DIR", str(tmp_path / "comfy"))
    assert pl._parser().parse_args(["uma ideia", "--visual"]).visual == "ia"


def test_visual_video_continua_valendo_como_o_video_por_ia():
    """Comando antigo não quebra: `video` é apelido de `ia`."""
    assert pl._parser().parse_args(["uma ideia", "--visual", "video"]).visual == "ia"
    assert pl.normalizar_visual("imagem") == "imagem"


def test_main_devolve_1_e_explica_a_falta_de_token(monkeypatch, capsys):
    def recusar(**kwargs):
        raise llm.LlError("O servidor LLM exigiu autenticação")

    monkeypatch.setattr(llm, "chat_json", recusar)
    assert pl.main(["qualquer coisa"]) == 1
    assert "ERRO" in capsys.readouterr().err


def test_main_imprime_titulo_fora_do_codepage_do_console(monkeypatch):
    """
    O resumo traz o título que o modelo escolheu, e o terminal do Windows é cp1252.

    Sem a troca para UTF-8, um "→" no título derrubava o print na última linha do
    pipeline — com o MP4 já renderizado e o resumo perdido.
    """
    monkeypatch.setattr(
        pl,
        "executar",
        lambda *a, **k: {"projeto_id": "abc12345", "titulo": "Foco → profundidade 🎬", "duracao": 38.2},
    )
    bytes_ = io.BytesIO()
    console = io.TextIOWrapper(bytes_, encoding="cp1252")
    monkeypatch.setattr(sys, "stdout", console)
    monkeypatch.setattr(sys, "stderr", console)

    assert pl.main(["uma ideia"]) == 0
    console.flush()
    assert "🎬" in bytes_.getvalue().decode("utf-8")


# ------------------------------------------------- progresso para outra superfície


def test_definir_ouvinte_entrega_a_linha_sem_tirar_do_console(capsys):
    """
    A página do editor lê o progresso pelo ouvinte; o console continua recebendo.

    Quem roda o pipeline pelo HTTP não tem terminal para ler o `print`.
    """
    linhas: list[str] = []
    pl.definir_ouvinte(linhas.append)
    try:
        pl._progresso("etapa medida")
    finally:
        pl.definir_ouvinte(None)
    pl._progresso("depois do job")
    assert linhas == ["etapa medida"]
    saida = capsys.readouterr().out
    assert "[pipeline] etapa medida" in saida
    assert "[pipeline] depois do job" in saida


def test_ouvinte_de_progresso_e_por_contexto_e_nao_global():
    """
    Dois jobs simultâneos não podem dividir o ouvinte um do outro.

    O contexto separado reproduz a thread do `asyncio.to_thread`: se o ouvinte
    fosse uma variável de módulo, o progresso de um job vazaria para o outro.
    """
    a: list[str] = []
    b: list[str] = []
    pl.definir_ouvinte(a.append)

    def job_b():
        pl.definir_ouvinte(b.append)
        pl._progresso("de b")

    contextvars.copy_context().run(job_b)
    pl._progresso("de a")
    assert a == ["de a"]
    assert b == ["de b"]


# ------------------------------------------------- cliente LLM (HTTP real)


def _provedor_isolado(monkeypatch, base_url: str = "", **extra) -> Provedor:
    """
    Um provedor de teste visto por todo o módulo.

    Mexe em `ai_provedores.ativo`, não em constantes que não existem mais: assim
    `llm.provedor()`, a chave de memória do response_format e as mensagens de erro
    exercitam o código real. O token fica no ambiente do processo, como manda a
    regra do repo — nunca no arquivo de estado.
    """
    prov = Provedor(
        id="laço",
        nome="Servidor de teste",
        base_url=base_url,
        api_key_env="CLIPMIND_LLM_API_KEY",
        **extra,
    )
    monkeypatch.setattr(llm.ai_provedores, "ativo", lambda: prov)
    monkeypatch.setattr(llm, "_rf_ok", {})
    monkeypatch.delenv("CLIPMIND_LLM_API_KEY", raising=False)
    return prov


def _cliente(monkeypatch, servidor: ServidorLLM, token: str = "") -> ServidorLLM:
    prov = _provedor_isolado(monkeypatch, servidor.base_url)
    if token:
        monkeypatch.setenv("CLIPMIND_LLM_API_KEY", token)
    assert prov.api_key == token
    return servidor


def _texto(conteudo: str) -> dict:
    return {"choices": [{"message": {"role": "assistant", "content": conteudo}}]}


def test_chat_json_fala_o_protocolo_openai(monkeypatch):
    with _cliente(monkeypatch, ServidorLLM(_texto(json.dumps(ROTEIRO, ensure_ascii=False)))) as srv:
        dados = llm.chat_json(system="instruções", user="peça", modelo="qwen-3.5-27b", temperatura=0.3)

    assert dados["titulo"] == "3 truques de foco"
    pedido = srv.pedidos[0]
    assert pedido["path"] == "/v1/chat/completions"
    assert pedido["json"]["model"] == "qwen-3.5-27b"
    assert pedido["json"]["response_format"] == {"type": "json_object"}
    assert pedido["json"]["temperature"] == 0.3
    assert [m["role"] for m in pedido["json"]["messages"]] == ["system", "user"]


def test_chat_json_sonda_outro_formato_quando_o_servidor_recusa(monkeypatch):
    """O LM Studio desta máquina responde 400 para json_object: o pedido tem que girar."""
    with _cliente(
        monkeypatch,
        ServidorLLM(_texto(json.dumps(ROTEIRO, ensure_ascii=False)), rf_aceito=("json_schema", "text")),
    ) as srv:
        dados = llm.chat_json(system="s", user="u")

    assert dados["titulo"] == "3 truques de foco"
    assert [p["json"]["response_format"]["type"] for p in srv.pedidos] == ["json_object", "text"]


def test_chat_json_nao_repete_a_sonda_que_ja_foi_respondida(monkeypatch):
    with _cliente(
        monkeypatch,
        ServidorLLM(_texto(json.dumps(ROTEIRO, ensure_ascii=False)), rf_aceito=("json_schema", "text")),
    ) as srv:
        llm.chat_json(system="s", user="u")
        llm.chat_json(system="s", user="u")

    assert [p["json"]["response_format"]["type"] for p in srv.pedidos] == [
        "json_object", "text", "text",
    ]


def test_chat_json_com_schema_pedice_a_gramatica_primeiro(monkeypatch):
    schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}
    with _cliente(monkeypatch, ServidorLLM(_texto('{"ok": true}'))) as srv:
        assert llm.chat_json(system="s", user="u", schema=schema, nome_schema="roteiro") == {"ok": True}

    enviado = srv.pedidos[0]["json"]["response_format"]
    assert enviado["type"] == "json_schema"
    assert enviado["json_schema"] == {"name": "roteiro", "strict": True, "schema": schema}


def test_chat_json_volta_a_o_json_object_para_um_servidor_sem_schema(monkeypatch):
    with _cliente(
        monkeypatch,
        ServidorLLM(_texto(json.dumps(ROTEIRO, ensure_ascii=False)), rf_aceito=("json_object", "text")),
    ) as srv:
        dados = llm.chat_json(system="s", user="u", schema=pl.ESQUEMA_ROTEIRO, nome_schema="roteiro")

    assert dados["titulo"] == "3 truques de foco"
    assert [p["json"]["response_format"]["type"] for p in srv.pedidos] == ["json_schema", "json_object"]


def test_chat_json_nao_gira_os_candidatos_para_um_400_aleatorio(monkeypatch):
    """400 que não fala de response_format é erro de verdade: repassar, não insistir."""
    def boom(*args, **kwargs):
        raise llm.LlError("HTTP 400 do servidor LLM: {'error':'model not loaded'}", codigo=400)

    monkeypatch.setattr(llm, "escolher_modelo", lambda modelo="", p=None: "qwen-3.5-27b")
    monkeypatch.setattr(llm, "_requisicao", boom)
    with pytest.raises(llm.LlError) as erro:
        llm.chat_json(system="s", user="u")
    assert "model not loaded" in str(erro.value)


def test_chat_json_esgota_os_formatos_e_cita_as_recusas(monkeypatch):
    with _cliente(
        monkeypatch,
        ServidorLLM(_texto('{"ok": true}'), rf_aceito=("nenhum_destes",)),
    ) as srv:
        with pytest.raises(llm.LlError) as erro:
            llm.chat_json(system="s", user="u")

    assert "Nenhum response_format foi aceito" in str(erro.value)
    assert "json_object" in str(erro.value) and "text" in str(erro.value)
    assert [p["json"]["response_format"]["type"] for p in srv.pedidos] == ["json_object", "text"]


def test_o_round_de_conserto_vale_dentro_do_formato_escolhido(monkeypatch):
    """Recusa de formato não gasta tentativa de conserto; JSON quebrado ainda tem as duas."""
    with _cliente(
        monkeypatch,
        ServidorLLM(
            [_texto('{"cenas": [},'), _texto(json.dumps(ROTEIRO, ensure_ascii=False))],
            rf_aceito=("json_schema", "text"),
        ),
    ) as srv:
        dados = llm.chat_json(system="s", user="u")

    assert dados["titulo"] == "3 truques de foco"
    assert [p["json"]["response_format"]["type"] for p in srv.pedidos] == [
        "json_object", "text", "text",
    ]


def test_erro_http_carrega_o_codigo_da_resposta(monkeypatch):
    with _cliente(monkeypatch, ServidorLLM(_texto("{}"), rf_aceito=("text",))) as srv:
        with pytest.raises(llm.LlError) as erro:
            llm._requisicao(
                "/chat/completions", {"response_format": {"type": "json_object"}}, metodo="POST"
            )
    assert erro.value.codigo == 400
    assert llm.LlError("qualquer coisa").codigo == 0


def test_formato_em_uso_accounta_o_que_o_servidor_aceitou(monkeypatch):
    with _cliente(
        monkeypatch,
        ServidorLLM(_texto('{"ok": true}'), rf_aceito=("json_schema", "text")),
    ):
        assert llm.formato_em_uso() == ""
        llm.chat_json(system="s", user="u")
        assert llm.formato_em_uso() == "text"


def test_formato_em_uso_reporta_a_gramatica_quando_o_servidor_a_conhece(monkeypatch):
    with _cliente(monkeypatch, ServidorLLM(_texto(json.dumps(ROTEIRO, ensure_ascii=False)))):
        llm.chat_json(system="s", user="u", schema=pl.ESQUEMA_ROTEIRO, nome_schema="roteiro")
        assert llm.formato_em_uso() == "json_schema"


def test_o_progresso_diz_como_a_estrutura_foi_imposta(monkeypatch, capsys):
    """Saber se foi gramática ou só pedido no prompt muda a confiança no roteiro."""
    prov = _provedor_isolado(monkeypatch, "http://127.0.0.1:1234/v1")

    def fake(**kwargs):
        llm._rf_ok[llm._chave_do_provedor(prov)] = {"type": "json_schema"}
        return ROTEIRO

    monkeypatch.setattr(llm, "chat_json", fake)
    pl.gerar_roteiro("tema qualquer")

    saida = capsys.readouterr().out
    assert "[json_schema]" in saida
    assert "roteiro via laço em http://127.0.0.1:1234/v1" in saida


def test_chat_json_envia_bearer_quando_o_servidor_exige(monkeypatch):
    with _cliente(monkeypatch, ServidorLLM(_texto('{"ok":true}'), token="token-de-teste"), token="token-de-teste") as srv:
        assert llm.chat_json(system="s", user="u") == {"ok": True}
    assert srv.pedidos[0]["auth"] == "Bearer token-de-teste"


def test_chat_json_sem_token_recebe_401_acionavel(monkeypatch):
    with _cliente(monkeypatch, ServidorLLM(_texto('{"ok":true}'), token="token-de-teste")) as srv:
        with pytest.raises(llm.LlError) as erro:
            llm.chat_json(system="s", user="u")
    assert "CLIPMIND_LLM_API_KEY" in str(erro.value)
    assert srv.pedidos[0]["auth"] is None


def test_chat_json_conserta_o_json_na_segunda_ida(monkeypatch):
    with _cliente(
        monkeypatch,
        ServidorLLM([_texto('{"cenas": [},'), _texto(json.dumps(ROTEIRO, ensure_ascii=False))]),
    ) as srv:
        dados = llm.chat_json(system="s", user="u")

    assert dados["titulo"] == "3 truques de foco"
    assert len(srv.pedidos) == 2
    mensagens = srv.pedidos[1]["json"]["messages"]
    assert [m["role"] for m in mensagens] == ["system", "user", "assistant", "user"]
    assert "APENAS" in mensagens[-1]["content"]


def test_chat_json_desiste_depois_das_tentativas(monkeypatch):
    with _cliente(monkeypatch, ServidorLLM(_texto("não é json {"))) as srv:
        with pytest.raises(llm.LlError) as erro:
            llm.chat_json(system="s", user="u", tentativas=2)
    assert "2 tentativas" in str(erro.value)
    assert len(srv.pedidos) == 2


def test_roster_de_cli_so_conta_o_que_parece_modelo(monkeypatch):
    """Linhas de tabela não são modelos; sem comando de roster não se inventa nada."""
    prov = _provedor_isolado(
        monkeypatch,
        tipo="cli",
        comando=("opencode", "run"),
        modelos_cmd=("opencode", "models"),
    )
    chamado: list[list[str]] = []

    def fake_executar(argv, limite):
        chamado.append(list(argv))
        return "> opencode\n│ openrouter/x\n\n"

    monkeypatch.setattr(llm, "_executar", fake_executar)
    assert llm.list_models(prov) == []
    assert chamado == [["opencode", "models"]]
    with pytest.raises(llm.LlError) as erro:
        llm.escolher_modelo(p=prov)
    assert "Nenhum modelo disponível em opencode run" in str(erro.value)


def test_cli_raspa_os_escapes_de_terminal_antes_de_parsear(monkeypatch):
    """
    O `lms chat` cola `\x1b[K\x1b[?25h` na frente da resposta, na mesma linha.

    Medido no run real: o modelo devolveu o roteiro inteiro e correto, e o parse
    morreu em `Expecting value: line 1 column 2` por causa dos dois escapes. O
    filtro de linha de baixo não alcança um escape que não começa a linha.
    """
    prov = _provedor_isolado(
        monkeypatch,
        tipo="cli",
        comando=("lms", "chat", "{modelo}", "{prompt}"),
        modelo="qwen/qwen3.8-27b",
    )
    monkeypatch.setattr(
        llm, "_executar", lambda argv, limite: '\x1b[K\x1b[?25h{"titulo": "sol de manhã"}\x1b[?25h'
    )
    assert llm.chat_json(system="s", user="u", p=prov) == {"titulo": "sol de manhã"}


def test_roster_de_cli_le_a_primeira_coluna_da_tabela(monkeypatch):
    """O `lms ls` escreve o modelo numa linha de tabela; o id é a primeira coluna."""
    prov = _provedor_isolado(
        monkeypatch, tipo="cli", comando=("lms", "chat"), modelos_cmd=("lms", "ls")
    )
    saida = (
        "\nYou have 2 models, taking up 17.83 GB of disk space.\n\n"
        "LLM                             PARAMS    ARCH      SIZE\n"
        "qwen/qwen3.8-27b (1 variant)    27B       qwen35    17.74 GB\n"
        "text-embedding-nomic-v1.5                   Nomic BERT 84.11 MB\n"
    )
    monkeypatch.setattr(llm, "_executar", lambda argv, limite: saida)
    assert llm.list_models(prov) == ["qwen/qwen3.8-27b"]


def test_roster_de_cli_nao_leva_o_codigo_de_cor_junto_do_id(monkeypatch):
    """Visto em 2026-12-24: o id saía com `\x1b[2m` grudado e o `lms chat` travava."""
    prov = _provedor_isolado(
        monkeypatch, tipo="cli", comando=("lms", "chat"), modelos_cmd=("lms", "ls")
    )
    saida = "qwen/qwen3.8-27b\x1b[2m (1 variant)\x1b[22m    27B    17.74 GB\n"
    monkeypatch.setattr(llm, "_executar", lambda argv, limite: saida)
    assert llm.list_models(prov) == ["qwen/qwen3.8-27b"]


def test_carga_do_modelo_nao_entra_na_resposta_da_cli(monkeypatch):
    saida = 'Loading qwen 0% ⠋\r\nLoading qwen 50% ⠙\r\n\x1b[K{"ok": 1}\n'
    monkeypatch.setattr(llm, "_executar", lambda argv, limite: saida)
    cli = _provedor_isolado(monkeypatch, tipo="cli", comando=("lms", "chat"))

    assert llm._texto_do_cli(cli, "oi", "qwen") == '{"ok": 1}'


def test_resposta_desandada_nao_e_reenviada_no_conserto(monkeypatch):
    """Um texto enorme e inválido estoura a linha de comando se voltar no pedido."""
    pedidos = []

    def responder(formato, modelo, conversa, temperatura, p):
        pedidos.append(len(conversa))
        return "{" + "x" * 20_000 if len(pedidos) == 1 else '{"ok": 1}'

    monkeypatch.setattr(llm, "_resposta_texto", responder)
    saida = llm._pedir_json({"type": "text"}, "m", [{"role": "user", "content": "oi"}], 0.1, 2, None)

    assert saida == {"ok": 1} and pedidos == [1, 1]


def test_lm_studio_por_cli_usa_o_servidor_http_quando_ele_responde(monkeypatch):
    """Só por HTTP o formato é garantido; sem servidor, segue pela CLI."""
    cli = _provedor_isolado(monkeypatch, tipo="cli", comando=("lms", "chat"))
    cli = dataclasses.replace(cli, id="lmstudio-cli", modelo="qwen/qwen3.8-27b")
    monkeypatch.setattr(llm, "list_models", lambda p: ["qwen/qwen3.8-27b"])
    escolhido = llm.com_formato_garantido(cli)
    assert (escolhido.id, escolhido.modelo) == ("lmstudio", "qwen/qwen3.8-27b")

    def fora_do_ar(p):
        raise llm.LlError("sem servidor")

    monkeypatch.setattr(llm, "list_models", fora_do_ar)
    assert llm.com_formato_garantido(cli) is cli


def test_comando_de_cli_com_tokens_posiciona_modelo_e_prompt(monkeypatch):
    """`lms chat` quer o modelo antes e o texto depois de -p — nem `-m` resolve isso."""
    prov = _provedor_isolado(
        monkeypatch,
        tipo="cli",
        comando=("lms", "chat", "{modelo}", "--reasoning", "off", "-p", "{prompt}"),
        modelo="qwen/qwen3.8-27b",
    )
    chamado: list[list[str]] = []
    monkeypatch.setattr(llm, "_executar", lambda argv, limite: chamado.append(list(argv)) or "ok")
    assert llm.gerar_texto(system="", user="escreve uma frase", p=prov) == "ok"
    assert chamado == [
        ["lms", "chat", "qwen/qwen3.8-27b", "--reasoning", "off", "-p", "escreve uma frase"]
    ]


def test_token_de_modelo_vazio_nao_deixa_argumento_solto(monkeypatch):
    """Sem modelo resolvido o token desaparece com o argumento; `lms chat` escolhe só."""
    prov = _provedor_isolado(
        monkeypatch, tipo="cli", comando=("lms", "chat", "{modelo}", "-p", "{prompt}")
    )
    chamado: list[list[str]] = []
    monkeypatch.setattr(llm, "_executar", lambda argv, limite: chamado.append(list(argv)) or "ok")
    assert llm._texto_do_cli(prov, "oi", "") == "ok"
    assert chamado == [["lms", "chat", "-p", "oi"]]


def test_cli_sem_roster_usa_o_modelo_que_eu_apontei(monkeypatch):
    """O pedido do usuário: apontar um modelo que só ele conhece, sem a CLI listar."""
    prov = _provedor_isolado(
        monkeypatch, tipo="cli", comando=("opencode", "run"), modelo="xpto/modelo-raro"
    )
    chamado: list[list[str]] = []
    monkeypatch.setattr(llm, "_executar", lambda argv, limite: chamado.append(list(argv)) or "oi")
    assert llm.escolher_modelo(p=prov) == "xpto/modelo-raro"
    assert llm.list_models(prov) == []
    assert chamado == []
    assert llm.gerar_texto(system="", user="oi", p=prov) == "oi"
    assert chamado == [["opencode", "run", "-m", "xpto/modelo-raro", "oi"]]


def test_a_lista_de_modelos_nao_espera_o_timeout_de_geracao(monkeypatch):
    """900 s serve ao 27B gerando roteiro; travar a UI num roster é outro negócio."""
    vistos: list = []

    def fake(caminho, payload=None, metodo="GET", p=None, timeout=None):
        vistos.append(timeout)
        return {"data": [{"id": "qwen-3.5-27b"}]}

    _provedor_isolado(monkeypatch, "http://127.0.0.1:1234/v1", timeout=900)
    monkeypatch.setattr(llm, "_requisicao", fake)
    llm.list_models()
    assert vistos == [llm._TIMEOUT_ROSTER]


def test_list_models_e_escolher_modelo_pelo_id(monkeypatch):
    with _cliente(monkeypatch, ServidorLLM(_texto("{}"))) as srv:
        assert llm.list_models() == ["qwen-3.5-27b"]
        assert llm.escolher_modelo("Qwen3.5-27B") == "qwen-3.5-27b"
        assert llm.escolher_modelo("") == "qwen-3.5-27b"
        with pytest.raises(llm.LlError) as erro:
            llm.escolher_modelo("gpt-9")
        assert "Disponíveis" in str(erro.value)
    assert srv.pedidos == []


def test_escolher_modelo_tolera_sufixo_de_arquivo_e_espacos_de_nome(monkeypatch):
    _provedor_isolado(monkeypatch)
    monkeypatch.setattr(
        llm,
        "list_models",
        lambda p=None: [
            "local/Qwen3.5-27B-Instruct/Qwen3.5-27B-Instruct.gguf",
            "qwen3.5:27b-instruct",
        ],
    )
    assert llm.escolher_modelo("qwen3.5-27b-instruct") == (
        "local/Qwen3.5-27B-Instruct/Qwen3.5-27B-Instruct.gguf"
    )
    assert llm.escolher_modelo("Qwen3.5/27B-Instruct") == "qwen3.5:27b-instruct"


def test_o_modelo_salvo_no_provedor_e_a_escolha_padrao(monkeypatch):
    """Apontar o modelo uma vez em `--usar x --modelo y` vale para todos os pedidos."""
    _provedor_isolado(monkeypatch, "http://127.0.0.1:1234/v1", modelo="qwen3.5:27b-instruct")
    monkeypatch.setattr(
        llm, "list_models", lambda p=None: ["mistral-7b", "qwen3.5:27b-instruct"]
    )
    assert llm.escolher_modelo() == "qwen3.5:27b-instruct"
    assert llm.escolher_modelo("Mistral 7B") == "mistral-7b"


def test_servidor_inacessivel_vira_mensagem_de_abrir_o_lm_studio(monkeypatch):
    _provedor_isolado(monkeypatch, "http://127.0.0.1:1/v1")
    with pytest.raises(llm.LlError) as erro:
        llm.list_models()
    assert "LM Studio" in str(erro.value)
    assert "http://127.0.0.1:1/v1" in str(erro.value)


def test_resposta_de_raiocinio_e_usada_quando_content_veio_vazio(monkeypatch):
    dados = {"choices": [{"message": {"role": "assistant", "content": "", "reasoning_content": '{"a":2}'}}]}
    with _cliente(monkeypatch, ServidorLLM(dados)):
        assert llm.chat_json(system="s", user="u") == {"a": 2}


def test_resposta_sem_conteudo_e_denunciada(monkeypatch):
    with _cliente(monkeypatch, ServidorLLM({"choices": []})):
        with pytest.raises(llm.LlError) as erro:
            llm.chat_json(system="s", user="u")
    assert "choices" in str(erro.value)


def test_so_json_isola_o_objeto_de_uma_resposta_tagarela():
    assert json.loads(llm._so_json("Claro!\n```json\n{\"a\":1}\n```\nEspero que ajude")) == {"a": 1}
    assert json.loads(llm._so_json("prefixo {\"a\":1} sufixo")) == {"a": 1}


def test_status_reporta_conectado_com_o_modelo_resolvido(monkeypatch):
    with _cliente(monkeypatch, ServidorLLM(_texto("{}"))) as srv:
        st = llm.status()
    assert st["connected"] is True
    assert st["model"] == "qwen-3.5-27b"
    assert st["auth"] is False
    assert st["provider"] == "laço"
    assert st["tipo"] == "openai"
    assert st["base_url"] == srv.base_url
    assert st["auth_env"] == "CLIPMIND_LLM_API_KEY"
    assert st["models_total"] == 1


def test_status_de_um_cli_reporta_o_comando_em_vezes_do_endereco(monkeypatch):
    """A UI precisa dizer o que será executado quando o provedor não é HTTP."""
    prov = _provedor_isolado(
        monkeypatch,
        tipo="cli",
        comando=("opencode", "run"),
        modelos_cmd=("opencode", "models"),
    )
    pedidos: list[list[str]] = []

    def fake_executar(argv, limite):
        pedidos.append(list(argv))
        return "openrouter/x\n> tabela\n"

    monkeypatch.setattr(llm, "_executar", fake_executar)
    st = llm.status()
    assert st["base_url"] == ""
    assert st["comando"] == ["opencode", "run"]
    assert st["model"] == "openrouter/x"
    assert st["models"] == ["openrouter/x"]
    assert st["models_total"] == 1
    assert prov.tipo == "cli"
    assert pedidos == [["opencode", "models"], ["opencode", "models"]]


def test_status_reporta_falha_sem_lancar(monkeypatch):
    prov = _provedor_isolado(monkeypatch, "http://127.0.0.1:1/v1")
    st = llm.status()
    assert st["connected"] is False
    assert "error" in st
    assert st["provider"] == prov.id


def test_status_do_painel_devolve_o_roster_inteiro_e_o_badge_corta_dez(monkeypatch):
    """
    Um provedor de nuvem anuncia centenas de modelos; oferecer dez não é escolher.

    O corte existe para o badge não crescer, então ele é medido nos dois caminhos:
    `limite_modelos=0` devolve todos e `models_total` continua o tamanho real.
    """
    modelos = tuple(f"modelo-{n}" for n in range(14))
    with _cliente(monkeypatch, ServidorLLM([], modelos=modelos)):
        badge = llm.status()
        painel = llm.status(limite_modelos=0)

    assert len(badge["models"]) == 10
    assert badge["models_total"] == 14
    assert painel["models"] == list(modelos)
    assert painel["models_total"] == 14


def test_main_do_llm_diz_o_provedor_e_o_modelo_ativo(monkeypatch, capsys):
    with _cliente(monkeypatch, ServidorLLM(_texto("{}"))):
        assert llm.main([]) == 0
    saida = capsys.readouterr().out
    assert "laço — Servidor de teste em http://127.0.0.1" in saida
    assert "modelo ativo: qwen-3.5-27b · 1 disponíveis" in saida
    assert "sem token" in saida


def test_main_do_llm_para_de_fora_com_o_servidor_morto(monkeypatch, capsys):
    _provedor_isolado(monkeypatch, "http://127.0.0.1:1/v1")
    assert llm.main([]) == 1
    assert "desconectado" in capsys.readouterr().out


def test_main_do_llm_atende_um_pedido_de_texto(monkeypatch, capsys):
    with _cliente(monkeypatch, ServidorLLM(_texto("Roteiro pronto."))) as srv:
        assert llm.main(["--texto", "escreve aí"]) == 0
    assert capsys.readouterr().out == "Roteiro pronto.\n"
    assert srv.pedidos[0]["json"]["response_format"] == {"type": "text"}


def test_main_do_llm_imprime_resposta_fora_do_codepage(monkeypatch):
    """
    O CMD desta máquina abre em cp1252 e a resposta do modelo é texto livre.

    Um "→" ou um emoji no que a IA devolve derrubaria o `print` depois do pedido
    já ter sido cobrado em VRAM — o console vira UTF-8 antes de qualquer saída.
    """
    bytes_ = io.BytesIO()
    console = io.TextIOWrapper(bytes_, encoding="cp1252")
    monkeypatch.setattr(sys, "stdout", console)
    monkeypatch.setattr(sys, "stderr", console)
    with _cliente(monkeypatch, ServidorLLM(_texto("Foco → profundidade 🎬"))):
        assert llm.main(["--texto", "escreve"]) == 0
    console.flush()
    assert bytes_.getvalue().decode("utf-8").strip() == "Foco → profundidade 🎬"


def test_main_do_llm_em_json_e_lido_por_maquina(monkeypatch, capsys):
    with _cliente(monkeypatch, ServidorLLM(_texto("{}"))):
        assert llm.main(["--json"]) == 0
    saida = json.loads(capsys.readouterr().out)
    assert saida["provider"] == "laço"
    assert saida["connected"] is True


def test_gerar_texto_nao_pede_json_ao_servidor(monkeypatch):
    with _cliente(monkeypatch, ServidorLLM(_texto("oi"))) as srv:
        assert llm.gerar_texto(system="persona", user="diga oi") == "oi"
    pedido = srv.pedidos[0]["json"]
    assert pedido["response_format"] == {"type": "text"}
    assert [m["role"] for m in pedido["messages"]] == ["system", "user"]


def test_gerar_texto_sem_system_manda_so_o_usuario(monkeypatch):
    with _cliente(monkeypatch, ServidorLLM(_texto("oi"))) as srv:
        llm.gerar_texto(system="", user="diga oi")
    assert [m["role"] for m in srv.pedidos[0]["json"]["messages"]] == ["user"]


def test_cli_de_texto_recebe_o_prompt_como_argumento(monkeypatch):
    """`opencode run` não tem /chat/completions: o pedido é um argv e a saída é texto."""
    chamadas: list[list[str]] = []

    def fake_executar(argv, limite):
        chamadas.append(list(argv))
        return "⚙ pensando\n> tabela de status\nClaro! Aqui vai o texto.\n"

    prov = _provedor_isolado(monkeypatch, tipo="cli", comando=("opencode", "run"), modelo="openrouter/x")
    monkeypatch.setattr(llm, "_executar", fake_executar)
    assert llm.gerar_texto(system="persona", user="diga oi", p=prov) == "Claro! Aqui vai o texto."
    assert chamadas == [["opencode", "run", "-m", "openrouter/x", "Instruções: persona\n\nUsuário: diga oi"]]


def test_cli_de_texto_sem_modelo_resolvido_nao_inventa_a_flag(monkeypatch):
    """`-m` só vai quando existe um modelo resolvido; sem ele a CLI escolhe sozinha."""
    chamadas: list[list[str]] = []

    def fake_executar(argv, limite):
        chamadas.append(list(argv))
        return "oi\n"

    prov = _provedor_isolado(monkeypatch, tipo="cli", comando=("opencode", "run"))
    monkeypatch.setattr(llm, "_executar", fake_executar)
    assert llm._texto_do_cli(prov, "diga oi", "") == "oi"
    assert chamadas == [["opencode", "run", "diga oi"]]


def test_chat_json_de_cli_sonda_formats_e_usa_o_round_de_conserto(monkeypatch):
    """A CLI não conhece response_format: um turno só, e o JSON quebrado ainda tem conserto."""
    respostas = ['{"cenas": [},', "```json\n" + json.dumps(ROTEIRO, ensure_ascii=False) + "\n```"]
    pedidos: list[str] = []

    def fake_executar(argv, limite):
        pedidos.append(argv[-1])
        return respostas.pop(0) + "\n"

    prov = _provedor_isolado(monkeypatch, tipo="cli", comando=("opencode", "run"), modelo="openrouter/x")
    monkeypatch.setattr(llm, "_executar", fake_executar)
    dados = llm.chat_json(system="s", user="u", schema=pl.ESQUEMA_ROTEIRO, p=prov)

    assert dados["titulo"] == "3 truques de foco"
    assert respostas == []
    assert len(pedidos) == 2
    assert "Isso não é JSON válido" in pedidos[1]
    assert "Assistente: {\"cenas\": [}," in pedidos[1]
    assert llm.formato_em_uso(prov) == "text"


def test_cli_que_nao_devolve_tool_calls_e_dita_o_caminho(monkeypatch):
    prov = _provedor_isolado(monkeypatch, tipo="cli", comando=("opencode", "run"))
    with pytest.raises(llm.LlError) as erro:
        llm.completar([{"role": "user", "content": "corta"}], ferramentas=[{"type": "function"}], p=prov)
    assert "--usar lmstudio" in str(erro.value)


def test_completar_fala_o_protocolo_de_ferramentas(monkeypatch):
    escolha = {
        "message": {"role": "assistant", "content": None, "tool_calls": [{"id": "1"}]},
        "finish_reason": "tool_calls",
    }
    with _cliente(monkeypatch, ServidorLLM({"choices": [escolha]})) as srv:
        saida = llm.completar(
            [{"role": "user", "content": "corta o silêncio"}],
            modelo="qwen-3.5-27b",
            ferramentas=[{"type": "function", "function": {"name": "add_cut"}}],
        )

    assert saida == escolha
    pedido = srv.pedidos[0]["json"]
    assert pedido["tools"][0]["function"]["name"] == "add_cut"
    assert pedido["tool_choice"] == "auto"
    assert pedido["messages"] == [{"role": "user", "content": "corta o silêncio"}]


def test_completar_sem_ferramentas_nao_manda_a_chave(monkeypatch):
    with _cliente(monkeypatch, ServidorLLM({"choices": [{"message": {"content": "ok"}}]})) as srv:
        assert llm.completar([{"role": "user", "content": "oi"}])["message"]["content"] == "ok"
    assert "tools" not in srv.pedidos[0]["json"]


def test_texto_da_mensagem_pega_o_conteudo_ou_o_raciocinio():
    assert llm._texto_da_mensagem({"content": " oi "}) == "oi"
    assert llm._texto_da_mensagem({"content": "", "reasoning_content": "pensado"}) == "pensado"
    assert llm._texto_da_mensagem({"content": None}) == ""


def test_provedor_cli_sem_modelos_vira_erro_que_aponta_a_saida_vazia(monkeypatch):
    prov = _provedor_isolado(monkeypatch, tipo="cli", comando=("opencode", "run"))
    monkeypatch.setattr(llm, "_executar", lambda argv, limite: "> nada\n")
    assert llm.list_models(prov) == []


def test_executar_traduz_falha_do_processo_em_erro_legivel(monkeypatch, tmp_path):
    """Comando inexistente e código != 0 têm de dizer o que tentar, sem traceback."""
    with pytest.raises(llm.LlError) as erro:
        llm._executar(["comando-que-nao-existe-clipmind"], 5)
    assert "não está no PATH" in str(erro.value)

    real = sys.executable
    with pytest.raises(llm.LlError) as erro:
        llm._executar([real, "-c", "import sys; sys.stderr.write('sem creditos'); sys.exit(3)"], 30)
    assert "código 3" in str(erro.value)
    assert "sem creditos" in str(erro.value)


def test_executar_resolve_o_nome_da_cli_antes_de_abrir_o_processo(monkeypatch):
    """
    O argv[0] é o nome da CLI, mas o que roda é o caminho que `shutil.which` achou.

    Sem essa resolução o Windows chama CreateProcess com `opencode` e leva
    FileNotFoundError — o CreateProcess só acrescenta `.exe` e as CLIs de npm são
    `.cmd`. O teste usa um nome inventado: se o nome cru vazasse para o processo, o
    subprocess não acharia nada e o erro seria "não está no PATH".
    """
    monkeypatch.setattr(llm.shutil, "which", lambda nome: sys.executable)

    assert llm._executar(["clipmind-nao-existe", "-c", "print('resolveu')"], 30).strip() == "resolveu"


@pytest.mark.skipif(os.name != "nt", reason="o PATHEXT do CreateProcess só existe no Windows")
def test_executar_acha_uma_cli_cmd_no_path_no_windows(monkeypatch, tmp_path):
    """Um shim `.cmd` real no PATH: o caso do `opencode` instalado pelo npm nesta máquina."""
    with open(tmp_path / "bob.cmd", "w", encoding="utf-8", newline="") as shim:
        shim.write("@echo off\r\necho bob resolveu\r\n")
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")

    assert llm._executar(["bob"], 30).strip() == "bob resolveu"
