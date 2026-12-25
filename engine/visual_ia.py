"""
Visual das cenas: animação gerada na GPU, imagem com push-in, ou nada.

Duas portas, cada uma com duas peças:

- `gerar_quadros` escreve movimento de verdade na GPU AMD (AnimateDiff: módulo V3 sobre o
  toonyou onde há ROCm, Lightning destilado onde é DirectML, 16 quadros por ciclo) e
  `montar_clipe_de_quadros` fecha o ciclo na duração da fala. Com `ancora`, a cena nasce do
  último quadro da cena anterior — é o que trava o personagem de uma cena para a outra, pela
  cauda animada do clipe e não por um frame congelado;
- `gerar_imagem` escreve um quadro só e `animar_imagem` dá a ele o push-in do
  FFmpeg — a porta leve, para quando a cena não precisa se mexer.

O visual é escolha, não dependência: sem GPU ou sem a pilha instalada o pipeline
segue com a paleta de catálogo e `VisualError` diz o que falta.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from contextlib import suppress
from math import ceil
from pathlib import Path
from typing import Callable, Optional, Sequence

LARGURA_PADRAO = 1080
ALTURA_PADRAO = 1920
FPS_PADRAO = 30
ZOOM_PADRAO = 0.10

# 12 fps é o ritmo do desenho animado (na animação limitada, dois quadros por
# segundo de tela) e o SD1.5 gera nessa cadência sem pagar a conta de 30 quadros
# por segundo. O contêiner continua em 30 fps: o FFmpeg repete os quadros, o
# projeto não recebe faixa com fps diferente do preset e o movimento é real.
FPS_ANIMACAO_PADRAO = 12

# Retrato 2:3: a faixa de vídeo do Short é 9:16, e 512×768 é o que o SD1.5 aceita
# sem distorcer — cortado em 9:16 ele perde 16% da largura, não o centro do
# enquadramento. A GPU desta máquina é uma Radeon RX 9060 XT de 16 GB (o campo
# `AdapterRAM` do WMI reporta 4 293 918 720 porque é de 32 bits, truncado: não é a
# VRAM). O que limita aqui é o DirectML, não o tamanho da placa: a memória que ele
# aceita num bloco só é pequena demais para o decoder inteiro do VAE em retrato e
# para a matriz de atenção de vários quadros em fp32.
LARGURA_IMAGEM = 512
ALTURA_IMAGEM = 768
MODELO_VISUAL_PADRAO = "stable-diffusion-v1-5/stable-diffusion-v1-5"
# Base da porta animada quando o módulo é o V3. Medido em 2026-12-24, seis casos na mesma
# semente (512×512, 25 passos, guia 8, âncora e negativo do engine): com o SD1.5 fotográfico o
# quadro entope de zebra — Δ 37,42 (prosa do roteiro), 33,78 (guia 4), 26,76 (prosa com objeto),
# 35,02 (sem âncora) — e nenhuma folha tem personagem. Trocando só o checkpoint para o toonyou,
# mesmo módulo e mesma receita, a cena sai desenho animado com o sujeito coerente nos 16 quadros,
# Δ 9,57 em 512² e 7,93–9,53 em 384×672. O toonyou já tinha sido recusado em 2026-12-23, mas sob
# Lightning a 4 passos e guia 1,0 (Δ 2,08, retrato que respira): a conta do V3 é outra, então a
# base segue o módulo em vez de valer para as duas portas.
MODELO_VISUAL_ANIMACAO = "frankjoshua/toonyou_beta6"

# Animação de fato, não foto que zooma: AnimateDiff-Lightning é o módulo de
# movimento destilado para 4 passos (0,91 GB) que encaixa no SD1.5 que a pilha já
# carrega. 384×672×16 quadros a 4 passos = 166,4 s medidos na RX 9060 XT em
# 2026-12-23 (10,40 s por quadro); 512×768 cabe também, mas custa 231,4 s e é
# retrato 2:3 — o corte para 9:16 joga 16% da largura fora, enquanto 384×672 fica a
# 1,5% do 9:16.
# A janela para em 16 porque é o `n_local_frames` nativo do módulo, e o que passa
# dela degrada — não é falta de memória: 24 e 32 quadros rodam (233,0 s e 192,4 s)
# e os quadros depois do primeiro bloco perdem a cena. A diferença entre vizinhos,
# que é 11,5–46,1 em 0–255 com 16, vira 56,5–103,0 com 24. `montar_clipe_de_quadros`
# então cobre a fala repetindo o ciclo de 16 (1,33 s de tela a 12 fps) ida e volta.
# Re-medido em 2026-12-24 no cano V3 sobre ROCm, com dois personagens no quadro: 24 quadros
# deu deriva interna 0,257 com o traço atual e 0,369 com o digital — os dois fora de
# `DERIVA_MAXIMA` (0,25) e com o sujeito dissolvendo em borrão na folha — contra 0,093 dos
# 16, que é o teto treinado do módulo.
MODOS_VISUAL = ("video", "imagem")
QUADROS_ANIMACAO = 16
PASSOS_ANIMACAO = 4
LARGURA_ANIMACAO = 384
ALTURA_ANIMACAO = 672
MODELO_MOVIMENTO = "ByteDance/AnimateDiff-Lightning"
# O módulo destilado não é o único, e ele é o que segura o quadro: medido com o ramo
# calado (escala 1e-9) o Δ sobe para 62,23 com 96,2% dos pixels mudando — sem o módulo os
# 16 quadros são denoises independentes do mesmo prompt. O V3 do guoyww é o módulo não
# destilado, que precisa de conta cheia (25 passos, guia 8) e só ficou alcançável depois
# que a atenção fundida do ROCm apareceu: 16 quadros × 25 passos em 512² custaram 38,1 s
# a quente com pico de 5,70 GB na RX 9060 XT, contra os 166,4 s do Lightning a 4 passos no
# DirectML. No DirectML ele não roda direito: o mesmo cano a ~4,84 s/quadro·passo leva
# ~20 min por cena.
MODELO_MOVIMENTO_V3 = "guoyww/animatediff-motion-adapter-v1-5-3"
ARQUIVO_MOVIMENTO_V3 = "diffusion_pytorch_model.fp16.safetensors"
PASSOS_V3 = 25
GUIA_V3 = 8.0
MOVIMENTO_AUTO = "auto"
MOVIMENTOS = (MOVIMENTO_AUTO, "lightning", "v3", "svd")
# O SVD-XT não é um módulo acoplado ao SD1.5: é um modelo de vídeo, com atenção temporal
# treinada sobre os 25 quadros. Foi recusado em 2026-12-23 porque pediu 15,82 GB, mas a causa
# era o `scaled_dot_product_attention` caindo no caminho math — ver `_preparar_rocm`, que
# documenta exatamente esse número. Com a flag acesa os pesos fp16 já estão no cache da
# máquina e o retrato 576×1024 é o 9:16 exato, sem o corte de largura que o 384×672 paga.
MODELO_SVD = "stabilityai/stable-video-diffusion-img2vid-xt"
QUADROS_SVD = 25
LARGURA_SVD = 576
ALTURA_SVD = 1024
# `motion_bucket_id` é a amplitude que o modelo espera do clipe: 127 é o padrão e é empurrão
# de câmera, 255 é o teto do treinamento. A sonda escolhe o número — ver docs/PROGRESSO.md.
MB_SVD = 180
# O decoder do VAE come os 25 quadros inteiros se ninguém fatiar; 4 é o que mantém o pico
# dentro da placa com o UNet do SVD residente.
CHUNK_DECODER_SVD = 4
# O módulo é destilado para um número de passos específico: o arquivo de 4 passos
# degenera se rodar em 8, e o de 8 em 4. Por isso `_cano_animacao` deriva o nome do
# arquivo dos passos pedidos em vez de ler o global — foi assim que uma sonda mediu
# "8 passos" carregando o módulo de 4 e concluiu que o 8-step era lento e ruim. Nem é o
# caminho do movimento: medido no ramo condicionado em 2026-12-24, 8 passos (4 efetivos sob
# força 0,6) deu Δ 6,08 contra Δ 7,54 dos 4 passos (2 efetivos), mesma âncora e semente.
PASSOS_DISPONIVEIS = (4, 8)

# Amplitude de movimento. O diffusers 0.31.0 não expõe `motion_scale`, mas o ramo de
# movimento é somado em `AnimateDiffTransformer3D.forward` como
# `output = hidden_states + residual`, logo depois do `proj_out`. Escalar a saída
# daquele `proj_out` com um gancho é exatamente o controle que falta: 1.0 é o módulo
# cru, e o que ele entrega cru foi medido como fervura de linha — delta 16,11/255 entre
# vizinhos, com o mesmo pose do começo ao fim do ciclo e deslocamento global (0,0). São
# 21 sítios de `proj_out` contados no `MotionAdapter` vazio desta versão.
ESCALA_MOVIMENTO = 1.0
ESCALA_MOVIMENTO_MAX = 6.0
_ESCALA_HANDLEs: list = []

# Força do condicionamento. `ancora` liga a cena seguinte ao que a anterior entregou: o
# clipe entra no `AnimateDiffVideoToVideoPipeline`, que codifica os quadros no latente,
# embaralha até o timestep `passos * força` e re-denoiseia do ponto — SDEdit. Com força 1,0 o
# material antigo é jogado fora (denoiseia do ruído puro, volta a ser texto-para-vídeo) e com
# 0,0 a cena congela na anterior. Medido em 2026-12-24 no cano que o engine entrega
# (`.venv-rocm`, V3 sobre toonyou, 25 passos, guia 8, 16 quadros, cauda do clipe anterior como
# âncora, mesma semente), no formato Δ médio / distância da âncora ao quadro 1:
# 0,45/1,5 → 8,57 / 0,081 · 0,60/1,0 → 6,73 / 0,098 · 0,60/1,5 → 10,38 / 0,113 ·
# 0,75/1,5 → 12,73 / 0,179 · 0,90/1,0 → 9,44 / 0,248 · 0,90/1,5 → 15,71 / 0,290 ·
# sem âncora a 1,5 → 21,77 / 0,385. A curva é monotônica dos dois lados: a âncora é o freio do
# movimento e a força é o pedal. 0,75 é o último degrau com a identidade dentro de
# `DERIVA_MAXIMA` (0,25) e quase o dobro do movimento do 0,60 com o módulo cru; a 0,90 o
# personagem já é outro, e a folha mostra roupa e objeto diferentes do clipe anterior.
# Sob DirectML a mesma varredura não vale: ali `int(4 × 0,6)` = 2 passos efetivos, o degrau de
# confete caía em 0,75 (Δ 30,60 a 0,553) e o que limitava era o orçamento de passos, não a força.
FORCA_CONDICIONAMENTO = 0.75
# Escala do módulo de movimento quando há âncora. Com 0,75 de força o ramo tem folga para andar,
# mas o teto é o fundo, não a régua: medido em 2026-12-24 na mesma semente e na mesma âncora
# (a cauda do clipe 1 do short entregue), 1,5 deu Δ 14,45 e 1,2 deu Δ 9,82 — e olhando as folhas
# o de 1,5 tem a parede estourada em cacos em todos os quadros depois da âncora, enquanto o de
# 1,2 segura o muro inteiro. A `DERIVA_MAXIMA` não viu a diferença (0,038 contra 0,062), que é a
# mesma cegueira do grão em escala 2,0: caco tem paleta estável. 1,0 também sai limpo, a Δ 8,16,
# mas aí o personagem fica na mesma pose — 1,2 é o último degrau com parede inteira.
ESCALA_CONDICIONAMENTO = 1.2
# O caminho aceito como âncora pode ser um frame (PNG) ou o clipe de partida, cuja cauda
# entra inteira — com movimento, para o gesto novo ter para onde ir.
SUFIXOS_VIDEO = (".mp4", ".mov", ".mkv", ".webm", ".avi")

# O módulo de movimento é destilado sobre clipe de animação 2D, e a prosa do roteiro
# sozinha cai no terreno fotográfico do SD1.5. A âncora é o que faz sair o desenho
# animado pedido. Medido em 2026-12-24 (mesma semente, âncora e receita, dois personagens
# no quadro): o traço digital limpo deu Δ 15,01 com deriva interna 0,093 e âncora→q1 0,164
# contra Δ 12,31 / 0,066 / 0,168 do "flat colors, thick outlines" — mais movimento com a
# identidade igual. O pincelada do toonyou não some com palavra nenhuma: o que o traço
# digital compra é o contorno e a saturação, não um cell limpo de estúdio.
ESTILO_ANIMACAO = (
    "clean digital 2D animation, flat cel colors, crisp vector lines, bright saturated "
    "palette, smooth shading, no painterly texture"
)

# O módulo é destilado para rodar sem CFG, e foi medido aqui que o guia alto não paga
# o que cobra: na mesma cena, mesma semente (20261223), mesmas 16 molduras em 384×672,
# guia 1.0 levou 201,1 s com delta de movimento 15,57/255 e deriva interna de paleta
# 0,132; guia 1.6 levou 344,5 s (+71%) com delta 11,23 e deriva 0,121. Ou seja, quase
# o dobro do tempo por um quadro mais parado e praticamente igual em coerência. Quem
# segura o personagem entre cenas é a âncora no pedido (`scripts/mede_paleta.py` mediu
# 0,747/0,702/0,398 sem âncora contra 0,501/0,524/0,435 com ela), não o guia.
GUIA_ANIMACAO = 1.0
# Nada aqui proíbe um segundo personagem, mas o quadro avisa: com dois sujeitos a guia
# 1.0 a anatomia segura e a identidade não — o texugo e o ouriço viraram dois humanos
# genéricos com uma terceira mancha branca inconsistente. A conversa se resolve em
# contra-plano (uma cena por personagem), não em plano único.
NEGATIVO_ANIMACAO = (
    "worst quality, normal quality, low quality, blurry, extra limbs, extra fingers, "
    "deformed, duplicate subject, text, watermark"
)

_CANO = None
_CANO_MODELO = ""
_CANO_ANIM = None
_CANO_ANIM_CHAVE: tuple = ("", 0)
_CANO_COND = None
_CANO_COND_CHAVE: tuple = ("", 0)
_CANO_SVD = None
_CANO_STILL = None
_CANO_STILL_CHAVE: tuple = ("", "")


class VisualError(RuntimeError):
    """Falha na etapa de visual, com a mensagem que o criador precisa ver."""


def _preparar_rocm() -> None:
    """
    Acende a atenção fundida do ROCm e põe o banco do MIOpen fora do repositório.

    Duas medidas nesta máquina em 2026-12-24 mandam a flag existir. A primeira: o
    `scaled_dot_product_attention` de `(8, 40960, 64)` fp16 pediu **50 GiB e estourou**
    sem ela, e custou **0,20 s com pico de 0,08 GB** com ela acesa — sem a flag o torch
    não tem flash nem mem-efficient em gfx1200 e cai no caminho math, que materializa
    `(lote·cabeças, seq, seq)` inteira. É daí que vinham os 15,82 GB que o SVD pediu numa
    placa de 16 GB, não da placa. A segunda: o torch lê a variável **na hora do dispatch**,
    não no `import`, então acender daqui do Python funciona — e `os.environ.setdefault`
    respeita quem já decidiu o contrário.

    O banco do MIOpen é a outra metade: sem ele cada processo re-sintoniza as convoluções
    do zero, medido como 17,8 s no primeiro SD1.5 contra 1,4 s no terceiro, e 74,04 s no
    primeiro passo do SVD contra 1–2 s nos seguintes. Vai para `%LOCALAPPDATA%` de
    propósito — dentro do repo seria lixo de git.
    """
    os.environ.setdefault("TORCH_ROCM_AOTRITON_ENABLE_EXPERIMENTAL", "1")
    if not os.environ.get("MIOPEN_USER_DB_PATH"):
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        os.environ["MIOPEN_USER_DB_PATH"] = str(Path(base) / "miopen-clipmind")


def dispositivo_gpu():
    """
    A GPU AMD alcançada pelo torch: `"cuda"` no build ROCm, senão o device do DirectML.

    A ordem é medida, não preferida: no ROCm nativo a mesma placa entrega 0,12 s/passo em
    SD1.5 512² contra ~4,84 s por quadro·passo no DirectML, e é o único caminho onde o
    5D de um UNet3D executa — o DirectML recusa com `the dimesion of at::Tensor must be 4
    or lower, but got 5`. Build sem `torch.version.hip` cai no ramo de antes, intacto.
    """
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


def em_rocm() -> bool:
    """Há um build ROCm do torch com a placa alcançada? Decide o módulo de movimento."""
    try:
        import torch
    except ImportError:
        return False
    return bool(getattr(torch.version, "hip", None)) and torch.cuda.is_available()


def _resolver_movimento(movimento: str) -> str:
    """
    `auto` vira o nome do módulo pela pilha real, não por lista fixa.

    Resolver num ponto só é o que impede a receita e o peso divergirem: se cada chamada
    decidisse o seu, um `auto` poderia pedir 4 passos e guia 1.0 ao módulo de 25.
    """
    if movimento == MOVIMENTO_AUTO:
        return "v3" if em_rocm() else "lightning"
    if movimento not in ("lightning", "v3", "svd"):
        raise VisualError(
            f"Módulo de movimento {movimento!r} não existe; use {MOVIMENTO_AUTO}, "
            '"lightning", "v3" ou "svd".'
        )
    if movimento == "svd" and not em_rocm():
        raise VisualError(
            'O "svd" é um UNet3D e o DirectML recusa o tensor de 5 dimensões. Rode com '
            "`.venv-rocm/Scripts/python.exe`, ou peça o V3."
        )
    return movimento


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


def _receita(modelo_base: str, passos: Optional[int], movimento: str) -> tuple:
    """
    A chave do cano: módulo resolvido pela pilha e a conta de passos do módulo.

    Resolver antes de olhar a cache é o que impede dois pedidos com o mesmo `auto`
    trocarem de cano entre chamadas sem que ninguém peça.
    """
    movimento = _resolver_movimento(movimento)
    if passos is None:
        passos = PASSOS_V3 if movimento == "v3" else PASSOS_ANIMACAO
    return (modelo_base, passos, movimento)


def _gpu_para_o_cano():
    dispositivo = dispositivo_gpu()
    if dispositivo is None:
        raise VisualError(
            "Não achei a GPU AMD (nem ROCm, nem torch-directml); a animação por cena "
            "precisa dela."
        )
    return dispositivo


def _montar_animacao(
    modelo_base: str, passos: int, movimento: str, condicionado: bool
):
    """
    O cano da `modelo_base` com o módulo de movimento da pilha, na GPU.

    `condicionado` troca a classe: `AnimateDiffPipeline` parte do ruído (texto → vídeo),
    `AnimateDiffVideoToVideoPipeline` parte do latente do clipe anterior (vídeo → vídeo),
    que é a porta do quadro âncora. O resto é igual — os mesmos pesos, a mesma conta de
    memória e o mesmo scheduler — porque trocar o ponto de partida não muda o que o UNet
    carrega.
    """
    try:
        import torch
        from diffusers import (
            AnimateDiffPipeline,
            AnimateDiffVideoToVideoPipeline,
            EulerDiscreteScheduler,
            MotionAdapter,
        )
        from diffusers.models.attention_processor import Attention
        from huggingface_hub import hf_hub_download
        from safetensors.torch import load_file
    except ImportError as e:
        raise VisualError(
            "Falta a pilha de animação na GPU: instale torch (com ROCm ou torch-directml), "
            f"diffusers e huggingface_hub (detalhe: {e})"
        ) from None
    rocm = em_rocm()
    classe = (
        AnimateDiffVideoToVideoPipeline if condicionado else AnimateDiffPipeline
    )
    dispositivo = _gpu_para_o_cano()
    try:
        if movimento == "v3":
            adaptador = MotionAdapter.from_pretrained(
                MODELO_MOVIMENTO_V3, torch_dtype=torch.float16, variant="fp16"
            )
            cano = classe.from_pretrained(
                modelo_base, motion_adapter=adaptador, torch_dtype=torch.float16
            )
        else:
            peso = hf_hub_download(
                MODELO_MOVIMENTO, f"animatediff_lightning_{passos}step_diffusers.safetensors"
            )
            adaptador = MotionAdapter()
            adaptador.load_state_dict(load_file(peso, device="cpu"))
            cano = classe.from_pretrained(
                modelo_base, motion_adapter=adaptador, torch_dtype=torch.float16
            )
            cano.scheduler = EulerDiscreteScheduler.from_config(
                cano.scheduler.config, timestep_spacing="trailing", beta_schedule="linear"
            )
        # Duas contas de memória, ambas medidas nesta máquina:
        # 1) o SD1.5 sobe a atenção para fp32 (`upcast_attention`), o que dobra a matriz de
        #    scores entre 16 quadros — desligar é para os dois backends, e no ROCm é o que
        #    mantém o kernel fundido em fp16;
        # 2) `UNetMotionModel` não implementa `set_attention_slice`, então o
        #    `pipe.enable_attention_slicing()` da pipeline não instala nada e cada atenção
        #    aloca (quadros·cabeças, seq, seq) inteira — 4,2 GB a 384×672. Fatiar por cabeça
        #    em cada módulo derruba isso para ~300 MB, e é o que o DirectML precisa. No
        #    ROCm com a atenção fundida o kernel não materializa a matriz: os probes de V3
        #    rodaram sem fatia em 5,70 GB de pico e 38,1 s, e a fatia só custaria lançamentos.
        for modulo in cano.unet.modules():
            if isinstance(modulo, Attention):
                modulo.upcast_attention = False
                modulo.upcast_softmax = False
                if not rocm:
                    modulo.set_attention_slice(8)
        cano.enable_vae_slicing()
        cano.to(dispositivo)
    except Exception as e:
        raise VisualError(
            f"Não consegui montar o cano de animação ({modelo_base}, {movimento}"
            f"{', condicionado' if condicionado else ''}): {e}"
        ) from None
    return cano, dispositivo


def _aposentar(qual: str) -> None:
    """
    Tira da cache os canos que não são o da vez, para a placa não carregar dois UNets.

    Cada cano é ~2,1 GB de pesos fp16 e a geração de 16 quadros em 384×672 picou 5,70 GB
    com um só. Numa cena encadeada o cano de texto-para-vídeo não serve mais depois da
    primeira, então ele sai antes do condicionado entrar — o preço é um remontar (~20 s a
    quente) se alguém voltar atrás no mesmo processo. O `still` e o SVD pagam o mesmo preço
    de propósito: 2,1 GB + 9,3 GB de pesos juntos não deixam espaço para o decoder de 25
    quadros, e a cena precisa dos dois, mas nunca ao mesmo tempo.
    """
    global _CANO_ANIM, _CANO_ANIM_CHAVE, _CANO_COND, _CANO_COND_CHAVE
    global _CANO_SVD, _CANO_STILL, _CANO_STILL_CHAVE
    if qual != "anim":
        _CANO_ANIM, _CANO_ANIM_CHAVE = None, ("", 0)
    if qual != "cond":
        _CANO_COND, _CANO_COND_CHAVE = None, ("", 0)
    if qual != "svd":
        _CANO_SVD = None
    if qual != "still":
        _CANO_STILL, _CANO_STILL_CHAVE = None, ("", "")
    with suppress(Exception):
        import torch

        if torch.cuda.is_available():
            torch.cuda.empty_cache()


def _cano_animacao(
    modelo_base: str, passos: Optional[int] = None, movimento: str = MOVIMENTO_AUTO
):
    """
    O cano de animação montado uma vez por processo, com a conta de memória paga.

    `movimento` escolhe o módulo: `lightning` é o destilado de 4 passos que o DirectML
    alcança, `v3` é o módulo não destilado do guoyww, que só faz sentido onde a atenção
    fundida existe — o `auto` decide pela pilha (`em_rocm`). Os passos seguem o módulo
    quando não são pedidos: o destilado degenera fora de 4/8 e o V3 foi medido em 25.
    """
    global _CANO_ANIM, _CANO_ANIM_CHAVE
    chave = _receita(modelo_base, passos, movimento)
    dispositivo = _gpu_para_o_cano()
    if _CANO_ANIM is not None and _CANO_ANIM_CHAVE == chave:
        return _CANO_ANIM, dispositivo
    _aposentar("anim")
    cano, _ = _montar_animacao(*chave, condicionado=False)
    _CANO_ANIM, _CANO_ANIM_CHAVE = cano, chave
    return cano, dispositivo


def _cano_condicionado(
    modelo_base: str, passos: Optional[int] = None, movimento: str = MOVIMENTO_AUTO
):
    """
    O mesmo cano do `_cano_animacao`, na variante que aceita um clipe de partida.

    Fica em cache separada porque as duas classes não dividem o ponto de entrada: a cena 1
    nasce do texto e as seguintes nascem da cauda do clipe anterior. A receita (base, passos,
    módulo) é a mesma, então o personagem não muda por troca de pesos no meio do roteiro.
    """
    global _CANO_COND, _CANO_COND_CHAVE
    chave = _receita(modelo_base, passos, movimento)
    dispositivo = _gpu_para_o_cano()
    if _CANO_COND is not None and _CANO_COND_CHAVE == chave:
        return _CANO_COND, dispositivo
    _aposentar("cond")
    cano, _ = _montar_animacao(*chave, condicionado=True)
    _CANO_COND, _CANO_COND_CHAVE = cano, chave
    return cano, dispositivo


def _cano_still(modelo_base: str, passos: int):
    """
    O cano de imagem parada que o SVD anima — e que, com `image=`, também re-denoiseia uma âncora.

    É o `StableDiffusionPipeline` puro, sem módulo de movimento, porque o trabalho dele aqui é a
    composição. Medido em 2026-12-24 com o mesmo toonyou, semente 4242 e 1024×576: 25 passos a
    guia 8 entregaram quatro personagens num cenário com balcão, prateleira e navalha, pico de
    5,40 GB, 48 s — o mesmo checkpoint que no caminho animado devolveu um sujeito tremendo.
    """
    global _CANO_STILL, _CANO_STILL_CHAVE
    chave = (modelo_base, passos)
    dispositivo = _gpu_para_o_cano()
    if _CANO_STILL is not None and _CANO_STILL_CHAVE == chave:
        return _CANO_STILL, dispositivo
    _aposentar("still")
    try:
        import torch
        from diffusers import StableDiffusionPipeline
    except ImportError as e:
        raise VisualError(
            f"Falta a pilha de imagem para o SVD (detalhe: {e})"
        ) from None
    try:
        cano = StableDiffusionPipeline.from_pretrained(
            modelo_base,
            torch_dtype=torch.float16,
            safety_checker=None,
            requires_safety_checker=False,
        )
        cano.enable_attention_slicing()
        cano.enable_vae_slicing()
        cano.to(dispositivo)
    except Exception as e:
        raise VisualError(
            f"Não consegui montar o cano de imagem ({modelo_base}): {e}"
        ) from None
    _CANO_STILL, _CANO_STILL_CHAVE = cano, chave
    return cano, dispositivo


def _cano_svd():
    """
    O SVD-XT em fp16: 25 quadros a partir de uma imagem, com atenção temporal própria.

    `variant="fp16"` não é economia de gosto — os blobs fp32 do mesmo repo estão no cache e
    são o dobro do tamanho. O cano não tem `guidance_scale`: a conta do SVD é
    `min_guidance_scale`/`max_guidance_scale`, e pedir a outra derruba a chamada com
    `unexpected keyword argument`, medido na sonda de 2026-12-24.
    """
    global _CANO_SVD
    dispositivo = _gpu_para_o_cano()
    if _CANO_SVD is not None:
        return _CANO_SVD, dispositivo
    _aposentar("svd")
    try:
        import torch
        from diffusers import StableVideoDiffusionPipeline
    except ImportError as e:
        raise VisualError(
            f"Falta a pilha de vídeo para o SVD (detalhe: {e})"
        ) from None
    try:
        cano = StableVideoDiffusionPipeline.from_pretrained(
            MODELO_SVD, torch_dtype=torch.float16, variant="fp16"
        )
        cano.enable_vae_slicing()
        cano.to(dispositivo)
    except Exception as e:
        raise VisualError(
            f"Não consegui montar o cano do SVD ({MODELO_SVD}): {e}"
        ) from None
    _CANO_SVD = cano
    return cano, dispositivo


def _quadros_svd(
    prompt: str,
    pasta: Path,
    *,
    modelo_base: str,
    largura: int,
    altura: int,
    quadros: int,
    passos: int,
    guia: float,
    negativo: Optional[str],
    semente: Optional[int],
    estilo: str,
    ancora: Optional[Path | str],
    forca: float,
) -> list[Path]:
    """
    Still forte -> SVD-XT. A composição nasce do texto limpo, o movimento nasce do modelo de vídeo.

    O caminho do AnimateDiff re-denoiseia um clipe inteiro a cada cena — força 0,75 são 19 passos
    efetivos sobre a cauda da cena 1 — e foi medido achatando a cena até sobrar um sujeito com Δ
    uniforme na cabeça, no tronco e nas pernas, que é fervura, não articulação. Aqui o still sai
    de um `txt2img` sem condicionamento de vídeo, o estado em que o checkpoint entrega cenário,
    adereço e mais de um personagem, e o único re-denoise é o do SVD.

    `ancora` muda de papel: não é mais material de vídeo-para-vídeo, é a imagem de partida do
    still, e `forca` é o quanto dela se joga fora (SDEdit numa imagem só). É o que repete o
    texugo entre cortes sem arrastar a fervura do clipe anterior.
    """
    import torch

    texto = f"{prompt}, {estilo}" if estilo else prompt
    gerador = (
        torch.Generator(device="cpu").manual_seed(semente)
        if semente is not None
        else None
    )
    cano, _ = _cano_still(modelo_base, passos)
    _avisa_corte_do_codificador(cano, texto)
    opcoes: dict = {
        "prompt": texto,
        "negative_prompt": negativo,
        "guidance_scale": guia,
        "num_inference_steps": passos,
        "height": altura,
        "width": largura,
        "generator": gerador,
    }
    if ancora is not None:
        opcoes["image"] = _frames_da_ancora(ancora, 1)[-1]
        opcoes["strength"] = forca
    try:
        still = cano(**opcoes).images[0]
    except Exception as e:
        raise VisualError(
            f"A GPU não desenhou o still do SVD ({largura}x{altura}): "
            f"{e or type(e).__name__}"
        ) from None
    cano_video, _ = _cano_svd()
    try:
        imagens = cano_video(
            still,
            height=altura,
            width=largura,
            num_frames=quadros,
            motion_bucket_id=MB_SVD,
            fps=FPS_ANIMACAO_PADRAO,
            decode_chunk_size=CHUNK_DECODER_SVD,
            generator=gerador,
        ).frames[0]
    except Exception as e:
        raise VisualError(
            f"A GPU não animou o still ({largura}x{altura}x{quadros}): "
            f"{e or type(e).__name__}. Se foi falta de memória, baixe os quadros ou "
            "rode com --visual imagem."
        ) from None
    caminhos = []
    for i, imagem in enumerate(imagens, 1):
        png = pasta / f"{i:04d}.png"
        imagem.convert("RGB").save(png)
        caminhos.append(png)
    return caminhos


def _instalar_escala(cano, escala: float) -> int:
    """
    Instala o gancho que multiplica o ramo de movimento do UNet e devolve quantos
    módulos receberam.

    O gancho vai no `proj_out` de cada `AnimateDiffTransformer3D` — a classe que o
    `MotionAdapter` do diffusers 0.31.0 monta, com 21 sítios no módulo destilado. É a
    última transformação antes do reshape que devolve o tensor ao formato de latente e do
    `output = hidden_states + residual`, então multiplicar ali escala só o que o módulo de
    movimento acrescenta, não a imagem. O gancho é reinstalado a cada chamada, e não
    guardado por cano: os handles anteriores saem do caminho (empilhar multiplicadores é o
    erro que a cache convidaria) e um pipeline novo nunca herda o "já instalado" do
    anterior. Reinstalar custa microssegundos contra os ~200 s da geração.

    A classe é conferida de propósito: `TransformerTemporalModel` tem o mesmo
    `proj_out`/residual e não aparece nenhum no cano de animação — apontar para ela
    entregou três gerações byte-idênticas antes de a contagem abaixo dizer zero.
    """
    from diffusers.models.unets.unet_motion_model import AnimateDiffTransformer3D

    unet = getattr(cano, "unet", None)
    temporais = [
        modulo for modulo in (unet.modules() if unet is not None else ())
        if isinstance(modulo, AnimateDiffTransformer3D) and hasattr(modulo, "proj_out")
    ]
    if not temporais and escala != ESCALA_MOVIMENTO:
        raise VisualError(
            f"O cano de animação não expõe um ramo de movimento para escalar; a escala "
            f"{escala} não teria efeito nenhum. Rode sem pedir escala ou com --visual imagem."
        )

    for handle in _ESCALA_HANDLEs:
        handle.remove()
    _ESCALA_HANDLEs.clear()

    def gancho(modulo, entrada, saida):
        return saida * escala

    for modulo in temporais:
        _ESCALA_HANDLEs.append(modulo.proj_out.register_forward_hook(gancho))
    return len(_ESCALA_HANDLEs)


def _fps_do_clipe(clipe: Path) -> float:
    saida = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=r_frame_rate", "-of", "default=nw=1:nk=1", str(clipe)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    ).stdout.strip()
    try:
        num, _, den = saida.partition("/")
        return float(num) / float(den or 1)
    except ValueError:
        return float(FPS_PADRAO)


def quadros_da_cauda(clipe: Path | str, quantidade: int = 1) -> list:
    """
    Os últimos `quantidade` quadros do clipe entregue, em PIL.

    Lê do MP4 e não dos PNGs do modelo porque o `montar_clipe_de_quadros` espelha o ciclo,
    estica o tempo e corta para 9:16: a cauda do arquivo é o que o espectador viu. A janela
    pede 0,5 s a mais que os quadros pedidos porque o GOP é de ~1 s e o FFmpeg decodifica
    do quadro-chave anterior — sobram quadros, a cauda é recortada à mão.
    """
    from PIL import Image

    origem = Path(clipe)
    if not origem.is_file():
        raise VisualError(f"Não achei o clipe {str(origem)!r} para ler a cauda.")
    if quantidade < 1:
        raise VisualError(f"Não há como ler {quantidade} quadros de {origem.name}.")
    fps = _fps_do_clipe(origem)
    janela = quantidade / max(fps, 1.0) + 0.5
    with tempfile.TemporaryDirectory() as td:
        resultado = subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-sseof", f"-{janela:.3f}", "-i", str(origem),
             "-fps_mode", "passthrough", str(Path(td) / "q_%04d.png")],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        achados = sorted(Path(td).glob("q_*.png"))
        if resultado.returncode != 0 or not achados:
            detalhe = (resultado.stderr or "").strip().splitlines()
            raise VisualError(
                f"O FFmpeg não leu a cauda de {origem.name}: "
                + (detalhe[-1] if detalhe else f"rc={resultado.returncode}")
            )
        return [Image.open(p).convert("RGB").copy() for p in achados[-quantidade:]]


def quadro_final(clipe: Path | str):
    """O último quadro do clipe entregue — a âncora de um frame só."""
    return quadros_da_cauda(clipe, 1)[0]


def _abrir_ancora(ancora: Path | str):
    """A imagem PIL de um quadro âncora, vindo caminho ou imagem."""
    from PIL import Image

    if isinstance(ancora, (str, Path)):
        png = Path(ancora)
        if not png.is_file():
            raise VisualError(f"Não achei o quadro âncora {str(png)!r}.")
        try:
            return Image.open(png).convert("RGB")
        except OSError as e:
            raise VisualError(
                f"O quadro âncora {str(png)!r} não é uma imagem legível: {e}"
            ) from None
    if hasattr(ancora, "convert"):
        return ancora.convert("RGB")
    raise VisualError(
        "O quadro âncora tem que ser uma imagem PIL, o caminho de um PNG ou o de um "
        f"clipe; {type(ancora).__name__} não é nenhum dos três."
    )


def _frames_da_ancora(ancora, quadros: int) -> list:
    """
    A âncora como `quadros` imagens: a cauda do clipe, uma lista de frames ou um frame.

    Um frame só é repetido nos `quadros` lugares — é o estado "cena parada" de onde o módulo
    de movimento tem que sair, e foi medido como o ponto em que a identidade segura e o
    corpo não. A cauda do clipe anterior entra inteira, com o movimento dela: o personagem
    vem junto e o novo gesto tem para onde ir. O que faltar repete o último quadro, que é o
    estado mais recente da cena.
    """
    if isinstance(ancora, (str, Path)) and Path(ancora).suffix.lower() in SUFIXOS_VIDEO:
        frames = quadros_da_cauda(ancora, quadros)
    elif isinstance(ancora, (list, tuple)):
        frames = [_abrir_ancora(item) for item in ancora]
    else:
        frames = [_abrir_ancora(ancora)]
    if not frames:
        raise VisualError("A âncora não tem nenhum quadro para condicionar a cena.")
    return frames[-quadros:] + [frames[-1]] * max(0, quadros - len(frames))


def _avisa_corte_do_codificador(cano, texto: str) -> None:
    """Avisa quando o codificador vai cortar a cauda do pedido.

    O `text_encoder` do SD1.5 é CLIP e trava em 77 tokens: o que passa não vira ruído,
    simplesmente não entra. Medido no short de 2026-12-24, 11 das 12 cenas passavam do
    orçamento e o trecho cortado era justamente o verbo da ação — é por isso que a cena
    se mexia sem fazer nada. O traço são 28 tokens, então a prosa do roteiro tem ~45.
    """
    tokenizer = getattr(cano, "tokenizer", None)
    limite = getattr(tokenizer, "model_max_length", None)
    if not isinstance(limite, int) or not 0 < limite <= 512:
        return
    try:
        total = len(tokenizer(texto, truncation=False).input_ids)
    except Exception:  # tokenizer sem o mesmo contrato não derruba a cena
        return
    if total > limite:
        print(
            f"[visual] o pedido tem {total} tokens e o codificador corta em {limite}: "
            "a cauda não chega ao modelo. Encurte a linha `Visual:` — o verbo é o que "
            "cai por último e é o que a cena mais precisa.",
            file=sys.stderr,
        )


def gerar_quadros(
    prompt: str,
    pasta: Path | str,
    modelo_base: Optional[str] = None,
    quadros: int = QUADROS_ANIMACAO,
    altura: int = ALTURA_ANIMACAO,
    largura: int = LARGURA_ANIMACAO,
    passos: Optional[int] = None,
    semente: Optional[int] = None,
    estilo: str = ESTILO_ANIMACAO,
    guia: Optional[float] = None,
    negativo: Optional[str] = NEGATIVO_ANIMACAO,
    escala: Optional[float] = None,
    movimento: str = MOVIMENTO_AUTO,
    ancora: Optional[Path | str] = None,
    forca: float = FORCA_CONDICIONAMENTO,
) -> list[Path]:
    """
    Texto -> sequência de quadros animados na GPU AMD, um PNG por quadro.

    `movimento` é `auto` por pilha: onde o torch é ROCm vai o V3 não destilado (25 passos,
    guia 8, medido em 38,1 s e 5,70 GB de pico para 16 quadros em 512²), onde é DirectML
    vai o Lightning destilado, que é o único que cabe no tempo daquele backend. `svd` troca de
    família — still forte sem condicionamento + SVD-XT, ver `_quadros_svd` — e nunca sai do
    `auto`, porque ninguém deve trocar de modelo sem pedir. Pedir
    `passos` e `guia` explicitamente manda sobre a receita do módulo.

    No Lightning os passos ficam em 4 porque o arquivo é destilado para essa conta — 8
    passos sem o módulo de 8 não é a mesma experiência — e `guia` em 1.0 pela medida
    (201,1 s contra 344,5 s a 1.6, com o quadro de 1.6 mais parado). `estilo` é a âncora de
    desenho animado que o roteiro não traz na prosa e vai DEPOIS do pedido: o codificador corta
    a 77 tokens, então o que está na frente é o que sobrevive, e sobreviver é o verbo. `modelo_base` vazio segue o módulo: o V3
    pede o toonyou (o SD1.5 fotográfico, a guia 8, fecha o quadro em estampa — medido acima) e
    o Lightning fica no SD1.5. `escala` é a amplitude do movimento:
    1.0 é o módulo cru, e o gancho multiplica só o ramo que o módulo acrescenta. Vazio, segue o
    caminho — `ESCALA_CONDICIONAMENTO` com âncora, `ESCALA_MOVIMENTO` sem. A primeira execução
    baixa o módulo.

    `ancora` é o que trava o personagem entre cenas: um PNG, uma imagem PIL, uma lista de
    frames ou o clipe da cena anterior (`gerar_quadros` pega a cauda dele). Com um frame só ele
    entra repetido nos `quadros` lugares — é o estado "cena parada" de onde o módulo de movimento
    sai, e medido em 2026-12-24 travou a POSE: o texugo balança, não varre. A cauda do clipe
    entra com o movimento dela, que é o espaço que o gesto novo precisa. `forca` é quanto do
    material é re-denoiseia (SDEdit): 1,0 joga a âncora fora, 0,0 congela nela. Sem âncora,
    texto → vídeo puro do ruído da `semente`.
    """
    movimento = _resolver_movimento(movimento)
    if movimento == "svd":
        if ancora is not None and not 0.0 < forca <= 1.0:
            raise VisualError(
                f"Com âncora, a força vai de 0 (não muda nada da cena anterior) a 1 (joga a "
                f"cena anterior fora); {forca} não é um valor pedível."
            )
        destino = Path(pasta)
        destino.mkdir(parents=True, exist_ok=True)
        # O tamanho do módulo manda quando o chamador não pediu um: 384×672 é a janela do
        # AnimateDiff, e o SVD tem a dele — 576×1024, que é o 9:16 exato do Short.
        if largura == LARGURA_ANIMACAO and altura == ALTURA_ANIMACAO:
            largura, altura = LARGURA_SVD, ALTURA_SVD
        if quadros == QUADROS_ANIMACAO:
            quadros = QUADROS_SVD
        return _quadros_svd(
            prompt,
            destino,
            modelo_base=modelo_base or MODELO_VISUAL_ANIMACAO,
            largura=largura,
            altura=altura,
            quadros=quadros,
            passos=passos or PASSOS_V3,
            guia=guia or GUIA_V3,
            negativo=negativo,
            semente=semente,
            estilo=estilo,
            ancora=ancora,
            forca=forca,
        )
    if modelo_base is None:
        modelo_base = MODELO_VISUAL_ANIMACAO if movimento == "v3" else MODELO_VISUAL_PADRAO
    if movimento == "v3":
        passos = PASSOS_V3 if passos is None else passos
        guia = GUIA_V3 if guia is None else guia
    else:
        passos = PASSOS_ANIMACAO if passos is None else passos
        guia = GUIA_ANIMACAO if guia is None else guia
        if passos not in PASSOS_DISPONIVEIS:
            raise VisualError(
                f"O módulo destilado sai para {PASSOS_DISPONIVEIS} passos; {passos} não "
                "tem arquivo. Use um dos números listados ou peça o V3."
            )
    if escala is None:
        # Com âncora o ramo tem folga para andar sem desfazer o sujeito; sem ela a escala
        # pedida é a do módulo cru, que é o que as receitas medidas da porta de texto usam.
        escala = ESCALA_CONDICIONAMENTO if ancora is not None else ESCALA_MOVIMENTO
    if not 0.0 < escala <= ESCALA_MOVIMENTO_MAX:
        raise VisualError(
            f"A escala de movimento tem que estar entre 0 (inclusive não: a cena para) "
            f"e {ESCALA_MOVIMENTO_MAX}; {escala} não é um valor pedível."
        )
    if ancora is not None and not 0.0 < forca <= 1.0:
        raise VisualError(
            f"Com âncora, a força vai de 0 (não muda nada da cena anterior) a 1 (joga a cena "
            f"anterior fora); {forca} não é um valor pedível."
        )
    frames = None if ancora is None else _frames_da_ancora(ancora, quadros)
    if frames is None:
        cano, dispositivo = _cano_animacao(modelo_base, passos, movimento)
    else:
        # Dois canos custam ~4,2 GB de pesos e a geração já picou 5,70 GB com um só, então
        # `_cano_condicionado` aposenta o outro ramo antes de montar — ver `_aposentar`.
        cano, dispositivo = _cano_condicionado(modelo_base, passos, movimento)
    _instalar_escala(cano, escala)
    try:
        import torch
    except ImportError as e:  # pragma: no cover - o cano acima já exige torch
        raise VisualError(f"Falta torch para a animação (detalhe: {e})") from None
    gerador = None
    if semente is not None:
        gerador = torch.Generator(device="cpu").manual_seed(semente)
    destino = Path(pasta)
    destino.mkdir(parents=True, exist_ok=True)
    texto = f"{prompt}, {estilo}" if estilo else prompt
    _avisa_corte_do_codificador(cano, texto)
    try:
        if frames is None:
            imagens = cano(
                texto,
                negative_prompt=negativo,
                guidance_scale=guia,
                num_inference_steps=passos,
                height=altura,
                width=largura,
                num_frames=quadros,
                generator=gerador,
            ).frames[0]
        else:
            # A cauda entra inteira e na ordem: o módulo de movimento tem de onde sair sem
            # congelar a POSE, que é o que o frame único repetido nos 16 lugares fazia. O que
            # re-denoiseia é o material animado, não um keyframe dele.
            imagens = cano(
                video=[frames],
                prompt=texto,
                negative_prompt=negativo,
                guidance_scale=guia,
                num_inference_steps=passos,
                strength=forca,
                height=altura,
                width=largura,
                generator=gerador,
            ).frames[0]
    except Exception as e:
        with suppress(OSError):
            destino.rmdir()
        raise VisualError(
            f"A GPU não animou a cena ({largura}x{altura}x{quadros}): {e or type(e).__name__}. "
            "Se foi falta de memória, rode com --visual imagem."
        ) from None
    caminhos = []
    for i, imagem in enumerate(imagens, 1):
        png = destino / f"{i:04d}.png"
        imagem.save(png)
        caminhos.append(png)
    return caminhos


def gerar_video(
    prompt: str,
    destino: Path | str,
    segundos: float,
    **opcoes,
) -> Path:
    """
    Texto -> clipe animado na faixa de vídeo: os quadros do modelo e a montagem.

    `opcoes` vai para `gerar_quadros`, incluindo `ancora` e `forca` quando a cena tem que
    nascer do clipe da cena 1; o contêiner sempre fecha no fps do projeto.
    Os PNGs são intermediário do clipe, não mídia do projeto: o `project.json` só
    aponta para o MP4, então a pasta sai junto com a montagem.
    """
    alvo = Path(destino)
    pasta = alvo.parent / f"{alvo.stem}_quadros"
    quadros = gerar_quadros(prompt, pasta, **opcoes)
    try:
        return montar_clipe_de_quadros(quadros, alvo, segundos)
    finally:
        with suppress(OSError):
            shutil.rmtree(pasta)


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


def montar_clipe_de_quadros(
    quadros: Sequence[Path | str],
    destino: Path | str,
    segundos: float,
    fps: int = FPS_PADRAO,
    nativo: int = FPS_ANIMACAO_PADRAO,
    largura: int = LARGURA_PADRAO,
    altura: int = ALTURA_PADRAO,
) -> Path:
    """
    Sequência de quadros -> clipe H.264 que se mexe durante toda a fala.

    O modelo entrega ~16 quadros, ou 1,3 s de movimento a 12 fps. Para cobrir a
    cena sem congelar o último quadro, o ciclo ganha a volta espelhada (ida e
    volta = 2,5 s) e é repetido as voltas que a fala pedir; `setpts` ajusta o resto
    — de 0,90 a 1,39 nas falas medidas de 3 a 5 s, que é o preço de casar com o tempo
    da voz. Os quadros do ciclo são escritos em pasta própria porque o `image2` lê por
    padrão numérico.
    A saída é `yuv420p` sem áudio: a fala já está na faixa a1 do projeto.
    """
    alvo = Path(destino)
    origem = [Path(q) for q in quadros]
    if not origem:
        raise VisualError("Não há quadros para montar o clipe.")
    faltando = [str(q) for q in origem if not q.is_file()]
    if faltando:
        raise VisualError(f"Faltam {len(faltando)} quadros da animação, ex.: {faltando[0]}")
    alvo.parent.mkdir(parents=True, exist_ok=True)

    ciclo = origem + origem[-2:0:-1] if len(origem) > 2 else origem
    pasta = alvo.parent / f"{alvo.stem}_ciclo"
    if pasta.is_dir():
        shutil.rmtree(pasta)
    pasta.mkdir(parents=True)
    for i, png in enumerate(ciclo, 1):
        shutil.copyfile(png, pasta / f"{i:04d}.png")

    duracao_ciclo = len(ciclo) / nativo
    totais = _quadros_na_faixa(segundos, fps)
    # O alvo é o contêiner, não a fala crua: se são 148 quadros, o `fps` do filtro
    # precisa de matéria para 148, não para 147,3.
    cobertos = totais / fps
    voltas = max(1, round(cobertos / duracao_ciclo))
    # N quadros ocupam N-1 intervalos: o último quadro do fonte pousa em
    # (voltas*N-1)/nativo, um intervalo antes da soma das voltas. Esticar até a soma
    # deixa o `fps` sem matéria no rabo e o clipe sai 1-3 quadros curto — 4,39 s de
    # fala viraram 4,33 s medidos. O fator vai até o vão real mais um quadro de folga,
    # e o `-frames:v` corta a sobra.
    valeta = (voltas * len(ciclo) - 1) / nativo
    fator = (cobertos + 1.0 / fps) / valeta
    filtro = (
        f"setpts=PTS*{fator:.6f},"
        f"scale={largura}:{altura}:flags=lanczos:force_original_aspect_ratio=increase,"
        f"crop={largura}:{altura},"
        f"fps={fps}"
    )
    comando = [
        "ffmpeg", "-y", "-stream_loop", str(voltas - 1), "-framerate", str(nativo),
        "-i", str(pasta / "%04d.png"), "-vf", filtro, "-frames:v", str(totais),
        "-c:v", "libx264", "-preset", "medium", "-crf", "18",
        "-pix_fmt", "yuv420p", "-an", str(alvo),
    ]
    try:
        resultado = subprocess.run(
            comando, capture_output=True, text=True, encoding="utf-8", errors="replace"
        )
    finally:
        shutil.rmtree(pasta, ignore_errors=True)
    if resultado.returncode != 0:
        detalhe = (resultado.stderr or "").strip().splitlines()
        raise VisualError(
            "O FFmpeg não montou o clipe animado: "
            + (detalhe[-1] if detalhe else f"rc={resultado.returncode}")
        )
    return alvo
