"""Vozes: a criada é de um personagem só, vai à placa uma vez por episódio e não se perde."""
from __future__ import annotations

import subprocess
import wave
from pathlib import Path

import pytest

from engine import comfy
from engine import serie as sr
from engine import traducao
from engine import vozes


def _tom(destino: Path, segundos: float = 1.0) -> None:
    """Um WAV com silêncio nas pontas e um tom no meio, como sai de um TTS."""
    destino.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
         f"sine=frequency=220:sample_rate=24000:duration={segundos}", "-af",
         "adelay=600:all=1,apad=pad_dur=0.6", "-c:a", "pcm_s16le", str(destino)],
        check=True,
    )


@pytest.fixture(autouse=True)
def fingidas(tmp_path, monkeypatch):
    """Biblioteca de vozes temporária e um Qwen fingido que anota cada ida à placa."""
    monkeypatch.setenv("CLIPMIND_SERIES", str(tmp_path / "series"))
    monkeypatch.setenv("CLIPMIND_VOZES", str(tmp_path / "vozes"))
    monkeypatch.setattr(vozes, "qwen_instalado", lambda: True)
    monkeypatch.setattr(comfy, "no_ar", lambda: False)
    monkeypatch.setattr(comfy, "subir", lambda *a, **k: None)
    monkeypatch.setattr(traducao, "para_ingles", lambda textos, *a, **k: ["a deep voice"])
    idas: list[tuple[str, list[dict]]] = []

    def rodar(tarefa, itens, avisar=lambda _t: None):
        idas.append((tarefa, itens))
        for item in itens:
            _tom(Path(item["saida"]))

    monkeypatch.setattr(vozes, "_rodar_qwen", rodar)
    return idas


def test_voz_criada_entra_no_catalogo_e_nunca_e_sorteada(fingidas):
    ident = vozes.desenhar_voz("Barbearia-Texugo", "grave e rouca", "m", 7)

    assert ident == "qwen:barbearia-texugo"
    assert vozes.catalogo()[0] == {"id": ident, "genero": "m", "descricao": "grave e rouca"}
    assert vozes.validar(ident) == ident
    for _ in range(3):
        assert not vozes.sortear([("kokoro:pm_alex", 0.0)], "m")[0].startswith("qwen:")
    tarefa, itens = fingidas[0]
    assert tarefa == "desenhar" and "Brazilian accent" in itens[0]["descricao"]


def test_as_falas_de_vozes_criadas_vao_a_placa_de_uma_vez(fingidas, tmp_path):
    a, b = vozes.desenhar_voz("s-a", "uma"), vozes.desenhar_voz("s-b", "outra")
    fingidas.clear()
    pedidos = [
        {"texto": "Senta aqui.", "destino": tmp_path / "1.wav", "voz": a},
        {"texto": "Não tenho tempo.", "destino": tmp_path / "2.wav", "voz": b},
        {"texto": "Rapidinho então.", "destino": tmp_path / "3.wav", "voz": a, "ritmo": 1.2},
    ]

    prontas = vozes.sintetizar_lote(pedidos)

    assert [t for t, _ in fingidas] == ["falar"] and len(fingidas[0][1]) == 3
    assert fingidas[0][1][0]["referencia"].endswith("s-a.wav")
    for pedido, pronta in zip(pedidos, prontas):
        with wave.open(str(pedido["destino"]), "rb") as wav:
            assert wav.getnframes() > 0
        # o silêncio das pontas saiu: a legenda começa quando a voz começa
        assert pronta["duracao"] < 1.6 and pronta["palavras"]
    assert prontas[2]["duracao"] < prontas[0]["duracao"]
    assert not list(tmp_path.glob("*_cru.wav"))


