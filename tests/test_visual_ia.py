"""Gates da etapa de visual: movimento medido no clipe, recusa sem imagem."""
from __future__ import annotations

import math
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image, ImageChops

from engine import visual_ia as vi
from engine.visual_ia import (
    VisualError,
    animar_imagem,
    gerar_quadros,
    gerar_video,
    montar_clipe_de_quadros,
)


def _mede(clipe: Path) -> dict[str, str]:
    medicao = subprocess.run(
        [
            "ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames",
            "-show_entries", "stream=width,height,nb_read_frames,pix_fmt,r_frame_rate",
            "-show_entries", "format=duration", "-of", "default=nw=1", str(clipe),
        ],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    assert medicao.returncode == 0, medicao.stderr
    return dict(
        linha.split("=", 1) for linha in medicao.stdout.strip().splitlines() if "=" in linha
    )


def _quadro(clipe: Path, tempo: float, destino: Path) -> Image.Image:
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-ss", f"{tempo:.3f}", "-i", str(clipe),
         "-frames:v", "1", str(destino)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=True,
    )
    return Image.open(destino)


def _imagem_sintetica(destino: Path) -> Path:
    Image.new("RGB", (832, 1216), (34, 68, 102)).save(destino)
    return destino


def test_animar_imagem_entrega_clipe_na_resolucao_do_shorts(tmp_path: Path) -> None:
    png = _imagem_sintetica(tmp_path / "cena.png")
    saida = animar_imagem(png, tmp_path / "cena.mp4", 1.0)
    campos = _mede(saida)
    assert campos["width"] == "1080"
    assert campos["height"] == "1920"
    assert campos["nb_read_frames"] == "30"
    assert campos["pix_fmt"] == "yuv420p"
    assert float(campos["duration"]) == pytest.approx(1.0, abs=0.05)


def test_animar_imagem_recusa_sem_a_imagem(tmp_path: Path) -> None:
    with pytest.raises(VisualError) as erro:
        animar_imagem(tmp_path / "sumiu.png", tmp_path / "cena.mp4", 1.0)
    assert "Não achei a imagem" in str(erro.value)


def test_animar_imagem_recusa_quando_o_ffmpeg_rejeita(tmp_path: Path) -> None:
    png = tmp_path / "corrompida.png"
    png.write_bytes(b"isto nao e um png")
    with pytest.raises(VisualError) as erro:
        animar_imagem(png, tmp_path / "cena.mp4", 1.0)
    assert "não animou a imagem" in str(erro.value)


def _sequencia(pasta: Path, n: int = 16) -> list[Path]:
    """Quadros que mudam de fato: a barra anda um passo a cada quadro."""
    from PIL import ImageDraw

    pasta.mkdir(parents=True, exist_ok=True)
    caminhos = []
    for i in range(1, n + 1):
        quadro = Image.new("RGB", (320, 448), (24, 48, 96))
        ImageDraw.Draw(quadro).rectangle(
            [0, i * 20, 320, i * 20 + 24], fill=(226, 120, 40)
        )
        png = pasta / f"{i:04d}.png"
        quadro.save(png)
        caminhos.append(png)
    return caminhos


def test_montar_clipe_de_quadros_fecha_a_conta_de_quadros_do_projeto(tmp_path) -> None:
    quadros = _sequencia(tmp_path / "quadros")
    clipe = montar_clipe_de_quadros(quadros, tmp_path / "cena.mp4", 3.0)
    campos = _mede(clipe)
    assert (campos["width"], campos["height"]) == ("1080", "1920")
    assert campos["pix_fmt"] == "yuv420p"
    assert campos["r_frame_rate"] == "30/1"
    assert campos["nb_read_frames"] == "90"
    assert float(campos["duration"]) == pytest.approx(3.0, abs=0.05)
    assert not (tmp_path / "cena_quadros").exists()


def test_montar_clipe_de_quadros_se_mexe_ate_o_fim_da_fala(tmp_path) -> None:
    quadros = _sequencia(tmp_path / "quadros")
    clipe = montar_clipe_de_quadros(quadros, tmp_path / "cena.mp4", 3.0)
    # 16 quadros a 12 fps duram 1,33 s: o ciclo ida-e-volta cobre a fala inteira,
    # então não existe quadro parado no fim da cena — o que o teste mede.
    amostras = [
        _quadro(clipe, t, tmp_path / f"q_{int(t * 100):03d}.png")
        for t in (0.05, 0.80, 1.60, 2.40, 2.90)
    ]
    for a, b in zip(amostras, amostras[1:]):
        assert ImageChops.difference(a, b).getbbox() is not None, "quadro parado no meio da fala"


def test_montar_clipe_de_quadros_corta_a_animacao_na_fala_curta(tmp_path) -> None:
    quadros = _sequencia(tmp_path / "quadros")
    clipe = montar_clipe_de_quadros(quadros, tmp_path / "cena.mp4", 0.5)
    campos = _mede(clipe)
    assert campos["nb_read_frames"] == "15"
    assert float(campos["duration"]) == pytest.approx(0.5, abs=0.05)


def test_montar_clipe_de_quadros_nunca_fica_curto_diante_da_fala(tmp_path) -> None:
    """
    4,91 s não são um número inteiro de quadros: o contêiner fecha em 148 (4,933 s),
    nunca em 147 — mais curto que a fala, o `out_point` é recusado pelo motor.
    """
    quadros = _sequencia(tmp_path / "quadros")
    clipe = montar_clipe_de_quadros(quadros, tmp_path / "cena.mp4", 4.91)
    campos = _mede(clipe)
    assert campos["nb_read_frames"] == "148"
    assert float(campos["duration"]) >= 4.91


# Durações medidas de três narrações Piper reais num run que o motor recusou. A conta
# vai escrita aqui, não importada do motor: se o helper arredondar para baixo, o gate
# tem que ficar vermelho junto.
FALAS_RECUSADAS = [4.945850, 4.388571, 3.320454, 6.7, 12.34]


