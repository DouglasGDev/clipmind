"""
Gera o fixture do Studio e dos testes: um projeto Shorts real, medido pelo
próprio motor (ffprobe de verdade, sem número inventado).

Os caminhos de mídia saem relativos à raiz do repo para o fixture continuar
lendo em qualquer máquina; quem renderiza converte com o root local.

    python scripts/gerar_fixture.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))

from engine import editor_project as ep  # noqa: E402

def relativo(caminho: str) -> str:
    try:
        return Path(caminho).resolve().relative_to(RAIZ).as_posix()
    except ValueError:
        return Path(caminho).resolve().as_posix()


def principal() -> int:
    midia = RAIZ / "test_videos"
    video = midia / "timeline_teste.mp4"
    pip = midia / "clipe_a.mp4"
    trilha = midia / "musica.mp3"
    legenda = midia / "legenda.srt"

    faltando = [str(p) for p in (video, pip, trilha, legenda) if not p.is_file()]
    if faltando:
        print("Mídia de teste ausente:", *faltando, sep="\n  ")
        return 1

    projeto = ep.new_project("Demo Short 9x16", 1080, 1920, 30)

    base = ep.add_clip(projeto, "v1", str(video), start=0, in_point=0, out_point=6)
    base["fade_in"] = 0.4

    sobre = ep.add_clip(projeto, "v2", str(pip), start=1.0, in_point=0, out_point=2.5)
    sobre["transform"] = {"x": 300, "y": -560, "scale": 0.42, "rotation": -4, "opacity": 0.95}
    sobre["volume"] = 0.0
    sobre["fade_in"] = 0.3
    sobre["fade_out"] = 0.3

    ep.add_text_clip(
        projeto,
        "t1",
        "ClipMind + Remotion",
        start=0.2,
        duration=2.6,
        font_size=92,
        color="white",
        position="topo",
        background=True,
    )
    ep.add_text_clip(
        projeto,
        "t1",
        "o motor de mídia é o legado,\na composição é React",
        start=3.0,
        duration=2.8,
        font_size=64,
        color="#FFD700",
        position="personalizado",
        background=False,
    )

    ep.add_subtitle_clip(
        projeto,
        "s1",
        str(legenda),
        start=0,
        font_size=58,
        color="white",
        margin_v=300,
        position="inferior",
    )

    trilha_clipe = ep.add_clip(projeto, "a1", str(trilha), start=0, in_point=0, out_point=6)
    trilha_clipe["volume"] = 0.3
    trilha_clipe["fade_in"] = 0.5
    trilha_clipe["fade_out"] = 1.0

    for info in projeto["media"].values():
        info["path"] = relativo(info["path"])
    for faixa in projeto["tracks"]:
        for clipe in faixa["clips"]:
            if clipe.get("source"):
                clipe["source"] = relativo(clipe["source"])
    projeto["media"] = {relativo(c): i for c, i in projeto["media"].items()}
    projeto["id"] = "p_demo_short"
    projeto["created_at"] = projeto["updated_at"] = "2026-12-03T00:00:00+00:00"
    projeto.pop("recent_operations", None)

    destino = RAIZ / "src" / "fixtures" / "demoShort.json"
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(
        json.dumps(projeto, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    dur = ep.project_duration(projeto)
    print(f"{destino.relative_to(RAIZ)}: {dur:.2f} s, {len(projeto['tracks'])} faixas, "
          f"{sum(len(t['clips']) for t in projeto['tracks'])} clipes")
    return 0


if __name__ == "__main__":
    raise SystemExit(principal())