def test_fala_ja_gravada_volta_igual_e_so_a_que_mudou_e_refeita(fingidas, tmp_path):
    voz = vozes.desenhar_voz("s-a", "uma")
    pedidos = [
        {"texto": "Senta aqui.", "destino": tmp_path / "1.wav", "voz": voz},
        {"texto": "Já vai.", "destino": tmp_path / "2.wav", "voz": voz},
    ]
    primeiras = vozes.sintetizar_lote(pedidos, reaproveitar=True)
    fingidas.clear()

    assert vozes.sintetizar_lote(pedidos, reaproveitar=True) == primeiras
    assert fingidas == []

    pedidos[1]["texto"] = "Espera um pouco."
    vozes.sintetizar_lote(pedidos, reaproveitar=True)

    [(tarefa, itens)] = fingidas
    assert tarefa == "falar" and [i["texto"] for i in itens] == ["Espera um pouco."]


def test_ouvir_uma_voz_criada_nao_usa_a_placa(fingidas, tmp_path):
    ident = vozes.desenhar_voz("s-a", "uma")
    fingidas.clear()

    destino = vozes.amostra(ident, tmp_path / "amostra.wav", "")

    assert destino.read_bytes() == vozes.referencia(ident).read_bytes()
    assert fingidas == []


def test_criar_a_voz_do_personagem_persiste_e_refazer_muda_a_semente(fingidas, monkeypatch):
    monkeypatch.setattr(vozes, "_kokoro_instalado", lambda: True)
    serie = sr.Serie.criar("Barbearia")
    serie.adicionar_personagem("Texugo", "a badger", voz="kokoro:pm_alex", tom=-2)

    serie.criar_voz("texugo", "grave, rouca e resmungona", "m")
    serie.criar_voz("texugo", "grave, rouca e resmungona", "m")
    serie.criar_voz("narrador", "contador de histórias")

    pessoas = sr.Serie.abrir("barbearia").dados
    assert pessoas["personagens"]["texugo"]["voz"] == "qwen:barbearia-texugo"
    assert pessoas["personagens"]["texugo"]["tom"] == 0.0
    assert pessoas["narrador"]["voz"] == "qwen:barbearia-narrador"
    assert fingidas[0][1][0]["semente"] != fingidas[1][1][0]["semente"]
    with pytest.raises(sr.SerieError, match="Descreva"):
        serie.criar_voz("texugo", "  ")


def test_voz_criada_que_sumiu_do_disco_e_recusada_com_o_caminho(fingidas):
    ident = vozes.desenhar_voz("s-a", "uma")
    vozes.referencia(ident).unlink()

    with pytest.raises(vozes.VozError, match="não está instalada"):
        vozes.validar(ident)


def test_gravacao_enviada_vira_a_voz_e_guarda_o_que_foi_dito(fingidas, tmp_path, monkeypatch):
    monkeypatch.setattr(vozes, "transcrever", lambda wav: "Uai, sô, que trem bão.")
    _tom(tmp_path / "envio.wav", 5.0)
    serie = sr.Serie.criar("Barbearia")
    serie.adicionar_personagem("Texugo", "a badger", voz="piper:pt_BR-faber-medium")

    serie.gravar_voz("texugo", (tmp_path / "envio.wav").read_bytes(), "m")

    assert sr.Serie.abrir("barbearia").dados["personagens"]["texugo"]["voz"] == "qwen:barbearia-texugo"
    ficha = vozes.dir_criadas() / "barbearia-texugo.json"
    assert "Uai, sô" in ficha.read_text(encoding="utf-8")
    assert not fingidas  # copiar uma gravação não usa a placa
    _tom(tmp_path / "curta.wav", 1.0)
    with pytest.raises(vozes.VozError, match="pelo menos"):
        serie.gravar_voz("texugo", (tmp_path / "curta.wav").read_bytes())


