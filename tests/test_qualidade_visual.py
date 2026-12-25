"""Gates do controle visual: quadro congelado e paleta que derrete não passam."""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from engine import qualidade_visual as qv


def _seq(pasta: Path, n: int = 16, modo: str = "anda") -> Path:
    """`anda`: barra que sobe sem mudar a paleta. `para`: mesmo quadro 16 vezes.
    `derrete`: matiz que roda quadro a quadro."""
    pasta.mkdir(parents=True, exist_ok=True)
    for i in range(1, n + 1):
        if modo == "anda":
            im = Image.new("RGB", (160, 224), (24, 48, 96))
            ImageDraw.Draw(im).rectangle([0, i * 12, 160, i * 12 + 18], fill=(226, 120, 40))
        elif modo == "para":
            im = Image.new("RGB", (160, 224), (24, 48, 96))
        else:
            im = Image.new("RGB", (160, 224), (20 * i % 255, 120, max(0, 200 - 10 * i)))
        im.save(pasta / f"{i:04d}.png")
    return pasta


def _estatica(pasta: Path, n: int = 16, semente: int = 7) -> Path:
    """Grão colorido sem cena: o que a amplitude de movimento escalada alto entrega."""
    import random

    pasta.mkdir(parents=True, exist_ok=True)
    for i in range(1, n + 1):
        pixels = random.Random(semente + i).randbytes(160 * 224 * 3)
        Image.frombytes("RGB", (160, 224), pixels).save(pasta / f"{i:04d}.png")
    return pasta


def test_a_estatica_e_recusada_pelo_teto_mesmo_com_a_paleta_estavel(tmp_path: Path) -> None:
    """
    O buraco que o K_2_0 abriu: grão sem cena tem paleta estatisticamente igual quadro a
    quadro, então a `deriva` fica baixa e aprovaria o lixo. Só o teto de movimento pega.
    """
    r = qv.medir([_estatica(tmp_path / "c4")])
    c = r["cenas"][0]
    assert c["movimento"] > qv.MOVIMENTO_TETO
    assert c["deriva"] < qv.DERIVA_MAXIMA, "sem paleta estável o teste não prova o buraco"
    assert not r["aprovado"]
    assert "c4" in r["avisos"][0] and "trocando de imagem" in r["avisos"][0]


def test_sem_teto_o_movimento_alto_nao_reprova(tmp_path: Path) -> None:
    """Os planos do vídeo por IA são medidos sem o teto, calibrado em outro gerador."""
    r = qv.medir([_estatica(tmp_path / "c4")], teto=None)
    assert r["cenas"][0]["movimento"] > qv.MOVIMENTO_TETO
    assert r["aprovado"], r["avisos"]


def test_o_teto_de_movimento_fica_entre_o_legitimo_e_a_estatica() -> None:
    """
    Os dois lados foram medidos em arquivo, na porta de entrega (4 cortes do MP4): o maior
    clipe legítimo deu 22,10 (`visual_02.mp4` de p_fe370c774e) e o run de escala 2.0, que é
    grão colorido sem cena, deu 73,27. Nos quadros crus o mesmo teto separa 20,41 de 100,31.
    A fração de pixels que mudam não separa nada: 63,3% no legítimo contra 60,8% na estática.
    """
    assert qv.MOVIMENTO_TETO > 22.10
    assert qv.MOVIMENTO_TETO < 73.27


def test_a_cena_que_se_mexe_sem_mudar_a_paleta_passa(tmp_path: Path) -> None:
    r = qv.medir([_seq(tmp_path / "c1")])
    c = r["cenas"][0]
    assert (c["movimento"], c["deriva"]) == (pytest.approx(16.46, abs=0.5), 0.0)
    assert r["aprovado"] and r["avisos"] == []


def test_quadro_congelado_e_recusado_pelo_nome_da_cena(tmp_path: Path) -> None:
    """É a régua que pega a porta errada: foto parada vendida como vídeo."""
    r = qv.medir([_seq(tmp_path / "c2", modo="para")])
    assert r["cenas"][0]["movimento"] == 0.0
    assert not r["aprovado"]
    assert "quadro congelado" in r["avisos"][0]
    assert "c2" in r["avisos"][0]


def test_paleta_que_derreta_aponta_o_contra_plano_como_saida(tmp_path: Path) -> None:
    r = qv.medir([_seq(tmp_path / "c3", modo="derrete")])
    assert r["cenas"][0]["deriva"] > qv.DERIVA_MAXIMA
    assert not r["aprovado"]
    assert "contra-plano" in r["avisos"][0]
    assert "UM personagem" in r["avisos"][0]


def test_duas_cenas_de_um_mesmo_desenho_sao_um_par_sem_peso_de_veredito(tmp_path) -> None:
    """O `padrao` sai informado e não gateia: o pior caso conhecido ficou MAIS
    parecido entre cenas que o caso bom, então aprovar por aí aprovaria a deformação."""
    a = _seq(tmp_path / "a")
    b = _seq(tmp_path / "b", n=12)
    r = qv.medir([a, b])
    assert [p["par"] for p in r["padrao"]["pares"]] == ["a x b"]
    assert r["padrao"]["media"] == pytest.approx(r["padrao"]["pior"], abs=0.3)
    assert "não gateia" in r["padrao"]["observacao"]
    assert r["mediana_movimento"] > qv.MOVIMENTO_PISO


def test_o_corte_vem_do_mp4_entregue_e_nao_da_pasta_de_quadros(tmp_path: Path) -> None:
    quadros, clipe = _seq(tmp_path / "quadros"), tmp_path / "c.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-framerate", "8", "-i", str(quadros / "%04d.png"),
         "-c:v", "libx264", "-pix_fmt", "yuv420p", str(clipe)],
        check=True,
    )
    r = qv.medir([clipe])
    assert r["cenas"][0]["amostras"] == qv.AMOSTRAS_PADRAO
    assert r["cenas"][0]["movimento"] > qv.MOVIMENTO_PISO
    assert r["aprovado"], r["avisos"]


def test_o_teto_fica_entre_as_duas_pontas_medidas_no_clipe_entregue(tmp_path) -> None:
    """
    O número separa os dois casos porque veio deles, medidos na mesma porta (4 cortes
    do MP4): o run de contra-plano foi de 0,103 a 0,219; o Short com dois sujeitos por
    quadro, de 0,279 a 0,309. Se o teto cair para fora dessa faixa, o gate reprova a
    receita padrão ou aprova a deformação.
    """
    assert qv.DERIVA_MAXIMA > 0.219
    assert qv.DERIVA_MAXIMA < 0.279
    # nos quadros crus a direção é a mesma: 0,132 (um sujeito) contra 0,177 (dois)
    assert qv.AMOSTRAS_PADRAO == 4


def test_sem_clipe_nao_inventa_relatorio(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="Não há clipes"):
        qv.medir([])
    with pytest.raises(FileNotFoundError, match="Não achei o clipe"):
        qv.medir([tmp_path / "sumiu.mp4"])


def test_o_resumo_e_a_linha_que_o_criador_le(tmp_path: Path) -> None:
    bom = qv.resumo(qv.medir([_seq(tmp_path / "c1")]))
    ruim = qv.resumo(qv.medir([_seq(tmp_path / "c2", modo="para")]))
    assert bom.startswith("controle visual segurou: c1 mov ")
    assert "deriva 0.000" in bom
    assert "controle visual QUEBROU" in ruim
