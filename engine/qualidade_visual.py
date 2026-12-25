"""
Controle do visual: as réguas que separam "animação que segura" de "quadro parado",
"quadro derretendo" e "quadro que virou estática".

Três perguntas, cada uma com um número:

- `movimento` — o quadro muda do anterior? Sem isso a cena é foto parada, não
  animação, e é a régua que pega a porta errada (`imagem` vendida como `video`);
- `movimento` acima do teto — mudar demais também é defeito. Com a amplitude de
  movimento escalada alto demais o modelo entrega grão colorido sem cena, e a paleta
  *continua* parecida entre quadros: a `deriva` fica baixa e aprovaria o lixo. É por
  isso que o teto existe ao lado do piso;
- `deriva` — a paleta da cena se mantém do primeiro ao último quadro? É a régua que
  pega o derretimento. No clipe entregue, o run de contra-plano (UM sujeito por cena)
  mediu 0,103 / 0,142 / 0,218 / 0,219 e o Short que o criador rejeitou (DOIS sujeitos
  no mesmo quadro) mediu 0,279 / 0,309 / 0,279 — os 4 cortes de 2026-12-23 que fixam o
  teto abaixo. Nos 16 quadros crus, antes da montagem, a mesma diferença aparece menor
  e na mesma direção: 0,132 contra 0,177.

O que esta etapa **não** sabe: distância de paleta *entre* cenas não denuncia
deformação. O vídeo deformado mediu 0,401 / 0,460 / 0,490 entre pares e o run de
quadros bons com âncora mediu 0,501 / 0,524 / 0,435 — o pior caso é o mais parecido
entre si, porque quando o modelo desiste dos personagens ele entrega figuras
genéricas parecidas. O valor sai no relatório como informação, não como veredito.

As amostras vêm do clipe entregue, não dos PNGs intermediários: `gerar_video` apaga a
pasta de quadros depois de montar, e o que o criador assiste é o MP4. O teto abaixo é
calibrado na porta do clipe entregue, então as referências comparáveis são os números
de 4 cortes do MP4, não os dos quadros crus.
"""
from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path
from typing import Sequence

from PIL import Image, ImageChops, ImageStat

# Quatro cortes por clipe: é a granularidade com que as duas medidas acima foram
# tomadas, e a `deriva` cresce com o número de amostras (as mesmas cenas do Short
# deformado dão 0,279/0,309/0,279 com 4 e 0,381/0,458/0,479 com 8). Mudar aqui é
# recalibrar `DERIVA_MAXIMA` contra arquivos medidos, não ajustar o teto.
AMOSTRAS_PADRAO = 4

# Política do produto, não lei da física, e calibrada no clipe entregue (a porta que
# esta função mede): as quatro cenas do run de contra-plano de 2026-12-23 deram 0,103 /
# 0,142 / 0,218 / 0,219 e as três cenas do Short deformado (dois sujeitos por quadro)
# deram 0,279 / 0,309 / 0,279. O teto fica entre as duas pontas medidas. Mover
# `AMOSTRAS_PADRAO` obriga a remedir os dois lados antes de mexer aqui.
DERIVA_MAXIMA = 0.25
# Abaixo de meio nível de cinza por quadro não há movimento visível: é o quadro
# congelado, que é o defeito que a flag `--visual video` promete não entregar.
MOVIMENTO_PISO = 0.5
# Acima de quarenta níveis de cinza por amostra a cena não está se mexendo, está
# trocando de imagem: é a estática que uma amplitude de movimento mal calibrada entrega.
# Medido em 2026-12-23 nas duas portas com o mesmo número — no clipe entregue, o maior
# valor legítimo foi 22,10 (`visual_02.mp4` de p_fe370c774e) contra 73,27 do run de
# escala 2.0, que visualmente é grão colorido sem cena; nos quadros crus, 20,41 (8 passos,
# um sujeito) contra 100,31 do mesmo run. A fração de pixels que mudam NÃO separa os
# casos: o clipe legítimo teve 63,3% e a estática 60,8%.
MOVIMENTO_TETO = 40.0


