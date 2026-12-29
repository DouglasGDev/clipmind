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
- Vídeo por IA precisa do ComfyUI ao lado do repositório (ou em `CLIPMIND_COMFYUI_DIR`) com FLUX.2 klein 4B e Wan 2.2 TI2V 5B. O som do lugar precisa do Stable Audio 3 (small, efeitos e música). Escreva `Ação:` com movimentos pequenos e lentos, sem nada voando ou jogado: a IA de vídeo deforma. A boca no tempo da fala precisa do InfiniteTalk (Wan 2.1 I2V 14B, patch, clip_vision_h, LoRA de 4 passos e wav2vec2 chinês) e a animação estável do Wan 2.2 S2V 14B, com o VAE 2.1 (em `ComfyUI/models` ou numa pasta apontada por `extra_model_paths.yaml`). Vozes criadas precisam de `ComfyUI/.venv-tts` e dos modelos Qwen3-TTS em `ComfyUI/models/qwen-tts`.

## 4. Procedimento
1. Criar: `python -m engine.serie criar "Nome" --premissa "..." --estilo animacao-3d --formato vertical`.
2. Elenco: `python -m engine.serie personagem <serie> "Nome" --descricao "appearance in English" --papel "jeito de falar" [--arte minha.png]`. Com `--arte` a sua imagem é a referência; `--padronizar` redesenha ela como ficha. Na tela, cada personagem e o narrador têm sotaque (São Paulo, Rio, Minas, Nordeste, Sul ou o da série) e podem copiar a voz de uma gravação de 10 a 20 s, com autorização de quem gravou.
3. Cenários: `python -m engine.serie cenario <serie> nome --descricao "the place, in English" [--ambiente "how it sounds"] [--radio "instrumental music"]`. Com `--radio`, o cenário ganha um rádio visível que toca essa música.
4. Ideias e rumo: `python -m engine.serie ideia <serie> "a coruja esconde um segredo"` e `historia <serie> --arco "para onde a série vai"`.
5. Roteiro: `python -m engine.serie roteiro <serie> "a ideia de hoje" --segundos 70` (OpenCode grátis; o editor já revisa) ou `novo <serie>` para escrever à mão; depois `validar <serie> ep001`.
6. Produzir: `python -m engine.serie produzir <serie> ep001` (para um vídeo maior, antes: `alongar <serie> ep001 --duracao 1:00`, que escreve mais falas). Sai `project.json` (v1 vídeo, a1 uma voz por fala, s1 legenda na cor de quem fala, t1 título) e o MP4.
7. Tudo isso também está na interface: `python -m engine.server`, página `/series` (abas Episódios, História, Elenco, Cenários e Ajustes).

