# Vídeo por IA

Como o ClipMind gera vídeo com modelos locais, no `--visual ia` do pipeline e nas
séries. O código está em [`engine/video_ia.py`](../engine/video_ia.py),
[`engine/comfy.py`](../engine/comfy.py),
[`engine/comfy_grafos.py`](../engine/comfy_grafos.py),
[`engine/decupagem.py`](../engine/decupagem.py) e
[`engine/improviso.py`](../engine/improviso.py).

## Fases

| Fase | Modelo | Saída |
| --- | --- | --- |
| Ficha de personagem e cenário | FLUX.2 klein 4B | imagens de referência, salvas na série |
| Quadro de cada plano | FLUX.2 klein 4B com referências | um PNG por plano |
| Movimento | Wan 2.2 TI2V 5B com LoRA Turbo (4 passos) | 704×1280, 24 fps, até 5 s |
| Fala | Wan 2.2 S2V 14B com LoRA de 4 passos | 480×864, 16 fps, boca guiada pelo áudio |
| Acabamento | FFmpeg | 1080×1920 ou 1920×1080, 24 fps, duração exata da fala |
| Montagem | Remotion | vídeo, voz, legenda e título |

As fases não se intercalam: primeiro todos os quadros, depois todos os movimentos,
para a placa trocar de modelo o mínimo possível.

## ComfyUI

O ClipMind fala com o ComfyUI por HTTP e o sobe sozinho quando precisa. Ele espera a
pasta `ComfyUI` ao lado do repositório (ou `CLIPMIND_COMFYUI_DIR`), com um ambiente
virtual em `ComfyUI/.venv` que tenha PyTorch para a sua placa. Testado com ComfyUI
v0.50.0 e PyTorch ROCm no Windows.

Ao subir o servidor, o motor:

- define `TORCH_ROCM_AOTRITON_ENABLE_EXPERIMENTAL=1` e `MIOPEN_USER_DB_PATH`;
- mede a memória de vídeo que outros programas já usam e passa `--reserve-vram`,
  para o modelo não transbordar para a RAM;
- grava o log em `ComfyUI/clipmind-servidor.log`.

Flags extras vão em `CLIPMIND_COMFYUI_FLAGS`.

## Modelos

Baixe de cada repositório no Hugging Face e coloque na subpasta de `ComfyUI/models`
indicada. Outra unidade de disco pode ser usada com `extra_model_paths.yaml`.

| Arquivo | Pasta | Tamanho | Repositório |
| --- | --- | --- | --- |
| `flux-2-klein-4b-fp8.safetensors` | `diffusion_models` | 4,1 GB | `black-forest-labs/FLUX.2-klein-4b-fp8` |
| `qwen_3_4b_fp4_flux2.safetensors` | `text_encoders` | 3,8 GB | `Comfy-Org/flux2-klein-4B` |
| `flux2-vae.safetensors` | `vae` | 0,3 GB | `Comfy-Org/flux2-klein-4B` |
| `wan2.2_ti2v_5B_fp16.safetensors` | `diffusion_models` | 10,0 GB | `Comfy-Org/Wan_2.2_ComfyUI_Repackaged` |
| `umt5_xxl_fp8_e4m3fn_scaled.safetensors` | `text_encoders` | 6,7 GB | `Comfy-Org/Wan_2.1_ComfyUI_repackaged` |
| `wan2.2_vae.safetensors` | `vae` | 1,4 GB | `Comfy-Org/Wan_2.2_ComfyUI_Repackaged` |
| `Wan22_TI2V_5B_Turbo_lora_rank_adaptive_quantile_0.15_fp16.safetensors` | `loras` | 0,2 GB | `Kijai/WanVideo_comfy` |

Sincronia labial (opcional):

