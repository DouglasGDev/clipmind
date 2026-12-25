"""Gates da porta leve de visual: push-in medido no clipe, recusa sem imagem e sem GPU."""
from __future__ import annotations

import math
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from engine import visual_ia as vi
from engine.visual_ia import VisualError, animar_imagem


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


# Durações medidas de três narrações Piper reais num run que o motor recusou. A conta
# vai escrita aqui, não importada do motor: se o helper arredondar para baixo, o gate
# tem que ficar vermelho junto.
FALAS_RECUSADAS = [4.945850, 4.388571, 3.320454, 6.7, 12.34]


@pytest.mark.parametrize("segundos", FALAS_RECUSADAS)
def test_o_push_in_cobre_a_fala_medida_do_pipeline(tmp_path, segundos: float) -> None:
    """Arredondar para baixo encurta o clipe e o motor recusa o `out_point`."""
    png = _imagem_sintetica(tmp_path / "c.png")
    campos = _mede(animar_imagem(png, tmp_path / "foto.mp4", segundos))
    assert int(campos["nb_read_frames"]) == math.ceil(segundos * 30 - 1e-6)
    assert float(campos["duration"]) >= segundos


def test_animar_imagem_tambem_cobre_a_fala_que_nao_cabe_em_quadros_inteiros(tmp_path) -> None:
    png = _imagem_sintetica(tmp_path / "cena.png")
    clipe = animar_imagem(png, tmp_path / "cena.mp4", 4.91)
    assert _mede(clipe)["nb_read_frames"] == "148"


def test_gerar_imagem_recusa_sem_a_gpu(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(vi, "dispositivo_gpu", lambda: None)
    with pytest.raises(VisualError, match="torch-directml"):
        vi.gerar_imagem("a fox", tmp_path / "cena.png")


def test_a_pilha_rocm_prefere_cuda_e_o_banco_fica_fora_do_repo(monkeypatch, tmp_path) -> None:
    """`torch.version.hip` existe no build ROCm e `torch.cuda` é a API ali."""
    falso = SimpleNamespace(
        version=SimpleNamespace(hip="6.4.0"),
        cuda=SimpleNamespace(is_available=lambda: True),
    )
    monkeypatch.setitem(sys.modules, "torch", falso)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.delenv("MIOPEN_USER_DB_PATH", raising=False)
    assert vi.dispositivo_gpu() == "cuda"
    assert Path(os.environ["MIOPEN_USER_DB_PATH"]) == tmp_path / "miopen-clipmind"


def test_a_flag_da_atencao_fundida_acende_de_dentro_do_motor(monkeypatch) -> None:
    """
    Lida na hora do despacho, não no import: medida em 0,20 s e 0,08 GB contra 50,00 GB e
    OOM sem ela, então o engine pode acender sozinha em vez de exigir lancador.
    """
    monkeypatch.delenv("TORCH_ROCM_AOTRITON_ENABLE_EXPERIMENTAL", raising=False)
    vi._preparar_rocm()
    assert os.environ["TORCH_ROCM_AOTRITON_ENABLE_EXPERIMENTAL"] == "1"
