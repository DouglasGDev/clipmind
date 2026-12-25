"""Quanto cada quadro difere do anterior: a régua de "tem animação de fato".

Aceita pasta de PNG (os quadros crus do modelo) e MP4 entregue (o que o olho vê no
Short, já com o ciclo ida-e-volta e o `setpts` por cima).
"""
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image


def _pngs_do_mp4(clipe: Path, tmp: Path, n: int, dur: float) -> list[Path]:
    """`n` amostras ao longo do clipe inteiro: o ciclo ida-e-volta tem metade quieta,
    e uma prévia só do começo diria que não há animação onde há."""
    achados = []
    for i in range(n):
        t = min(dur * i / max(1, n - 1), max(0.0, dur - 0.05))
        saida = tmp / f"{clipe.stem}_{i:03d}.png"
        subprocess.run(
            ["ffmpeg", "-v", "error", "-ss", f"{t:.3f}", "-i", str(clipe),
             "-frames:v", "1", str(saida)],
            check=True,
        )
        if saida.is_file():
            achados.append(saida)
    return achados


def _sequencia(alvo: Path, tmp: Path) -> list[Path]:
    if alvo.is_dir():
        return sorted(alvo.glob("*.png"))
    dur = float(subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of",
         "default=nw=1:nk=1", str(alvo)],
        capture_output=True, text=True, check=True).stdout.strip())
    return _pngs_do_mp4(alvo, tmp, 16, dur)


def main(alvos: list[str]) -> None:
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        for nome in alvos:
            alvo = Path(nome)
            arquivos = _sequencia(alvo, tmp)
            if len(arquivos) < 2:
                print(f"{alvo.name}: quadros insuficientes ({len(arquivos)})", flush=True)
                continue
            v = [np.asarray(Image.open(f).convert("L"), dtype=np.int16) for f in arquivos]
            delta = [float(np.abs(b - a).mean()) for a, b in zip(v, v[1:])]
            print(
                f"{alvo.name}: delta médio {sum(delta) / len(delta):.2f}/255 em "
                f"{len(delta)} pares, pior {max(delta):.2f}, melhor {min(delta):.2f}",
                flush=True,
            )


if __name__ == "__main__":
    main(sys.argv[1:])
