"""
O som do lugar: barulho leve do ambiente, música num rádio em cena e o som das ações.

Os três saem do Stable Audio 3 (small), no mesmo ComfyUI do vídeo, e são misturados no
áudio do clipe de cada cena: a voz continua na faixa dela e, no editor, o volume do clipe
de vídeo é o volume do ambiente.

Ambiente e rádio são do cenário e ficam em `series/<id>/som/`, para o mesmo lugar soar
igual em todo episódio. Um arquivo posto à mão ali com o nome `<cenario>_ambiente` ou
`<cenario>_radio` (wav, mp3, flac, m4a, ogg) vale no lugar do gerado.
"""
from __future__ import annotations

import hashlib
import re
import subprocess
from pathlib import Path
from typing import Callable, Optional

from engine import comfy
from engine import comfy_grafos as grafos

SEGUNDOS_AMBIENTE = 30.0
SEGUNDOS_MUSICA = 60.0
# o modelo encerra a peça em fade; o que repete em volta perde esse final
SOBRA = {"ambiente": 2.0, "radio": 6.0}
# volume de cada camada (LUFS), bem abaixo da voz, que fica perto de -16
NIVEL = {"ambiente": -44.0, "radio": -35.0, "efeito": -29.0}
GANHO_MAXIMO = 24.0  # dB: um efeito quase mudo não vira chiado
# o alto-falante pequeno de um rádio antigo: sem graves nem agudos
FILTRO_RADIO = "highpass=f=220,lowpass=f=4200"
EXTENSOES = (".wav", ".mp3", ".flac", ".m4a", ".ogg")


class SomError(RuntimeError):
    """Falha ao misturar o som de uma cena."""


def disponivel() -> bool:
    """Os três arquivos do Stable Audio 3 estão onde o ComfyUI procura."""
    return (
        comfy.tem_modelo("CheckpointLoaderSimple", "ckpt_name", grafos.SOM_EFEITOS)
        and comfy.tem_modelo("CheckpointLoaderSimple", "ckpt_name", grafos.SOM_MUSICA)
        and comfy.tem_modelo("CLIPLoader", "clip_name", grafos.SOM_TEXTO)
    )


def gerar(
    pedido: str, segundos: float, destino: Path, *, musica: bool = False,
    semente: int = 0, cache: Optional[Path] = None,
) -> Path:
    grafo = grafos.grafo_som(
        pedido, segundos=segundos, semente=semente,
        modelo=grafos.SOM_MUSICA if musica else grafos.SOM_EFEITOS,
    )
    return comfy.rodar(grafo, destino, cache=cache)


def _aparar(bruto: Path, destino: Path, segundos: float) -> Path:
    """Fica com o começo, com um fade curtinho nas pontas para a emenda não estalar."""
    feito = subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", str(bruto), "-t", f"{segundos:.3f}", "-af",
         f"afade=t=in:d=0.05,afade=t=out:st={segundos - 0.1:.3f}:d=0.1", str(destino)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300,
    )
    if feito.returncode != 0 or not destino.is_file():
        raise SomError(f"Não consegui aparar {bruto.name}: {feito.stderr[-300:]}")
    bruto.unlink()
    return destino


def _do_lugar(
    pasta: Path, nome: str, pedido: str, segundos: float, sobra: float, *, musica: bool,
    semente: int, cache: Optional[Path], avisar: Callable[[str], None],
) -> Path:
    """O som guardado de um cenário: o posto à mão ganha; mudou o pedido, gera outro."""
    for extensao in EXTENSOES:
        meu = pasta / f"{nome}{extensao}"
        if meu.is_file():
            return meu
    marca = hashlib.sha256(pedido.encode("utf-8")).hexdigest()[:8]
    destino = pasta / f"{nome}_{marca}.flac"
    if not destino.is_file():
        avisar(f"som: {'rádio' if musica else 'ambiente'} de {nome.rsplit('_', 1)[0]}")
        bruto = destino.with_name(f"bruto_{destino.name}")
        gerar(pedido, segundos, bruto, musica=musica, semente=semente, cache=cache)
        _aparar(bruto, destino, segundos - sobra)
    return destino