## 5. Critérios e parâmetros
- Formato do episódio (`series/<id>/episodios/ep001.md`): `# Título`, `Resumo:`, `Gancho:`, `Ideia:`, `Evolução: Nome — o que mudou`, `Duração: 2:00` (opcional), depois `## Cena N: cenario`, `Visual:` (inglês), `Ação:` (inglês: o trabalho que se vê), `Ação <id>:` (o que cada personagem faz), `Movimento:` (inglês), `Som:` (inglês: o que se ouve das ações), `Em cena:`, `Objetos:` (até 2 ids de objetos da série) e as falas `NOME: fala`. `NARRADOR:` é o locutor.
- Objetos (`python -m engine.serie objeto <serie> "Tesoura da sorte" "..."`): adereços com arte própria que voltam iguais e puxam a história. Entram nos planos abertos; no close só cabe o rosto.
- Capa para postar: sai junto com o vídeo (`output/<serie>_<ep>_capa.jpg`, 1080×1920). `python -m engine.serie capa <serie> <ep> --proxima` troca o quadro.
- Quem escreve: os modelos grátis do OpenCode, sem login (anexo, modo de planejamento, pasta vazia); se todos falham, o modelo deste PC, menos com vídeo na placa. Local só imagem, vídeo, voz, som e a tradução curta das descrições.
- Regras de envolvimento em `engine/envolvimento.py`: valem também para roteiro escrito à mão. Primeira fala no susto, de personagem que não é ave e com um objeto na mão; cada cena termina em piada, flagra ou pergunta; o mistério principal demora; a última fala é de um personagem, em ! ou ?. `python -m engine.serie melhorar <serie> ep007` relê e reforça um episódio pronto (o anterior fica em `.bak`).
- `historia_secreta.md`, na pasta da série, guarda a verdade do mistério: o redator lê e não entrega. Atualize quando a história andar.
- Vertical 1080×1920 (gerado em 704×1280; planos animados pelo S2V ou InfiniteTalk em 480×864) ou horizontal 1920×1080, 24 fps.
- Cada plano tem no máximo 5 s; o plano troca quando muda quem fala.
- O elenco não tem limite, e cada episódio desenha e grava só quem está no roteiro dele (`Em cena:` e as falas). Num plano aparecem no máximo 3. As vozes brasileiras instaladas são poucas: personagem novo pode repetir uma delas com outro tom.
- A decupagem é automática, como numa novela: plano geral quando o lugar muda, médio, contra-plongée e por cima do ombro alternados, close na frase com exclamação, reação de quem ouve numa fala longa. Cada personagem fica sempre do mesmo lado da tela. Ave falando fica sempre de perto, com o bico fechado no quadro inicial.
- Cena com `Ação:` abre no trabalho acontecendo, com quem fala de frente e quem ouve de costas, e quem só ouve em pé fica fora do quadro (na narração pode ser um detalhe das mãos), e as falas seguintes mantêm a pose de cada um. Se a cena abre com uma ave falando, o plano do trabalho vem na primeira fala do outro.
- `Duração:` (ou o campo "Tempo do vídeo" na tela) é o tamanho pedido ao roteirista, não enchimento: o vídeo dura o que as falas durarem, e nunca se completa o tempo com planos mudos. Para chegar lá, `alongar` (botão "Escrever mais falas") escreve mais conversa sem mexer no que se vê; o texto anterior fica em `ep001.bak`. Confira o roteiro novo antes de produzir.
- Som: ambiente e música no rádio são do cenário e se repetem em todo episódio; `Som:` é da cena, só com o que se vê ou acontece nela. `Ambiente:` troca o fundo numa cena (noite, chuva) e `Rádio: desligado` cala o rádio quando ele não faz sentido. Tudo entra baixo no áudio do clipe, e o rádio abaixa nas falas. Precisa dos modelos Stable Audio 3; sem eles o vídeo sai só com as vozes.
- `Movimento: parado` numa cena mostra o quadro de abertura parado, só com a câmera se aproximando: é o conserto rápido quando a animação deforma mãos ou objetos. A fala desse plano sai sem mexer a boca, então não use por padrão.
- Narração sobre um lugar sem ninguém não passa pela IA de vídeo: o quadro fica parado e só a câmera se move (animado, o modelo inventava um bicho na sala).
- Refazer um episódio reaproveita a fala já gravada e os planos cujo pedido não mudou; só o que mudou volta para a placa.
- Na linha `Ação <personagem>:`, não cite o outro (`toward the owl`, `beside him`): o desenho ganha um bicho a mais ou misturado.
- Plano deformado (`bruto_16.mp4`): `cenas/tentativas.json` com `{"16": 1}` anima só ele de novo; some 1 para tentar outra vez. Se o defeito já está no quadro (`quadro_16.png`), use `{"q16": 1}`: redesenha só aquele quadro. Não peça na pose um efeito solto no ar (sopro, vapor): o desenho vira fumaça.
- Voz natural (`cb:<voz do Piper>` ou `cb:<gravação>`): fala com o sotaque do Brasil pelo Chatterbox, copiando o timbre; é mais lenta de gerar. Ouça antes de trocar a voz de um personagem.
- Voz criada (`qwen:<serie>-<personagem>`): descreva idade, timbre e jeito; ela fica gravada em `series/.vozes/` e é repetida em todo episódio.

## 6. Erros comuns
- Escrever episódio sem ler a memória da série: personagem esquece o que viveu.
- Cena sem `Ação:`, com os dois só conversando: o episódio sai parado.
- Não conferir o quadro da ação: o gerador pode repetir um personagem citado também dentro da frase da ação.
- Descrição de bicho sem dizer que é bicho ("a male peacock barber"): sai uma pessoa fantasiada. Escreva "an anthropomorphic peacock bird, not a human". Cenário que cita gente ("an elderly lady's room") sai com a pessoa dentro: descreva o lugar vazio ("with no one in it").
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
- A boca acompanha a fala nos planos com um rosto à vista (InfiniteTalk); no plano geral, no detalhe, na reação e na narração ela não é sincronizada. Assista antes de publicar.
- O sotaque por região muda o vocabulário do roteiro e o pedido de voz criada; ele não garante a pronúncia. Para o sotaque de uma pessoa de verdade, copie a voz de uma gravação dela.
- A geração é lenta: minutos por plano na placa; cada fala de 3 s leva por volta de 7 min no InfiniteTalk e um episódio de 1 minuto passa de 2 h.
- Sem os modelos Stable Audio 3, os trechos sem fala ficam em silêncio.
- O modelo não recebe o formato obrigatório quando roda por CLI; revise o roteiro antes de produzir.
- Voz criada pela descrição pode puxar para o sotaque de Portugal; ouça antes de usar, ou fique com as vozes Kokoro e Piper em português do Brasil.
- Não há publicação automática em rede social.

## 10. Ferramentas e skills relacionadas
- `engine.serie` (CLI), `engine.serie_api` (API de `/series`), `engine.video_ia` (FLUX + Wan pelo ComfyUI), `engine.vozes` (Chatterbox, Qwen3-TTS, Kokoro, Piper).
- Skills: `shorts-pipeline`, `storytelling-and-pacing`, `subtitles-and-captions`, `youtube-delivery`, `video-editor-core`.
