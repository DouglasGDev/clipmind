"""
Os grafos do gerador, no formato de API, transcritos dos fluxos oficiais do ComfyUI
(`video_wan2_2_5B_ti2v`, `video_wan2_2_14B_s2v`, `image_flux2_klein_image_edit_4b_distilled` e
`audio_stable_audio_3_medium`, aqui com os modelos pequenos).
"""
from __future__ import annotations

from typing import Optional, Sequence

WAN_MODELO = "wan2.2_ti2v_5B_fp16.safetensors"
WAN_TEXTO = "umt5_xxl_fp8_e4m3fn_scaled.safetensors"
WAN_VAE = "wan2.2_vae.safetensors"
WAN_TURBO = "Wan22_TI2V_5B_Turbo_lora_rank_adaptive_quantile_0.15_fp16.safetensors"
FLUX_MODELO = "flux-2-klein-4b-fp8.safetensors"
FLUX_TEXTO = "qwen_3_4b_fp4_flux2.safetensors"
FLUX_VAE = "flux2-vae.safetensors"

FPS_VIDEO = 24
QUADROS_MAX = 121  # 5,04 s: o que o 5B foi treinado para entregar de uma vez
# Sincronia labial: o Wan 2.2 S2V anima o quadro a partir do áudio da fala
FALA_MODELO = "wan2.2_s2v_14B_fp8_scaled.safetensors"
FALA_LORA = "wan2.2_t2v_lightx2v_4steps_lora_v1.1_high_noise.safetensors"
FALA_OUVIDO = "wav2vec2_large_english_fp16.safetensors"
FALA_VAE = "wan_2.1_vae.safetensors"
FALA_FPS = 16
# InfiniteTalk: a fala desenhada pelo modelo, sobre o Wan 2.1 I2V
CONVERSA_MODELO = "Wan2_1-I2V-14B-480p_fp8_e4m3fn_scaled_KJ.safetensors"
CONVERSA_PATCH = "wan2.1_infiniteTalk_single_fp16.safetensors"
CONVERSA_LORA = "lightx2v_I2V_14B_480p_cfg_step_distill_rank64_bf16.safetensors"
CONVERSA_OUVIDO = "wav2vec2-chinese-base_fp16.safetensors"
CONVERSA_VISAO = "clip_vision_h.safetensors"
CONVERSA_FPS = 25
# Som do lugar: Stable Audio 3 pequeno, um para efeitos e ambiente e outro para música
SOM_EFEITOS = "stable_audio_3_small_sfx.safetensors"
SOM_MUSICA = "stable_audio_3_small_music.safetensors"
SOM_TEXTO = "t5gemma_b_b_ul2.safetensors"


