"""Som do lugar: a mistura usa FFmpeg de verdade; os pesos e a placa são fingidos."""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from engine import comfy
from engine import comfy_grafos as grafos
from engine import serie as sr
from engine import som
from engine import video_ia
from engine import vozes

CATALOGO = [{"id": "piper:pt_BR-faber-medium", "genero": "m", "motor": "piper"}]


def _ffmpeg(*args: str) -> None:
    subprocess.run(["ffmpeg", "-y", "-v", "error", *args], check=True, capture_output=True)


def _tom(destino: Path, segundos: float, hz: int = 440, volume: float = 0.5) -> Path:
    destino.parent.mkdir(parents=True, exist_ok=True)
    _ffmpeg("-f", "lavfi", "-i", f"sine=frequency={hz}:duration={segundos}",
            "-af", f"volume={volume}", str(destino))
    return destino


def _video(destino: Path, segundos: float) -> Path:
    destino.parent.mkdir(parents=True, exist_ok=True)
    _ffmpeg("-f", "lavfi", "-i", f"testsrc=size=128x224:rate=24:duration={segundos}", str(destino))
    return destino


def _duracao_do_audio(arquivo: Path) -> float:
    saida = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=duration",
         "-of", "csv=p=0", str(arquivo)], capture_output=True, text=True, check=True,
    ).stdout.strip()
    return float(saida) if saida else 0.0


def _trecho(arquivo: Path, inicio: float, fim: float) -> float:
    """Volume médio (dB) de um pedaço do áudio."""
    saida = subprocess.run(
        ["ffmpeg", "-hide_banner", "-ss", str(inicio), "-to", str(fim), "-i", str(arquivo),
         "-af", "volumedetect", "-vn", "-f", "null", "-"], capture_output=True, text=True,
    ).stderr
    return float(saida.split("mean_volume:")[1].split("dB")[0])


@pytest.fixture(autouse=True)
def isolada(tmp_path, monkeypatch):
    monkeypatch.setenv("CLIPMIND_SERIES", str(tmp_path / "series"))
    monkeypatch.setattr(vozes, "catalogo", lambda: list(CATALOGO))
    monkeypatch.setattr(comfy, "subir", lambda *a, **k: None)
    monkeypatch.setattr(comfy, "no_ar", lambda: False)
    monkeypatch.setattr(comfy, "liberar", lambda: None)
    return tmp_path


def test_grafo_de_som_pede_a_duracao_e_o_modelo_certo():
    grafo = grafos.grafo_som("scissors", segundos=4.2, semente=7, modelo=grafos.SOM_MUSICA)
    assert grafo["latente"]["inputs"]["seconds"] == 4.2
    assert grafo["modelo"]["inputs"]["ckpt_name"] == grafos.SOM_MUSICA
    assert grafo["decodifica"]["inputs"]["vae"] == ["modelo", 2]


def test_a_cena_ganha_som_e_o_radio_abaixa_na_fala(tmp_path):
    video = _video(tmp_path / "cena.mp4", 4.0)
    radio = _tom(tmp_path / "radio.wav", 3.0)  # mais curto que a cena: repete
    fala = _tom(tmp_path / "fala.wav", 1.5, hz=200, volume=1.0)

    saida = som.misturar(
        video, tmp_path / "com_som.mp4", inicio=2.0, duracao=4.0, radio=radio,
        falas=[{"audio": fala, "inicio": 0.5}],
    )

    assert _duracao_do_audio(saida) == pytest.approx(4.0, abs=0.1)
    assert _trecho(saida, 1.0, 1.8) < _trecho(saida, 3.2, 3.9) - 3, "o rádio não abaixou"


def test_sem_som_nenhum_o_clipe_fica_como_esta(tmp_path):
    video = _video(tmp_path / "cena.mp4", 1.0)
    assert som.misturar(video, tmp_path / "x.mp4", inicio=0, duracao=1.0) == video


def test_arquivo_posto_a_mao_vale_no_lugar_do_gerado(tmp_path, monkeypatch):
    minha = _tom(tmp_path / "som" / "barbearia_radio.wav", 1.0)
    pedidos: list[str] = []

    def gerar(pedido, segundos, destino, **_k):
        pedidos.append(pedido)
        return _tom(destino, 1.0)

    monkeypatch.setattr(som, "gerar", gerar)
    lugares = [{"nome": "barbearia", "ambiente": "quiet room", "radio": "bossa nova"}]
    prontos, das_cenas = som.preparar(
        lugares, [("", 3.0), ("scissors", 3.0)], tmp_path / "som", tmp_path / "efeitos", 1,
    )

    assert prontos["barbearia"]["radio"] == minha
    assert das_cenas[0] is None and das_cenas[1].is_file()
    assert pedidos == ["quiet room", "scissors"]