def _exec(cmd: list[str]) -> str:
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        detalhe = (r.stderr or "").strip().splitlines()
        raise RuntimeError(
            f"O FFmpeg não mediu o clipe: {detalhe[-1] if detalhe else f'rc={r.returncode}'}"
        )
    return r.stdout


def _cestos(hist: list[int], n: int) -> list[float]:
    """Agrega 0..255 em `n` cestos contíguos e normaliza. Fatiar a lista jogaria a
    maior parte da faixa de matiz fora — foi o erro da versão anterior desta régua."""
    k = len(hist) // n
    ag = [sum(hist[i * k:(i + 1) * k]) for i in range(n)]
    total = sum(ag) or 1
    return [x / total for x in ag]


def histograma(png: Path | str) -> list[float]:
    im = Image.open(str(png)).convert("HSV")
    h, s, v = im.split()
    vtr = (_cestos(h.histogram(), 32) + _cestos(s.histogram(), 16)
           + _cestos(v.histogram(), 16))
    # Cada canal normaliza sozinho, então o vetor concatenado soma 3: sem dividir pelo
    # total a interseção passa de 1 e a "distância" sai negativa.
    total = sum(vtr) or 1
    return [x / total for x in vtr]


def distancia(a: list[float], b: list[float]) -> float:
    return 1.0 - sum(min(x, y) for x, y in zip(a, b))


def _duracao(clipe: Path) -> float:
    saida = _exec([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=nw=1:nk=1", str(clipe),
    ]).strip()
    try:
        return float(saida)
    except ValueError:
        raise RuntimeError(f"O ffprobe não devolveu a duração de {str(clipe)!r}.") from None


def amostras(alvo: Path | str, tmp: Path, n: int = AMOSTRAS_PADRAO) -> list[Path]:
    """
    Os PNGs que representam o clipe: a pasta do modelo, ou `n` cortes do MP4.

    No clipe as amostras caem no centro de cada fatia do tempo — o ciclo ida-e-volta
    tem metade quieta, e amostrar só o começo diria que não há animação onde há.
    """
    alvo = Path(alvo)
    if alvo.is_dir():
        todos = sorted(alvo.glob("*.png"))
        if n <= 1:
            return todos[:1]
        return [todos[int(i * (len(todos) - 1) / (n - 1))] for i in range(n)]
    dur = _duracao(alvo)
    achados: list[Path] = []
    for i in range(n):
        t = dur * (i + 0.5) / n
        saida = tmp / f"{alvo.stem}_{i:03d}.png"
        _exec(["ffmpeg", "-y", "-v", "error", "-ss", f"{t:.3f}", "-i", str(alvo),
               "-frames:v", "1", str(saida)])
        if saida.is_file():
            achados.append(saida)
    return achados


def _movimento(qs: Sequence[Path]) -> list[float]:
    """|Δluma| médio entre vizinhos, em 0-255, um valor por par de quadros."""
    v = [Image.open(str(q)).convert("L") for q in qs]
    return [float(ImageStat.Stat(ImageChops.difference(a, b)).mean[0])
            for a, b in zip(v, v[1:])]


