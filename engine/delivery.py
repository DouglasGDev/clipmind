"""
Entrega no padrão YouTube: medir, normalizar e conferir o loudness do MP4 final.

O render do núcleo Remotion entrega o áudio como ele foi mixado — uma narração
de TTS costuma chegar em −18…−22 LUFS. O YouTube não normaliza upload, então o
arquivo publicado fica mais baixo que o resto da timeline. Este módulo fecha o
ciclo com o mesmo FFmpeg do resto do projeto:

1. `medir`          — loudnorm em modo print, que devolve LUFS integrado, true
                      peak, LRA e o threshold reais do arquivo.
2. `normalizar`     — duas passadas: a medida vira entrada da segunda, com
                     `linear=true` para ganhar o headroom sem compressão.
3. `conferir_entrega` — mede o arquivo final e diz se ele bate com o alvo.
4. `conferir_video`   — lê no contêiner o codec, a faixa e a matriz de cores que
                        o YouTube espera num upload SDR.

O vídeo é copiado byte a byte (`-c:v copy`); só o áudio é reencodado.

Uso:
    python -m engine.delivery output/meu-short.mp4
    python -m engine.delivery output/meu-short.mp4 --medir
    python -m engine.delivery render.mp4 --saida entrega.mp4 --lufs -16
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Optional

RAIZ = Path(__file__).resolve().parents[1]

# Alvo do YouTube: −14 LUFS integrado, −1 dBTP de true peak, LRA típico de fala.
LUFS_ALVO = -14.0
PICO_TETO_DBTP = -1.0
LRA_ALVO = 11.0

# Margem de 0,5 dB no true peak: o medidor do FFmpeg superamostra em 4x e o
# último frame sempre chega um hair acima do alvo pedido.
PICO_ALVO_DBTP = -1.5
TOLERANCIA_LUFS = 0.9


class EntregaError(RuntimeError):
    """Falha de medição ou de normalização, com mensagem acionável."""


def _ultimo(texto: str) -> str:
    linhas = [l.strip() for l in (texto or "").splitlines() if l.strip()]
    return " | ".join(linhas[-3:])[:300]


def _rodar(binario: str, nome: str, args: list[str], timeout: int) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            [binario, "-hide_banner", *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except FileNotFoundError:
        raise EntregaError(f"{nome} não está no PATH. Instale-o ou chame com o caminho completo.") from None
    except subprocess.TimeoutExpired:
        raise EntregaError(f"O {nome} não terminou em {timeout}s.") from None


def _ffmpeg(args: list[str], timeout: int) -> str:
    processo = _rodar("ffmpeg", "FFmpeg", ["-nostats", *args], timeout)
    if processo.returncode != 0:
        raise EntregaError(f"FFmpeg falhou (código {processo.returncode}): {_ultimo(processo.stderr)}")
    return processo.stderr


def _ffprobe(arquivo: Path, timeout: int) -> dict[str, dict]:
    """Streams do contêiner, indexados por tipo (video/audio)."""
    processo = _rodar(
        "ffprobe",
        "FFprobe",
        ["-v", "quiet", "-print_format", "json", "-show_streams", str(arquivo)],
        timeout,
    )
    if processo.returncode != 0:
        raise EntregaError(f"FFprobe falhou (código {processo.returncode}) em {arquivo.name}.")
    try:
        streams = json.loads(processo.stdout).get("streams", [])
    except json.JSONDecodeError as e:
        raise EntregaError(f"O FFprobe devolveu JSON inválido para {arquivo.name}.") from e
    por_tipo = {s.get("codec_type"): s for s in streams if s.get("codec_type")}
    if "video" not in por_tipo:
        raise EntregaError(f"{arquivo.name} não tem trilha de vídeo.")
    return por_tipo


_BLOCO = re.compile(r"\{[^{}]*\}", re.DOTALL)


def _ultimo_json(texto: str) -> dict:
    """Pega o bloco JSON do loudnorm, que o FFmpeg imprime no fim do stderr."""
    for bloco in reversed(_BLOCO.findall(texto or "")):
        try:
            dados = json.loads(bloco)
        except json.JSONDecodeError:
            continue
        if isinstance(dados, dict) and "input_i" in dados:
            return dados
    raise EntregaError(f"O FFmpeg não devolveu a medição de loudnorm. Fim do log: {_ultimo(texto)}")


def _numero(dados: dict, chave: str) -> float:
    try:
        return float(dados[chave])
    except (KeyError, TypeError, ValueError):
        raise EntregaError(f"Medição sem o campo {chave!r}: {dados}") from None


def medir(
    arquivo: str | Path,
    lufs: float = LUFS_ALVO,
    pico: float = PICO_ALVO_DBTP,
    lra: float = LRA_ALVO,
    com_alvo: bool = False,
    timeout: int = 600,
) -> dict:
    """
    Loudness integrado, true peak, LRA e threshold medidos no arquivo.

    `com_alvo=True` pede a normalização na mesma passada: os campos `output_*`
    passam a ser a previsão para aquele alvo, e é deles que sai o `offset` da
    segunda passada. Sem isso, o FFmpeg prevê contra o alvo padrão (−24) e o
    offset sai errado.
    """
    caminho = Path(arquivo)
    if not caminho.is_file():
        raise EntregaError(f"Arquivo não encontrado: {caminho}")
    cadeia = "loudnorm=print_format=json"
    if com_alvo:
        cadeia = f"loudnorm=I={lufs}:TP={pico}:LRA={lra}:print_format=json"
    stderr = _ffmpeg(
        ["-i", str(caminho.resolve()), "-af", cadeia, "-f", "null", "-"],
        timeout=timeout,
    )
    dados = _ultimo_json(stderr)
    return {
        "arquivo": str(caminho.resolve()),
        "lufs": _numero(dados, "input_i"),
        "true_peak_dbtp": _numero(dados, "input_tp"),
        "lra": _numero(dados, "input_lra"),
        "threshold": _numero(dados, "input_thresh"),
        "output_lufs": _numero(dados, "output_i"),
    }


def normalizar(
    entrada: str | Path,
    saida: Optional[str | Path] = None,
    lufs: float = LUFS_ALVO,
    pico: float = PICO_ALVO_DBTP,
    lra: float = LRA_ALVO,
    bitrate_kbps: int = 192,
    amostragem: int = 48000,
    timeout: int = 1800,
) -> dict:
    """
    Duas passadas de loudnorm com a medida da primeira reimposta na segunda.

    Sem `measured_*`, o FFmpeg improvisa o gate em tempo real e o resultado
    oscila; com eles, a curva é a que foi realmente medida no arquivo.
    `linear=true` aplica ganho puro quando cabe headroom — sem pumping.
    """
    origem = Path(entrada)
    destino = Path(saida) if saida else origem
    if not origem.is_file():
        raise EntregaError(f"Arquivo não encontrado: {origem}")

    primeira = medir(origem, lufs=lufs, pico=pico, lra=lra, com_alvo=True, timeout=timeout)
    # O offset da receita de duas passadas é o resíduo entre o alvo e o que a
    # primeira passada PREVÊ (output_i), não a diferença bruta de ganho — essa
    # o próprio loudnorm calcula a partir de measured_I.
    offset = lufs - primeira["output_lufs"]
    temporario = destino.with_name(destino.name + f".{os.getpid()}.eq.mp4")

    def aplicar(teto: float) -> dict:
        cadeia = (
            f"loudnorm=I={lufs}:TP={teto}:LRA={lra}"
            f":measured_I={primeira['lufs']}:measured_TP={primeira['true_peak_dbtp']}"
            f":measured_LRA={primeira['lra']}:measured_thresh={primeira['threshold']}"
            f":offset={offset:.2f}:linear=true:print_format=summary"
        )
        _ffmpeg(
            [
                "-y",
                "-i",
                str(origem.resolve()),
                "-af",
                cadeia,
                "-c:v",
                "copy",
                "-c:a",
                "aac",
                "-b:a",
                f"{bitrate_kbps}k",
                "-ar",
                str(amostragem),
                "-movflags",
                "+faststart",
                str(temporario.resolve()),
            ],
            timeout=timeout,
        )
        return medir(temporario, timeout=timeout)

    try:
        final = aplicar(pico)
        if final["true_peak_dbtp"] > PICO_TETO_DBTP:
            # O AAC devolve parte do pico que o loudnorm cortou: um episódio saiu em -0,96
            # com o alvo em -1,5. Baixar o alvo na medida do estouro resolve na segunda vez.
            estouro = final["true_peak_dbtp"] - PICO_TETO_DBTP
            final = aplicar(round(pico - estouro - 0.5, 2))
        if abs(final["lufs"] - lufs) > TOLERANCIA_LUFS:
            raise EntregaError(
                f"A normalização parou em {final['lufs']:.1f} LUFS (alvo {lufs}). "
                "Provável falha de linear=true: tente outra passada ou reduza o LRA."
            )
        if final["true_peak_dbtp"] > PICO_TETO_DBTP:
            raise EntregaError(
                f"True peak {final['true_peak_dbtp']:.1f} dBTP acima de {PICO_TETO_DBTP}. "
                "Baixe o pico pedido (TP=) e rode de novo."
            )
        os.replace(temporario, destino)
    finally:
        temporario.unlink(missing_ok=True)

    return {"antes": primeira, "depois": final, "offset": round(offset, 2), "saida": str(destino.resolve())}


def _console_utf8() -> None:
    """
    Troca o codepage do console para UTF-8 antes de imprimir o diagnóstico.

    O CMD/PowerShell do Windows abre em cp1252; um caminho com caractere fora
    dele derrubaria o `print` depois de o FFmpeg já ter feito o trabalho.
    """
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")


def conferir_video(arquivo: str | Path, timeout: int = 60) -> dict:
    """
    Compara as etiquetas do contêiner com o padrão de upload SDR do YouTube.

    H.264 em `yuv420p`, faixa limitada e matriz BT.709. Um master full-range
    (`yuvj420p` / range `pc`) faz o transcode da plataforma estourar pretos e
    brancos; a Remotion entrega isso por padrão quando o `colorSpace` não é
    pedido, então a conferência é obrigatória antes de publicar.

    O `profile` é devolvido junto, mas não é recusado: quem escolhe o profile é o
    x264 a partir do preset, e o preset já vem do formato.
    """
    caminho = Path(arquivo)
    streams = _ffprobe(caminho, timeout=timeout)
    video = streams["video"]
    audio = streams.get("audio") or {}
    erros: list[str] = []

    esperados = {"codec_name": "h264", "pix_fmt": "yuv420p"}
    for campo, alvo in esperados.items():
        if video.get(campo) != alvo:
            erros.append(f"Vídeo {campo}={video.get(campo) or 'ausente'}; o upload pede {alvo}.")
    if video.get("color_range") not in {"tv", "limited"}:
        erros.append(
            f"Faixa de cores {video.get('color_range') or 'não marcada'}; o YouTube pede faixa limitada (tv)."
        )
    if video.get("color_space") != "bt709":
        erros.append(f"Matriz {video.get('color_space') or 'não marcada'}; SDR do YouTube é BT.709.")

    if not audio:
        erros.append("Sem trilha de áudio — um Short publicado mudo perde alcance.")
    else:
        if audio.get("codec_name") != "aac":
            erros.append(f"Áudio {audio.get('codec_name') or 'ausente'}; o padrão é AAC.")
        if str(audio.get("sample_rate", "")) != "48000":
            erros.append(f"Amostragem {audio.get('sample_rate') or 'ausente'} Hz; o padrão é 48 kHz.")

    return {
        "arquivo": str(caminho.resolve()),
        "video": {c: video.get(c) for c in ("codec_name", "profile", "pix_fmt", "color_range", "color_space")},
        "audio": {c: audio.get(c) for c in ("codec_name", "sample_rate", "channels")} if audio else {},
        "erros": erros,
    }


def conferir_entrega(arquivo: str | Path, lufs: float = LUFS_ALVO, teto: float = PICO_TETO_DBTP) -> dict:
    """Diagnóstico de publicação: o que está no arquivo e o que falta para o padrão."""
    medida = medir(arquivo)
    erros = []
    if abs(medida["lufs"] - lufs) > TOLERANCIA_LUFS:
        desloca = lufs - medida["lufs"]
        erros.append(
            f"Loudness integrado {medida['lufs']:.1f} LUFS; o alvo é {lufs:.0f} LUFS "
            f"({desloca:+.1f} LU de ganho)."
        )
    if medida["true_peak_dbtp"] > teto:
        erros.append(f"True peak {medida['true_peak_dbtp']:.1f} dBTP acima de {teto:.1f} dBTP.")
    return {"ok": not erros, "medida": medida, "erros": erros, "alvo": {"lufs": lufs, "teto_dbtp": teto}}


def _parser(argv: Optional[list[str]] = None) -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m engine.delivery",
        description="Mede e normaliza o loudness de um MP4 para o padrão do YouTube.",
    )
    p.add_argument("arquivo", help="MP4 final (o render do núcleo Remotion)")
    p.add_argument("--saida", default="", help="destino; vazio normaliza o próprio arquivo")
    p.add_argument("--medir", action="store_true", help="só mede, não altera o arquivo")
    p.add_argument("--lufs", type=float, default=LUFS_ALVO, help="alvo integrado (padrão -14)")
    p.add_argument(
        "--pico", type=float, default=PICO_ALVO_DBTP,
        help="alvo de true peak na normalização, em dBTP (o exame usa o teto da plataforma)",
    )
    return p


def main(argv: Optional[list[str]] = None) -> int:
    _console_utf8()
    args = _parser(argv).parse_args(argv)
    try:
        alvo = Path(args.saida) if args.saida else Path(args.arquivo)
        if not args.medir:
            normalizar(args.arquivo, saida=alvo, lufs=args.lufs, pico=args.pico)
        # O exame é contra o teto da plataforma, não contra o alvo que foi pedido ao
        # loudnorm: medido em 2026-12-05, um Short normalizado em -1,5 dBTP chegou a
        # -1,48 e o próprio laudo reprovava o arquivo que o próprio `--pico` produziu.
        teto = max(args.pico, PICO_TETO_DBTP)
        resultado = conferir_entrega(alvo, lufs=args.lufs, teto=teto)
        estrutura = conferir_video(alvo)
        resultado["video"] = estrutura["video"]
        resultado["audio"] = estrutura["audio"]
        resultado["erros"] += estrutura["erros"]
        resultado["ok"] = not resultado["erros"]
        if not args.medir:
            resultado["saida"] = str(alvo.resolve())
    except EntregaError as e:
        print(f"[entrega] ERRO: {e}", file=sys.stderr)
        return 1
    print(json.dumps(resultado, ensure_ascii=False, indent=2))
    return 0 if resultado["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
