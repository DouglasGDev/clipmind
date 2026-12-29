"""Séries: elenco persistente, roteiro padrão, arte própria, produção e API."""
from __future__ import annotations

import contextlib
import dataclasses
import subprocess
import time
import wave
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from engine import ai_provedores
from engine import comfy
from engine import serie as sr
from engine import decupagem
from engine import serie_api
from engine import som
from engine import traducao
from engine import video_ia
from engine import vozes
from engine.editor_project import ProjectStore, validate_project

CATALOGO = [
    {"id": "kokoro:pf_dora", "genero": "f"},
    {"id": "kokoro:pm_alex", "genero": "m"},
    {"id": "piper:pt_BR-faber-medium", "genero": "m"},
]

EPISODIO = """# Corte às sete
Resumo: a coruja chega antes da loja abrir.

## Cena 1: barbearia
Visual: the badger barber sweeps the floor, the owl rushes in
Movimento: the camera pushes in
Em cena: texugo, Dona Coruja

NARRADOR: Seis da manhã e a luz já está acesa.
TEXUGO: Cliente que chega cedo senta primeiro.
DONA CORUJA: Primeiro e depressa, que eu tenho reunião.

## Cena 2
Visual: close on the owl looking at the mirror

Dona Coruja: Ficou bom. Mas não espalha.
"""


@pytest.fixture(autouse=True)
def isolada(tmp_path, monkeypatch):
    """Séries numa pasta temporária, vozes fingidas e nenhuma placa."""
    monkeypatch.setenv("CLIPMIND_SERIES", str(tmp_path / "series"))
    monkeypatch.setattr(vozes, "catalogo", lambda: list(CATALOGO))
    monkeypatch.setattr(traducao, "para_ingles", lambda textos, *a, **k: list(textos))
    monkeypatch.setattr(comfy, "subir", lambda *a, **k: None)
    monkeypatch.setattr(comfy, "no_ar", lambda: False)
    monkeypatch.setattr(som, "disponivel", lambda: False)
    return tmp_path


def _serie(formato: str = "vertical") -> sr.Serie:
    serie = sr.Serie.criar("Barbearia do Texugo", "um barbeiro", formato=formato)
    serie.adicionar_personagem("Texugo", "a badger barber", genero="m")
    serie.adicionar_personagem("Dona Coruja", "an owl lady", genero="f")
    serie.adicionar_cenario("barbearia", "a cozy barbershop")
    return serie


def _wav(destino: Path, segundos: float) -> Path:
    destino.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(destino), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(22050)
        w.writeframes(b"\x00\x00" * int(22050 * segundos))
    return destino


def _imagem(destino: Path, filtro: str = "color=c=red:size=64x96") -> Path:
    destino.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", filtro, "-frames:v", "1", str(destino)],
        check=True,
    )
    return destino


# ----------------------------------------------------------------- elenco

def test_cada_personagem_ganha_uma_voz_propria_e_ela_persiste():
    serie = _serie()
    reaberta = sr.Serie.abrir("barbearia-do-texugo")
    pessoas = reaberta.dados["personagens"]

    assert pessoas["texugo"]["voz"] == "kokoro:pm_alex"
    assert pessoas["dona-coruja"]["voz"] == "kokoro:pf_dora"
    assert pessoas["texugo"]["cor"] != pessoas["dona-coruja"]["cor"]
    assert serie.dados["narrador"]["voz"] == "piper:pt_BR-faber-medium"


def test_alterar_um_campo_mantem_o_resto_do_personagem():
    serie = _serie()
    antes = dict(serie.dados["personagens"]["texugo"])

    serie.adicionar_personagem("texugo", papel="resmungão", tom=-2)

    depois = serie.dados["personagens"]["texugo"]
    assert (depois["tom"], depois["papel"]) == (-2.0, "resmungão")
    for campo in ("voz", "cor", "descricao", "semente", "nome", "ritmo"):
        assert depois[campo] == antes[campo]


def test_voz_que_nao_existe_e_tom_fora_da_faixa_sao_recusados():
    serie = _serie()
    with pytest.raises(vozes.VozError, match="não está instalada"):
        serie.adicionar_personagem("texugo", voz="kokoro:nao_existe")
    with pytest.raises(sr.SerieError, match="tom"):
        serie.adicionar_personagem("texugo", tom=30)


def test_remover_move_para_a_lixeira_e_nao_apaga():
    serie = _serie()
    _imagem(serie.ficha("texugo"))

    destino = serie.remover("personagem", "texugo")

    assert "texugo" not in sr.Serie.abrir(serie.dados["id"]).dados["personagens"]
    assert (destino / "ficha.png").is_file()
    assert (destino / "dados.json").is_file()


def test_arte_enviada_vira_a_referencia_e_o_original_fica_guardado(isolada):
    serie = _serie()
    enviada = _imagem(isolada / "arte.png", "color=c=blue@0.0:size=200x300,format=rgba")

    referencia = serie.importar_arte("personagem", "texugo", enviada.read_bytes())

    assert referencia == serie.ficha("texugo") and referencia.is_file()
    assert serie.original("personagem", "texugo").is_file()
    referencia.write_bytes(b"outra")
    assert serie.usar_original("personagem", "texugo").read_bytes() != b"outra"
    with pytest.raises(sr.SerieError, match="PNG, JPG ou WEBP"):
        serie.importar_arte("personagem", "texugo", b"<html>nada</html>")


# ---------------------------------------------------------------- roteiro

