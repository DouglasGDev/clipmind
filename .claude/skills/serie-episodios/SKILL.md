---
name: serie-episodios
title: Séries animadas com elenco e história contínua
description: Série com elenco, cenários e vozes fixos, roteiro que lembra os episódios anteriores e vídeo gerado por IA.
triggers: série, serie, episódio, episodio, personagem, personagens, elenco, cenário, voz do personagem, locutor, narrador, roteiro contínuo, história, vídeo por IA, wan, flux, animação
tools: load_editor_skill, inspect_edit_project, validate_timeline
---

## 1. Objetivo
Produzir episódios que continuam uns aos outros: os mesmos personagens com a mesma cara e a mesma voz, cenários fixos, um roteiro num formato padrão e o vídeo animado por IA na própria máquina, montado pelo núcleo Remotion.

## 2. Quando usar
Quando o pedido fala em série, episódio, personagem que volta, voz por personagem ou "continuar a história". Para um Short solto, sem elenco fixo, use `shorts-pipeline`.

## 3. Diagnóstico antes de editar
- `python -m engine.serie listar` e `python -m engine.serie mostrar <serie>`: elenco, cenários e episódios que já existem.
- `python -m engine.serie historia <serie>`: o rumo, o que já aconteceu, os fios soltos e a caixa de ideias. Leia antes de escrever qualquer episódio.
- Vídeo por IA precisa do ComfyUI ao lado do repositório (ou em `CLIPMIND_COMFYUI_DIR`) com FLUX.2 klein 4B e Wan 2.2 TI2V 5B. Sincronia labial precisa ainda do Wan 2.2 S2V 14B, da LoRA de 4 passos, do wav2vec2 e do VAE 2.1 (em `ComfyUI/models` ou numa pasta apontada por `extra_model_paths.yaml`). Vozes criadas precisam de `ComfyUI/.venv-tts` e dos modelos Qwen3-TTS em `ComfyUI/models/qwen-tts`.

## 4. Procedimento
1. Criar: `python -m engine.serie criar "Nome" --premissa "..." --estilo animacao-3d --formato vertical`.
2. Elenco: `python -m engine.serie personagem <serie> "Nome" --descricao "appearance in English" --papel "jeito de falar" [--arte minha.png]`. Com `--arte` a sua imagem é a referência; `--padronizar` redesenha ela como ficha. Na tela, cada personagem e o narrador têm sotaque (São Paulo, Rio, Minas, Nordeste, Sul ou o da série) e podem copiar a voz de uma gravação de 10 a 20 s, com autorização de quem gravou.
3. Cenários: `python -m engine.serie cenario <serie> nome --descricao "the place, in English"`.
4. Ideias e rumo: `python -m engine.serie ideia <serie> "a coruja esconde um segredo"` e `historia <serie> --arco "para onde a série vai"`.
5. Roteiro: `python -m engine.serie roteiro <serie> "a ideia de hoje" --segundos 45` (LLM local) ou `novo <serie>` para escrever à mão; depois `validar <serie> ep001`.
6. Produzir: `python -m engine.serie produzir <serie> ep001` (com `--duracao 2:00` para um vídeo mais longo que as falas). Sai `project.json` (v1 vídeo, a1 uma voz por fala, s1 legenda na cor de quem fala, t1 título) e o MP4.
7. Tudo isso também está na interface: `python -m engine.server`, página `/series` (abas Episódios, História, Elenco, Cenários e Ajustes).