def test_sotaque_vai_para_o_roteiro_e_para_a_voz_criada(fingidas, monkeypatch):
    serie = sr.Serie.criar("Barbearia")
    serie.adicionar_personagem("Texugo", "a badger", voz="piper:pt_BR-faber-medium")
    serie.ajustar(sotaque="mineiro")
    assert "gente de Minas Gerais" in sr._biblia(serie)

    serie.adicionar_personagem("Texugo", sotaque="carioca")
    serie.criar_voz("texugo", "grave e rouca", "m")
    serie.adicionar_personagem("Texugo", "a badger with glasses")  # não perde o que já tinha

    pessoa = sr.Serie.abrir("barbearia").dados["personagens"]["texugo"]
    assert (pessoa["sotaque"], pessoa["voz_descricao"]) == ("carioca", "grave e rouca")
    assert "carioca" in fingidas[0][1][0]["descricao"]
    with pytest.raises(vozes.VozError, match="não existe"):
        serie.ajustar(sotaque="lisboeta")


def test_pausas_ficam_do_mesmo_tamanho_e_a_legenda_acompanha(tmp_path):
    wav = tmp_path / "fala.wav"
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
         "sine=frequency=220:sample_rate=24000:duration=0.5", "-filter_complex",
         "[0]asplit[a][b];[a]adelay=600:all=1,apad=pad_dur=0.8[x];[b]apad=pad_dur=0.6[y];"
         "[x][y]concat=n=2:v=0:a=1", "-c:a", "pcm_s16le", str(wav)],
        check=True,
    )
    palavras = [{"texto": "um", "inicio": 0.6, "fim": 1.1},
                {"texto": "dois", "inicio": 1.9, "fim": 2.4}]

    novas = vozes.acertar_pausas(wav, palavras)

    with wave.open(str(wav), "rb") as audio:
        duracao = audio.getnframes() / audio.getframerate()
    ponta, dentro = vozes.PONTA_INICIO, vozes.PAUSA_DENTRO
    assert duracao == pytest.approx(ponta + 0.5 + dentro + 0.5 + vozes.PONTA_FIM, abs=0.03)
    assert novas[0]["inicio"] == pytest.approx(ponta, abs=0.03)
    assert novas[1]["inicio"] == pytest.approx(ponta + 0.5 + dentro, abs=0.03)
    assert vozes.acertar_pausas(wav, novas) == novas  # passar de novo não muda nada


def test_frases_saem_corridas_e_a_legenda_fica_como_foi_escrita(tmp_path, monkeypatch):
    falado = []

    def piper(texto, destino, voz="", ritmo=1.0):
        falado.append(texto)
        _tom(Path(destino))
        return {"palavras": [{"texto": p, "inicio": 0.6, "fim": 0.9} for p in texto.split()]}

    monkeypatch.setattr(vozes.pl, "sintetizar", piper)
    escrito = "Tá fechado, ó! Mas entra... Que foi? Nada."

    pronta = vozes.sintetizar(escrito, tmp_path / "f.wav", voz="piper:pt_BR-jeff-medium")

    assert falado == ["Tá fechado, ó, Mas entra, Que foi? Nada."]
    assert " ".join(p["texto"] for p in pronta["palavras"]) == escrito


def test_elenco_grande_repete_voz_brasileira_em_vez_de_soar_a_portugal(monkeypatch):
    instaladas = [{"id": "piper:pt_BR-helena-medium", "genero": "f"},
                  {"id": "piper:pt_BR-cadu-medium", "genero": "m"},
                  {"id": "piper:pt_BR-jeff-medium", "genero": "m"},
                  {"id": "kokoro:pm_alex", "genero": "m"},
                  {"id": "kokoro:pf_dora", "genero": "f"}]
    monkeypatch.setattr(vozes, "catalogo", lambda: instaladas)
    usadas: list[tuple[str, float]] = []
    for genero in ("f", "f", "f", "m", "m", "m", "m"):
        usadas.append(vozes.sortear(usadas, genero))

    assert all(voz.startswith("piper:") for voz, _ in usadas)
    assert len(set(usadas)) == len(usadas)  # ninguém soa igual a ninguém


def test_ponto_entre_sons_iguais_continua_sendo_pausa():
    assert vozes._corrido("Roxa a senhora já é. É o xale.") == "Roxa a senhora já é. É o xale."
    assert vozes._corrido("Tá bom. E o que é?") == "Tá bom, E o que é?"
    emendada = {"texto": "Já é. É.", "voz": "piper:pt_BR-jeff-medium"}
    assert vozes._tem_fusao(emendada["texto"]) and not vozes._tem_fusao("Que foi? Nada. Vem.")


