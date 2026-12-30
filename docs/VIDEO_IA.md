# Vídeo por IA

Como o ClipMind gera vídeo com modelos locais, no `--visual ia` do pipeline e nas
séries. O código está em [`engine/video_ia.py`](../engine/video_ia.py),
[`engine/comfy.py`](../engine/comfy.py),
[`engine/comfy_grafos.py`](../engine/comfy_grafos.py) e
[`engine/decupagem.py`](../engine/decupagem.py).

## Fases

| Fase | Modelo | Saída |
| --- | --- | --- |
| Ficha de personagem e cenário | FLUX.2 klein 4B | imagens de referência, salvas na série |
| Quadro de cada plano | FLUX.2 klein 4B com referências | um PNG por plano |
| Movimento sem o S2V instalado | Wan 2.2 TI2V 5B com LoRA Turbo (4 passos) | 704×1280, 24 fps, até 5 s |
| Fala com o rosto à vista | InfiniteTalk sobre Wan 2.1 I2V 14B, LoRA de 4 passos | 480×864, 25 fps, boca guiada pelo áudio |
| Outros planos | Wan 2.2 S2V 14B com LoRA de 4 passos | 480×864, 16 fps |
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
  para o modelo não transbordar para a RAM (no mínimo 3 GB), e pede 1 GB livre no pico
  com `--vram-headroom`, quando o ComfyUI conhece a opção;
- carrega o freio por temperatura (`engine/comfy_nos`), só para placa AMD no Windows: ele faz
  pausas entre os blocos do modelo para segurar o ponto mais quente perto de 90 °C. A conta é
  a mesma; só demora mais. `CLIPMIND_TEMPERATURA_ALVO` muda o alvo e `0` desliga;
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

Fala com a boca desenhada pelo modelo (opcional, usa também o `wan_2.1_vae` e o
`umt5_xxl` acima):

| Arquivo | Pasta | Tamanho | Repositório |
| --- | --- | --- | --- |
| `Wan2_1-I2V-14B-480p_fp8_e4m3fn_scaled_KJ.safetensors` | `diffusion_models` | 16,6 GB | `Kijai/WanVideo_comfy_fp8_scaled` |
| `wan2.1_infiniteTalk_single_fp16.safetensors` | `model_patches` | 5,1 GB | `Comfy-Org/Wan_2.1_ComfyUI_repackaged` |
| `clip_vision_h.safetensors` | `clip_vision` | 1,3 GB | `Comfy-Org/Wan_2.1_ComfyUI_repackaged` |
| `lightx2v_I2V_14B_480p_cfg_step_distill_rank64_bf16.safetensors` | `loras` | 0,7 GB | `Kijai/WanVideo_comfy` |
| `wav2vec2-chinese-base_fp16.safetensors` | `audio_encoders` | 0,2 GB | `Kijai/wav2vec2_safetensors` |

Som do lugar (opcional):

| Arquivo | Pasta | Tamanho | Repositório |
| --- | --- | --- | --- |
| `stable_audio_3_small_sfx.safetensors` | `checkpoints` | 2,3 GB | `Comfy-Org/stable-audio-3` |
| `stable_audio_3_small_music.safetensors` | `checkpoints` | 2,3 GB | `Comfy-Org/stable-audio-3` |
| `t5gemma_b_b_ul2.safetensors` | `text_encoders` | 1,2 GB | `Comfy-Org/stable-audio-3` |

A licença é a Stability AI Community License, gratuita para quem fatura menos de
US$ 1 milhão por ano; leia-a antes de uso comercial.

## Vozes

| Motor | Onde ficam os arquivos | Observação |
| --- | --- | --- |
| Chatterbox pt-BR | `ComfyUI/models/chatterbox-ptbr/` e ambiente `ComfyUI/.venv-chatterbox` | voz mais natural (`cb:`); copia o timbre de uma voz Piper ou de uma gravação; cerca de 3,2 GB; MIT, com marca inaudível de IA no áudio |
| Piper | `models/piper/*.onnx` | vozes `pt_BR`; roda no processador |
| Kokoro | `models/kokoro/` (`kokoro-v1.0.onnx`, `voices-v1.0.bin`) | requer `pip install kokoro-onnx` |
| Qwen3-TTS 1.7B | `ComfyUI/models/qwen-tts/` e ambiente `ComfyUI/.venv-tts` | cria voz por descrição e copia voz de gravação; cerca de 8,5 GB |

