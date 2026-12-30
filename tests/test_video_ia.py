"""Gerador de vídeo por IA: divisão em planos, pedidos e acabamento — sem placa."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from engine import comfy
from engine import comfy_grafos as grafos
from engine import traducao
from engine import decupagem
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


def test_objeto_aparece_nos_planos_abertos_e_nao_muda_os_outros():
    sem = video_ia.planejar(ROTEIRO, [7.0])
    cena = {**ROTEIRO["cenas"][0], "objetos": ["trofeu"]}
    com = video_ia.planejar(
        {**ROTEIRO, "objetos": [{"nome": "trofeu", "descricao": "a golden trophy"}], "cenas": [cena]},
        [7.0],
    )
    for antes, depois in zip(sem, com):
        if depois.tipo in ("Close", "Contra-plongée"):
            assert depois.pedido_quadro == antes.pedido_quadro and depois.objetos == []
        else:
            # personagens, lugar, objeto: a imagem dele vem depois das deles
            numero = len(depois.personagens) + 2
            assert f"object from image {numero} (a golden trophy)" in depois.pedido_quadro
            assert depois.objetos == ["trofeu"] and depois.chave.endswith("|trofeu")
    assert any(p.objetos for p in com)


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
    assert "(an owl lady) is speaking" in planos[1].pedido_movimento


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
    monkeypatch.setattr(video_ia, "fala_disponivel", lambda: False)
    monkeypatch.setattr(video_ia, "conversa_disponivel", lambda: False)
    monkeypatch.setattr(video_ia, "movimento_disponivel", lambda: True)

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


def test_passar_do_prazo_interrompe_o_servidor_e_explica(monkeypatch):
    pedidos: list[str] = []

    def pedir(caminho, *_args, **_kwargs):
        pedidos.append(caminho)
        return b'{"prompt_id": "x"}' if caminho == "/prompt" else b"{}"

    monkeypatch.setattr(comfy, "_pedir", pedir)
    with pytest.raises(comfy.ComfyError, match="outro programa"):
        comfy.executar({"no": {}}, timeout=0.0)
    assert pedidos == ["/prompt", "/interrupt"]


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


def _sem_ave(roteiro: dict) -> dict:
    """A conversa de novela comum: ave tem regra própria (bico só se vê de perto)."""
    elenco = [dict(p, descricao="a fox lady") if p["nome"] == "coruja" else p
              for p in roteiro["personagens"]]
    return {**roteiro, "personagens": elenco}


def _planejar(roteiro: dict) -> list:
    return video_ia.planejar(roteiro, [sum(s for s, _q in roteiro["cenas"][0]["trechos"])])


def test_conversa_alterna_planos_como_novela_e_nao_so_close():
    planos = _planejar(_sem_ave(_conversa(
        (2.0, "texugo", "Tá fechado."), (2.0, "coruja", "Preciso agora!"),
        (2.0, "texugo", "Entra aí."), (2.0, "coruja", "Obrigada."),
        (2.0, "texugo", "Senta."), (2.0, "coruja", "Capricha."),
    )))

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
    roteiro = _sem_ave(_conversa((2.0, "texugo", "Senta aí."), (2.0, "coruja", "Obrigada.")))
    roteiro["cenas"][0].update(
        acao="the badger cuts the owl's feathers with scissors",
        poses={"texugo": "snipping with silver scissors", "coruja": "sitting in the barber chair"},
    )
    abertura, fala = _planejar(roteiro)

    assert abertura.tipo == "acao" and abertura.boca  # quem fala está de frente, o outro de costas
    assert "cuts the owl's feathers" in abertura.pedido_movimento
    assert "snipping with silver scissors" in abertura.pedido_quadro
    assert "sitting in the chair with the back turned" in abertura.pedido_quadro
    # com a pose de todos, a ação não repete ninguém no pedido do quadro (saíam duas corujas)
    assert "owl's feathers" not in abertura.pedido_quadro
    del roteiro["cenas"][0]["poses"]["coruja"]
    assert "standing with the back turned" in _planejar(roteiro)[0].pedido_quadro
    assert fala.boca and "sitting in the barber chair" in fala.pedido_quadro
    assert "sitting in the barber chair" in fala.pedido_movimento


def test_movimento_parado_deixa_o_quadro_da_acao_sem_animar():
    roteiro = _conversa((2.0, "texugo", "Olha aí."), (2.0, "coruja", "Ficou bom."))
    roteiro["cenas"][0].update(acao="the badger holds a mirror", parado=True)
    abertura, fala = _planejar(roteiro)

    assert not abertura.anima and abertura.camera == "aproxima"
    assert fala.anima, "os planos de fala continuam animados"


def test_fala_de_quem_age_sobre_o_outro_mostra_os_dois():
    roteiro = _conversa((2.0, "coruja", "Oi."), (2.0, "texugo", "Relaxa."))
    roteiro["cenas"][0]["poses"] = {"texugo": "draping a cape over her"}
    planos = _planejar(roteiro)

    falando = [p for p in planos if p.orador == "texugo"][0]
    assert falando.tipo in ("ombro", "close", "geral"), "nunca plano médio sozinho"


def test_close_de_quem_age_sobre_o_outro_nao_pede_o_gesto():
    """Sozinho no quadro, "jogando a capa nela" vestia a capa em quem falava."""
    roteiro = _conversa((2.0, "coruja", "Oi."), (2.0, "texugo", "Para já!"))
    roteiro["cenas"][0]["poses"] = {"texugo": "draping a cape over her"}
    closes = [p for p in _planejar(roteiro) if p.tipo == "close" and p.orador == "texugo"]

    assert closes and all("cape" not in p.pedido_movimento for p in closes)


def test_cenas_de_trabalho_seguidas_alternam_a_acao_com_o_detalhe_das_maos():
    cena = _conversa((2.0, "", "Um."))["cenas"][0]
    cena = dict(cena, acao="the badger combs the owl")
    roteiro = {**ROTEIRO, "cenas": [dict(cena), dict(cena), dict(cena)]}
    planos = video_ia.planejar(roteiro, [2.0, 2.0, 2.0])

    assert [p.tipo for p in planos] == ["acao", "detalhe", "acao"]
    assert "Close shot of the work" in planos[1].pedido_quadro


def test_quem_fala_trabalhando_nunca_vira_detalhe_das_maos():
    """O desenho do detalhe mostrava o rosto e a boca ficava fechada a fala inteira."""
    cena = _conversa((2.0, "texugo", "Um."))["cenas"][0]
    cena = dict(cena, acao="the badger combs the owl")
    roteiro = {**ROTEIRO, "cenas": [dict(cena), dict(cena), dict(cena)]}
    planos = video_ia.planejar(roteiro, [2.0, 2.0, 2.0])

    assert [p.tipo for p in planos] == ["acao", "acao", "acao"]
    assert all(p.boca for p in planos)


def test_quem_so_ouve_em_pe_sai_do_plano_de_quem_fala_trabalhando():
    """O modelo de fala virava a cabeça de quem ouvia, e às vezes com outra cara."""
    base = _conversa((2.0, "texugo", "Um."))["cenas"][0]
    base = dict(base, acao="the badger sweeps while the owl waits")

    def plano(**poses):
        cena = dict(base, poses=poses)
        return video_ia.planejar({**ROTEIRO, "cenas": [cena]}, [2.0])[0]

    sozinho = plano(texugo="far to the left of the frame, sweeping", coruja="standing, waiting")
    sentada = plano(texugo="sweeping", coruja="sitting in the barber chair")
    no_corpo = plano(texugo="combing her feathers", coruja="standing still")

    assert sozinho.personagens == ["texugo"] and "owl" not in sozinho.pedido_movimento
    assert "left of the frame" not in sozinho.pedido_quadro
    assert sentada.personagens == ["texugo", "coruja"]
    assert "only listens" not in sentada.pedido_movimento
    assert no_corpo.personagens == ["texugo", "coruja"]
    assert "(an owl lady) only listens" in no_corpo.pedido_movimento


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
    planos = _planejar(_sem_ave(_conversa((11.0, "coruja", "Uma história comprida."))))

    assert [p.tipo for p in planos][:2] == ["geral", "reacao"]
    reacao = planos[1]
    assert reacao.personagens == ["texugo"] and not reacao.boca
    assert "mouth closed" in reacao.pedido_quadro
    assert reacao.inicio == pytest.approx(planos[0].segundos)


def test_fala_de_quem_se_olha_no_espelho_nao_desenha_o_reflexo():
    cena = dict(_conversa((2.0, "coruja", "Ficou bom."))["cenas"][0], personagens=["coruja"],
                poses={"coruja": "sitting in the chair, admiring her hairdo in the mirror"})

    [plano] = _planejar(_sem_ave({**ROTEIRO, "cenas": [cena]}))

    assert plano.boca and "admiring her hairdo" in plano.pedido_quadro
    assert "in the mirror" not in plano.pedido_quadro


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


def test_comecar_o_audio_antes_da_cena_poe_silencio_na_frente(tmp_path):
    falas = [{"inicio": 0.0, "duracao": 1.0, "audio": _tom(tmp_path / "f.wav", 1.0)}]

    wav = video_ia.audio_do_plano(falas, -0.5, 1.5, tmp_path / "plano.wav")

    com_voz = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostats", "-i", str(wav), "-af",
         "silencedetect=noise=-50dB:d=0.2", "-f", "null", "-"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    ).stderr
    assert "silence_start: 0" in com_voz and "silence_end: 0.5" in com_voz


def test_o_audio_do_plano_comeca_na_hora_da_fala(tmp_path):
    falas = [{"inicio": 1.0, "duracao": 1.0, "audio": _tom(tmp_path / "f.wav", 1.0)}]

    wav = video_ia.audio_do_plano(falas, 0.5, 2.0, tmp_path / "plano.wav")

    assert video_ia._duracao(wav) == pytest.approx(2.0, abs=0.02)
    assert _volume(wav, 0.0, 0.4) < -60, "antes da fala, silêncio"
    assert _volume(wav, 0.6, 0.8) > -30
    assert _volume(wav, 1.6, 0.4) < -60
    assert video_ia.audio_do_plano(falas, 5.0, 1.0, tmp_path / "mudo.wav").is_file()


@pytest.mark.parametrize("conversa,ouve", [(True, True), (False, True), (False, False)])
def test_quem_fala_de_rosto_a_vista_usa_o_modelo_que_desenha_a_boca(
    tmp_path, monkeypatch, conversa, ouve
):
    rodados: list[str] = []
    avisos: list[str] = []

    def rodar(grafo, destino, **_kwargs):
        destino = Path(destino)
        if "conversa" in grafo:
            rodados.append("conversa")
            entradas = grafo["conversa"]["inputs"]
            assert entradas["length"] % 4 == 1
            assert entradas["length"] >= 2.0 * grafos.CONVERSA_FPS  # cobre o plano inteiro
            assert "in time with the voice" in grafo["positivo"]["inputs"]["text"]
            return _clipe(destino, 3.0)
        if "fala" in grafo:
            rodados.append("boca")
            quadros = grafo["fala"]["inputs"]["length"]
            assert quadros % 4 == 1
            # o começo borrado sai, e ainda sobra o plano inteiro de 2 s
            assert grafo["apara"]["inputs"]["batch_index"] == 4 + video_ia.GUARDA_FALA
            assert quadros - video_ia.GUARDA_FALA >= 2.0 * grafos.FALA_FPS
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
    monkeypatch.setattr(video_ia, "conversa_disponivel", lambda: conversa)
    monkeypatch.setattr(video_ia, "movimento_disponivel", lambda: True)
    monkeypatch.setattr(video_ia, "fala_disponivel", lambda: ouve)
    roteiro = _conversa((2.0, "texugo", "Oi."), (2.0, "coruja", "Ajuda!"))
    wav = _tom(tmp_path / "f.wav", 1.5)
    roteiro["cenas"][0]["falas"] = [
        {"inicio": 0.0, "duracao": 1.5, "audio": wav},
        {"inicio": 2.0, "duracao": 1.5, "audio": wav},
    ]

    video_ia.gerar_filme(roteiro, [4.0], tmp_path / "cenas", semente=1, avisar=avisos.append)

    # o plano geral que abre mostra os dois de frente; só o close da coruja ganha a fala
    if conversa:
        assert rodados == ["boca", "conversa"]
    else:
        assert rodados == (["boca", "boca"] if ouve else ["video", "video"])
    assert any("InfiniteTalk ausente" in a for a in avisos) is not conversa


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

    # placa quase vazia (ou sem medida): a folga da tela continua garantida
    for ocupada in (0.0, 0.9):
        monkeypatch.setattr(comfy, "_placa_ocupada_gb", lambda valor=ocupada: valor)
        assert comfy.reserva_de_vram([]) == ["--reserve-vram", "3.0"]
    monkeypatch.setattr(comfy, "_placa_ocupada_gb", lambda: 12.0)
    assert comfy.reserva_de_vram([]) == ["--reserve-vram", "8.0"]


def test_quem_mexe_na_cabeca_do_outro_nao_vira_por_cima_do_ombro():
    estado = decupagem.Estado(elenco={"t": "a badger barber", "c": "a lady owl"}, lugar="salao",
                              ultimo="close")
    poses = {"t": "standing behind her chair, cutting the feathers on top of her head"}

    tomada = decupagem.tomada(estado, "t", ["t", "c"], "Fica quieta.", cenario="salao",
                              acao="the badger cuts the owl's feathers", poses=poses)

    assert tomada.tipo == "acao" and tomada.visiveis == ["t", "c"] and tomada.boca
    assert "cutting the feathers" in tomada.pedido_quadro
    assert "sitting" not in tomada.pedido_quadro  # sem pose dizendo que senta, fica de pé
    assert "back turned to the camera" in tomada.pedido_quadro
    assert "talks while working" in tomada.pedido_movimento


def test_pavao_e_arara_sao_aves():
    from engine import decupagem

    assert decupagem.e_ave("a flamboyant male peacock barber")
    assert decupagem.e_ave("a young female scarlet macaw reporter")
    assert not decupagem.e_ave("a plump female capybara")


def test_ave_ganha_gesto_de_asa_e_nao_de_mao():
    estado = decupagem.Estado(elenco={"c": "a lady owl"}, lugar="salao", ultimo="close")

    tomada = decupagem.tomada(estado, "c", ["c"], "Bom dia.", cenario="salao")

    assert tomada.tipo == "medio"
    assert "wings folded" in tomada.pedido_quadro and "no hands" in tomada.pedido_quadro
    assert "wings stay folded" in tomada.pedido_movimento


def test_falar_do_proprio_penteado_continua_com_a_boca_em_sincronia():
    estado = decupagem.Estado(elenco={"t": "a badger barber", "c": "a lady owl"}, lugar="salao",
                              ultimo="close")
    poses = {"c": "standing up, proud, the feathers on her head combed into a neat tuft"}

    tomada = decupagem.tomada(estado, "c", ["t", "c"], "Amanhã eu volto.", cenario="salao",
                              acao="the badger takes the cape off", poses=poses)

    assert tomada.tipo == "medio" and tomada.boca


def test_ave_falando_fica_de_perto_e_parte_de_bico_fechado():
    estado = decupagem.Estado(elenco={"t": "a badger barber", "c": "a lady owl"})
    falas = [("c", "Cheguei!"), ("t", "Entra."), ("c", "Preciso de um corte."),
             ("t", "Senta aí."), ("c", "Capricha, hein.")]

    tomadas = [
        decupagem.tomada(estado, quem, ["t", "c"], texto, cenario="salao",
                         acao="the badger sweeps", abre_cena=i == 0)
        for i, (quem, texto) in enumerate(falas)
    ]

    da_ave = tomadas[2::2]
    assert {t.tipo for t in da_ave} <= {"medio", "close", "baixo"}
    # o bico abre no tempo da fala (boca.py): partindo aberto, ficava aberto no silêncio
    assert all(t.boca and decupagem.BOCA_FECHADA in t.pedido_quadro for t in da_ave)
    assert all("head nods" in t.pedido_movimento for t in da_ave)
    # a cena abre com a ave falando: o ofício espera a primeira fala do outro
    assert tomadas[1].tipo == "acao" and tomadas[0].tipo != "acao"


def test_ave_sentada_nao_desenha_uma_segunda_cadeira():
    estado = decupagem.Estado(elenco={"t": "a badger barber", "c": "a lady owl"}, lugar="salao",
                              ultimo="ombro")
    poses = {"c": "sitting in the red barber chair under a white hairdressing cape"}

    tomada = decupagem.tomada(estado, "c", ["t", "c"], "Bom dia.", cenario="salao", poses=poses)

    pedidos = f"{tomada.pedido_quadro} {tomada.pedido_movimento}"
    assert tomada.tipo == "medio" and "from the chest up" in pedidos
    assert "chair" not in pedidos and "half of the frame" not in pedidos
    assert "white hairdressing cape that hides" in tomada.pedido_quadro


def test_ficha_de_bicho_pede_bicho_e_de_gente_nao(tmp_path, monkeypatch):
    pedidos: list[str] = []

    def rodar(grafo, destino, **_kwargs):
        pedidos.append(str(grafo))
        return destino

    monkeypatch.setattr(comfy, "rodar", rodar)
    video_ia.desenhar_personagem("a male peacock barber", tmp_path / "a.png", 1)
    video_ia.desenhar_personagem("a young man with a cat-like smile and a hat", tmp_path / "b.png", 1)
    video_ia.desenhar_personagem("an old fisherman", tmp_path / "c.png", 1)
    assert "not a human" in pedidos[0]
    assert "not a human" not in pedidos[1]
    assert "not a human" not in pedidos[2]


def test_tradutor_nao_troca_o_bicho_do_personagem(monkeypatch):
    from engine import traducao

    pedidos: list[str] = []

    def para_ingles(textos, avisar=None, contexto=''):
        pedidos.extend(textos)
        return ["a male singer in a white suit"]

    monkeypatch.setattr(traducao, "para_ingles", para_ingles)
    monkeypatch.setattr(traducao, "_ler_cache", dict)
    saida = traducao.personagem_para_ingles("um galo cantor de terno branco")
    assert pedidos == ["um rooster cantor de terno branco"]
    assert saida == "a rooster: a male singer in a white suit"
    assert traducao.bicho_principal("um menino com um gato") == ("", "")


def test_tentativa_nova_muda_so_a_animacao_do_plano_pedido(tmp_path, monkeypatch):
    rodadas: list[list[int]] = []

    def rodar(grafo, destino, **_kwargs):
        destino = Path(destino)
        if "latente" in grafo and grafo["latente"]["class_type"] == "Wan22ImageToVideoLatent":
            rodadas[-1].append(grafo["amostra"]["inputs"]["seed"])
            return _clipe(destino, 3.0)
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_bytes(b"png")
        return destino

    monkeypatch.setattr(comfy, "subir", lambda *a, **k: None)
    monkeypatch.setattr(comfy, "enviar", lambda arquivo: f"clipmind/{Path(arquivo).name}")
    monkeypatch.setattr(comfy, "liberar", lambda: None)
    monkeypatch.setattr(comfy, "rodar", rodar)
    monkeypatch.setattr(video_ia, "fala_disponivel", lambda: False)
    monkeypatch.setattr(video_ia, "conversa_disponivel", lambda: False)
    monkeypatch.setattr(video_ia, "movimento_disponivel", lambda: True)

    for pedido in (None, '{"2": 1}'):
        if pedido:
            (tmp_path / "tentativas.json").write_text(pedido, encoding="utf-8")
        rodadas.append([])
        video_ia.gerar_filme(ROTEIRO, [7.0], tmp_path, semente=1)

    antes, depois = rodadas
    assert depois[0] == antes[0]
    assert depois[1] != antes[1]
    # "q" pede outro quadro, sem mexer na semente da animação
    (tmp_path / "tentativas.json").write_text('{"2": 1, "q1": 1}', encoding="utf-8")
    assert video_ia._tentativas(tmp_path) == ({2: 1}, {1: 1})


def test_maquina_sem_modelo_de_animacao_entrega_os_quadros_parados(tmp_path, monkeypatch):
    avisos: list[str] = []

    def rodar(grafo, destino, **_kwargs):
        assert "amostra" not in grafo or grafo["salva"]["class_type"] == "SaveImage"
        destino = Path(destino)
        destino.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=gray:s=64x112",
             "-frames:v", "1", str(destino)], check=True,
        )
        return destino

    monkeypatch.setattr(comfy, "subir", lambda *a, **k: None)
    monkeypatch.setattr(comfy, "enviar", lambda arquivo: f"clipmind/{Path(arquivo).name}")
    monkeypatch.setattr(comfy, "liberar", lambda: None)
    monkeypatch.setattr(comfy, "rodar", rodar)
    for nome in ("conversa_disponivel", "fala_disponivel", "movimento_disponivel"):
        monkeypatch.setattr(video_ia, nome, lambda: False)

    cenas = video_ia.gerar_filme(ROTEIRO, [3.0], tmp_path, semente=1, avisar=avisos.append)

    assert cenas and all(c.is_file() for c in cenas)
    assert any("quadro parado" in a for a in avisos)


def test_quem_age_na_cabeca_do_outro_aponta_para_ele():
    elenco = {"texugo": "a badger", "coruja": "an owl"}
    poses = {"texugo": "combing the feathers on top of her head with a comb",
             "coruja": "sitting in the chair"}
    estado = decupagem.Estado(elenco)

    quadro = decupagem._trabalho_falando(estado, "texugo", ["coruja"], poses)
    assert "her head" not in quadro
    assert "the head of the character from image 2, the one in the foreground" in quadro

    mudo, _ = decupagem._trabalho(estado, ["coruja", "texugo"], "he works", poses, False)
    assert "the head of the character from image 1, both arms" in mudo

    # segurar a própria cabeça não vira ofício no outro
    assert decupagem._no_outro("holding his head with both paws", 2) == (
        "holding his head with both paws"
    )


def test_oficio_na_cabeca_do_outro_nunca_vira_plano_sozinho():
    estado = decupagem.Estado({"texugo": "a badger", "coruja": "an owl"})
    poses = {"texugo": "drying the feathers on her head with a towel",
             "coruja": "sitting in the chair"}
    for _ in range(6):  # passa por médio, contra-plongée e por cima do ombro
        t = decupagem.tomada(estado, "texugo", ["texugo", "coruja"], "Calma.", "barbearia",
                             poses=poses)
        assert t.tipo in ("geral", "close", "reacao") or "coruja" in t.visiveis


def test_placa_travada_reabre_o_gerador_e_tenta_de_novo(tmp_path, monkeypatch):
    tentativas, reaberturas = [], []

    def executar(grafo, timeout):
        tentativas.append(1)
        if len(tentativas) == 1:
            raise comfy.ComfyError("A geração falhou — Sampler: CUDA error: unspecified launch failure")
        return {"1": {"images": [{"filename": "a.png"}]}}

    monkeypatch.setattr(comfy, "executar", executar)
    monkeypatch.setattr(comfy, "reiniciar", lambda *a: reaberturas.append(1) or True)
    monkeypatch.setattr(comfy, "_pedir", lambda *a, **k: b"png")

    assert comfy.rodar({}, tmp_path / "a.png").read_bytes() == b"png"
    assert len(tentativas) == 2 and len(reaberturas) == 1

    tentativas.clear()
    monkeypatch.setattr(comfy, "reiniciar", lambda *a: False)  # o servidor não é do app
    with pytest.raises(comfy.ComfyError, match="CUDA"):
        comfy.rodar({}, tmp_path / "b.png")


def test_por_cima_do_ombro_na_rua_nao_pede_parede_nem_movel():
    loja = "a cozy small barbershop interior on a quiet street"
    rua = "the sidewalk in front of a small barbershop, colorful low houses"
    pedido = (
        "Beyond, framed against the shelves and the window, the wall mirror out of frame. "
        "The place from image 3, the same room, furniture and colors."
    )

    assert video_ia._na_rua(pedido, loja) == pedido
    fora = video_ia._na_rua(pedido, rua)
    assert "outdoors" in fora and "same outdoor place" in fora
    assert not any(palavra in fora for palavra in ("shelves", "mirror", "furniture", "room"))