def grafo_imagem(
    pedido: str,
    *,
    largura: int,
    altura: int,
    semente: int,
    referencias: Sequence[str] = (),
    passos: int = 4,
    prefixo: str = "clipmind/quadro",
) -> dict:
    """FLUX.2 klein: texto → imagem, com zero ou mais imagens de referência do personagem."""
    g: dict = {
        "modelo": {"class_type": "UNETLoader",
                   "inputs": {"unet_name": FLUX_MODELO, "weight_dtype": "default"}},
        "clip": {"class_type": "CLIPLoader",
                 "inputs": {"clip_name": FLUX_TEXTO, "type": "flux2", "device": "default"}},
        "vae": {"class_type": "VAELoader", "inputs": {"vae_name": FLUX_VAE}},
        "texto": {"class_type": "CLIPTextEncode", "inputs": {"text": pedido, "clip": ["clip", 0]}},
        "vazio": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["texto", 0]}},
    }
    positivo, negativo = ["texto", 0], ["vazio", 0]
    for i, nome in enumerate(referencias):
        g[f"ref{i}"] = {"class_type": "LoadImage", "inputs": {"image": nome}}
        g[f"ref{i}_escala"] = {
            "class_type": "ImageScaleToTotalPixels",
            "inputs": {"image": [f"ref{i}", 0], "upscale_method": "lanczos",
                       "megapixels": 1.0, "resolution_steps": 1},
        }
        g[f"ref{i}_latente"] = {"class_type": "VAEEncode",
                                "inputs": {"pixels": [f"ref{i}_escala", 0], "vae": ["vae", 0]}}
        g[f"ref{i}_pos"] = {"class_type": "ReferenceLatent",
                            "inputs": {"conditioning": positivo, "latent": [f"ref{i}_latente", 0]}}
        g[f"ref{i}_neg"] = {"class_type": "ReferenceLatent",
                            "inputs": {"conditioning": negativo, "latent": [f"ref{i}_latente", 0]}}
        positivo, negativo = [f"ref{i}_pos", 0], [f"ref{i}_neg", 0]
    g.update({
        "ruido": {"class_type": "RandomNoise", "inputs": {"noise_seed": semente}},
        "guia": {"class_type": "CFGGuider",
                 "inputs": {"model": ["modelo", 0], "positive": positivo,
                            "negative": negativo, "cfg": 1.0}},
        "amostrador": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "euler"}},
        "sigmas": {"class_type": "Flux2Scheduler",
                   "inputs": {"steps": passos, "width": largura, "height": altura}},
        "latente": {"class_type": "EmptyFlux2LatentImage",
                    "inputs": {"width": largura, "height": altura, "batch_size": 1}},
        "amostra": {"class_type": "SamplerCustomAdvanced",
                    "inputs": {"noise": ["ruido", 0], "guider": ["guia", 0],
                               "sampler": ["amostrador", 0], "sigmas": ["sigmas", 0],
                               "latent_image": ["latente", 0]}},
        "decodifica": {"class_type": "VAEDecode",
                       "inputs": {"samples": ["amostra", 0], "vae": ["vae", 0]}},
        "salva": {"class_type": "SaveImage",
                  "inputs": {"images": ["decodifica", 0], "filename_prefix": prefixo}},
    })
    return g


def grafo_video(
    imagem: str,
    pedido: str,
    *,
    largura: int,
    altura: int,
    quadros: int,
    semente: int,
    negativo: str,
    passos: int = 4,
    cfg: float = 1.0,
    deslocamento: float = 8.0,
    turbo: Optional[str] = WAN_TURBO,
    prefixo: str = "clipmind/clipe",
) -> dict:
    """Wan 2.2 TI2V 5B: imagem inicial + descrição do movimento → MP4 a 24 fps."""
    g: dict = {
        "modelo": {"class_type": "UNETLoader",
                   "inputs": {"unet_name": WAN_MODELO, "weight_dtype": "default"}},
        "clip": {"class_type": "CLIPLoader",
                 "inputs": {"clip_name": WAN_TEXTO, "type": "wan", "device": "default"}},
        "vae": {"class_type": "VAELoader", "inputs": {"vae_name": WAN_VAE}},
    }
    fonte = ["modelo", 0]
    if turbo:
        g["turbo"] = {"class_type": "LoraLoaderModelOnly",
                      "inputs": {"model": fonte, "lora_name": turbo, "strength_model": 1.0}}
        fonte = ["turbo", 0]
    g.update({
        "amostragem": {"class_type": "ModelSamplingSD3",
                       "inputs": {"model": fonte, "shift": deslocamento}},
        "positivo": {"class_type": "CLIPTextEncode", "inputs": {"text": pedido, "clip": ["clip", 0]}},
        "negativo": {"class_type": "CLIPTextEncode",
                     "inputs": {"text": negativo, "clip": ["clip", 0]}},
        "inicio": {"class_type": "LoadImage", "inputs": {"image": imagem}},
        "latente": {"class_type": "Wan22ImageToVideoLatent",
                    "inputs": {"vae": ["vae", 0], "width": largura, "height": altura,
                               "length": quadros, "batch_size": 1, "start_image": ["inicio", 0]}},
        "amostra": {"class_type": "KSampler",
                    "inputs": {"model": ["amostragem", 0], "positive": ["positivo", 0],
                               "negative": ["negativo", 0], "latent_image": ["latente", 0],
                               "seed": semente, "steps": passos, "cfg": cfg,
                               "sampler_name": "uni_pc", "scheduler": "simple", "denoise": 1.0}},
        # Bloco fixo de 256 px cobrindo o clipe inteiro no tempo. Medido em 2026-12-24 na
        # RX 9060 XT, latente de 9 quadros: 256 px = 0,7 s, 512 px = 8,7 s — o custo da
        # convolução 3D dispara com a área, e em 704×1280 sem bloco o MIOpen pede 18,56 GiB.
        # Fatiar no tempo só repetia trabalho: 121 quadros num bloco de 256 px custam 8,2 s.
        # O modo automático do `VAEDecode` cresce o bloco até estourar, por isso é explícito.
        "decodifica": {"class_type": "VAEDecodeTiled",
                       "inputs": {"samples": ["amostra", 0], "vae": ["vae", 0],
                                  "tile_size": 256, "overlap": 32,
                                  "temporal_size": 4096, "temporal_overlap": 8}},
        "monta": {"class_type": "CreateVideo",
                  "inputs": {"images": ["decodifica", 0], "fps": FPS_VIDEO}},
        "salva": {"class_type": "SaveVideo",
                  "inputs": {"video": ["monta", 0], "filename_prefix": prefixo,
                             "format": "auto", "codec": "auto"}},
    })
    return g