def test_episodio_no_formato_padrao_e_lido_e_reescrito_igual():
    serie = _serie()
    lido = sr.ler_episodio(EPISODIO, serie)

    assert lido["titulo"] == "Corte às sete"
    assert [c["cenario"] for c in lido["cenas"]] == ["barbearia", ""]
    assert [f["quem"] for f in lido["cenas"][0]["falas"]] == ["narrador", "texugo", "dona-coruja"]
    assert lido["cenas"][0]["em_cena"] == ["texugo", "dona-coruja"]
    de_novo = sr.ler_episodio(sr.escrever_episodio(lido, serie), serie)
    assert de_novo["cenas"] == lido["cenas"]


def test_objeto_da_serie_entra_na_cena_e_volta_igual():
    serie = _serie()
    serie.adicionar_objeto("Tesoura da Sorte", "golden scissors with a red ribbon")
    texto = EPISODIO.replace("Em cena: texugo, Dona Coruja", "Em cena: texugo, Dona Coruja\nObjetos: Tesoura da Sorte")
    lido = sr.ler_episodio(texto, serie)
    assert lido["cenas"][0]["objetos"] == ["tesoura-da-sorte"]
    de_novo = sr.ler_episodio(sr.escrever_episodio(lido, serie), serie)
    assert de_novo["cenas"] == lido["cenas"]
    with pytest.raises(sr.SerieError, match="não está na série"):
        sr.ler_episodio(texto.replace("Objetos: Tesoura da Sorte", "Objetos: varinha"), serie)


def test_api_guarda_objetos_como_elenco(cliente):
    cliente.post("/api/series", json={"nome": "Barbearia"})
    base = "/api/series/barbearia"
    corpo = {"nome": "Troféu", "descricao": "a golden trophy cup"}
    criado = cliente.post(f"{base}/objetos", json=corpo)
    assert criado.status_code == 200
    assert [o["id"] for o in criado.json()["serie"]["objetos"]] == ["trofeu"]
    assert cliente.post(f"{base}/objetos", json=corpo).status_code == 409
    assert cliente.delete(f"{base}/objetos/trofeu").json()["serie"]["objetos"] == []


def test_capa_usa_um_quadro_do_episodio_e_troca_quando_pedido(tmp_path):
    from PIL import Image

    from engine import capa

    cenas = tmp_path / "cenas"
    cenas.mkdir()
    for nome, cor in (("quadro_01.png", "red"), ("quadro_02.png", "blue")):
        Image.new("RGB", (72, 128), cor).save(cenas / nome)
    (cenas / "planos.json").write_text(
        '[{"quadro": "quadro_01.png", "plano": "Plano geral"}, {"quadro": "quadro_02.png", "plano": "Close"}]',
        encoding="utf-8",
    )
    feita = capa.gerar(tmp_path, "Barbearia do Texugo", 3, "A Grande Final", copia=tmp_path / "v_capa.jpg")
    with Image.open(feita) as img:
        assert img.size == (1080, 1920)
        azul = img.getpixel((60, 120))  # o close vai na frente do plano geral
    assert azul[2] > azul[0] and (tmp_path / "v_capa.jpg").is_file()
    capa.gerar(tmp_path, "Barbearia do Texugo", 3, "A Grande Final", proxima=True)
    with Image.open(feita) as img:
        assert img.getpixel((60, 120))[0] > 200


def test_acao_da_cena_e_de_cada_personagem_sobrevivem_a_ida_e_volta():
    serie = _serie()
    texto = EPISODIO.replace(
        "Em cena: texugo, Dona Coruja",
        "Ação: the badger cuts the owl's feathers\nAção Dona Coruja: sitting under a white cape\n"
        "Em cena: texugo, Dona Coruja",
    )
    assert texto != EPISODIO

    cena = sr.ler_episodio(texto, serie)["cenas"][0]

    assert cena["acao"] == "the badger cuts the owl's feathers"
    assert cena["poses"] == {"dona-coruja": "sitting under a white cape"}
    lido = sr.ler_episodio(texto, serie)
    assert sr.ler_episodio(sr.escrever_episodio(lido, serie), serie)["cenas"] == lido["cenas"]
    with pytest.raises(sr.SerieError, match="pinguim"):
        sr.ler_episodio(texto.replace("Ação Dona Coruja:", "Ação pinguim:"), serie)


@pytest.mark.parametrize(
    "texto, erro",
    [
        ("## Cena\nVisual: x\nTEXUGO: oi", "título"),
        ("# T\n## Cena\nVisual: x\nPINGUIM: oi", "Linha 4"),
        ("# T\n## Cena: praia\nVisual: x\nTEXUGO: oi", "praia"),
        ("# T\n## Cena\nTEXUGO: oi", "Visual"),
        ("# T\n## Cena\nVisual: x", "nenhuma fala"),
    ],
)
def test_erro_de_roteiro_aponta_o_que_falta(texto, erro):
    with pytest.raises(sr.SerieError, match=erro):
        sr.ler_episodio(texto, _serie())


def test_esqueleto_em_branco_ja_e_um_episodio_valido():
    serie = _serie()
    lido = sr.ler_episodio(sr.modelo_de_episodio(serie, "Piloto"), serie)
    assert len(lido["cenas"]) == len(serie.dados["estrutura"])


def test_tempos_nao_se_sobrepoem_e_o_plano_troca_com_quem_fala():
    episodio = {"cenas": [{"falas": [
        {"quem": "narrador", "texto": "a"}, {"quem": "texugo", "texto": "b"},
        {"quem": "dona-coruja", "texto": "c"},
    ]}]}
    cena = sr.marcar_tempos(episodio, [[3.5, 3.5, 8.0]])[0]

    for antes, depois in zip(cena["falas"], cena["falas"][1:]):
        assert antes["inicio"] + antes["duracao"] < depois["inicio"]
    assert [orador for _, orador in cena["trechos"]] == ["", "texugo", "dona-coruja"]
    assert sum(s for s, _ in cena["trechos"]) == pytest.approx(cena["duracao"])