A voz Helena usada no exemplo é `pt_BR-helena-medium`
(`brunodbarros/piper-tts-pt_BR-helena-medium`, MIT). Copie a voz de uma pessoa só com
autorização dela.

A voz `cb:<voz do Piper>` usa como referência um parágrafo lido pela própria Piper, guardado
em `series/.vozes/cb-<nome>.wav`. Cada fala é conferida por transcrição e, se sair torta, é
gerada de novo com outra semente (até 3 vezes); os estalos soltos das pontas são cortados.

Toda fala sai com o mesmo compasso (`vozes.acertar_pausas`): as pontas mudas são cortadas e
uma parada dentro da fala dura no máximo 0,09 s. Ponto e exclamação no meio da fala viram
vírgula só na hora de falar, para a frase sair corrida (a legenda não muda). O intervalo entre falas fica por conta da
montagem (`PAUSA_FALA` e `FOLGA_CENA`). Fala já gravada de um episódio é reaproveitada como
está; apague a pasta `falas/` para gravar de novo.

## Decupagem

[`engine/decupagem.py`](../engine/decupagem.py) escolhe o plano de cada fala:

| Situação | Plano |
| --- | --- |
| lugar novo | geral |
| conversa | médio, contra-plongée e por cima do ombro, alternados |
| frase com exclamação | close |
| fala longa | reação de quem ouve |
| linha `Ação:` | o trabalho acontecendo (quem fala de frente, quem ouve de costas; quem só ouve em pé sai do quadro); na narração, também um detalhe das mãos |
| quem fala mexe na cabeça ou nas penas do outro | volta ao plano dos dois trabalhando |
| quem fala é uma ave | sempre de perto, do peito para cima (ou close) |

Cada personagem fica sempre do mesmo lado da tela; dois do mesmo plano nunca dividem o
lado. O elenco não tem limite, mas cada episódio desenha só quem está no roteiro dele, e um
plano mostra no máximo três. O pedido do quadro cita cada personagem uma única vez: citar
duas vezes faz o modelo desenhar dois.

Duas correções vieram de quadros conferidos um a um: o plano médio e o contra-plongée pedem
enquadramento da cintura para cima (de corpo inteiro o personagem subia no móvel ou vinha
duplicado), e "her head" num ofício vira a referência à imagem do outro (o modelo penteava
o próprio barbeiro).

Ave falando de longe ou de costas não parece falar: o bico é pequeno no quadro. Por
isso ela não entra em plano geral, por cima do ombro nem reação enquanto fala, e o
plano do ofício espera a fala do outro personagem. O plano de perto não cita o móvel
em que ela está sentada: "sentada na cadeira" num lado da tela desenhava uma segunda
cadeira.

## Sincronia labial

Onde alguém fala com um rosto à vista (médio, contra-plongée, close, por cima do ombro e o
plano do trabalho),
o clipe sai do InfiniteTalk (Wan 2.1 I2V 14B, LoRA de 4 passos): o quadro inicial e o
áudio da fala geram o plano a 25 fps, com a boca fazendo parte do corpo. Sem esses pesos,
o S2V anima o plano e a boca acompanha mal, sobretudo em bicho.

Só um rosto pode aparecer de frente nesses planos: com dois, o modelo mexia a boca dos
dois. Os outros (geral, detalhe, reação e narração) saem do Wan 2.2
S2V, que deforma menos os objetos que o 5B. A produção roda um modelo de cada vez: trocar
a cada plano recarregaria dezenas de GB.

No S2V, cada clipe começa borrado (pano e mãos "surgindo"); por isso o áudio entra meio segundo
antes e os 8 primeiros quadros são descartados. Os quadros a 16 fps são interpolados
para 24 fps com `minterpolate`; repetir quadros deixava o movimento aos trancos.

Pedidos de movimento amplo (bater asas, jogar um pano, penas voando, pular) produzem
objetos que se transformam. Escreva a `Ação:` com movimentos pequenos e lentos.

## Som do lugar

[`engine/som.py`](../engine/som.py) põe três camadas no áudio do clipe de cada cena:

| Camada | De onde vem | Nível |
| --- | --- | --- |
| ambiente | campo "Som do lugar" do cenário; vazio, é deduzido da descrição; `nenhum` desliga | −42 LUFS |
| rádio | campo "Música no rádio" do cenário; vazio, não há rádio | −32 LUFS, abaixa nas falas |
| ações | linha `Som:` de cada cena | −28 LUFS |

O som segue a cena: ponha só o que tem origem no que se vê, e desligue o rádio quando ele
não faz sentido (loja fechada, madrugada).