@pytest.fixture
def natural(tmp_path, monkeypatch):
    """Um Chatterbox fingido: grava um tom por fala e anota cada carregamento do modelo."""
    monkeypatch.setattr(vozes, "chatterbox_instalado", lambda: True)
    vozes.dir_criadas().mkdir(parents=True, exist_ok=True)
    _tom(vozes.dir_criadas() / "cb-barbearia-texugo.wav", 4.0)
    (vozes.dir_criadas() / "cb-barbearia-texugo.json").write_text(
        '{"descricao": "gravação enviada", "genero": "m"}', encoding="utf-8")
    idas: list[list[dict]] = []

    def rodar(python, worker, corpo, nome, avisar=lambda _t: None, extra=None):
        idas.append(corpo["itens"])
        for item in corpo["itens"]:
            _tom(Path(item["saida"]))

    monkeypatch.setattr(vozes, "_rodar_motor", rodar)
    monkeypatch.setattr(vozes, "_nota", lambda audio, texto: 1.0)
    return idas


def test_voz_natural_entra_no_catalogo_e_nunca_e_sorteada(natural):
    ids = [v["id"] for v in vozes.catalogo()]

    assert "cb:barbearia-texugo" in ids
    assert not any(i.startswith("qwen:cb-") for i in ids)  # a gravação não vira voz do Qwen
    for genero in ("m", "f", "m"):
        assert not vozes.sortear([], genero)[0].startswith("cb:")


def test_falas_naturais_carregam_o_modelo_uma_vez(natural, tmp_path):
    pedidos = [{"texto": t, "destino": tmp_path / f"{i}.wav", "voz": "cb:barbearia-texugo"}
               for i, t in enumerate(("Tá fechado, ó!", "Mas entra aí."))]

    prontas = vozes.sintetizar_lote(pedidos)

    assert len(natural) == 1 and len(natural[0]) == 2
    assert all(p["duracao"] > 0 and p["palavras"] for p in prontas)
    assert natural[0][0]["referencia"].endswith("cb-barbearia-texugo.wav")


def test_fala_natural_torta_e_gerada_de_novo_e_fica_a_melhor(natural, tmp_path, monkeypatch):
    notas = iter((0.2, 0.95, 0.92))
    monkeypatch.setattr(vozes, "_nota", lambda audio, texto: next(notas))
    pedidos = [{"texto": "Primeira fala.", "destino": tmp_path / "a.wav", "voz": "cb:barbearia-texugo"},
               {"texto": "Segunda fala.", "destino": tmp_path / "b.wav", "voz": "cb:barbearia-texugo"}]

    vozes.sintetizar_lote(pedidos)

    assert [len(ida) for ida in natural] == [2, 1]  # só a que saiu torta volta à placa
    assert natural[1][0]["texto"] == "Primeira fala."
    assert natural[1][0]["semente"] != natural[0][0]["semente"]
    assert (tmp_path / "a.wav").is_file() and (tmp_path / "b.wav").is_file()


def test_o_transcritor_formal_nao_reprova_a_fala_coloquial():
    assert vozes._parecida("Peraí, tô só varrendo. Tá?", "Espera aí, estou só varrendo, está?") > 0.95
    assert vozes._parecida("Não falei que era rapidinho?", "O gato subiu no telhado azul.") < 0.5


def test_gravacao_enviada_prefere_a_voz_natural(natural, tmp_path, monkeypatch):
    monkeypatch.setattr(vozes, "transcrever", lambda wav: "Uai, sô, que trem bão.")
    _tom(tmp_path / "envio.wav", 5.0)

    assert vozes.gravar_voz("barbearia-coruja", (tmp_path / "envio.wav").read_bytes(), "f") == \
        "cb:barbearia-coruja"
    assert (vozes.dir_criadas() / "cb-barbearia-coruja.wav").is_file()
