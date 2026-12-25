"""Gerador de vídeo por IA: divisão em planos, pedidos e acabamento — sem placa."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from engine import comfy
from engine import comfy_grafos as grafos
from engine import traducao
from engine import video_ia

ROTEIRO = {
    "titulo": "Corte às sete",
    "personagens": [
        {"nome": "texugo", "descricao": "a badger barber"},
        {"nome": "coruja", "descricao": "an owl lady"},
    ],
    "cenarios": [{"nome": "barbearia", "descricao": "a cozy barbershop"}],
    "cenas": [
        {
            "narracao": "Seis da manhã.", "visual": "the badger sweeps the floor",
            "movimento": "slow push in", "cenario": "barbearia",
            "personagens": ["texugo", "coruja"], "trechos": [(3.0, ""), (4.0, "coruja")],
        },
    ],
}


def _clipe(destino: Path, segundos: float, tamanho: str = "128x224") -> Path:
    destino.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
         f"testsrc=size={tamanho}:rate=24:duration={segundos}", "-pix_fmt", "yuv420p", str(destino)],
        check=True,
    )
    return destino


def _medir(arquivo: Path) -> tuple[int, int, int]:
    saida = subprocess.run(
        ["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0", "-show_entries",
         "stream=width,height,nb_read_frames", "-of", "json", str(arquivo)],
        capture_output=True, text=True, check=True,
    ).stdout
    s = json.loads(saida)["streams"][0]
    return s["width"], s["height"], int(s["nb_read_frames"])


@pytest.mark.parametrize("segundos", [0.5, 2.0, 3.3, 5.0, 9.0])
def test_quadros_sao_quatro_n_mais_um_dentro_da_janela(segundos):
    quadros = video_ia.quadros_para(segundos)
    assert (quadros - 1) % 4 == 0
    assert video_ia.QUADROS_MIN <= quadros <= grafos.QUADROS_MAX


def test_fala_longa_vira_varios_planos_que_somam_a_duracao():
    partes = video_ia.dividir_em_planos(14.0)
    assert len(partes) == 3
    assert sum(partes) == pytest.approx(14.0)
    assert all(p <= video_ia.PLANO_MAX + 1e-6 for p in partes)


def test_quem_fala_entra_primeiro_nas_referencias_e_no_movimento():
    planos = video_ia.planejar(ROTEIRO, [7.0])

    assert [p.personagens[0] for p in planos] == ["texugo", "coruja"]
    assert "from image 3" in planos[0].pedido_quadro, "cenário é a referência depois do elenco"
    assert "Vertical composition" in planos[0].pedido_quadro
    assert "(an owl lady) is talking" in planos[1].pedido_movimento


def test_formato_horizontal_muda_a_composicao_e_formato_desconhecido_e_recusado():
    deitado = video_ia.planejar({**ROTEIRO, "formato": "horizontal"}, [7.0])
    assert "Wide horizontal composition" in deitado[0].pedido_quadro
    with pytest.raises(comfy.ComfyError, match="quadrado"):
        video_ia.medidas("quadrado")


def test_acabar_cobre_a_fala_sem_repetir_o_clipe(tmp_path):
    curto = _clipe(tmp_path / "a.mp4", 1.0)
    longo = _clipe(tmp_path / "b.mp4", 3.0)

    saida = video_ia.acabar(
        [(curto, 1.1), (longo, 2.0)], tmp_path / "cena.mp4", 3.1, (270, 480)
    )

    largura, altura, quadros = _medir(saida)
    assert (largura, altura) == (270, 480)
    assert quadros == 75  # ceil(3,1 s × 24): nunca menor que a fala


def test_clipe_de_16_fps_ganha_quadros_no_meio_em_vez_de_repetir(tmp_path):
    lento = tmp_path / "a.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
         "testsrc2=size=270x480:rate=16:duration=2", "-pix_fmt", "yuv420p", str(lento)],
        check=True,
    )

    saida = video_ia.acabar([(lento, 2.0)], tmp_path / "cena.mp4", 2.0, (270, 480))

    medida = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(saida), "-vf",
         "format=gray,tblend=all_mode=difference,signalstats,"
         "metadata=print:key=lavfi.signalstats.YAVG:file=-", "-f", "null", "-"],
        capture_output=True, text=True, check=True,
    ).stdout
    passos = [float(linha.split("=")[1]) for linha in medida.splitlines() if "YAVG=" in linha]
    assert _medir(saida) == (270, 480, 48)
    # repetindo quadro, um em cada três passos seria zero
    assert sum(p < 0.05 for p in passos) <= 2


def test_gerar_filme_desenha_fichas_quadros_e_clipes_em_fases(tmp_path, monkeypatch):
    grafos_rodados: list[str] = []

    def rodar(grafo, destino, **_kwargs):
        destino = Path(destino)
        if "latente" in grafo and grafo["latente"]["class_type"] == "Wan22ImageToVideoLatent":
            grafos_rodados.append("video")
            return _clipe(destino, 3.0)
        grafos_rodados.append("imagem")
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_bytes(b"png")
        return destino

    monkeypatch.setattr(comfy, "subir", lambda *a, **k: None)
    monkeypatch.setattr(comfy, "enviar", lambda arquivo: f"clipmind/{Path(arquivo).name}")
    monkeypatch.setattr(comfy, "liberar", lambda: grafos_rodados.append("liberar"))
    monkeypatch.setattr(comfy, "rodar", rodar)

    cenas = video_ia.gerar_filme(ROTEIRO, [7.0], tmp_path, semente=1)

    # 2 fichas + 1 cenário + 2 quadros, depois os 2 vídeos, e a placa é devolvida
    assert grafos_rodados == ["imagem"] * 5 + ["video"] * 2 + ["liberar"]
    assert _medir(cenas[0])[:2] == (1080, 1920)


def test_cancelar_interrompe_antes_de_mandar_o_proximo_pedido(monkeypatch):
    monkeypatch.setattr(comfy, "_pedir", lambda *a, **k: b"{}")
    comfy.cancelar()
    try:
        with pytest.raises(comfy.Cancelado):
            comfy.executar({"no": {}})
    finally:
        comfy.rearmar()


def test_traducao_so_o_portugues_e_uma_vez(tmp_path, monkeypatch):
    pedidos: list[str] = []

    def executar(grafo, **_kwargs):
        pedidos.append(grafo["gera"]["inputs"]["prompt"])
        return {"mostra": {"text": ["an owl lady"]}}

    monkeypatch.setattr(traducao, "ARQUIVO_CACHE", tmp_path / "traducoes.json")
    monkeypatch.setattr(comfy, "subir", lambda *a, **k: None)
    monkeypatch.setattr(comfy, "executar", executar)
    textos = ["uma coruja senhora", "a badger barber", ""]

    assert traducao.para_ingles(textos) == ["an owl lady", "a badger barber", ""]
    assert traducao.para_ingles(textos) == ["an owl lady", "a badger barber", ""]
    assert len(pedidos) == 1


def test_traducao_que_falha_avisa_e_mantem_o_texto(tmp_path, monkeypatch):
    def quebrar(*_a, **_k):
        raise comfy.ComfyError("sem placa")

    monkeypatch.setattr(traducao, "ARQUIVO_CACHE", tmp_path / "traducoes.json")
    monkeypatch.setattr(comfy, "subir", quebrar)
    avisos: list[str] = []

    assert traducao.para_ingles(["uma coruja"], avisos.append) == ["uma coruja"]
    assert any("sem placa" in a for a in avisos)


def _conversa(*falas, visual: str = "") -> dict:
    """Uma cena de diálogo: cada fala é (segundos, quem, texto)."""
    cena = dict(
        ROTEIRO["cenas"][0], cenario="", visual=visual or "the two talk",
        movimento="everything flies around the room",
        trechos=[(s, quem) for s, quem, _t in falas], textos=[t for _s, _q, t in falas],
    )
    return {**ROTEIRO, "cenas": [cena]}


def _planejar(roteiro: dict) -> list:
    return video_ia.planejar(roteiro, [sum(s for s, _q in roteiro["cenas"][0]["trechos"])])


def test_conversa_alterna_planos_como_novela_e_nao_so_close():
    planos = _planejar(_conversa(
        (2.0, "texugo", "Tá fechado."), (2.0, "coruja", "Preciso agora!"),
        (2.0, "texugo", "Entra aí."), (2.0, "coruja", "Obrigada."),
        (2.0, "texugo", "Senta."), (2.0, "coruja", "Capricha."),
    ))

    assert [p.tipo for p in planos] == ["geral", "close", "ombro", "medio", "ombro", "baixo"]
    geral, close, ombro = planos[:3]
    assert geral.personagens == ["texugo", "coruja"] and not geral.boca
    assert close.personagens == ["coruja"] and close.boca
    assert ombro.personagens == ["texugo", "coruja"], "quem fala e, de costas, quem ouve"
    assert "Over-the-shoulder" in ombro.pedido_quadro
    assert all(p.cenario == "barbearia" for p in planos), "série de um cenário só não fica sem fundo"
    assert all("flies" not in p.pedido_movimento for p in planos), "o exagero do roteiro não entra"
    assert len({p.camera for p in planos}) > 2


def test_cena_com_acao_abre_no_trabalho_e_a_pose_segue_nas_falas():
    roteiro = _conversa((2.0, "texugo", "Senta aí."), (2.0, "coruja", "Obrigada."))
    roteiro["cenas"][0].update(
        acao="the badger cuts the owl's feathers with scissors",
        poses={"texugo": "snipping with silver scissors", "coruja": "sitting in the barber chair"},
    )
    abertura, fala = _planejar(roteiro)

    assert abertura.tipo == "acao" and not abertura.boca
    assert "cuts the owl's feathers" in abertura.pedido_movimento
    assert "snipping with silver scissors" in abertura.pedido_quadro
    # com a pose de todos, a ação não repete ninguém no pedido do quadro (saíam duas corujas)
    assert "owl's feathers" not in abertura.pedido_quadro
    del roteiro["cenas"][0]["poses"]["coruja"]
    assert "cuts the owl's feathers" in _planejar(roteiro)[0].pedido_quadro
    assert fala.boca and "sitting in the barber chair" in fala.pedido_quadro
    assert "sitting in the barber chair" in fala.pedido_movimento


def test_movimento_parado_deixa_o_quadro_da_acao_sem_animar():
    roteiro = _conversa((2.0, "texugo", "Olha aí."), (2.0, "coruja", "Ficou bom."))
    roteiro["cenas"][0].update(acao="the badger holds a mirror", parado=True)
    abertura, fala = _planejar(roteiro)

    assert not abertura.anima and abertura.camera == "aproxima"
    assert fala.anima, "os planos de fala continuam animados"


def test_plano_sem_fala_mostra_o_trabalho_o_detalhe_e_o_objeto_sem_boca_falando():
    roteiro = _conversa((3.0, "texugo", "Olha aí."))
    roteiro["cenas"][0].update(
        acao="the badger cuts her feathers",
        trechos=[(3.0, ""), (3.0, ""), (3.0, "texugo")], textos=["", "", "Olha aí."],
        respiros=[
            {"tipo": "detalhe", "poses": {"texugo": "oiling the scissors"},
             "o_que": "her hands oil the scissors", "movimento": "a drop falls"},
            {"tipo": "objeto", "poses": {}, "o_que": "a comb in a jar", "movimento": ""},
            None,
        ],
    )
    detalhe, objeto, fala = _planejar(roteiro)

    assert detalhe.tipo == "detalhe" and detalhe.silencioso and not detalhe.boca
    assert "oiling the scissors" in detalhe.pedido_quadro
    assert "a drop falls" in detalhe.pedido_movimento and "mouths closed" in detalhe.pedido_movimento
    assert objeto.tipo == "objeto" and not objeto.anima and objeto.personagens == []
    assert "a comb in a jar" in objeto.pedido_quadro
    assert not fala.silencioso and fala.inicio == pytest.approx(6.0)


def test_plano_sem_fala_mantem_a_posicao_da_cena_e_traz_quem_sofre_a_acao():
    roteiro = _conversa((2.0, "texugo", "Pronto."))
    roteiro["cenas"][0].update(
        acao="the badger takes the cape off",
        poses={"texugo": "holding the cape", "coruja": "sitting in the red chair"},
        trechos=[(3.0, ""), (3.0, ""), (3.0, "texugo")], textos=["", "", "Pronto."],
        respiros=[
            {"tipo": "acao", "poses": {"texugo": "pulling the cape off her shoulders"},
             "o_que": "the cape comes off", "movimento": ""},
            {"tipo": "detalhe", "poses": {"coruja": "adjusting her glasses"},
             "o_que": "her glasses", "movimento": ""},
            None,
        ],
    )
    capa, oculos, _fala = _planejar(roteiro)

    assert capa.personagens == ["texugo", "coruja"], "ela aparece: a capa sai dela"
    assert "holding the cape, and now pulling the cape off her shoulders" in capa.pedido_quadro
    assert "sitting in the red chair" in capa.pedido_quadro
    assert oculos.personagens == ["coruja"]
    assert oculos.pedido_quadro.startswith("Medium close-up"), "um só não vira close de mãos"
    assert "sitting in the red chair, and now adjusting her glasses" in oculos.pedido_quadro
    assert "no human hands" in oculos.pedido_quadro


def test_fala_de_quem_age_sobre_o_outro_mostra_os_dois():
    roteiro = _conversa((2.0, "coruja", "Oi."), (2.0, "texugo", "Relaxa."))
    roteiro["cenas"][0]["poses"] = {"texugo": "draping a cape over her"}
    planos = _planejar(roteiro)

    falando = [p for p in planos if p.orador == "texugo"][0]
    assert falando.tipo in ("ombro", "close", "geral"), "nunca plano médio sozinho"


def test_cenas_de_trabalho_seguidas_alternam_a_acao_com_o_detalhe_das_maos():
    cena = _conversa((2.0, "texugo", "Um."))["cenas"][0]
    cena = dict(cena, acao="the badger combs the owl")
    roteiro = {**ROTEIRO, "cenas": [dict(cena), dict(cena), dict(cena)]}
    planos = video_ia.planejar(roteiro, [2.0, 2.0, 2.0])

    assert [p.tipo for p in planos] == ["acao", "detalhe", "acao"]
    assert "Close shot of the work" in planos[1].pedido_quadro


def test_cada_personagem_fica_sempre_do_mesmo_lado_e_a_camera_se_repete():
    planos = _planejar(_conversa(
        (2.0, "texugo", "Um."), (2.0, "coruja", "Dois!"), (2.0, "texugo", "Três."),
        (2.0, "coruja", "Quatro!"),
    ))
    closes = [p for p in planos if p.tipo == "close"]

    assert all("toward the left side" in p.pedido_quadro for p in closes), "a coruja entrou por segundo"
    assert closes[0].chave == closes[1].chave
    assert closes[0].pedido_quadro == closes[1].pedido_quadro, "mesmo quadro, como num estúdio"


def test_fala_longa_corta_para_a_reacao_de_quem_ouve():
    planos = _planejar(_conversa((11.0, "coruja", "Uma história comprida.")))

    assert [p.tipo for p in planos][:2] == ["geral", "reacao"]
    reacao = planos[1]
    assert reacao.personagens == ["texugo"] and not reacao.boca
    assert "mouth closed" in reacao.pedido_quadro
    assert reacao.inicio == pytest.approx(planos[0].segundos)


def test_reacao_de_quem_se_olha_no_espelho_nao_desenha_o_reflexo():
    cena = dict(ROTEIRO["cenas"][0], personagens=["coruja"], visual="an owl in a chair",
                poses={"coruja": "sitting in the chair, admiring her hairdo in the mirror"},
                trechos=[(3.0, "")], textos=[""],
                respiros=[{"tipo": "reacao", "poses": {}, "o_que": "she looks",
                           "movimento": "she blinks"}])

    [reacao] = _planejar({**ROTEIRO, "cenas": [cena]})

    assert reacao.tipo == "reacao" and "mirror" not in reacao.pedido_quadro
    assert "admiring her hairdo," in reacao.pedido_quadro


def test_narracao_sem_ninguem_em_cena_mostra_o_lugar_vazio():
    cena = dict(ROTEIRO["cenas"][0], personagens=[], visual="an empty chair",
                trechos=[(3.0, "")], textos=["E acabou."])

    [plano] = video_ia.planejar({**ROTEIRO, "cenas": [cena]}, [3.0])

    assert plano.personagens == [] and not plano.boca
    assert "no characters and no people" in plano.pedido_quadro
    assert "an empty chair" in plano.pedido_quadro
    assert not plano.anima and plano.camera == "afasta"


def test_lugar_vazio_nao_passa_pela_ia_de_video(tmp_path, monkeypatch):
    rodados: list[str] = []

    def rodar(grafo, destino, **_kwargs):
        destino = Path(destino)
        assert destino.suffix == ".png", "a sala vazia não pode ser animada pelo modelo"
        rodados.append("imagem")
        destino.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=navy:s=704x1280",
             "-frames:v", "1", str(destino)], check=True,
        )
        return destino

    monkeypatch.setattr(comfy, "subir", lambda *a, **k: None)
    monkeypatch.setattr(comfy, "enviar", lambda arquivo: f"clipmind/{Path(arquivo).name}")
    monkeypatch.setattr(comfy, "liberar", lambda: None)
    monkeypatch.setattr(comfy, "rodar", rodar)
    cena = dict(ROTEIRO["cenas"][0], personagens=[], visual="an empty chair",
                trechos=[(3.0, "")], textos=["E acabou."])

    [saida] = video_ia.gerar_filme({**ROTEIRO, "cenas": [cena]}, [3.0], tmp_path, semente=1)

    assert _medir(saida) == (1080, 1920, 72)


def _tom(destino: Path, segundos: float) -> Path:
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
         f"sine=frequency=300:sample_rate=24000:duration={segundos}", str(destino)], check=True,
    )
    return destino


def _volume(wav: Path, inicio: float, duracao: float) -> float:
    saida = subprocess.run(
        ["ffmpeg", "-hide_banner", "-ss", str(inicio), "-t", str(duracao), "-i", str(wav),
         "-af", "volumedetect", "-f", "null", "-"], capture_output=True, text=True, check=True,
    ).stderr
    return float(saida.split("mean_volume:")[1].split("dB")[0])


def test_o_audio_do_plano_comeca_na_hora_da_fala(tmp_path):
    falas = [{"inicio": 1.0, "duracao": 1.0, "audio": _tom(tmp_path / "f.wav", 1.0)}]

    wav = video_ia.audio_do_plano(falas, 0.5, 2.0, tmp_path / "plano.wav")

    assert video_ia._duracao(wav) == pytest.approx(2.0, abs=0.02)
    assert _volume(wav, 0.0, 0.4) < -60, "antes da fala, silêncio"
    assert _volume(wav, 0.6, 0.8) > -30
    assert _volume(wav, 1.6, 0.4) < -60
    assert video_ia.audio_do_plano(falas, 5.0, 1.0, tmp_path / "mudo.wav").is_file()


@pytest.mark.parametrize("instalado", [True, False])
def test_boca_grande_usa_o_modelo_que_ouve_o_audio(tmp_path, monkeypatch, instalado):
    rodados: list[str] = []
    avisos: list[str] = []

    def rodar(grafo, destino, **_kwargs):
        destino = Path(destino)
        if "fala" in grafo:
            rodados.append("boca")
            assert grafo["fala"]["inputs"]["length"] % 4 == 1
            return _clipe(destino, 3.0)
        if "latente" in grafo and grafo["latente"]["class_type"] == "Wan22ImageToVideoLatent":
            rodados.append("video")
            return _clipe(destino, 3.0)
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_bytes(b"png")
        return destino

    monkeypatch.setattr(comfy, "subir", lambda *a, **k: None)
    monkeypatch.setattr(comfy, "enviar", lambda arquivo: f"clipmind/{Path(arquivo).name}")
    monkeypatch.setattr(comfy, "liberar", lambda: None)
    monkeypatch.setattr(comfy, "rodar", rodar)
    monkeypatch.setattr(video_ia, "fala_disponivel", lambda: instalado)
    roteiro = _conversa((2.0, "texugo", "Oi."), (2.0, "coruja", "Ajuda!"))
    wav = _tom(tmp_path / "f.wav", 1.5)
    roteiro["cenas"][0]["falas"] = [
        {"inicio": 0.0, "duracao": 1.5, "audio": wav},
        {"inicio": 2.0, "duracao": 1.5, "audio": wav},
    ]

    video_ia.gerar_filme(roteiro, [4.0], tmp_path / "cenas", semente=1, avisar=avisos.append)

    # o plano geral não precisa da boca; o close precisa e vai primeiro
    assert rodados == (["boca", "video"] if instalado else ["video", "video"])
    assert any("sincronia labial ausente" in a for a in avisos) is not instalado


@pytest.mark.parametrize("camera", ["aproxima", "afasta", "desliza"])
def test_movimento_de_camera_mantem_quadro_e_duracao(tmp_path, camera):
    clipe = _clipe(tmp_path / "a.mp4", 2.0)

    saida = video_ia.acabar(
        [(clipe, 1.5)], tmp_path / "cena.mp4", 1.5, (270, 480), [camera]
    )

    assert _medir(saida) == (270, 480, 36)


def test_o_gerador_reserva_a_memoria_de_video_que_o_windows_ja_usa(monkeypatch):
    monkeypatch.setattr(comfy, "_placa_ocupada_gb", lambda: 6.8)
    assert comfy.reserva_de_vram([]) == ["--reserve-vram", "7.3"]
    assert comfy.reserva_de_vram(["--reserve-vram", "2"]) == []

    monkeypatch.setattr(comfy, "_placa_ocupada_gb", lambda: 0.9)
    assert comfy.reserva_de_vram([]) == []
    monkeypatch.setattr(comfy, "_placa_ocupada_gb", lambda: 12.0)
    assert comfy.reserva_de_vram([]) == ["--reserve-vram", "8.0"]