Ambiente e rádio ficam em `series/<id>/som/` e soam iguais em todo episódio; a música
continua de uma cena para a outra. Para usar um som seu, ponha ali
`<cenario>_ambiente.mp3` ou `<cenario>_radio.mp3` (também wav, flac, m4a ou ogg).

Um cenário com música ganha um rádio visível: a arte feita pelo app é editada para
incluí-lo (a anterior fica em `sem_radio.png`). Arte enviada por você só muda se usar
o botão **Colocar o rádio na imagem**.

A voz fica na faixa dela. No editor, o volume do clipe de vídeo é o volume do som do
lugar.

## Roteiro que prende

O episódio é escrito em duas etapas, a partir do que a série já contou (resumos, evolução dos
personagens, fios soltos, as falas do último episódio e, se existir, o guia
`series/<serie>/historia_secreta.md`, com a verdade por trás do mistério):

1. **Redator**: escreve seguindo as regras de `engine/envolvimento.py` (abertura no susto, cada
   cena piora o problema, mistério que demora, final cortado na fala de um personagem).
2. **Editor**: relê, recebe a lista do que falhou nas regras e reescreve. A versão nova só fica se
   não tiver mais defeitos que a anterior; sobrando defeito, há uma segunda rodada.

Quem escreve são os modelos grátis do OpenCode, sem login: a conta do criador não é usada e nenhum
modelo pago fica ao alcance. Se um falha ou chega ao limite, entra o próximo; se todos falham,
assume o modelo do LM Studio ou do Ollama deste PC, menos quando há vídeo na placa. Os textos da
série vão para o serviço do OpenCode; imagem, voz e vídeo continuam nesta máquina.

Num episódio já escrito e ainda sem vídeo, o botão **Deixar mais envolvente** roda só o editor:

```bash
python -m engine.serie melhorar <serie> ep007   # o texto anterior fica em ep007.bak
```

## Duração

O vídeo dura o que as falas durarem: tempo é roteiro, não plano mudo. Para um
episódio maior, escolha o tempo na página dele e clique em **Escrever mais falas**, ou:

```bash
python -m engine.serie alongar <serie> ep001 --duracao 1:00
```

O redator mantém as cenas, o que se vê em cada uma e o começo e o fim da história, e
desenvolve a conversa. O texto anterior fica em `ep001.bak`. O alvo é aproximado (conte
com uns 15% para mais ou para menos). O formato vertical vai até 3 min.

## Cache

Cada grafo enviado ao ComfyUI é identificado pelo conteúdo (prompt, semente, imagens
e parâmetros) e guardado em `state/cache_ia`. Refazer um episódio reaproveita a voz
já gravada e todos os planos cujo pedido não mudou.

Um plano que saiu deformado ganha outra tentativa sem mexer nos demais: crie
`episodios/<episodio>/cenas/tentativas.json` com o número do plano e a tentativa, por
exemplo `{"16": 1, "18": 1}`, e produza de novo. O número é o mesmo dos arquivos
`quadro_16.png` e `bruto_16.mp4`. Quando o defeito já está no quadro, `"q16": 1` redesenha só o
quadro daquele plano.

## Ajustes por cena

| Linha no roteiro | Efeito |
| --- | --- |
| `Visual:` | o que aparece (em inglês) |
| `Ação:` / `Ação <personagem>:` | o que se faz em cena |
| `Movimento:` | o que se mexe; `parado` mostra o quadro sem animar |
| `Som:` | o que se ouve das ações (em inglês) |
| `Ambiente:` | som de fundo só desta cena, no lugar do som do cenário; `nenhum` tira |
| `Rádio:` | `desligado` cala o rádio nesta cena; outro texto toca outra música |

`Movimento: parado` é o conserto rápido quando a animação deforma mãos ou objetos, mas o plano
parado também não mexe a boca: use só onde a ação importa mais que a fala.

## Problemas comuns

| Sintoma | Causa e saída |
| --- | --- |
| um plano leva muito mais que os outros | a placa está ocupada por outro programa; feche e produza de novo |
| falta de memória | reduza o que usa a placa ou passe `--reserve-vram` em `CLIPMIND_COMFYUI_FLAGS` |
| dois personagens iguais no quadro | a pose cita o personagem duas vezes ou um reflexo no espelho |
| objeto surgindo em cenário vazio | cenas sem personagem não devem ser animadas pela IA (o motor já deixa o quadro parado) |