def grafo_fala(
    imagem: str,
    audio: str,
    pedido: str,
    *,
    largura: int,
    altura: int,
    quadros: int,
    semente: int,
    negativo: str,
    passos: int = 4,
    cfg: float = 1.0,
    descarte: int = 0,
    prefixo: str = "clipmind/fala",
) -> dict:
    """
    Wan 2.2 S2V 14B: quadro inicial + áudio da fala → MP4 a 16 fps com a boca em sincronia.

    O VAE queima o primeiro quadro; como no fluxo oficial, o primeiro latente é repetido antes
    de decodificar e os quadros a mais (4) saem, sem deslocar a imagem em relação ao áudio.
    `descarte` tira mais quadros do começo: quem chama começa o áudio mais cedo na mesma medida.
    """
    return {
        "modelo": {"class_type": "UNETLoader",
                   "inputs": {"unet_name": FALA_MODELO, "weight_dtype": "default"}},
        "turbo": {"class_type": "LoraLoaderModelOnly",
                  "inputs": {"model": ["modelo", 0], "lora_name": FALA_LORA,
                             "strength_model": 1.0}},
        "amostragem": {"class_type": "ModelSamplingSD3",
                       "inputs": {"model": ["turbo", 0], "shift": 8.0}},
        "clip": {"class_type": "CLIPLoader",
                 "inputs": {"clip_name": WAN_TEXTO, "type": "wan", "device": "default"}},
        "vae": {"class_type": "VAELoader", "inputs": {"vae_name": FALA_VAE}},
        "positivo": {"class_type": "CLIPTextEncode", "inputs": {"text": pedido, "clip": ["clip", 0]}},
        "negativo": {"class_type": "CLIPTextEncode",
                     "inputs": {"text": negativo, "clip": ["clip", 0]}},
        "ouvido": {"class_type": "AudioEncoderLoader",
                   "inputs": {"audio_encoder_name": FALA_OUVIDO}},
        "som": {"class_type": "LoadAudio", "inputs": {"audio": audio}},
        "escuta": {"class_type": "AudioEncoderEncode",
                   "inputs": {"audio_encoder": ["ouvido", 0], "audio": ["som", 0]}},
        "inicio": {"class_type": "LoadImage", "inputs": {"image": imagem}},
        "fala": {"class_type": "WanSoundImageToVideo",
                 "inputs": {"positive": ["positivo", 0], "negative": ["negativo", 0],
                            "vae": ["vae", 0], "width": largura, "height": altura,
                            "length": quadros, "batch_size": 1,
                            "audio_encoder_output": ["escuta", 0], "ref_image": ["inicio", 0]}},
        "amostra": {"class_type": "KSampler",
                    "inputs": {"model": ["amostragem", 0], "positive": ["fala", 0],
                               "negative": ["fala", 1], "latent_image": ["fala", 2],
                               "seed": semente, "steps": passos, "cfg": cfg,
                               "sampler_name": "uni_pc", "scheduler": "simple", "denoise": 1.0}},
        "primeiro": {"class_type": "LatentCut",
                     "inputs": {"samples": ["amostra", 0], "dim": "t", "index": 0, "amount": 1}},
        "dobrado": {"class_type": "LatentConcat",
                    "inputs": {"samples1": ["primeiro", 0], "samples2": ["amostra", 0], "dim": "t"}},
        "decodifica": {"class_type": "VAEDecodeTiled",
                       "inputs": {"samples": ["dobrado", 0], "vae": ["vae", 0],
                                  "tile_size": 256, "overlap": 32,
                                  "temporal_size": 4096, "temporal_overlap": 8}},
        "apara": {"class_type": "ImageFromBatch",
                  "inputs": {"image": ["decodifica", 0], "batch_index": 4 + descarte,
                             "length": 4096}},
        "monta": {"class_type": "CreateVideo",
                  "inputs": {"images": ["apara", 0], "fps": FALA_FPS}},
        "salva": {"class_type": "SaveVideo",
                  "inputs": {"video": ["monta", 0], "filename_prefix": prefixo,
                             "format": "auto", "codec": "auto"}},
    }