# --------------------------------------------------------------- tempo do vídeo

@pytest.mark.parametrize("texto, segundos", [
    ("2:00", 120), ("2 min", 120), ("1min30", 90), ("1 minuto e 5 s", 0), ("90", 90),
    ("45 s", 45), ("auto", 0), ("", 0),
])
def test_tempo_do_video_aceita_os_jeitos_de_escrever(texto, segundos):
    if texto == "1 minuto e 5 s":
        assert sr.ler_duracao(texto) == 65
    else:
        assert sr.ler_duracao(texto) == segundos


@pytest.mark.parametrize("texto", ["dois minutos", "3 s", "11:00", "2:75"])
def test_tempo_fora_da_faixa_ou_ilegivel_e_recusado(texto):
    with pytest.raises(sr.SerieError):
        sr.ler_duracao(texto)


def test_tempo_do_video_fica_no_topo_do_roteiro_e_pode_sair():
    serie = _serie()
    arquivo = serie.proximo_episodio()
    arquivo.parent.mkdir(parents=True, exist_ok=True)
    arquivo.write_text(sr.modelo_de_episodio(serie, "Piloto"), encoding="utf-8")

    assert sr.definir_duracao(serie, arquivo.stem, 120) == 120
    texto = arquivo.read_text(encoding="utf-8")
    assert texto.splitlines()[1] == "Duração: 2:00"
    assert sr.ler_episodio(texto, serie)["duracao"] == 120
    assert sr.escrever_episodio(sr.ler_episodio(texto, serie), serie).splitlines()[1] == "Duração: 2:00"

    sr.definir_duracao(serie, arquivo.stem, "")
    assert "Duração" not in arquivo.read_text(encoding="utf-8")
    with pytest.raises(sr.SerieError, match="horizontal"):
        sr.definir_duracao(serie, arquivo.stem, "4:00")


def test_tempo_pedido_vira_conta_de_falas():
    assert sr.tamanho_do_roteiro(45, 5) == (5, 18)
    assert sr.tamanho_do_roteiro(60, 5) == (5, 24)
    cenas, falas = sr.tamanho_do_roteiro(120, 5)
    assert cenas == 10 and falas == 48, "episódio longo ganha cenas, não só falas empilhadas"
    assert sr.tamanho_do_roteiro(15, 5) == (3, 6)


def _resposta_de_falas(por_cena: int, cenas: int):
    return {"cenas": [
        {"falas": [{"quem": "texugo" if i % 2 else "dona-coruja", "texto": f"fala {c} {i} mais"}
                   for i in range(por_cena)]}
        for c in range(cenas)
    ]}


def test_alongar_escreve_mais_falas_sem_mexer_no_que_se_ve(monkeypatch):
    serie = _serie()
    arquivo = serie.proximo_episodio()
    arquivo.parent.mkdir(parents=True, exist_ok=True)
    arquivo.write_text(EPISODIO, encoding="utf-8")
    antes = sr.ler_episodio(EPISODIO, serie)
    pedidos: list[str] = []

    def chat_json(**kwargs):
        pedidos.append(kwargs["user"])
        return _resposta_de_falas(8, len(antes["cenas"]))

    monkeypatch.setattr(sr.llm, "chat_json", chat_json)
    _sem_placa(monkeypatch)
    monkeypatch.setattr(sr.comfy, "no_ar", lambda *a, **k: False)

    assert sr.alongar_com_llm(serie, "1", 40) == arquivo
    depois = sr.ler_episodio(arquivo.read_text(encoding="utf-8"), serie)

    assert depois["duracao"] == 40
    assert [len(c["falas"]) for c in depois["cenas"]] == [8] * len(antes["cenas"])
    for velha, nova in zip(antes["cenas"], depois["cenas"]):
        for campo in ("visual", "movimento", "cenario", "acao", "poses", "em_cena"):
            assert nova.get(campo) == velha.get(campo), campo
    assert arquivo.with_suffix(".bak").read_text(encoding="utf-8") == EPISODIO
    assert serie.episodios() == [arquivo], "a cópia não vira episódio"
    assert "O que já aconteceu" not in pedidos[0], "o próprio episódio não é passado"

    with pytest.raises(sr.SerieError, match="tempo maior"):
        sr.alongar_com_llm(serie, "1", 5)


def test_alongar_recusa_quando_o_llm_nao_escreve_mais(monkeypatch):
    serie = _serie()
    arquivo = serie.proximo_episodio()
    arquivo.parent.mkdir(parents=True, exist_ok=True)
    arquivo.write_text(EPISODIO, encoding="utf-8")
    monkeypatch.setattr(sr.llm, "chat_json", lambda **_k: {"cenas": []})
    _sem_placa(monkeypatch)
    monkeypatch.setattr(sr.comfy, "no_ar", lambda *a, **k: False)

    with pytest.raises(sr.SerieError, match="não escreveu"):
        sr.alongar_com_llm(serie, "1", 60)
    assert arquivo.read_text(encoding="utf-8") == EPISODIO


# --------------------------------------------------------------- produção

