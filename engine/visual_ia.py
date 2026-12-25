"""
Visual leve das cenas: um quadro gerado na GPU e o push-in do FFmpeg sobre ele.

`gerar_imagem` escreve o quadro (SD1.5) e `animar_imagem` dá a ele um zoom lento no
tempo exato da fala. É a porta `--visual imagem`, para a máquina sem o ComfyUI ou para
quando a cena não precisa se mexer. Vídeo gerado de verdade é o `engine.video_ia`
(FLUX.2 klein + Wan 2.2), a porta `ia`.

O visual é escolha, não dependência: sem GPU ou sem a pilha instalada o pipeline
segue com a paleta de catálogo e `VisualError` diz o que falta.
"""
from __future__ import annotations

import os
import subprocess
from math import ceil
from pathlib import Path
from typing import Optional

LARGURA_PADRAO = 1080
ALTURA_PADRAO = 1920
FPS_PADRAO = 30
ZOOM_PADRAO = 0.10

# Retrato 2:3: a faixa de vídeo do Short é 9:16, e 512×768 é o que o SD1.5 aceita
# sem distorcer — cortado em 9:16 ele perde 16% da largura, não o centro do
# enquadramento. A GPU desta máquina é uma Radeon RX 9060 XT de 16 GB (o campo
# `AdapterRAM` do WMI reporta 4 293 918 720 porque é de 32 bits, truncado: não é a
# VRAM). O que limita aqui é o DirectML, não o tamanho da placa: a memória que ele
# aceita num bloco só é pequena demais para o decoder inteiro do VAE em retrato.
LARGURA_IMAGEM = 512
ALTURA_IMAGEM = 768
MODELO_VISUAL_PADRAO = "stable-diffusion-v1-5/stable-diffusion-v1-5"
# Os modos que este módulo atende; o vídeo gerado por IA é do `engine.video_ia`.
MODOS_VISUAL = ("imagem",)

_CANO = None
_CANO_MODELO = ""


class VisualError(RuntimeError):
    """Falha na etapa de visual, com a mensagem que o criador precisa ver."""


def _preparar_rocm() -> None:
    """
    Acende a atenção fundida do ROCm e põe o banco do MIOpen fora do repositório.

    Sem a flag o torch não tem atenção flash nem mem-efficient em gfx1200 e cai no
    caminho `math`, que materializa a matriz inteira e estoura a placa. O torch lê a
    variável na hora do despacho, então acender daqui funciona — e `setdefault` respeita
    quem já decidiu o contrário. O banco do MIOpen guarda a sintonia das convoluções
    entre processos; vai para `%LOCALAPPDATA%`, fora do git.
    """
    os.environ.setdefault("TORCH_ROCM_AOTRITON_ENABLE_EXPERIMENTAL", "1")
    if not os.environ.get("MIOPEN_USER_DB_PATH"):
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        os.environ["MIOPEN_USER_DB_PATH"] = str(Path(base) / "miopen-clipmind")


def dispositivo_gpu():
    """A GPU AMD alcançada pelo torch: `"cuda"` no build ROCm, senão o device do DirectML."""
    _preparar_rocm()
    try:
        import torch
    except ImportError:
        return None
    if getattr(torch.version, "hip", None) and torch.cuda.is_available():
        return "cuda"
    try:
        import torch_directml
    except ImportError:
        return None
    return torch_directml.device()