def grafo_conversa(
    imagem: str,
    audio: str,
    pedido: str,
    *,
    largura: int,
    altura: int,
    quadros: int,
    semente: int,
    passos: int = 6,
    prefixo: str = "clipmind/conversa",
) -> dict:
    """
    InfiniteTalk (Wan 2.1 I2V 14B): quadro inicial + áudio da fala → MP4 a 25 fps.

    A boca sai do próprio modelo, junto com o corpo, e o áudio começa no primeiro quadro.
    """
    return {
        "modelo": {"class_type": "UNETLoader",
                   "inputs": {"unet_name": CONVERSA_MODELO, "weight_dtype": "default"}},
        "turbo": {"class_type": "LoraLoaderModelOnly",
                  "inputs": {"model": ["modelo", 0], "lora_name": CONVERSA_LORA,
                             "strength_model": 1.0}},
        "remendo": {"class_type": "ModelPatchLoader", "inputs": {"name": CONVERSA_PATCH}},
        "clip": {"class_type": "CLIPLoader",
                 "inputs": {"clip_name": WAN_TEXTO, "type": "wan", "device": "default"}},
        "vae": {"class_type": "VAELoader", "inputs": {"vae_name": FALA_VAE}},
        "positivo": {"class_type": "CLIPTextEncode", "inputs": {"text": pedido, "clip": ["clip", 0]}},
        "negativo": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["positivo", 0]}},
        "visao": {"class_type": "CLIPVisionLoader", "inputs": {"clip_name": CONVERSA_VISAO}},
        "inicio": {"class_type": "LoadImage", "inputs": {"image": imagem}},
        "olhar": {"class_type": "CLIPVisionEncode",
                  "inputs": {"clip_vision": ["visao", 0], "image": ["inicio", 0], "crop": "none"}},
        "ouvido": {"class_type": "AudioEncoderLoader",
                   "inputs": {"audio_encoder_name": CONVERSA_OUVIDO}},
        "som": {"class_type": "LoadAudio", "inputs": {"audio": audio}},
        "escuta": {"class_type": "AudioEncoderEncode",
                   "inputs": {"audio_encoder": ["ouvido", 0], "audio": ["som", 0]}},
        "conversa": {"class_type": "WanInfiniteTalkToVideo",
                     "inputs": {"mode": "single_speaker", "model": ["turbo", 0],
                                "model_patch": ["remendo", 0], "positive": ["positivo", 0],
                                "negative": ["negativo", 0], "vae": ["vae", 0],
                                "width": largura, "height": altura, "length": quadros,
                                "clip_vision_output": ["olhar", 0], "start_image": ["inicio", 0],
                                "audio_encoder_output_1": ["escuta", 0],
                                "motion_frame_count": 9, "audio_scale": 1.0}},
        "ruido": {"class_type": "RandomNoise", "inputs": {"noise_seed": semente}},
        "guia": {"class_type": "CFGGuider",
                 "inputs": {"model": ["conversa", 0], "positive": ["conversa", 1],
                            "negative": ["conversa", 2], "cfg": 1.0}},
        "metodo": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "euler"}},
        "sigmas": {"class_type": "BasicScheduler",
                   "inputs": {"model": ["conversa", 0], "scheduler": "normal", "steps": passos,
                              "denoise": 1.0}},
        "amostra": {"class_type": "SamplerCustomAdvanced",
                    "inputs": {"noise": ["ruido", 0], "guider": ["guia", 0],
                               "sampler": ["metodo", 0], "sigmas": ["sigmas", 0],
                               "latent_image": ["conversa", 3]}},
        "decodifica": {"class_type": "VAEDecodeTiled",
                       "inputs": {"samples": ["amostra", 0], "vae": ["vae", 0],
                                  "tile_size": 256, "overlap": 32,
                                  "temporal_size": 4096, "temporal_overlap": 8}},
        "monta": {"class_type": "CreateVideo",
                  "inputs": {"images": ["decodifica", 0], "fps": CONVERSA_FPS}},
        "salva": {"class_type": "SaveVideo",
                  "inputs": {"video": ["monta", 0], "filename_prefix": prefixo,
                             "format": "auto", "codec": "auto"}},
    }