@pytest.mark.parametrize("formato, quadro", [("vertical", (1080, 1920)), ("horizontal", (1920, 1080))])
def test_producao_monta_a_timeline_com_uma_voz_e_uma_cor_por_fala(
    isolada, monkeypatch, formato, quadro
):
    serie = _serie(formato)
    episodio = serie.proximo_episodio()
    episodio.write_text(EPISODIO, encoding="utf-8")
    vozes_usadas: list[str] = []

    def sintetizar(texto, destino, voz="", tom=0.0, ritmo=1.0):
        vozes_usadas.append(voz)
        _wav(Path(destino), 1.5)
        palavras = [{"texto": p, "inicio": i * 0.2, "fim": i * 0.2 + 0.2}
                    for i, p in enumerate(texto.split()[:5])]
        return {"path": Path(destino), "duracao": 1.5, "palavras": palavras}

    def gerar_filme(roteiro, duracoes, pasta, semente, avisar, cache=None):
        clipes = []
        for i, duracao in enumerate(duracoes, 1):
            destino = Path(pasta) / f"visual_{i:02d}.mp4"
            destino.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run(
                ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
                 f"testsrc=size=128x224:rate=24:duration={duracao + 0.1}", str(destino)],
                check=True,
            )
            clipes.append(destino)
        return clipes

    monkeypatch.setattr(vozes, "sintetizar", sintetizar)
    monkeypatch.setattr(video_ia, "gerar_filme", gerar_filme)
    monkeypatch.setattr(sr.Serie, "desenhar", lambda self, *a, **k: None)
    loja = ProjectStore(root=isolada / "projects")

    resumo = sr.produzir(serie, "1", store=loja, render=False, avisar=lambda _t: None)

    projeto = loja.get(resumo["projeto_id"])
    faixas = {t["id"]: t["clips"] for t in projeto["tracks"]}
    assert (projeto["settings"]["width"], projeto["settings"]["height"]) == quadro
    assert vozes_usadas == [
        "piper:pt_BR-faber-medium", "kokoro:pm_alex", "kokoro:pf_dora", "kokoro:pf_dora",
    ]
    assert (len(faixas["v1"]), len(faixas["a1"]), len(faixas["s1"]), len(faixas["t1"])) == (2, 4, 4, 1)
    cores = [c["subtitle"]["color"].upper() for c in faixas["s1"]]
    assert cores[0] == "#FFFFFF" and len(set(cores)) == 3
    assert [p for p in validate_project(projeto, check_media=True) if p["severity"] == "error"] == []
    assert (episodio.parent / episodio.stem / "resultado.json").is_file()


def test_producao_nao_enche_o_tempo_pedido_com_silencio(isolada, monkeypatch):
    serie = _serie()
    episodio = serie.proximo_episodio()
    episodio.write_text(EPISODIO, encoding="utf-8")
    sr.definir_duracao(serie, "1", "40 s")
    recebidos: dict = {}

    def sintetizar(texto, destino, voz="", tom=0.0, ritmo=1.0):
        _wav(Path(destino), 1.5)
        return {"path": Path(destino), "duracao": 1.5,
                "palavras": [{"texto": "oi", "inicio": 0.0, "fim": 0.3}]}

    def gerar_filme(roteiro, duracoes, pasta, semente, avisar, cache=None):
        recebidos.update(roteiro=roteiro, duracoes=duracoes)
        clipes = []
        for i, duracao in enumerate(duracoes, 1):
            destino = Path(pasta) / f"visual_{i:02d}.mp4"
            destino.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run(
                ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
                 f"testsrc=size=128x224:rate=24:duration={duracao + 0.1}", str(destino)],
                check=True,
            )
            clipes.append(destino)
        return clipes

    monkeypatch.setattr(vozes, "sintetizar", sintetizar)
    monkeypatch.setattr(video_ia, "gerar_filme", gerar_filme)
    monkeypatch.setattr(sr.Serie, "desenhar", lambda self, *a, **k: None)
    loja = ProjectStore(root=isolada / "projects")

    avisos: list[str] = []

    resumo = sr.produzir(serie, "1", store=loja, render=False, avisar=avisos.append)

    assert resumo["duracao"] < 30, "o vídeo dura o que as falas durarem"
    for cena in recebidos["roteiro"]["cenas"]:
        assert all(texto for texto in cena["textos"]), "nenhum trecho sem fala"
    assert any("escreva mais falas" in a for a in avisos)


def test_roteiro_do_llm_respeita_a_biblia_e_sai_no_formato_padrao(monkeypatch):
    serie = _serie()
    pedidos: list[str] = []

    def chat_json(**kwargs):
        pedidos.append(kwargs["user"])
        return {"titulo": "Pressa", "resumo": "a coruja corre", "cenas": [{
            "cenario": "barbearia", "visual": "the owl rushes in", "movimento": "fast pan",
            "em_cena": ["dona-coruja", "ninguem"], "acao": "the barber  cuts",
            "fazendo": [{"quem": "dona-coruja", "o_que": "sitting"}, {"quem": "narrador", "o_que": "x"}],
            "falas": [{"quem": "dona-coruja", "texto": "Tenho reunião!"}],
        }]}

    monkeypatch.setattr(sr.llm, "chat_json", chat_json)
    _sem_placa(monkeypatch)

    destino = sr.escrever_com_llm(serie, "cliente apressada")

    lido = sr.ler_episodio(destino.read_text(encoding="utf-8"), serie)
    assert (destino.name, lido["titulo"]) == ("ep001.md", "Pressa")
    assert lido["cenas"][0]["em_cena"] == ["dona-coruja"]
    assert lido["cenas"][0]["acao"] == "the barber cuts"
    assert lido["cenas"][0]["poses"] == {"dona-coruja": "sitting"}
    assert "cliente apressada" in pedidos[0] and "Dona Coruja" in pedidos[0]