def gerar_imagem(
    prompt: str,
    destino: Path | str,
    modelo: str = MODELO_VISUAL_PADRAO,
    altura: int = ALTURA_IMAGEM,
    largura: int = LARGURA_IMAGEM,
    passos: int = 25,
    semente: Optional[int] = None,
) -> Path:
    """
    Texto -> imagem na GPU AMD (torch-directml + diffusers), salva em PNG.

    O cano fica em cache no processo: gerar uma imagem por cena não pode pagar o
    carregamento do modelo N vezes. Sem GPU ou sem modelo, `VisualError` diz o que
    falta em vez de falhar em silêncio.
    """
    global _CANO, _CANO_MODELO
    try:
        import torch
        from diffusers import AutoPipelineForText2Image
    except ImportError as e:
        raise VisualError(
            "Falta a pilha de imagem na GPU: instale torch-directml e diffusers "
            f"(detalhe: {e})"
        ) from None
    dispositivo = dispositivo_gpu()
    if dispositivo is None:
        raise VisualError(
            "Não achei a GPU AMD via torch-directml; a imagem por cena precisa dela."
        )
    if _CANO is None or _CANO_MODELO != modelo:
        _CANO = AutoPipelineForText2Image.from_pretrained(
            modelo, torch_dtype=torch.float16, safety_checker=None,
            requires_safety_checker=False,
        ).to(dispositivo)
        # Sem tiling o decoder do VAE em retrato pede uma alocação única que o
        # DirectML recusa; os tijolos decodificam por partes e o pico cai. Com o
        # overlap padrão de 0.25 a emenda entre tijolos aparece como uma faixa
        # horizontal na imagem; 0.5 alarga a mistura e a some.
        _CANO.enable_vae_tiling()
        _CANO.vae.tile_overlap_factor = 0.5
        _CANO_MODELO = modelo
    if semente is not None:
        torch.manual_seed(semente)
    imagem = _CANO(
        prompt, num_inference_steps=passos, guidance_scale=7.5,
        height=altura, width=largura,
    ).images[0]
    destino = Path(destino)
    destino.parent.mkdir(parents=True, exist_ok=True)
    imagem.save(destino)
    return destino


def _quadros_na_faixa(segundos: float, fps: int) -> int:
    """
    Quantos quadros cobrem `segundos` por inteiro — nunca menos que a fala pede.

    Arredondar para baixo encurta o clipe e o motor recusa o `out_point`: 4,91 s são
    147,3 quadros, e 147 duram 4,90 s. Um quadro a mais o motor corta sozinho.
    """
    return max(2, ceil(segundos * fps - 1e-6))


def animar_imagem(
    png: Path | str,
    destino: Path | str,
    segundos: float,
    fps: int = FPS_PADRAO,
    largura: int = LARGURA_PADRAO,
    altura: int = ALTURA_PADRAO,
    zoom: float = ZOOM_PADRAO,
) -> Path:
    """
    Push-in lento sobre a imagem estática, um quadro por quadro do clipe.

    A imagem entra ampliada em 2× antes do `zoompan`: escalar durante o zoom sem
    margem deixa o movimento trêmulo. A saída é H.264 `yuv420p` sem áudio, porque
    a fala entra pela faixa a1 do projeto.
    """
    origem = Path(png)
    alvo = Path(destino)
    if not origem.is_file():
        raise VisualError(f"Não achei a imagem {str(origem)!r} para animar.")
    quadros = _quadros_na_faixa(segundos, fps)
    filtro = (
        f"scale={largura * 2}:{altura * 2}:force_original_aspect_ratio=increase,"
        f"crop={largura * 2}:{altura * 2},"
        f"zoompan=z='1+{zoom:.3f}*on/{quadros - 1}':"
        f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={quadros}:s={largura}x{altura}:fps={fps}"
    )
    comando = [
        "ffmpeg", "-y", "-i", str(origem), "-vf", filtro,
        "-frames:v", str(quadros), "-c:v", "libx264", "-preset", "medium",
        "-crf", "18", "-pix_fmt", "yuv420p", "-an", str(alvo),
    ]
    resultado = subprocess.run(
        comando, capture_output=True, text=True, encoding="utf-8", errors="replace"
    )
    if resultado.returncode != 0:
        detalhe = (resultado.stderr or "").strip().splitlines()
        raise VisualError(
            "O FFmpeg não animou a imagem: "
            + (detalhe[-1] if detalhe else f"rc={resultado.returncode}")
        )
    return alvo