| Arquivo | Pasta | Tamanho | Repositório |
| --- | --- | --- | --- |
| `wan2.2_s2v_14B_fp8_scaled.safetensors` | `diffusion_models` | 16,4 GB | `Comfy-Org/Wan_2.2_ComfyUI_Repackaged` |
| `wan2.2_t2v_lightx2v_4steps_lora_v1.1_high_noise.safetensors` | `loras` | 1,2 GB | `Comfy-Org/Wan_2.2_ComfyUI_Repackaged` |
| `wav2vec2_large_english_fp16.safetensors` | `audio_encoders` | 0,6 GB | `Comfy-Org/Wan_2.2_ComfyUI_Repackaged` |
| `wan_2.1_vae.safetensors` | `vae` | 0,3 GB | `Comfy-Org/Wan_2.2_ComfyUI_Repackaged` |

## Vozes

| Motor | Onde ficam os arquivos | Observação |
| --- | --- | --- |
| Piper | `models/piper/*.onnx` | vozes `pt_BR`; roda no processador |
| Kokoro | `models/kokoro/` (`kokoro-v1.0.onnx`, `voices-v1.0.bin`) | requer `pip install kokoro-onnx` |
| Qwen3-TTS 1.7B | `ComfyUI/models/qwen-tts/` e ambiente `ComfyUI/.venv-tts` | cria voz por descrição e copia voz de gravação; cerca de 8,5 GB |

A voz Helena usada no exemplo é `pt_BR-helena-medium`
(`brunodbarros/piper-tts-pt_BR-helena-medium`, MIT). Copie a voz de uma pessoa só com
autorização dela.

## Decupagem

[`engine/decupagem.py`](../engine/decupagem.py) escolhe o plano de cada fala:

| Situação | Plano |
| --- | --- |
| lugar novo | geral |
| conversa | médio, contra-plongée e por cima do ombro, alternados |
| frase com exclamação | close |
| fala longa | reação de quem ouve |
| linha `Ação:` | o trabalho acontecendo ou detalhe das mãos, com a fala por cima |

Cada personagem fica sempre do mesmo lado da tela. O pedido do quadro cita cada
personagem uma única vez: citar duas vezes faz o modelo desenhar dois.

## Sincronia labial

Planos com rosto grande passam pelo Wan 2.2 S2V, que recebe o áudio da fala. O quadro
inicial precisa estar de boca fechada. A abertura é discreta, sobretudo em bicos.
Planos gerais, de ação e de narração não têm sincronia. Os quadros a 16 fps são
interpolados para 24 fps com `minterpolate`; repetir quadros deixava o movimento
aos trancos.

## Duração definida

Com `Duração: M:SS` no roteiro, o campo "Tempo do vídeo" na tela ou `--duracao`, o
tempo que passa das falas vira planos sem fala de cerca de 4 s, antes de cada fala:
ação, detalhe, reação e objetos do lugar (estes com o quadro parado e a câmera em
movimento). O LLM local propõe o conteúdo, que fica em `improviso.json` ao lado do
episódio; apague o arquivo para gerar outro. Sem LLM, o motor faz um rodízio com o
material da própria cena. O formato vertical vai até 3 min. Os planos acrescentados
não têm som: música e ambiente precisam ser postos no editor.

## Cache

Cada grafo enviado ao ComfyUI é identificado pelo conteúdo (prompt, semente, imagens
e parâmetros) e guardado em `state/cache_ia`. Refazer um episódio reaproveita a voz
já gravada e todos os planos cujo pedido não mudou.

## Ajustes por cena

| Linha no roteiro | Efeito |
| --- | --- |
| `Visual:` | o que aparece (em inglês) |
| `Ação:` / `Ação <personagem>:` | o que se faz em cena |
| `Movimento:` | o que se mexe; `parado` mostra o quadro sem animar |

`Movimento: parado` é o conserto rápido quando a animação deforma mãos ou objetos.

## Problemas comuns

| Sintoma | Causa e saída |
| --- | --- |
| um plano leva muito mais que os outros | a placa está ocupada por outro programa; feche e produza de novo |
| falta de memória | reduza o que usa a placa ou passe `--reserve-vram` em `CLIPMIND_COMFYUI_FLAGS` |
| dois personagens iguais no quadro | a pose cita o personagem duas vezes ou um reflexo no espelho |
| objeto surgindo em cenário vazio | cenas sem personagem não devem ser animadas pela IA (o motor já deixa o quadro parado) |