NUVEM = ai_provedores.Provedor(id="opencode", nome="nuvem", tipo="cli", modelo="opencode/um-free")
OUTRO = dataclasses.replace(NUVEM, modelo="opencode/dois-free")
LOCAL = ai_provedores.Provedor(id="lmstudio", nome="local", modelo="gemma")


def _roteiro(primeira: str, ultima: str, quantas: int = 3) -> dict:
    return {"titulo": "Sumiu o Pente", "resumo": "r", "gancho": "quem levou?", "cenas": [
        {"cenario": "barbearia", "visual": "v", "acao": "the barber looks for a comb", "movimento": "",
         "em_cena": ["texugo"], "falas": [
             {"quem": "texugo", "texto": primeira if c == 0 else f"Procura ali, no canto {c}!"},
             {"quem": "dona-coruja", "texto": f"Já olhei o canto {c}."},
             {"quem": "texugo", "texto": ultima if c == quantas - 1 else f"E o canto {c + 10}?"}]}
        for c in range(quantas)]}


def test_o_editor_melhora_o_rascunho_e_recebe_os_defeitos(monkeypatch):
    serie, pedidos, avisos = _serie(), [], []

    def chat_json(**kwargs):
        pedidos.append((kwargs["nome_schema"], kwargs["user"]))
        return (_roteiro("Bom dia, dona.", "Então tá.") if kwargs["nome_schema"] == "episodio"
                else _roteiro("Levaram o meu pente!", "Foi a senhora?!"))

    monkeypatch.setattr(sr.llm, "chat_json", chat_json)
    _sem_placa(monkeypatch)
    lido = sr.ler_episodio(sr.escrever_com_llm(
        serie, "", 20, avisar=avisos.append).read_text(encoding="utf-8"), serie)

    assert lido["cenas"][0]["falas"][0]["texto"] == "Levaram o meu pente!"
    assert [nome for nome, _ in pedidos] == ["episodio", "revisao"], "sem defeito não há 2ª rodada"
    assert "cumprimento" in pedidos[1][1] and "Bom dia, dona." in pedidos[1][1]


def test_nome_com_letra_trocada_e_resposta_ruim_nao_perdem_o_roteiro(monkeypatch):
    serie, pedidos = _serie(), []
    torto = _roteiro("Levaram o meu pente!", "Foi a senhora?!")
    torto["cenas"][0]["cenario"] = "lua"
    for cena in torto["cenas"]:
        cena["falas"][0]["quem"] = "TEXURGO"
    respostas = [{"cenas": []}, torto, torto]

    def chat_json(**kwargs):
        pedidos.append(kwargs["user"])
        return respostas[len(pedidos) - 1]

    monkeypatch.setattr(sr.llm, "chat_json", chat_json)
    _sem_placa(monkeypatch)
    lido = sr.ler_episodio(sr.escrever_com_llm(serie, "", 20).read_text(encoding="utf-8"), serie)
    assert lido["cenas"][0]["falas"][0]["quem"] == "texugo" and lido["cenas"][0]["cenario"] == ""
    assert "não serviu" in pedidos[1]


def test_o_editor_nao_troca_por_uma_versao_pior(monkeypatch):
    serie = _serie()
    monkeypatch.setattr(sr.llm, "chat_json", lambda **k: (
        _roteiro("Levaram o meu pente!", "Foi a senhora?!") if k["nome_schema"] == "episodio"
        else _roteiro("Bom dia, dona.", "Então tá.")))
    _sem_placa(monkeypatch)
    assert "Levaram o meu pente!" in sr.escrever_com_llm(serie, "", 20).read_text(encoding="utf-8")


def test_acabou_o_gratis_entra_o_modelo_deste_pc(monkeypatch):
    serie, usados, avisos = _serie(), [], []

    def chat_json(**kwargs):
        usados.append(kwargs["p"].modelo)
        if kwargs["p"] is not LOCAL:
            raise sr.llm.LlError("limite de uso")
        return _roteiro("Levaram o meu pente!", "Foi a senhora?!")

    monkeypatch.setattr(sr.llm, "chat_json", chat_json)
    _sem_placa(monkeypatch)
    monkeypatch.setattr(sr.llm, "redatores", lambda _m="": [NUVEM, OUTRO])
    monkeypatch.setattr(sr.llm, "_descansando", {})
    monkeypatch.setattr(sr.llm, "reserva_local", lambda: LOCAL)
    monkeypatch.setattr(sr.comfy, "no_ar", lambda *a, **k: False)
    sr.escrever_com_llm(serie, "", 20, avisar=avisos.append)
    assert usados == ["opencode/um-free", "opencode/dois-free", "gemma", "gemma"], (
        "o editor não insiste nos que acabaram de falhar")
    assert any("modelo deste PC (gemma)" in a for a in avisos)

    # sem modelo no PC não sobra outro caminho: insiste nos grátis
    usados.clear()
    monkeypatch.setattr(sr.llm, "reserva_local", lambda: None)
    with pytest.raises(sr.llm.LlError, match="Nenhum modelo"):
        sr.escrever_com_llm(serie, "", 20)
    assert usados == ["opencode/um-free", "opencode/dois-free"]
    monkeypatch.setattr(sr.llm, "reserva_local", lambda: LOCAL)

    # com um vídeo na placa o local não entra: os dois juntos derrubam o vídeo
    usados.clear()
    monkeypatch.setattr(sr, "placa_ocupada", lambda: True)
    with pytest.raises(sr.llm.LlError, match="fazendo um vídeo"):
        sr.escrever_com_llm(serie, "", 20)
    assert "gemma" not in usados