@pytest.mark.parametrize("segundos", FALAS_RECUSADAS)
def test_as_duas_portas_cobrem_a_fala_medida_do_pipeline(tmp_path, segundos: float) -> None:
    """N quadros ocupam N-1 intervalos: esticar até a soma das voltas encurta o rabo."""
    alvo = math.ceil(segundos * 30 - 1e-6)
    quadros = _sequencia(tmp_path / "quadros")
    animado = _mede(montar_clipe_de_quadros(quadros, tmp_path / "anim.mp4", segundos))
    foto = _mede(animar_imagem(_imagem_sintetica(tmp_path / "c.png"), tmp_path / "foto.mp4", segundos))
    for nome, campos in (("animação", animado), ("push-in", foto)):
        assert int(campos["nb_read_frames"]) == alvo, f"{nome} em {segundos}s"
        assert float(campos["duration"]) >= segundos, f"{nome} mais curto que a fala"


def test_animar_imagem_tambem_cobre_a_fala_que_nao_cabe_em_quadros_inteiros(tmp_path) -> None:
    png = _imagem_sintetica(tmp_path / "cena.png")
    clipe = animar_imagem(png, tmp_path / "cena.mp4", 4.91)
    assert _mede(clipe)["nb_read_frames"] == "148"


def test_montar_clipe_de_quadros_sem_quadros_recusa(tmp_path) -> None:
    with pytest.raises(VisualError, match="Não há quadros"):
        montar_clipe_de_quadros([], tmp_path / "cena.mp4", 2.0)


def test_montar_clipe_de_quadros_aponta_o_quadro_que_falta(tmp_path) -> None:
    quadros = _sequencia(tmp_path / "quadros", n=3) + [tmp_path / "sumiu.png"]
    with pytest.raises(VisualError, match="Faltam 1 quadros"):
        montar_clipe_de_quadros(quadros, tmp_path / "cena.mp4", 2.0)


def test_gerar_quadros_nao_deixa_pasta_vazia_quando_a_gpu_recusa(tmp_path, monkeypatch) -> None:
    """A recusa diz para onde ir (`--visual imagem`) e não deixa lixo no projeto."""

    def cano_que_recusa(prompt, **kwargs):
        raise RuntimeError("Could not allocate tensor with 66060288 bytes")

    monkeypatch.setattr(
        "engine.visual_ia._cano_animacao", lambda base, passos=None, movimento="lightning": (cano_que_recusa, "dml:0")
    )
    with pytest.raises(VisualError, match="--visual imagem"):
        gerar_quadros("raposa andando", tmp_path / "q")
    assert not (tmp_path / "q").exists()