## 5. Critérios e parâmetros
- Formato do episódio (`series/<id>/episodios/ep001.md`): `# Título`, `Resumo:`, `Gancho:`, `Ideia:`, `Evolução: Nome — o que mudou`, `Duração: 2:00` (opcional), depois `## Cena N: cenario`, `Visual:` (inglês), `Ação:` (inglês: o trabalho que se vê), `Ação <id>:` (o que cada personagem faz), `Movimento:` (inglês), `Em cena:` e as falas `NOME: fala`. `NARRADOR:` é o locutor.
- Vertical 1080×1920 (gerado em 704×1280; planos com sincronia labial em 480×864) ou horizontal 1920×1080, 24 fps.
- Cada plano tem no máximo 5 s; o plano troca quando muda quem fala.
- A decupagem é automática, como numa novela: plano geral quando o lugar muda, médio, contra-plongée e por cima do ombro alternados, close na frase com exclamação, reação de quem ouve numa fala longa. Cada personagem fica sempre do mesmo lado da tela.
- Cena com `Ação:` abre no trabalho acontecendo (ou num detalhe das mãos) com a fala por cima; esses planos saem do modelo de movimento, sem sincronia labial, e as falas seguintes mantêm a pose de cada um.
- Com `Duração:` (ou o campo "Tempo do vídeo" na tela), o que passar das falas vira planos sem fala de uns 4 s, antes de cada fala: trabalho, detalhe das mãos, reação e objetos do lugar (estes parados, só com a câmera). O LLM local inventa o que mostrar e guarda em `episodios/<ep>/improviso.json`; apague o arquivo para inventar de novo. Vertical vai até 3 min.
- `Movimento: parado` numa cena mostra o quadro de abertura parado, só com a câmera se aproximando: é o conserto rápido quando a animação deforma mãos ou objetos.
- Narração sobre um lugar sem ninguém não passa pela IA de vídeo: o quadro fica parado e só a câmera se move (animado, o modelo inventava um bicho na sala).
- Refazer um episódio reaproveita a fala já gravada e os planos cujo pedido não mudou; só o que mudou volta para a placa.
- Voz criada (`qwen:<serie>-<personagem>`): descreva idade, timbre e jeito; ela fica gravada em `series/.vozes/` e é repetida em todo episódio.

## 6. Erros comuns
- Escrever episódio sem ler a memória da série: personagem esquece o que viveu.
- Cena sem `Ação:`, com os dois só conversando: o episódio sai parado.
- Não conferir o quadro da ação: o gerador pode repetir um personagem citado também dentro da frase da ação.
- `Visual:` em português ou com texto escrito na imagem: o modelo de imagem erra o bicho ou inventa letras.
- Dar a dois personagens a mesma voz e o mesmo tom.
- Rodar outro programa pesado na placa durante a produção: o gerador falha por falta de memória.

## 7. Checklist de qualidade
- Cada personagem tem ficha, voz e cor próprias.
- O episódio tem várias cenas, retoma um fio solto e termina com um gancho.
- A legenda não passa da fala e os títulos não se repetem.
- O vídeo foi assistido do começo ao fim antes de publicar.

## 8. Validação objetiva
- `python -m engine.serie validar <serie> <ep>` — aponta a linha do erro.
- `validate_timeline` no projeto criado — nenhum `error`.
- `episodios/<ep>/resultado.json` — duração, número de planos, minutos de produção e `a_conferir` (planos quase parados ou com as cores mudando, medidos por `engine.qualidade_visual`).
- `python -m engine.delivery output/<arquivo>.mp4 --medir` — loudness do arquivo final.

## 9. Limitações atuais do ClipMind
- O vídeo é gerado plano a plano: detalhes de roupa e cenário podem variar um pouco entre planos.
- A sincronia labial vale nos planos em que quem fala está grande no quadro; no plano geral e na narração a boca não é sincronizada. Com bicho o resultado varia: assista antes de publicar.
- O sotaque por região muda o vocabulário do roteiro e o pedido de voz criada; ele não garante a pronúncia. Para o sotaque de uma pessoa de verdade, copie a voz de uma gravação dela.
- A geração é lenta: minutos por plano na placa; um episódio curto leva dezenas de minutos e cada minuto a mais soma por volta de 1 h.
- Os trechos sem fala ficam em silêncio: o ClipMind não cria música nem som ambiente.
- O LLM local não recebe o formato obrigatório quando roda por CLI; revise o roteiro antes de produzir.
- Voz criada pela descrição pode puxar para o sotaque de Portugal; ouça antes de usar, ou fique com as vozes Kokoro e Piper em português do Brasil.
- Não há publicação automática em rede social.

## 10. Ferramentas e skills relacionadas
- `engine.serie` (CLI), `engine.serie_api` (API de `/series`), `engine.video_ia` (FLUX + Wan pelo ComfyUI), `engine.vozes` (Qwen3-TTS, Kokoro, Piper).
- Skills: `shorts-pipeline`, `storytelling-and-pacing`, `subtitles-and-captions`, `youtube-delivery`, `video-editor-core`.