def test_melhorar_um_episodio_do_meio_conhece_o_que_vem_depois(monkeypatch):
    serie, pedidos = _serie(), []
    textos = []
    for n, nome in enumerate(("Primeiro", "Segundo", "Terceiro"), 1):
        ep_ = _roteiro("Bom dia, dona.", "Então tá.")
        ep_.update(titulo=nome, resumo=f"resumo {n}", ganchos=["g"], cenas=[
            {**c, "falas": [dict(f, texto=f"{f['texto']} {nome}") for f in c["falas"]]} for c in ep_["cenas"]])
        arquivo = serie.proximo_episodio()
        arquivo.parent.mkdir(parents=True, exist_ok=True)
        arquivo.write_text(sr.escrever_episodio(ep_, serie), encoding="utf-8")
        textos.append(arquivo.read_text(encoding="utf-8"))
    (serie.pasta / sr.GUIA_SECRETO).write_text("a coruja esconde a chave", encoding="utf-8")

    def chat_json(**kwargs):
        pedidos.append(kwargs["user"])
        return _roteiro("Levaram o meu pente!", "Foi a senhora?!")

    monkeypatch.setattr(sr.llm, "chat_json", chat_json)
    _sem_placa(monkeypatch)
    arquivo = sr.melhorar_com_llm(serie, "2")
    passado, depois = pedidos[0].split("O que vem DEPOIS")
    assert "resumo 1" in passado and "resumo 3" not in passado and "resumo 3" in depois
    assert "a coruja esconde a chave" in passado
    assert "Levaram o meu pente!" in arquivo.read_text(encoding="utf-8")
    assert arquivo.with_suffix(".bak").read_text(encoding="utf-8") == textos[1]


def _roteirista(monkeypatch, pedidos: list[str], **extra):
    """Um LLM fingido que devolve um episódio curto e anota o que leu."""
    def chat_json(**kwargs):
        if kwargs["nome_schema"] == "revisao":
            return {}  # o editor não devolveu nada: fica o que o redator escreveu
        pedidos.append(kwargs["user"])
        cena = {"cenario": "", "visual": "v", "movimento": "m", "em_cena": [],
                "falas": [{"quem": "texugo", "texto": "oi"}]}
        return {"titulo": f"Capítulo {len(pedidos)}", "resumo": f"fato número {len(pedidos)}",
                "cenas": [dict(cena) for _ in range(3)], **extra}

    monkeypatch.setattr(sr.llm, "chat_json", chat_json)
    _sem_placa(monkeypatch)


def _sem_placa(monkeypatch):
    """Nenhum modelo de verdade no teste."""
    monkeypatch.setattr(sr.llm, "redatores", lambda _modelo="": [NUVEM])
    monkeypatch.setattr(sr.llm, "reserva_local", lambda: None)
    monkeypatch.setattr(sr.llm, "sem_ocupar_a_placa", lambda p=None: contextlib.nullcontext())


def test_a_historia_continua_com_arco_fios_soltos_evolucao_e_ideias(monkeypatch):
    serie = _serie()
    serie.ajustar(arco="a barbearia precisa de clientes")
    serie.adicionar_ideia("o espelho quebra")
    pedidos: list[str] = []
    _roteirista(
        monkeypatch, pedidos, gancho="quem quebrou o espelho?",
        evolucao=[{"quem": "texugo", "texto": "pede desculpa"}, {"quem": "ninguem", "texto": "x"}],
    )

    sr.escrever_com_llm(serie, "")
    sr.escrever_com_llm(sr.Serie.abrir(serie.dados["id"]), "a coruja volta")

    assert "o espelho quebra" in pedidos[0] and "clientes" in pedidos[0]
    for lembranca in ("fato número 1", "quem quebrou o espelho?", "pede desculpa", "a coruja volta"):
        assert lembranca in pedidos[1]
    assert "o espelho quebra" not in pedidos[1].split("Ideias do criador")[1]
    lembrancas = sr.memoria(sr.Serie.abrir(serie.dados["id"]))
    assert [e["id"] for e in lembrancas["episodios"]] == ["ep001", "ep002"]
    assert [m["episodio"] for m in lembrancas["personagens"]["texugo"]] == ["ep001", "ep002"]
    ideias = sr.Serie.abrir(serie.dados["id"]).historia["ideias"]
    assert [i["usada_em"] for i in ideias] == ["ep001", "ep002"]


def test_episodio_de_uma_cena_so_e_pedido_de_novo(monkeypatch):
    serie = _serie()
    pedidos: list[str] = []
    _roteirista(monkeypatch, pedidos, cenas=[{
        "cenario": "", "visual": "v", "movimento": "m", "em_cena": [],
        "falas": [{"quem": "texugo", "texto": "oi"}],
    }])

    sr.escrever_com_llm(serie, "", segundos=20)

    assert len(pedidos) == 2 and "Escreva 5 cenas" in pedidos[0]
    assert "veio com 1 cena(s)" in pedidos[1]


def test_memoria_vai_no_topo_do_episodio_e_volta_na_leitura():
    serie = _serie()
    texto = ("# T\nResumo: r\nGancho: g\nIdeia: i\nEvolução: Dona Coruja — sorri\n"
             "## Cena\nVisual: v\nTEXUGO: oi")

    lido = sr.ler_episodio(texto, serie)

    assert (lido["ganchos"], lido["ideias"]) == (["g"], ["i"])
    assert lido["evolucao"] == [{"quem": "dona-coruja", "texto": "sorri"}]
    de_novo = sr.ler_episodio(sr.escrever_episodio(lido, serie), serie)
    assert de_novo["evolucao"] == lido["evolucao"] and de_novo["ganchos"] == ["g"]
    with pytest.raises(sr.SerieError, match="antes das cenas"):
        sr.ler_episodio("# T\n## Cena\nVisual: v\nResumo: tarde\nTEXUGO: oi", serie)


