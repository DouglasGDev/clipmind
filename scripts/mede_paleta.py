"""Distância de paleta entre clipes finais: 0 = igual, 1 = sem nada em comum.

A régua morena em `engine/qualidade_visual.py` (é ela que gateia o pipeline); este CLI
só imprime a matriz de pares e a deriva interna, que a etapa de controle não precisa.
"""
import subprocess
import sys
import tempfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))

from engine.qualidade_visual import distancia, histograma  # noqa: E402


def quadros(clipe: Path, pasta: Path, n: int = 4) -> list[Path]:
    dur = float(subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of",
         "default=nw=1:nk=1", str(clipe)],
        capture_output=True, text=True, check=True).stdout.strip())
    achados = []
    for i in range(n):
        t = dur * (i + 0.5) / n
        saida = pasta / f"{clipe.stem}_{i}.png"
        subprocess.run(
            ["ffmpeg", "-v", "error", "-ss", f"{t:.3f}", "-i", str(clipe),
             "-frames:v", "1", str(saida)], check=True)
        achados.append(saida)
    return achados


def quadros_de_pasta(pasta: Path, n: int = 4) -> list[Path]:
    todos = sorted(pasta.glob("*.png"))
    if not todos:
        return []
    return [todos[int(i * (len(todos) - 1) / (n - 1))] for i in range(n)] if n > 1 else todos[:1]


def main(alvos: list[str]) -> None:
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        hist = {}
        for nome in alvos:
            alvo = Path(nome)
            qs = (quadros_de_pasta(alvo) if alvo.is_dir()
                  else quadros(alvo, tmp, n=4))
            if not qs:
                print(f"{alvo.name}: nenhum PNG na pasta", flush=True)
                continue
            hs = [histograma(q) for q in qs]
            hist[alvo.name] = hs
            print(f"{alvo.name}: deriva interna {max(distancia(x, hs[0]) for x in hs):.3f}",
                  flush=True)
        nomes = list(hist)
        for i, a in enumerate(nomes):
            for b in nomes[i + 1:]:
                pares = [distancia(x, y) for x in hist[a] for y in hist[b]]
                print(f"{a} x {b}: média {sum(pares) / len(pares):.3f}, "
                      f"pior {max(pares):.3f}", flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