def preparar(
    lugares: list[dict], efeitos: list[tuple[str, float]], pasta_serie: Path,
    pasta_efeitos: Path, semente: int, cache: Optional[Path] = None,
    avisar: Callable[[str], None] = lambda _t: None,
) -> tuple[dict[str, dict], list[Optional[Path]]]:
    """
    Gera o que falta. `lugares` são `{"nome", "ambiente", "radio"}` (pedidos em inglês) e
    `efeitos` é um `(pedido, segundos)` por cena, com pedido vazio quando não há o que ouvir.
    """
    prontos: dict[str, dict] = {}
    for lugar in lugares:
        nome = lugar["nome"]
        chave = int(hashlib.sha256(nome.encode("utf-8")).hexdigest()[:8], 16)
        prontos[nome] = {
            tipo: _do_lugar(
                pasta_serie, f"{nome}_{tipo}", lugar[tipo], segundos, SOBRA[tipo],
                musica=tipo == "radio", semente=chave, cache=cache, avisar=avisar,
            ) if lugar.get(tipo) else None
            for tipo, segundos in (("ambiente", SEGUNDOS_AMBIENTE), ("radio", SEGUNDOS_MUSICA))
        }
    das_cenas: list[Optional[Path]] = []
    for i, (pedido, segundos) in enumerate(efeitos, 1):
        if not pedido:
            das_cenas.append(None)
            continue
        comfy.conferir_cancelamento()
        avisar(f"som: ações da cena {i}")
        das_cenas.append(gerar(
            pedido, round(min(max(segundos, 2.0), SEGUNDOS_AMBIENTE), 2),
            pasta_efeitos / f"efeito_{i:02d}.flac", semente=semente + i, cache=cache,
        ))
    return prontos, das_cenas


def volume_medio(arquivo: Path) -> float:
    """Loudness integrado em LUFS; silêncio devolve -70."""
    saida = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostats", "-i", str(arquivo), "-vn", "-af", "ebur128",
         "-f", "null", "-"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    ).stderr
    achados = re.findall(r"I:\s*(-?\d+(?:\.\d+)?) LUFS", saida)
    return float(achados[-1]) if achados else -70.0


def _ganho(arquivo: Path, camada: str) -> float:
    return round(min(NIVEL[camada] - volume_medio(arquivo), GANHO_MAXIMO), 1)


def misturar(
    video: Path, destino: Path, *, inicio: float, duracao: float,
    ambiente: Optional[Path] = None, radio: Optional[Path] = None,
    efeito: Optional[Path] = None, falas: Optional[list[dict]] = None,
) -> Path:
    """
    Põe o som no clipe da cena. `inicio` é onde a cena começa no episódio: o ambiente e o
    rádio seguem dali, sem recomeçar a cada corte. `falas` (`audio` e `inicio` na cena)
    abaixam o rádio enquanto alguém fala.
    """
    entradas: list[str] = ["-i", str(video)]
    filtros: list[str] = []
    camadas: list[str] = []
    comum = "aformat=sample_rates=48000:channel_layouts=stereo"
    indice = 1

    def em_volta(arquivo: Path, camada: str, extra: str = "") -> str:
        nonlocal indice
        entradas.extend(["-stream_loop", "-1", "-i", str(arquivo)])
        rotulo = f"[{camada}]"
        filtros.append(
            f"[{indice}:a]{comum},atrim=start={inicio:.3f}:duration={duracao:.3f},"
            f"asetpts=PTS-STARTPTS,{extra}volume={_ganho(arquivo, camada)}dB{rotulo}"
        )
        indice += 1
        return rotulo

    if ambiente:
        camadas.append(em_volta(ambiente, "ambiente"))
    if radio:
        musica = em_volta(radio, "radio", f"{FILTRO_RADIO},")
        vozes = [f for f in falas or [] if Path(f["audio"]).is_file()]
        if vozes:
            rotulos = []
            for n, fala in enumerate(vozes):
                entradas.extend(["-i", str(fala["audio"])])
                atraso = max(0, round(float(fala["inicio"]) * 1000))
                filtros.append(f"[{indice}:a]{comum},adelay={atraso}:all=1[v{n}]")
                rotulos.append(f"[v{n}]")
                indice += 1
            filtros.append(
                f"{''.join(rotulos)}amix=inputs={len(rotulos)}:normalize=0,apad,"
                f"atrim=duration={duracao:.3f}[chave]"
            )
            filtros.append(
                f"{musica}[chave]sidechaincompress=threshold=0.02:ratio=4:attack=25:"
                "release=450[radio_baixo]"
            )
            musica = "[radio_baixo]"
        camadas.append(musica)
    if efeito:
        entradas.extend(["-i", str(efeito)])
        filtros.append(
            f"[{indice}:a]{comum},apad,atrim=duration={duracao:.3f},"
            f"volume={_ganho(efeito, 'efeito')}dB,afade=t=in:d=0.15,"
            f"afade=t=out:st={max(0.0, duracao - 0.3):.3f}:d=0.3[efeito]"
        )
        camadas.append("[efeito]")
    if not camadas:
        return video
    filtros.append(
        f"{''.join(camadas)}amix=inputs={len(camadas)}:normalize=0,apad,"
        f"atrim=duration={duracao:.3f}[som]"
    )
    feito = subprocess.run(
        ["ffmpeg", "-y", "-v", "error", *entradas, "-filter_complex", ";".join(filtros),
         "-map", "0:v:0", "-map", "[som]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
         "-shortest", str(destino)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300,
    )
    if feito.returncode != 0 or not destino.is_file():
        raise SomError(f"Não consegui misturar o som de {video.name}: {feito.stderr[-400:]}")
    return destino