# -------------------------------------------------------------------- API

@pytest.fixture
def cliente():
    from engine.server import app

    serie_api._TRABALHOS.clear()
    with TestClient(app) as c:
        yield c


def _esperar(cliente: TestClient, ident: str) -> dict:
    for _ in range(100):
        trabalho = next(t for t in cliente.get("/api/series/trabalhos").json()["trabalhos"]
                        if t["id"] == ident)
        if trabalho["status"] not in ("na fila", "rodando"):
            return trabalho
        time.sleep(0.05)
    raise AssertionError("o trabalho não terminou")


def test_api_cria_serie_personagem_e_episodio_e_recusa_duplicado(cliente):
    criada = cliente.post("/api/series", json={"nome": "Barbearia", "estilo": "anime"})
    assert criada.status_code == 200
    assert criada.json()["serie"]["estilo"] == sr.ESTILOS["anime"][1]
    base = "/api/series/barbearia"
    pessoa = {"nome": "Texugo", "descricao": "a badger barber"}
    assert cliente.post(f"{base}/personagens", json=pessoa).status_code == 200
    assert cliente.post(f"{base}/personagens", json=pessoa).status_code == 409

    novo = cliente.post(f"{base}/episodios", json={"modo": "branco"}).json()
    assert novo["id"] == "ep001"
    lido = cliente.get(f"{base}/episodios/ep001").json()
    assert lido["validacao"]["ok"]
    quebrado = cliente.put(f"{base}/episodios/ep001", json={"texto": "# T\n## Cena\n"}).json()
    assert not quebrado["validacao"]["ok"]
    assert cliente.post(f"{base}/episodios/ep001/produzir").status_code == 400
    assert cliente.get("/series").status_code == 200


def test_api_recebe_a_arte_e_so_serve_o_que_e_da_serie(cliente, isolada):
    cliente.post("/api/series", json={"nome": "Barbearia"})
    base = "/api/series/barbearia"
    cliente.post(f"{base}/personagens", json={"nome": "Texugo", "descricao": "a badger"})
    arte = _imagem(isolada / "arte.png")

    enviado = cliente.post(
        f"{base}/personagens/texugo/arte", files={"arquivo": ("a.png", arte.read_bytes(), "image/png")}
    )
    url = enviado.json()["serie"]["personagens"][0]["imagem"]

    assert cliente.get(url).status_code == 200
    for fora in ("../serie.json", "serie.json", "../../arte.png", str(arte)):
        assert cliente.get(f"{base}/arquivo", params={"p": fora}).status_code == 404
    assert cliente.get("/api/series/..%2F..").status_code in (404, 405)


def test_api_poe_a_geracao_na_fila_e_mostra_o_erro(cliente, monkeypatch):
    cliente.post("/api/series", json={"nome": "Barbearia"})
    base = "/api/series/barbearia"
    cliente.post(f"{base}/personagens", json={"nome": "Texugo", "descricao": "a badger"})

    def falhar(self, tipo, ident, modo, avisar):
        avisar("começando")
        raise comfy.ComfyError("sem memória")

    monkeypatch.setattr(sr.Serie, "gerar_arte", falhar)
    pedido = cliente.post(f"{base}/personagens/texugo/gerar", json={"modo": "novo"}).json()
    fim = _esperar(cliente, pedido["trabalho"]["id"])

    assert (fim["status"], fim["erro"]) == ("erro", "sem memória")
    assert fim["progresso"] == ["começando"]


def test_api_guarda_ideias_e_devolve_a_que_o_episodio_removido_usou(cliente, monkeypatch):
    cliente.post("/api/series", json={"nome": "Barbearia"})
    base = "/api/series/barbearia"
    cliente.post(f"{base}/personagens", json={"nome": "Texugo", "descricao": "a badger"})
    guardada = cliente.post(f"{base}/ideias", json={"texto": "o espelho quebra"}).json()
    assert cliente.post(f"{base}/ideias", json={"texto": "  "}).status_code == 400
    ideia = guardada["serie"]["historia"]["ideias"][0]
    _roteirista(monkeypatch, [])

    pedido = cliente.post(f"{base}/episodios", json={"modo": "ia", "ideias": [ideia["id"]]}).json()
    assert _esperar(cliente, pedido["trabalho"]["id"])["status"] == "pronto"
    assert cliente.get(base).json()["serie"]["historia"]["ideias"][0]["usada_em"] == "ep001"

    depois = cliente.delete(f"{base}/episodios/ep001").json()
    assert depois["serie"]["historia"]["ideias"][0]["usada_em"] is None
    assert cliente.delete(f"{base}/ideias/{ideia['id']}").json()["serie"]["historia"]["ideias"] == []


def test_api_melhora_o_roteiro_e_poupa_o_que_ja_tem_video(cliente, monkeypatch):
    serie = _serie()
    arquivo = serie.proximo_episodio()
    arquivo.parent.mkdir(parents=True, exist_ok=True)
    arquivo.write_text(EPISODIO, encoding="utf-8")
    monkeypatch.setattr(
        sr.llm, "chat_json", lambda **_k: _roteiro("Levaram o meu pente!", "Foi a senhora?!"))
    _sem_placa(monkeypatch)
    rota = f"/api/series/{serie.dados['id']}/episodios/{arquivo.stem}"

    fim = _esperar(cliente, cliente.post(f"{rota}/melhorar").json()["trabalho"]["id"])
    assert fim["status"] == "pronto", fim["erro"]
    assert "Levaram o meu pente!" in arquivo.read_text(encoding="utf-8")

    pronto = {**serie_api._episodio(serie, arquivo.stem), "resultado": {"video": "/v.mp4"}}
    monkeypatch.setattr(serie_api, "_episodio", lambda *_a: pronto)
    recusa = cliente.post(f"{rota}/melhorar")
    assert recusa.status_code == 400 and "vídeo pronto" in recusa.json()["detail"]