def medir(
    clipes: Sequence[Path | str],
    amostras_por_clipe: int = AMOSTRAS_PADRAO,
) -> dict:
    """
    Números por clipe + o veredito. Nada estimado: sem FFmpeg ou sem quadro, falha.

    `cenas` traz `movimento` (|Δluma| médio entre quadros vizinhos, 0-255) e `deriva`
    (distância de paleta do primeiro quadro ao pior dos demais). `padrao` é informativo.
    `aprovado` cai para False quando uma cena congela (abaixo de `MOVIMENTO_PISO`),
    quando ela troca de imagem entre amostras (acima de `MOVIMENTO_TETO`) ou quando a
    deriva passa de `DERIVA_MAXIMA`.
    """
    alvos = [Path(c) for c in clipes]
    if not alvos:
        raise ValueError("Não há clipes para medir.")
    faltando = [str(c) for c in alvos if not c.exists()]
    if faltando:
        raise FileNotFoundError(f"Não achei o clipe {faltando[0]!r} para medir.")

    cenas: list[dict] = []
    histo: list[list[list[float]]] = []
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        for alvo in alvos:
            qs = amostras(alvo, tmp, amostras_por_clipe)
            if len(qs) < 2:
                raise RuntimeError(
                    f"{alvo.name} rendeu {len(qs)} quadro(s) de amostra; a régua precisa de 2."
                )
            deltas = _movimento(qs)
            hs = [histograma(q) for q in qs]
            cenas.append({
                "nome": alvo.name,
                "amostras": len(qs),
                "movimento": round(sum(deltas) / len(deltas), 2),
                "pior_delta": round(max(deltas), 2),
                "melhor_delta": round(min(deltas), 2),
                "deriva": round(max(distancia(x, hs[0]) for x in hs), 3),
            })
            histo.append(hs)

    pares = []
    for i in range(len(histo)):
        for j in range(i + 1, len(histo)):
            vals = [distancia(x, y) for x in histo[i] for y in histo[j]]
            pares.append({
                "par": f"{alvos[i].name} x {alvos[j].name}",
                "media": round(sum(vals) / len(vals), 3),
                "pior": round(max(vals), 3),
            })

    avisos: list[str] = []
    for c in cenas:
        if c["movimento"] < MOVIMENTO_PISO:
            avisos.append(
                f"{c['nome']}: movimento {c['movimento']}/255 é quadro congelado — "
                "não é a animação que a flag `--visual video` entrega."
            )
        if c["movimento"] > MOVIMENTO_TETO:
            avisos.append(
                f"{c['nome']}: movimento {c['movimento']}/255 por amostra passou o teto "
                f"{MOVIMENTO_TETO}. Isso não é animação rápida, é a cena trocando de "
                "imagem entre amostras — o maior movimento legítimo medido no clipe "
                "entregue foi 22,10. Baixe a escala de movimento (ESCALA_MOVIMENTO) ou "
                "refaça a cena; se a intenção era um corte seco, ele pertence à timeline, "
                "não ao modelo."
            )
        if c["deriva"] > DERIVA_MAXIMA:
            avisos.append(
                f"{c['nome']}: a paleta derivou {c['deriva']} dentro da cena, acima do teto "
                f"{DERIVA_MAXIMA}. No run de contra-plano (um sujeito por quadro) a maior "
                "deriva medida no clipe entregue foi 0,219; com dois sujeitos no mesmo "
                "quadro foi 0,279 a 0,309. Refaça a cena em contra-plano: UM personagem "
                "por linha `Visual:`."
            )
    mediana = sorted(c["movimento"] for c in cenas)[len(cenas) // 2]
    return {
        "cenas": cenas,
        "mediana_movimento": mediana,
        "padrao": {
            "media": round(sum(p["media"] for p in pares) / len(pares), 3) if pares else None,
            "pior": max((p["pior"] for p in pares), default=None),
            "pares": pares,
            "observacao": "informativo: o pior caso conhecido (dois sujeitos por quadro) "
                          "ficou MAIS parecido entre cenas que o caso bom — não gateia.",
        },
        "avisos": avisos,
        "aprovado": not avisos,
    }


def resumo(relatorio: dict) -> str:
    """A linha que o criador lê no progresso: números, na ordem das cenas."""
    cenas = " | ".join(
        f"c{i} mov {c['movimento']:.1f} deriva {c['deriva']:.3f}"
        for i, c in enumerate(relatorio["cenas"], 1)
    )
    estado = "segurou" if relatorio["aprovado"] else "QUEBROU"
    return f"controle visual {estado}: {cenas}"
