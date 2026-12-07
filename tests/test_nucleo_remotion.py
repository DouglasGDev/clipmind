"""
Teste de integração do CLI do núcleo (`scripts/render.ts`).

Ele existe porque o `--frame` do script chamava `renderMedia` com saída `.png` e
o Remotion recusava (h264 + aac exige mp4/mkv/mov): a opção estava na ajuda e
morria depois de empacotar. Só rodar o script de verdade pega isso — e de quebra
o teste mede os pixels do quadro e prova que a camada de fundo pinta.
"""

import os
import statistics
import subprocess
from pathlib import Path

import pytest

from conftest import RAIZ
from engine import pipeline as pl
from engine.editor_project import ProjectStore, add_text_clip, set_project_settings

NPM = "npm.cmd" if os.name == "nt" else "npm"

LARGURA, ALTURA = 1080, 1920

requires_nucleo = pytest.mark.skipif(
    not (RAIZ / "node_modules" / "@remotion" / "renderer").is_dir(),
    reason="núcleo Remotion não instalado (rode npm install)",
)


def _renderiza(project_json: Path, saida: Path, frame: int) -> Path:
    processo = subprocess.run(
        [NPM, "run", "render:project", "--", str(project_json), str(saida),
         "--frame", str(frame), "--format", "shorts"],
        cwd=str(RAIZ),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=900,
    )
    assert processo.returncode == 0, (processo.stdout + processo.stderr)[-2500:]
    assert saida.is_file(), f"o still não gravou {saida.name}"
    return saida


def _luminancias(png: Path) -> list[float]:
    """O quadro inteiro, decodificado pelo FFmpeg — sem dependência nova."""
    processo = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(png), "-pix_fmt", "rgb24", "-f", "rawvideo", "-"],
        capture_output=True,
        timeout=300,
    )
    assert processo.returncode == 0, processo.stderr.decode("utf-8", "replace")[-800:]
    dados = processo.stdout
    assert len(dados) == LARGURA * ALTURA * 3, (len(dados), LARGURA * ALTURA * 3)
    return [
        0.2126 * dados[i] + 0.7152 * dados[i + 1] + 0.0722 * dados[i + 2]
        for i in range(0, len(dados), 3)
    ]


def _projeto_titulado(loja: ProjectStore, tema: str) -> tuple[str, Path]:
    """Um Short do zero sem mídia: título na zona segura sobre a paleta pedida."""
    pid = loja.create("qc nucleo fundo", 1080, 1920, 30)["id"]
    with loja.edit(pid, "qc") as vivo:
        set_project_settings(vivo, background=tema)
        clipe = add_text_clip(
            vivo,
            track_id="t1",
            text="Você perde 2h por dia",
            start=0,
            duration=6,
            font_size=pl.FONTE_TITULO,
            color="white",
            position="personalizado",
            background=True,
        )
        clipe["text"]["x"] = pl.TITULO_X
        clipe["text"]["y"] = pl.TITULO_Y
    return pid, loja.project_dir(pid) / "project.json"


@requires_nucleo
def test_frame_unico_png_existe_e_o_fundo_nao_e_preto(tmp_path):
    loja = ProjectStore(root=tmp_path / "projects")
    tema = pl.ep.templates_de_fundo()[0]
    _, pj = _projeto_titulado(loja, tema)

    luminancias = _luminancias(_renderiza(pj, tmp_path / "com-fundo.png", 45))
    media = statistics.fmean(luminancias)
    # O quadro medido do aurora dá ~29; sem a camada, o mesmo projeto dá ~3,5.
    assert media > 12, f"o fundo deveria sair do preto; média medida = {media:.1f}"
    assert max(luminancias) == pytest.approx(255, abs=1), "o título branco tem de continuar branco"
    # gradiente + manchas + vinheta: um fundo chapado seria um template quebrado
    assert statistics.pstdev(luminancias) > 8


@requires_nucleo
def test_a_camada_e_o_que_muda_o_quadro(tmp_path):
    """Prova diferencial: mesmo projeto, com e sem `settings.background`."""
    loja = ProjectStore(root=tmp_path / "projects")
    tema = pl.ep.templates_de_fundo()[0]
    pid, pj = _projeto_titulado(loja, tema)

    com = _luminancias(_renderiza(pj, tmp_path / "a.png", 45))
    with loja.edit(pid, "sem fundo") as vivo:
        set_project_settings(vivo, background="none")
    assert "background" not in loja.get(pid)["settings"]
    sem = _luminancias(_renderiza(pj, tmp_path / "b.png", 45))

    assert statistics.fmean(sem) < 8
    assert statistics.fmean(com) - statistics.fmean(sem) > 8
    # o branco do título não depende do fundo para existir
    assert max(sem) == pytest.approx(255, abs=1)