def test_api_mostra_o_storyboard_a_capa_e_a_tela_inicial(cliente, isolada):
    serie = _serie()
    serie.proximo_episodio().write_text(EPISODIO, encoding="utf-8")
    cenas = serie.pasta / "episodios" / "ep001" / "cenas"
    _imagem(cenas / "quadro_01.png")
    (cenas / "planos.json").write_text(
        '[{"cena": 1, "quadro": "quadro_01.png"}, {"cena": 2, "quadro": "quadro_02.png"}]',
        encoding="utf-8",
    )
    base = f"/api/series/{serie.dados['id']}"

    episodio = cliente.get(f"{base}/episodios/ep001").json()

    assert episodio["titulo"] == "Corte às sete" and episodio["resultado"] is None
    primeira, segunda = episodio["cenas"]
    assert [f["nome"] for f in primeira["falas"]] == ["Narrador", "Texugo", "Dona Coruja"]
    assert len(primeira["quadros"]) == 1 and segunda["quadros"] == []
    assert cliente.get(episodio["capa"]).status_code == 200
    inicio = cliente.get("/api/inicio").json()
    assert [s["id"] for s in inicio["series"]] == [serie.dados["id"]]
    assert inicio["series"][0]["episodios"] == 1 and inicio["videos"] == []
    for pagina in ("/", "/ferramentas", "/series", "/fonts/Inter-latin.woff2"):
        assert cliente.get(pagina).status_code == 200


def test_plano_parado_e_apontado_para_conferir(tmp_path):
    """A régua roda no plano cru; um quadro congelado aparece com o número dele."""
    cenas = tmp_path / "cenas"
    cenas.mkdir()
    for nome, fonte in (("bruto_01", "testsrc2=s=160x284:r=8"), ("bruto_02", "color=c=blue:s=160x284:r=8")):
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", fonte, "-t", "2",
             "-pix_fmt", "yuv420p", str(cenas / f"{nome}.mp4")],
            check=True,
        )
    ruins = sr.planos_a_conferir(tmp_path)

    assert ruins == [{"plano": 2, "motivo": "quase não se mexe"}]

    # a sala vazia é parada de propósito: só a câmera se move, no acabamento
    (cenas / "planos.json").write_text(
        '[{"clipe": "bruto_02.mp4", "parado": true}]', encoding="utf-8"
    )
    assert sr.planos_a_conferir(tmp_path) == []

    # sobra de um corte mais longo, fora do mapa: não é deste vídeo
    (cenas / "bruto_03.mp4").write_bytes((cenas / "bruto_02.mp4").read_bytes())
    assert sr.planos_a_conferir(tmp_path) == []


def test_elenco_grande_so_desenha_e_grava_quem_o_episodio_usa(isolada, monkeypatch):
    serie = _serie()
    for extra in ("carteiro", "padeira", "vizinho", "gari"):
        serie.adicionar_personagem(extra, f"a {extra} character")
    serie.proximo_episodio().write_text(EPISODIO, encoding="utf-8")
    visto: dict = {}

    def sintetizar(texto, destino, voz="", tom=0.0, ritmo=1.0):
        _wav(Path(destino), 1.0)
        return {"path": Path(destino), "duracao": 1.0, "palavras": []}

    class Basta(Exception):
        pass

    def gerar_filme(roteiro, *a, **k):
        visto["elenco"] = [p["nome"] for p in roteiro["personagens"]]
        raise Basta

    monkeypatch.setattr(vozes, "sintetizar", sintetizar)
    monkeypatch.setattr(video_ia, "gerar_filme", gerar_filme)
    monkeypatch.setattr(sr.Serie, "desenhar", lambda self, personagens, *a, **k:
                        visto.__setitem__("desenhados", list(personagens)))

    with pytest.raises(Basta):
        sr.produzir(serie, "1", store=ProjectStore(root=isolada / "projects"), render=False,
                    avisar=lambda _t: None)

    assert len(serie.dados["personagens"]) == 6
    assert sorted(visto["elenco"]) == sorted(visto["desenhados"]) == ["dona-coruja", "texugo"]


def test_elenco_grande_nao_corta_quem_fala_nem_empilha():
    serie = sr.Serie.criar("Praça", "vizinhos")
    nomes = ["ana", "beto", "caio", "duda", "eva", "fabio"]
    for nome in nomes:
        serie.adicionar_personagem(nome, f"a {nome} character")
    cena = {"visual": "a square", "acao": "", "poses": {}, "em_cena": ["ana"],
            "falas": [{"quem": q, "texto": "oi"} for q in ("ana", "beto", "caio", "duda")]}

    # o quarto a falar continua na cena: o limite de três é de cada plano
    assert sr._elenco_da_cena(serie, cena) == ["ana", "beto", "caio", "duda"]

    estado = decupagem.Estado({n: f"a {n} character" for n in nomes[:5]})
    for presentes in (["ana", "beto", "caio"], ["duda", "caio", "ana"], ["eva", "duda", "beto"]):
        estado.posicionar(presentes)
        assert len({estado.lado(p)[0] for p in presentes}) == len(presentes)