def test_gerar_video_recusa_sem_a_gpu(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("engine.visual_ia.dispositivo_gpu", lambda: None)
    with pytest.raises(VisualError, match="torch-directml"):
        gerar_video("raposa andando", tmp_path / "visual_01.mp4", 2.0)


def test_gerar_video_e_o_quadro_do_modelo_montado_na_fala_certa(tmp_path, monkeypatch) -> None:

    """A porta `video` é o par gerar+montar: o tempo da fala vai todo para a montagem."""
    pedidos: dict = {}

    def quadros_falsos(prompt, pasta, **kwargs):
        pedidos["prompt"] = prompt
        pedidos["pasta"] = Path(pasta)
        pedidos.update(kwargs)
        return _sequencia(Path(pasta))

    monkeypatch.setattr("engine.visual_ia.gerar_quadros", quadros_falsos)
    clipe = gerar_video("raposa andando", tmp_path / "visual_01.mp4", 2.5, semente=7)
    assert clipe == tmp_path / "visual_01.mp4"
    assert pedidos["pasta"] == tmp_path / "visual_01_quadros"
    assert pedidos["semente"] == 7
    assert pedidos["prompt"] == "raposa andando"
    assert _mede(clipe)["nb_read_frames"] == "75"
    assert not pedidos["pasta"].exists(), "os PNGs intermediários ficaram no projeto"


def test_gerar_quadros_ancora_o_estilo_de_desenho_animado(tmp_path, monkeypatch) -> None:
    """A prosa do roteiro sozinha cai no fotográfico; o traço fecha o pedido."""
    vistos: list[str] = []

    def cano_falso(prompt, **kwargs):
        vistos.append(prompt)
        return SimpleNamespace(frames=[[Image.new("RGB", (8, 8))]])

    monkeypatch.setattr(
        "engine.visual_ia._cano_animacao", lambda base, passos=None, movimento="lightning": (cano_falso, "dml:0")
    )
    gerar_quadros("raposa andando", tmp_path / "q")
    assert vistos == [f"raposa andando, {vi.ESTILO_ANIMACAO}"]


def test_o_pedido_vai_na_frente_porque_o_codificador_corta_a_cauda(tmp_path, monkeypatch) -> None:
    """CLIP trava em 77 tokens: o que passa do limite não entra, e era o verbo que caía."""
    vistos: list[str] = []

    def cano_falso(prompt, **kwargs):
        vistos.append(prompt)
        return SimpleNamespace(frames=[[Image.new("RGB", (8, 8))]])

    monkeypatch.setattr(
        "engine.visual_ia._cano_animacao", lambda base, passos=None, movimento="lightning": (cano_falso, "dml:0")
    )
    gerar_quadros("raposa andando", tmp_path / "q")
    assert vistos[0].startswith("raposa andando")


def test_avisa_quando_o_pedido_passa_do_orcamento_do_codificador(capsys) -> None:
    class Tokenizer:
        model_max_length = 77

        def __call__(self, texto, truncation=False):
            return SimpleNamespace(input_ids=list(range(len(texto.split()))))

    class Cano:
        tokenizer = Tokenizer()

    vi._avisa_corte_do_codificador(Cano(), "a " * 90)
    saida = capsys.readouterr().err
    assert "77" in saida and "Visual" in saida


def test_nao_avisa_o_que_cabe_nem_o_cano_sem_tokenizer(capsys) -> None:
    class Tokenizer:
        model_max_length = 77

        def __call__(self, texto, truncation=False):
            return SimpleNamespace(input_ids=list(range(len(texto.split()))))

    class Cano:
        tokenizer = Tokenizer()

    vi._avisa_corte_do_codificador(Cano(), "a b c")
    vi._avisa_corte_do_codificador(lambda p: p, "a " * 90)
    assert capsys.readouterr().err == ""


def test_gerar_quadros_aceita_outro_estilo_sem_perder_a_fala(tmp_path, monkeypatch) -> None:
    """`estilo=""` manda a prosa do roteiro crua para o modelo."""
    vistos: list[str] = []

    def cano_falso(prompt, **kwargs):
        vistos.append(prompt)
        return SimpleNamespace(frames=[[Image.new("RGB", (8, 8))]])

    monkeypatch.setattr(
        "engine.visual_ia._cano_animacao", lambda base, passos=None, movimento="lightning": (cano_falso, "dml:0")
    )
    gerar_quadros("raposa andando", tmp_path / "q", estilo="")
    assert vistos == ["raposa andando"]


def _cano_que_anota_kw(monkeypatch):
    """Cano falso que guarda os kwargs do pedido: é ali que guia e negativo têm que estar."""
    chamados: list[dict] = []

    def cano_falso(prompt, **kwargs):
        kwargs["prompt"] = prompt
        chamados.append(kwargs)
        return SimpleNamespace(frames=[[Image.new("RGB", (8, 8))]])

    monkeypatch.setattr("engine.visual_ia._cano_animacao", lambda base, passos=None, movimento="lightning": (cano_falso, "dml:0"))
    return chamados


def test_a_receita_de_guia_e_negativo_vai_para_o_cano(tmp_path, monkeypatch) -> None:
    """Guia 1.0 é a receita do módulo destilado; 1.6 foi medido mais lento e mais parado."""
    chamados = _cano_que_anota_kw(monkeypatch)
    gerar_quadros("a fox crossing a pine forest", tmp_path / "q")
    assert chamados[0]["guidance_scale"] == vi.GUIA_ANIMACAO == 1.0
    assert chamados[0]["negative_prompt"] == vi.NEGATIVO_ANIMACAO
    assert "duplicate subject" in vi.NEGATIVO_ANIMACAO


def test_o_negativo_nao_proibe_o_segundo_personagem() -> None:
    """As histórias são dois personagens conversando: proibir "two animals" no
    padrão brigava com o pedido da cena, não com o defeito."""
    baixo = vi.NEGATIVO_ANIMACAO.lower()
    assert "two animals" not in baixo
    assert "extra animals" not in baixo


def test_o_guia_pode_subir_sem_perder_o_negativo(tmp_path, monkeypatch) -> None:
    """1.0 é o padrão medido; subir é escolha do criador e continua pedível."""
    chamados = _cano_que_anota_kw(monkeypatch)
    gerar_quadros("a fox", tmp_path / "q", guia=1.6)
    assert chamados[0]["guidance_scale"] == 1.6
    assert chamados[0]["negative_prompt"] == vi.NEGATIVO_ANIMACAO


def test_os_passos_pedidos_sao_os_passos_do_modulo(tmp_path, monkeypatch) -> None:
    """
    O módulo de movimento é destilado por número de passos e o arquivo tem que seguir.

    Carregar o de 4 passos e rodar 8 foi medido como "o 8-step é lento e ruim" numa
    sonda anterior — a comparação estava errada porque o módulo não era o dos passos.
    """
    vistos: list = []

    def cano_falso(prompt, **kwargs):
        return SimpleNamespace(frames=[[Image.new("RGB", (8, 8))]])

    def registra(base, passos=None, movimento=vi.MOVIMENTO_AUTO):
        vistos.append((base, passos))
        return cano_falso, "dml:0"

    monkeypatch.setattr("engine.visual_ia._cano_animacao", registra)
    gerar_quadros("a fox", tmp_path / "q", passos=8)
    assert vistos == [(vi.MODELO_VISUAL_PADRAO, 8)]


def test_passos_sem_arquivo_no_modulo_sao_recusados_antes_da_gpu(tmp_path, monkeypatch) -> None:
    """Sem arquivo destilado para o número, a conta é recusada com a lista, não rod torta."""

    def nunca(*a, **k):  # pragma: no cover - a recusa vem antes
        raise AssertionError("montou o cano com passos que não têm módulo")

    monkeypatch.setattr("engine.visual_ia._cano_animacao", nunca)
    with pytest.raises(VisualError, match="destilado"):
        gerar_quadros("a fox", tmp_path / "q", passos=6)
    assert vi.PASSOS_DISPONIVEIS == (4, 8)


# ---------------- amplitude do movimento -------------------------------------------
# O motivo destes testes: o delta entre quadros vizinhos do módulo cru foi medido como
# fervura de linha (16,11/255 entre vizinhos, deslocamento global (0,0), o mesmo pose do
# primeiro ao último quadro na cena do barbeiro), e o diffusers 0.31.0 não tem
# `motion_scale` no `AnimateDiffPipeline`. O gancho no `proj_out` de
# `AnimateDiffTransformer3D` é a alavanca — então ela tem que ser verificada em CPU, com
# a classe de verdade, e não só prometida na GPU.


def _temporal():
    """Um `AnimateDiffTransformer3D` pequeno e real: é a classe do `MotionAdapter`."""
    torch = pytest.importorskip("torch")
    from diffusers.models.unets.unet_motion_model import AnimateDiffTransformer3D

    torch.manual_seed(0)
    return AnimateDiffTransformer3D(
        num_attention_heads=2, attention_head_dim=4, in_channels=8, norm_num_groups=8
    ).eval()


def _latente(torch, n=4):
    return torch.arange(n * 8 * 2 * 2, dtype=torch.float32).reshape(n, 8, 2, 2) / 97.0


def _ramo(modulo, x):
    """O que o módulo de movimento acrescenta ao latente: `output - residual`."""
    import torch

    with torch.no_grad():
        return modulo(x, num_frames=4) - x


def test_a_escala_multiplica_o_ramo_de_movimento_e_nao_a_imagem() -> None:
    """
    O teste da alavanca: `output = ramo + residual`, então o ramo tem que vir 3× maior
    e o residual — a imagem que já estava ali — intocado.
    """
    torch = pytest.importorskip("torch")
    modulo = _temporal()
    x = _latente(torch)
    base = _ramo(modulo, x)
    vi._instalar_escala(SimpleNamespace(unet=modulo), 3.0)
    assert torch.allclose(_ramo(modulo, x), base * 3.0, atol=1e-5)
    assert float(base.abs().sum()) > 0, "sem ramo de movimento o teste não prova nada"


def test_trocar_de_escala_troca_o_ganho_em_vez_de_empilhar() -> None:
    """
    O cano fica em cache no processo, e um gancho por chamada empilharia os
    multiplicadores: 2.0 seguido de 3.0 teria que valer 3.0, não 6.0.
    """
    torch = pytest.importorskip("torch")
    modulo = _temporal()
    cano = SimpleNamespace(unet=modulo)
    x = _latente(torch)
    base = _ramo(modulo, x)
    vi._instalar_escala(cano, 2.0)
    vi._instalar_escala(cano, 3.0)
    tres = _ramo(modulo, x)
    assert torch.allclose(tres, base * 3.0, atol=1e-5)
    assert not torch.allclose(tres, base * 6.0, atol=1e-3)
    assert 0 < vi._instalar_escala(cano, 3.0) == len(vi._ESCALA_HANDLEs)


def test_a_mesma_escala_em_outro_cano_instala_o_ganho_de_novo() -> None:
    """
    O cache é guardado por objeto, não por número: um pipeline novo com a escala do
    anterior tem que receber o gancho, e o anterior tem que sair do caminho — a VRAM não
    comporta dois canos escalados ao mesmo tempo.
    """
    torch = pytest.importorskip("torch")
    a, b = _temporal(), _temporal()
    x = _latente(torch)
    cru_a, cru_b = _ramo(a, x), _ramo(b, x)
    vi._instalar_escala(SimpleNamespace(unet=a), 2.0)
    vi._instalar_escala(SimpleNamespace(unet=b), 2.0)
    assert torch.allclose(_ramo(b, x), cru_b * 2.0, atol=1e-5)
    assert torch.allclose(_ramo(a, x), cru_a, atol=1e-6)


def test_a_escala_chega_ao_ganho_quando_o_pipeline_monta(tmp_path, monkeypatch) -> None:
    """`gerar_quadros(..., escala=k)` não é enfeite: o valor tem que chegar ao gancho."""
    pedidos: list = []

    def anota(cano, escala):
        pedidos.append(escala)
        return 0

    def cano_falso(prompt, **kwargs):
        return SimpleNamespace(frames=[[Image.new("RGB", (8, 8))]])

    monkeypatch.setattr(
        "engine.visual_ia._cano_animacao", lambda base, passos=None, movimento="lightning": (cano_falso, "dml:0")
    )
    monkeypatch.setattr("engine.visual_ia._instalar_escala", anota)
    gerar_quadros("a fox", tmp_path / "q", escala=4.5)
    assert pedidos == [4.5]


@pytest.mark.parametrize("valor", [0.0, -1.0, 6.5, float("nan")])
def test_escala_fora_da_faixa_e_recusada_antes_de_pisar_na_gpu(
    tmp_path, monkeypatch, valor
) -> None:
    """Escala 0 para a cena e número gigante deforma: a recusa vem antes do cano."""

    def nunca(*a, **k):  # pragma: no cover - a recusa vem antes
        raise AssertionError("montou o cano com uma escala inválida")

    monkeypatch.setattr("engine.visual_ia._cano_animacao", nunca)
    with pytest.raises(VisualError, match="escala de movimento"):
        gerar_quadros("a fox", tmp_path / "q", escala=valor)
    assert 0.0 < vi.ESCALA_MOVIMENTO <= vi.ESCALA_MOVIMENTO_MAX


def test_o_cano_sem_ramo_de_movimento_recusa_a_escala_pedita() -> None:
    """
    Sem o transformer de movimento no cano, pedir amplitude é pedir nada: o criador
    recebe a recusa em vez de um clipe cru achando que escalou. Em escala 1.0 o gancho é
    desnecessário, então a porta continua aberta.
    """
    with pytest.raises(VisualError, match="não expõe um ramo de movimento"):
        vi._instalar_escala(SimpleNamespace(unet=None), 2.0)
    assert vi._instalar_escala(SimpleNamespace(unet=None), 1.0) == 0


def test_o_ganco_aponta_a_classe_que_o_motion_adapter_monta() -> None:
    """
    A régua que faltava: a primeira versão do gancho procurava `TransformerTemporalModel`
    e a sonda devolveu três gerações byte-idênticas (delta 16,11 em escala 2.0, 3.5 e 5.0)
    porque o `MotionAdapter` do 0.31.0 monta `AnimateDiffTransformer3D`. Testar com a
    classe errada aprova o enfeite — aqui o adapter vazio, sem GPU e sem download, é a
    prova de que o filtro acha os sítios reais.
    """
    pytest.importorskip("torch")
    from diffusers import MotionAdapter
    from diffusers.models.unets.unet_motion_model import AnimateDiffTransformer3D

    adapter = MotionAdapter()
    sites = [m for m in adapter.modules() if isinstance(m, AnimateDiffTransformer3D)]
    assert len(sites) == vi._instalar_escala(SimpleNamespace(unet=adapter), 2.0) > 0


# ---------------- o módulo de movimento por pilha ------------------------------------
# Medido na RX 9060 XT: 16 quadros em 512² a 25 passos custam 38,1 s com 5,70 GB de pico
# pelo V3, contra ~4,84 s/quadro·passo pelo Lightning sob DirectML. A pilha decide o módulo,
# então a receita de passos e guia tem que acompanhar a decisão — carregar o V3 e rodar os
# 4 passos destilados do Lightning é o erro que estes testes fecham.


def test_o_v3_troca_a_receita_de_passos_e_guia(tmp_path, monkeypatch) -> None:
    chamados = _cano_que_anota_kw(monkeypatch)
    monkeypatch.setattr("engine.visual_ia.em_rocm", lambda: True)
    gerar_quadros("a fox", tmp_path / "q")
    assert chamados[0]["num_inference_steps"] == vi.PASSOS_V3 == 25
    assert chamados[0]["guidance_scale"] == vi.GUIA_V3 == 8.0


def test_o_lightning_continua_destilado_em_quatro_passos(tmp_path, monkeypatch) -> None:
    chamados = _cano_que_anota_kw(monkeypatch)
    monkeypatch.setattr("engine.visual_ia.em_rocm", lambda: False)
    gerar_quadros("a fox", tmp_path / "q")
    assert chamados[0]["num_inference_steps"] == vi.PASSOS_ANIMACAO == 4
    assert chamados[0]["guidance_scale"] == vi.GUIA_ANIMACAO == 1.0


@pytest.mark.parametrize(
    "rocm,esperado", [(True, "v3"), (False, "lightning")], ids=["rocm", "directml"]
)
def test_o_auto_escolhe_o_modulo_pelo_backend(monkeypatch, rocm: bool, esperado: str) -> None:
    monkeypatch.setattr("engine.visual_ia.em_rocm", lambda: rocm)
    assert vi._resolver_movimento(vi.MOVIMENTO_AUTO) == esperado


def test_pedir_o_modulo_explicito_manda_sobre_a_pilha(monkeypatch) -> None:
    monkeypatch.setattr("engine.visual_ia.em_rocm", lambda: True)
    assert vi._resolver_movimento("lightning") == "lightning"


def test_um_modulo_que_nao_existe_e_recusado_antes_da_gpu(tmp_path, monkeypatch) -> None:
    def nunca(*a, **k):  # pragma: no cover - a recusa vem antes
        raise AssertionError("montou o cano com um módulo que não existe")

    monkeypatch.setattr("engine.visual_ia._cano_animacao", nunca)
    with pytest.raises(VisualError, match="não existe"):
        gerar_quadros("a fox", tmp_path / "q", movimento="v2")


def test_os_passos_do_v3_nao_precisam_de_arquivo_destilado(tmp_path, monkeypatch) -> None:
    """25 passos não tem arquivo Lightning; o V3 é pesado por identificador, então passa."""
    vistos: list = []

    def cano_falso(prompt, **kwargs):
        return SimpleNamespace(frames=[[Image.new("RGB", (8, 8))]])

    def registra(base, passos=None, movimento=vi.MOVIMENTO_AUTO):
        vistos.append((passos, movimento))
        return cano_falso, "cuda"

    monkeypatch.setattr("engine.visual_ia._cano_animacao", registra)
    gerar_quadros("a fox", tmp_path / "q", movimento="v3")
    assert vistos == [(vi.PASSOS_V3, "v3")]


def test_a_conta_de_passos_do_lightning_continua_recusada(tmp_path, monkeypatch) -> None:
    """A porta do V3 não afrouxa a do Lightning: 6 passos seguem sem arquivo."""
    vistos: list = []

    def cano_falso(prompt, **kwargs):
        return SimpleNamespace(frames=[[Image.new("RGB", (8, 8))]])

    def registra(base, passos=None, movimento=vi.MOVIMENTO_AUTO):
        return cano_falso, "cuda"

    monkeypatch.setattr("engine.visual_ia._cano_animacao", registra)
    with pytest.raises(VisualError, match="destilado"):
        gerar_quadros("a fox", tmp_path / "q", movimento="lightning", passos=6)
    assert vistos == [], "a recusa chegou depois de montar o cano"


def test_a_pilha_rocm_prefere_cuda_e_o_banco_fica_fora_do_repo(monkeypatch, tmp_path) -> None:
    """
    `torch.version.hip` existe no build ROCm e `torch.cuda` é a API ali — sem checar o hip,
    o motor cairia no DirectML e perderia os ~40× medidos.
    """
    falso = SimpleNamespace(
        version=SimpleNamespace(hip="6.4.0"),
        cuda=SimpleNamespace(is_available=lambda: True),
    )
    monkeypatch.setitem(sys.modules, "torch", falso)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.delenv("MIOPEN_USER_DB_PATH", raising=False)
    assert vi.dispositivo_gpu() == "cuda"
    assert vi.em_rocm() is True
    banco = Path(os.environ["MIOPEN_USER_DB_PATH"])
    assert banco == tmp_path / "miopen-clipmind"


def test_a_flag_da_atencao_fundida_acende_de_dentro_do_motor(monkeypatch) -> None:
    """
    Lida na hora do despacho, não no import: medida em 0,20 s e 0,08 GB contra 50,00 GB e
    OOM sem ela, então o engine pode acender sozinha em vez de exigir lancador.
    """
    monkeypatch.delenv("TORCH_ROCM_AOTRITON_ENABLE_EXPERIMENTAL", raising=False)
    vi._preparar_rocm()
    assert os.environ["TORCH_ROCM_AOTRITON_ENABLE_EXPERIMENTAL"] == "1"


def test_o_que_o_criador_pediu_manda_sobre_a_receita_do_modulo(tmp_path, monkeypatch) -> None:
    chamados = _cano_que_anota_kw(monkeypatch)
    monkeypatch.setattr("engine.visual_ia.em_rocm", lambda: True)
    gerar_quadros("a fox", tmp_path / "q", passos=40, guia=6.0)
    assert (chamados[0]["num_inference_steps"], chamados[0]["guidance_scale"]) == (40, 6.0)


# ---------------- a base segue o módulo ------------------------------------------------
# Seis casos medidos em 2026-12-24, mesma semente, 512², 25 passos, guia 8: com o SD1.5
# fotográfico o V3 a guia 8 fecha o quadro em estampa (Δ 37,42 / 33,78 a guia 4 / 26,76 com
# objeto na mão / 35,02 sem âncora) e nenhuma folha tem personagem; com o toonyou a mesma
# receita dá Δ 9,57 e 16 quadros do mesmo sujeito. O toonyou foi recusado em 2026-12-23 sob
# Lightning a 4 passos (Δ 2,08), então a base acompanha o módulo em vez de valer para os dois.


def _cano_que_anota_base(monkeypatch) -> list:
    vistos: list = []

    def cano_falso(prompt, **kwargs):
        return SimpleNamespace(frames=[[Image.new("RGB", (8, 8))]])

    def registra(base, passos=None, movimento=vi.MOVIMENTO_AUTO):
        vistos.append(base)
        return cano_falso, "cuda"

    monkeypatch.setattr("engine.visual_ia._cano_animacao", registra)
    return vistos


def test_o_v3_pede_a_base_de_desenho_animado(tmp_path, monkeypatch) -> None:
    vistos = _cano_que_anota_base(monkeypatch)
    monkeypatch.setattr("engine.visual_ia.em_rocm", lambda: True)
    gerar_quadros("a fox", tmp_path / "q")
    assert vistos == [vi.MODELO_VISUAL_ANIMACAO]


def test_o_lightning_fica_na_base_fotografica(tmp_path, monkeypatch) -> None:
    """A recusa do toonyou foi medida no Lightning: a porta velha não muda de base sozinha."""
    vistos = _cano_que_anota_base(monkeypatch)
    monkeypatch.setattr("engine.visual_ia.em_rocm", lambda: False)
    gerar_quadros("a fox", tmp_path / "q")
    assert vistos == [vi.MODELO_VISUAL_PADRAO]


def test_a_base_pedida_manda_sobre_a_receita(tmp_path, monkeypatch) -> None:
    vistos = _cano_que_anota_base(monkeypatch)
    monkeypatch.setattr("engine.visual_ia.em_rocm", lambda: True)
    gerar_quadros("a fox", tmp_path / "q", modelo_base="outro/checkpoint")
    assert vistos == ["outro/checkpoint"]


def test_a_porta_de_imagem_continua_na_base_fotografica() -> None:
    """O caso medido é a porta animada: `--visual imagem` não muda de base junto com ela."""
    import inspect

    padrao_imagem = inspect.signature(vi.gerar_imagem).parameters["modelo"].default
    assert padrao_imagem == vi.MODELO_VISUAL_PADRAO
    assert vi.MODELO_VISUAL_ANIMACAO != vi.MODELO_VISUAL_PADRAO


def _canos_que_anotam(monkeypatch) -> dict:
    """Os dois canos registrados e o que o modelo recebeu — a porta muda, a receita não."""
    vistos: dict = {"cano": None, "kwargs": None}

    def cano_falso(*args, **kwargs):
        vistos["kwargs"] = kwargs
        quadros = kwargs.get("num_frames") or len(kwargs["video"][0])
        return SimpleNamespace(frames=[[Image.new("RGB", (8, 8)) for _ in range(quadros)]])

    def registra(base, passos=None, movimento=vi.MOVIMENTO_AUTO, rotulo=""):
        vistos["cano"] = rotulo
        return cano_falso, "cuda"

    monkeypatch.setattr("engine.visual_ia._instalar_escala", lambda cano, escala: 21)
    monkeypatch.setattr(
        "engine.visual_ia._cano_animacao",
        lambda base, passos=None, movimento=vi.MOVIMENTO_AUTO: registra(
            base, passos, movimento, "texto-para-vídeo"
        ),
    )
    monkeypatch.setattr(
        "engine.visual_ia._cano_condicionado",
        lambda base, passos=None, movimento=vi.MOVIMENTO_AUTO: registra(
            base, passos, movimento, "vídeo-para-vídeo"
        ),
    )
    return vistos


def test_a_ancora_troca_o_cano_e_a_pedida_de_quadros_sai_do_video(tmp_path, monkeypatch) -> None:
    """Com âncora o `num_frames` é o comprimento do clipe de partida, não um parâmetro à parte."""
    vistos = _canos_que_anotam(monkeypatch)
    quadro = Image.new("RGB", (8, 8), (200, 30, 30))
    gerar_quadros("a fox", tmp_path / "q", ancora=quadro, quadros=4, semente=7)
    assert vistos["cano"] == "vídeo-para-vídeo"
    kw = vistos["kwargs"]
    assert len(kw["video"][0]) == 4
    assert kw["video"][0][0].getpixel((0, 0)) == (200, 30, 30)
    assert kw["strength"] == vi.FORCA_CONDICIONAMENTO
    assert "num_frames" not in kw
    assert kw["prompt"] == f"a fox, {vi.ESTILO_ANIMACAO}"


def test_sem_ancora_a_cena_continua_nascendo_do_ruido(tmp_path, monkeypatch) -> None:
    vistos = _canos_que_anotam(monkeypatch)
    gerar_quadros("a fox", tmp_path / "q", quadros=6)
    assert vistos["cano"] == "texto-para-vídeo"
    assert vistos["kwargs"]["num_frames"] == 6
    assert "video" not in vistos["kwargs"] and "strength" not in vistos["kwargs"]


def test_a_escala_padrao_segue_o_caminho_da_ancora(tmp_path, monkeypatch) -> None:
    """
    Com âncora o ramo tem folga para andar (medido: 1,5 é o ponto antes do fundo virar
    mosaico); sem ela fica o módulo cru. Pedir escala explicitamente manda sobre os dois.
    """
    _canos_que_anotam(monkeypatch)
    instaladas: list = []
    monkeypatch.setattr(
        "engine.visual_ia._instalar_escala",
        lambda cano, escala: instaladas.append(escala) or 21,
    )
    quadro = Image.new("RGB", (8, 8))
    gerar_quadros("a fox", tmp_path / "a", ancora=quadro, quadros=4)
    gerar_quadros("a fox", tmp_path / "b", quadros=4)
    gerar_quadros("a fox", tmp_path / "c", ancora=quadro, quadros=4, escala=1.2)
    assert instaladas == [vi.ESCALA_CONDICIONAMENTO, vi.ESCALA_MOVIMENTO, 1.2]
    assert vi.ESCALA_MOVIMENTO < vi.ESCALA_CONDICIONAMENTO <= vi.ESCALA_MOVIMENTO_MAX
    assert 0.0 < vi.FORCA_CONDICIONAMENTO < 1.0


def test_a_ancora_pode_ser_um_png_em_disco(tmp_path, monkeypatch) -> None:
    """O caminho entra direto: quem encadeia cenas pode ter só o PNG, sem PIL na mão."""
    vistos = _canos_que_anotam(monkeypatch)
    png = tmp_path / "ancora.png"
    Image.new("RGB", (8, 8), (10, 220, 40)).save(png)
    gerar_quadros("a fox", tmp_path / "q", ancora=png, quadros=3)
    assert vistos["cano"] == "vídeo-para-vídeo"
    assert vistos["kwargs"]["video"][0][0].getpixel((0, 0)) == (10, 220, 40)
    assert len(vistos["kwargs"]["video"][0]) == 3


@pytest.mark.parametrize("forca", [0.0, -0.5, 1.2])
def test_a_forca_do_condicionamento_tem_faixa(tmp_path, monkeypatch, forca: float) -> None:
    """Força 0 congela no frame anterior e 1 joga ele fora: nenhuma das duas trava personagem."""
    def nunca(*a, **kw):
        raise AssertionError("a valida da forca tem que vir antes de pisar na GPU")

    monkeypatch.setattr("engine.visual_ia._cano_animacao", nunca)
    monkeypatch.setattr("engine.visual_ia._cano_condicionado", nunca)
    with pytest.raises(VisualError, match="não é um valor pedível"):
        gerar_quadros(
            "a fox", tmp_path / "q", ancora=Image.new("RGB", (8, 8)), forca=forca
        )


def test_a_ancora_de_um_clipe_entra_com_o_movimento_da_cauda(tmp_path, monkeypatch) -> None:
    """
    O MP4 da cena anterior é a âncora boa: a cauda entra animada, não um frame congelado.

    Um frame só repetido trava a POSE (medido em 2026-12-24: o texugo balança, não varre).
    A cauda tem quadros diferentes entre si, então o módulo de movimento sai de um gesto em
    andamento — e é a cauda do arquivo entregue, com o espelhamento e o corte 9:16 que o
    espectador viu, não os PNGs crus do modelo.
    """
    vistos = _canos_que_anotam(monkeypatch)
    quadros = []
    for i, cor in enumerate([(200, 30, 30), (30, 200, 30), (30, 30, 200), (200, 200, 30)]):
        png = tmp_path / f"{i + 1:04d}.png"
        Image.new("RGB", (64, 114), cor).save(png)
        quadros.append(png)
    clipe = tmp_path / "visual_01.mp4"
    montar_clipe_de_quadros(quadros, clipe, 1.0)

    gerar_quadros("a fox", tmp_path / "q", ancora=clipe, quadros=6)

    janela = vistos["kwargs"]["video"][0]
    assert vistos["cano"] == "vídeo-para-vídeo"
    assert len(janela) == 6
    assert all(f.size == (1080, 1920) for f in janela)
    cores = {f.getpixel((540, 960)) for f in janela}
    assert len(cores) > 1, "a âncora virou um frame repetido: a pose fica travada"
    # a janela é a cauda mesmo: termina no quadro que o espectador viu por último
    assert janela[-1].getpixel((540, 960)) == vi.quadro_final(clipe).getpixel((540, 960))


def test_a_ancora_curta_repete_o_ultimo_quadro_ate_a_janela(tmp_path, monkeypatch) -> None:
    """Menos frames que a janela não é erro: o estado mais recente segura o resto."""
    vistos = _canos_que_anotam(monkeypatch)
    a = Image.new("RGB", (8, 8), (10, 10, 10))
    b = Image.new("RGB", (8, 8), (90, 90, 90))
    gerar_quadros("a fox", tmp_path / "q", ancora=[a, b], quadros=5)
    janela = vistos["kwargs"]["video"][0]
    assert len(janela) == 5
    assert janela[0].getpixel((0, 0)) == (10, 10, 10)
    assert [f.getpixel((0, 0)) for f in janela[1:]] == [(90, 90, 90)] * 4


def test_uma_ancora_que_nao_e_imagem_nem_caminho_e_recusada(tmp_path) -> None:
    with pytest.raises(VisualError, match="imagem PIL"):
        gerar_quadros("a fox", tmp_path / "q", ancora=object())


def test_quadro_final_le_o_que_o_clipe_entrega_sem_inventar_cor(tmp_path) -> None:
    """O frame vem do MP4 montado: cor de um dos quadros do modelo, no tamanho do Short."""
    quadros = []
    for i, cor in enumerate([(200, 30, 30), (30, 200, 30), (30, 30, 200), (200, 200, 30)]):
        png = tmp_path / f"{i + 1:04d}.png"
        Image.new("RGB", (64, 114), cor).save(png)
        quadros.append(png)
    mp4 = tmp_path / "visual_01.mp4"
    montar_clipe_de_quadros(quadros, mp4, 1.0)
    quadro = vi.quadro_final(mp4)
    assert quadro.size == (1080, 1920)
    rgb = quadro.getpixel((540, 960))
    # O `scale` lanczos + o round-trip yuv420p mexem poucos pontos por canal; o que não
    # pode acontecer é o quadro vir de uma cor que nenhum dos quatro quadros tinha.
    fontes = [(200, 30, 30), (30, 200, 30), (30, 30, 200), (200, 200, 30)]
    vizinha = min(fontes, key=lambda alvo: sum(abs(a - b) for a, b in zip(alvo, rgb)))
    assert max(abs(a - b) for a, b in zip(vizinha, rgb)) <= 12, (rgb, vizinha)


def test_quadro_final_aponta_o_clipe_que_nao_existe(tmp_path) -> None:
    with pytest.raises(VisualError, match="Não achei o clipe"):
        vi.quadro_final(tmp_path / "nao-tem.mp4")


def test_os_duas_portas_de_cano_nao_carregam_dois_unets(monkeypatch) -> None:
    """A cena 1 usa o cano de texto e as seguintes o de vídeo: a placa não carrega os dois."""
    montagens: list[bool] = []

    def montar(modelo_base, passos, movimento, condicionado):
        montagens.append(condicionado)
        return {"condicionado": condicionado}, "cuda:0"

    for nome in ("_CANO_ANIM", "_CANO_ANIM_CHAVE", "_CANO_COND", "_CANO_COND_CHAVE"):
        monkeypatch.setattr(vi, nome, None if nome.endswith(("ANIM", "COND")) else ("", 0))
    monkeypatch.setattr(vi, "_montar_animacao", montar)
    monkeypatch.setattr(vi, "dispositivo_gpu", lambda: "cuda:0")
    monkeypatch.setattr(vi, "em_rocm", lambda: True)

    primeiro, dispositivo = vi._cano_animacao("base", 25, "v3")
    assert dispositivo == "cuda:0"
    assert primeiro == {"condicionado": False}, "a cache guardou o par (cano, gpu), não o cano"
    assert vi._CANO_ANIM is primeiro
    segundo, _ = vi._cano_condicionado("base", 25, "v3")
    assert segundo == {"condicionado": True}
    assert vi._CANO_ANIM is None, "o cano de texto ficou residente com o outro montado"
    assert vi._cano_condicionado("base", 25, "v3")[0] is segundo, "remontou o cano em cache"
    assert montagens == [False, True]
    vi._cano_animacao("base", 25, "v3")
    assert vi._CANO_COND is None
    assert montagens == [False, True, False]


# ------------------------------------------------------- still forte -> SVD


def test_o_auto_nunca_troca_de_familia_para_o_svd(monkeypatch) -> None:
    """SVD é pedido, não herdado: ninguém troca de modelo por configuração ausente."""
    monkeypatch.setattr(vi, "em_rocm", lambda: False)
    assert vi._resolver_movimento("auto") == "lightning"
    with pytest.raises(VisualError, match="DirectML"):
        vi._resolver_movimento("svd")
    monkeypatch.setattr(vi, "em_rocm", lambda: True)
    assert vi._resolver_movimento("svd") == "svd"
    assert vi._resolver_movimento("auto") == "v3"


def test_gerar_quadros_no_svd_troca_a_janela_e_o_tamanho(tmp_path, monkeypatch) -> None:
    """384×672 é a janela do AnimateDiff; o SVD tem a dele e ela é o 9:16 exato."""
    pedidos: dict = {}

    def finge_still(prompt, pasta, **kw):
        pedidos.update(kw)
        return [pasta / "0001.png"]

    monkeypatch.setattr(vi, "_quadros_svd", finge_still)
    monkeypatch.setattr(vi, "em_rocm", lambda: True)
    caminhos = gerar_quadros("texugo varrendo", tmp_path / "q", movimento="svd")
    assert caminhos == [tmp_path / "q" / "0001.png"]
    assert pedidos["quadros"] == vi.QUADROS_SVD == 25
    assert (pedidos["largura"], pedidos["altura"]) == (576, 1024)
    assert (vi.LARGURA_SVD, vi.ALTURA_SVD) == (576, 1024)
    assert pedidos["modelo_base"] == vi.MODELO_VISUAL_ANIMACAO
    assert (pedidos["passos"], pedidos["guia"]) == (vi.PASSOS_V3, vi.GUIA_V3)


def test_gerar_quadros_no_svd_respeita_o_que_foi_pedido(tmp_path, monkeypatch) -> None:
    pedidos: dict = {}
    monkeypatch.setattr(vi, "_quadros_svd", lambda p, pasta, **kw: pedidos.update(kw) or [])
    monkeypatch.setattr(vi, "em_rocm", lambda: True)
    gerar_quadros(
        "texugo", tmp_path / "q", movimento="svd", quadros=14, largura=512, altura=896,
        passos=20, guia=6.0, modelo_base="base",
    )
    assert pedidos["quadros"] == 14
    assert (pedidos["largura"], pedidos["altura"]) == (512, 896)
    assert (pedidos["passos"], pedidos["guia"], pedidos["modelo_base"]) == (20, 6.0, "base")


def test_quadros_svd_desenha_o_still_antes_de_animar(tmp_path, monkeypatch) -> None:
    vistos: dict = {}

    class CanoStill:
        def __call__(self, **kw):
            vistos["still"] = kw
            return SimpleNamespace(images=[Image.new("RGB", (8, 8))])

    class CanoVideo:
        def __call__(self, imagem, **kw):
            vistos["video"] = kw
            vistos["imagem"] = imagem
            return SimpleNamespace(frames=[[Image.new("RGB", (8, 8)) for _ in range(3)]])

    monkeypatch.setattr(vi, "_cano_still", lambda base, passos: (CanoStill(), "cuda"))
    monkeypatch.setattr(vi, "_cano_svd", lambda: (CanoVideo(), "cuda"))
    pngs = vi._quadros_svd(
        "texugo varrendo", tmp_path, modelo_base="toonyou", largura=576, altura=1024,
        quadros=3, passos=25, guia=8.0, negativo="blurry", semente=7, estilo="traço",
        ancora=None, forca=0.75,
    )
    assert len(pngs) == 3 and all(p.exists() for p in pngs)
    assert vistos["still"]["prompt"] == f"texugo varrendo, traço"
    assert "image" not in vistos["still"], "sem âncora o still nasce do texto"
    assert vistos["video"]["num_frames"] == 3
    assert vistos["video"]["motion_bucket_id"] == vi.MB_SVD
    assert vistos["video"]["decode_chunk_size"] == vi.CHUNK_DECODER_SVD
    assert isinstance(vistos["imagem"], Image.Image), "o SVD não recebeu o still desenhado"


def test_quadros_svd_usa_a_ancora_como_imagem_de_partida(tmp_path, monkeypatch) -> None:
    """A âncora do SVD é o still anterior, não um clipe re-denoiseado: SDEdit numa imagem só."""
    vistos: dict = {}

    class CanoStill:
        def __call__(self, **kw):
            vistos["still"] = kw
            return SimpleNamespace(images=[Image.new("RGB", (8, 8))])

    class CanoVideo:
        def __call__(self, imagem, **kw):
            return SimpleNamespace(frames=[[Image.new("RGB", (8, 8))]])

    monkeypatch.setattr(vi, "_cano_still", lambda base, passos: (CanoStill(), "cuda"))
    monkeypatch.setattr(vi, "_cano_svd", lambda: (CanoVideo(), "cuda"))
    monkeypatch.setattr(
        vi, "_frames_da_ancora", lambda ancora, n: [Image.new("RGB", (8, 8))] * n
    )
    vi._quadros_svd(
        "texugo", tmp_path, modelo_base="b", largura=8, altura=8, quadros=1, passos=25,
        guia=8.0, negativo=None, semente=None, estilo="", ancora="cena.mp4", forca=0.6,
    )
    assert vistos["still"]["strength"] == 0.6
    assert isinstance(vistos["still"]["image"], Image.Image)
    assert vistos["still"]["generator"] is None


def test_aposentar_deixa_um_so_unet_na_placa(monkeypatch) -> None:
    """still (2,1 GB) + SVD (9,3 GB) não deixam espaço para o decoder de 25 quadros."""
    for nome in ("_CANO_ANIM", "_CANO_COND", "_CANO_SVD", "_CANO_STILL"):
        monkeypatch.setattr(vi, nome, object())
    for nome in ("_CANO_ANIM_CHAVE", "_CANO_COND_CHAVE", "_CANO_STILL_CHAVE"):
        monkeypatch.setattr(vi, nome, ("x", 1))

    vi._aposentar("svd")
    assert vi._CANO_SVD is not None, "aposentou o cano da vez"
    assert vi._CANO_STILL is None and vi._CANO_ANIM is None and vi._CANO_COND is None

    monkeypatch.setattr(vi, "_CANO_SVD", object())
    monkeypatch.setattr(vi, "_CANO_STILL", object())
    vi._aposentar("still")
    assert vi._CANO_STILL is not None
    assert vi._CANO_SVD is None