def grafo_traducao(texto: str, contexto: str = "") -> dict:
    """
    Português → inglês no Qwen3 4B que o FLUX já usa como codificador de texto.

    Medido em 2026-12-24: 37 s com o carregamento; os itens seguintes aproveitam o modelo.
    """
    return {
        "clip": {"class_type": "CLIPLoader",
                 "inputs": {"clip_name": FLUX_TEXTO, "type": "flux2", "device": "default"}},
        "gera": {"class_type": "TextGenerate",
                 "inputs": {"clip": ["clip", 0], "max_length": 256, "sampling_mode": "off",
                            "thinking": False, "use_default_template": True,
                            "prompt": "Translate this Portuguese visual description to English. "
                                      "Keep every detail, add nothing. Reply with the "
                                      "translation only."
                                      + (f"\n\nThe characters are:\n{contexto}" if contexto else "")
                                      + f"\n\nPortuguese: {texto}\nEnglish:"}},
        "mostra": {"class_type": "PreviewAny", "inputs": {"source": ["gera", 0]}},
    }


def grafo_som(
    pedido: str,
    *,
    segundos: float,
    semente: int,
    modelo: str = SOM_EFEITOS,
    passos: int = 8,
    prefixo: str = "clipmind/som",
) -> dict:
    """Stable Audio 3: texto → FLAC estéreo com a duração pedida."""
    return {
        "modelo": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": modelo}},
        "clip": {"class_type": "CLIPLoader",
                 "inputs": {"clip_name": SOM_TEXTO, "type": "stable_audio", "device": "default"}},
        "positivo": {"class_type": "CLIPTextEncode", "inputs": {"text": pedido, "clip": ["clip", 0]}},
        "negativo": {"class_type": "CLIPTextEncode", "inputs": {"text": "", "clip": ["clip", 0]}},
        "latente": {"class_type": "EmptyLatentAudio",
                    "inputs": {"seconds": segundos, "batch_size": 1}},
        "amostra": {"class_type": "KSampler",
                    "inputs": {"model": ["modelo", 0], "positive": ["positivo", 0],
                               "negative": ["negativo", 0], "latent_image": ["latente", 0],
                               "seed": semente, "steps": passos, "cfg": 1.0,
                               "sampler_name": "lcm", "scheduler": "simple", "denoise": 1.0}},
        "decodifica": {"class_type": "VAEDecodeAudio",
                       "inputs": {"samples": ["amostra", 0], "vae": ["modelo", 2]}},
        "salva": {"class_type": "SaveAudio",
                  "inputs": {"audio": ["decodifica", 0], "filename_prefix": prefixo}},
    }