def test_producao_poe_o_som_no_clipe_da_cena(tmp_path, monkeypatch):
    serie = sr.Serie.criar("Barbearia", "um barbeiro")
    serie.adicionar_cenario("barbearia", "a cozy barbershop", radio="bossa nova")
    pedidos: list[str] = []

    def gerar(pedido, segundos, destino, **_k):
        pedidos.append(pedido)
        return _tom(destino, min(segundos, 7.0))

    monkeypatch.setattr(som, "disponivel", lambda: True)
    monkeypatch.setattr(som, "gerar", gerar)
    clipe = _video(tmp_path / "ep" / "cenas" / "visual_01.mp4", 3.0)
    roteiro = {
        "cenarios": [{"nome": "barbearia", "descricao": "a cozy barbershop",
                      "ambiente": "", "radio": "bossa nova"}],
        "cenas": [{"cenario": "barbearia", "som": "scissors snipping", "falas": []}],
    }

    sr._sonorizar(serie, roteiro, [{"inicio": 0.0, "duracao": 3.0}], [clipe], tmp_path / "ep",
                  1, lambda _t: None)

    assert _duracao_do_audio(clipe) == pytest.approx(3.0, abs=0.1)
    assert [p.split(",")[0] for p in pedidos] == [
        "quiet room tone inside a cozy barbershop", "bossa nova", "scissors snipping",
    ]


def test_falha_no_som_nao_derruba_o_video(tmp_path, monkeypatch):
    serie = sr.Serie.criar("Barbearia", "um barbeiro")

    def quebra(*_a, **_k):
        raise comfy.ComfyError("sem memória")

    monkeypatch.setattr(som, "disponivel", lambda: True)
    monkeypatch.setattr(som, "preparar", quebra)
    avisos: list[str] = []

    sr._sonorizar(serie, {"cenarios": [], "cenas": []}, [], [], tmp_path, 1, avisos.append)

    assert "sem o som do lugar" in avisos[-1]


def test_radio_entra_na_arte_do_app_e_nao_na_enviada(monkeypatch):
    serie = sr.Serie.criar("Barbearia", "um barbeiro")
    serie.adicionar_cenario("barbearia", "a cozy barbershop")
    imagem = serie.imagem_cenario("barbearia")
    imagem.parent.mkdir(parents=True, exist_ok=True)
    imagem.write_bytes(b"antes")
    feitos: list[str] = []

    def por(arte, objeto, destino, *_a, **_k):
        feitos.append(objeto)
        destino.write_bytes(b"com radio")
        return destino

    monkeypatch.setattr(video_ia, "por_no_cenario", por)

    serie.desenhar([], ["barbearia"])
    assert feitos == [], "sem música não há rádio"

    serie.adicionar_cenario("barbearia", radio="bossa nova")
    serie.desenhar([], ["barbearia"])
    serie.desenhar([], ["barbearia"])

    assert feitos == [sr.RADIO_EM_CENA]
    assert imagem.read_bytes() == b"com radio"
    assert imagem.with_name("sem_radio.png").read_bytes() == b"antes"

    serie.original("cenario", "barbearia").write_bytes(b"minha arte")
    serie.usar_original("cenario", "barbearia")
    serie.desenhar([], ["barbearia"])
    assert len(feitos) == 1


def test_a_linha_som_sobrevive_a_ida_e_volta():
    serie = sr.Serie.criar("Barbearia", "um barbeiro")
    texto = "# T\n\n## Cena 1\nVisual: a room\nSom: scissors snipping\n\nNARRADOR: Oi.\n"

    lido = sr.ler_episodio(texto, serie)

    assert lido["cenas"][0]["som"] == "scissors snipping"
    assert sr.ler_episodio(sr.escrever_episodio(lido, serie), serie)["cenas"] == lido["cenas"]


def test_a_cena_desliga_o_radio_e_troca_o_ambiente(tmp_path, monkeypatch):
    serie = sr.Serie.criar("Barbearia", "um barbeiro")
    usados: list[dict] = []

    monkeypatch.setattr(som, "disponivel", lambda: True)
    monkeypatch.setattr(som, "gerar", lambda pedido, segundos, destino, **_k: _tom(destino, 7.0))
    monkeypatch.setattr(som, "misturar",
                        lambda video, destino, **k: usados.append(k) or video)
    lugar = {"nome": "salao", "descricao": "a shop", "ambiente": "street", "radio": "bossa"}
    cenas = [{"cenario": "salao", "som": "", "ambiente": "", "radio": "", "falas": []},
             {"cenario": "salao", "som": "", "ambiente": "rooster at dawn", "radio": "off",
              "falas": []}]
    marcas = [{"inicio": 0.0, "duracao": 3.0}, {"inicio": 3.0, "duracao": 3.0}]

    sr._sonorizar(serie, {"cenarios": [lugar], "cenas": cenas}, marcas, ["a.mp4", "b.mp4"],
                  tmp_path, 1, lambda _t: None)

    assert usados[0]["radio"].name.startswith("salao_radio")
    assert usados[1]["radio"] is None, "a cena desligou o rádio"
    assert usados[1]["ambiente"].name.startswith("cena2_salao_ambiente")
    assert usados[0]["ambiente"].name.startswith("salao_ambiente")


def test_radio_e_ambiente_da_cena_sobrevivem_a_ida_e_volta():
    serie = sr.Serie.criar("Barbearia", "um barbeiro")
    texto = "# T\n\n## Cena 1\nVisual: a room\nAmbiente: rain\nRádio: desligado\n\nNARRADOR: Oi.\n"

    lido = sr.ler_episodio(texto, serie)

    assert (lido["cenas"][0]["ambiente"], lido["cenas"][0]["radio"]) == ("rain", "desligado")
    assert sr.ler_episodio(sr.escrever_episodio(lido, serie), serie)["cenas"] == lido["cenas"]

