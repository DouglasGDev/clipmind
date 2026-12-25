---
name: shorts-pipeline
title: Pipeline de Shorts (núcleo Remotion)
description: Fluxo do ClipMind 2.0 para produzir um Short 1080x1920 a partir do project.json, renderizado pelo núcleo Remotion com presets YouTube 2026.
triggers: short, shorts, pipeline, remotion, 9:16, 1080x1920, vertical, render remotion, studio, project.json
tools: inspect_edit_project, analyze_timeline_clip, add_timeline_clip, add_timeline_text, add_timeline_subtitles, trim_timeline_clip, set_timeline_clip, validate_timeline, load_editor_skill
---

## 1. Objetivo
Produzir um Short 1080×1920, 30 ou 60 fps, até 180 s, renderizado pelo núcleo Remotion (composição `Timeline`) a partir do project.json que o motor escreve. A timeline é editada pelas ferramentas do motor; o render é o do Remotion, com presets de bitrate, codec e zonas seguras do YouTube.

## 2. Quando usar
Sempre que o destino for um Short do YouTube no fluxo novo (ClipMind 2.0). Também vale para 16:9 trocando o preset de formato. Não use para o render FFmpeg legado (`render_timeline`) nem para upload — o upload não existe aqui.

## 3. Diagnóstico antes de editar
- `inspect_edit_project`: faixas, ids, tempos reais, resolução e fps do projeto.
- Se o corte depender de conteúdo, meça antes: `analyze_timeline_clip` com kind="silence", "scenes", "loudness" ou "peaks".
- Confira as settings: para Shorts precisam ser 1080×1920 e fps 30 ou 60; duração total ≤ 180 s.
- Verifique que a mídia de cada clipe é alcançável pelo servidor de mídia (raiz do repositório, pasta do projeto ou `CLIPMIND_MEDIA_ROOTS`).

## 4. Procedimento
1. Do zero (prompt → roteiro → voz → project.json → render → entrega):
   `python -m engine.pipeline "ideia do short" --segundos 40`
   São seis etapas reais e encadeadas: LLM local (`engine.llm`), Piper TTS, legenda SRT com o timing das palavras, `settings.background`, timeline pelo motor e o render do núcleo. `--sem-render` para no project.json; `--tema` escolhe a paleta (`none` = preto); vazio = a paleta sai de um hash do prompt, então a mesma ideia sempre cai no mesmo fundo. `--visual video` escreve animação de verdade por cena na GPU AMD (AnimateDiff escolhido pela pilha: V3 não-destilado onde há ROCm — 16 quadros, 25 passos, guia 8,0, ~34 s de GPU por cena em 384×672 — e Lightning destilado onde é DirectML — 4 passos, guia 1,0) e `--visual imagem` é a porta leve — um quadro SD1.5 + push-in; a flag sozinha vale `video` e o seletor **Visual por cena** da página `/editor` faz o mesmo. Sem a pilha de GPU a etapa falha com a mensagem do que falta, não cai em fundo falso. Uma semente só vale para o roteiro inteiro (`semente_do_roteiro`, derivada do título por sha256): ruído inicial diferente por cena troca o traço do personagem, e o roteiro reproduz o mesmo visual.
   1b. **Um personagem por `Visual:`.** Dois sujeitos no mesmo quadro foi medido duas vezes: a anatomia até segura, mas os personagens viram figuras genéricas e a identidade se perde — e a deriva de paleta dentro da cena sobe de 0,132 para 0,177 nos mesmos 16 quadros crus da mesma receita. A conversa entre dois personagens se resolve em **contra-plano**: uma cena para cada um, alternando o olhar (`looking just past the left edge of the frame` / `right`), com o personagem descrito pelas mesmas palavras em todas as cenas.
1c. **Nenhuma palavra de estampa no `Visual:`.** "striped", "spotted", "checkered" e afins vazam para o quadro inteiro: medido na mesma semente, o barbeiro foi de Δ 29,93 (avental azul) a 78,47 (avental listrado) com o fundo virando zebra. Descreva cor e material, não padrão.
   1c. Antes do render, `controlar_visuais` (`engine/qualidade_visual.py`) corta 4 quadros de cada MP4 entregue e mede duas réguas: `movimento` (|Δluma| entre vizinhos — pega quadro congelado) e `deriva` (distância de paleta do primeiro quadro ao pior dos demais — pega o derretimento). O veredito sai no progresso (`controle visual segurou|QUEBROU`) e no resumo JSON em `controle_visual`, com o nome de cada arquivo. A distância de paleta *entre* cenas é informativa e não gateia: o caso deformado ficou mais parecido entre cenas que o caso bom.
2. Editando à mão, monte a timeline com as ferramentas (`create_edit_project`, `add_timeline_clip`, `add_timeline_text`, `add_timeline_subtitles`, `trim_timeline_clip`), valide com `validate_timeline` e corrija todo `error`.
3. Renderize pelo núcleo Remotion, a partir da raiz do repositório:
   `npm run render:project -- projects/<id>/project.json --format shorts`
   O script sobe um servidor de mídia efêmero com Range, valida o formato (resolução, duração, fps), passa `colorSpace: bt709` e escreve em `output/<nome>_shorts.mp4`. opções: `--preview <seg>`, `--frame <n>` (PNG de um quadro), `--safe-zones`, `--scale`, `--crf`, `--force`.
4. Um quadro só serve para conferir composição antes de gastar o render inteiro:
   `npm run render:project -- projects/<id>/project.json saida.png --frame 45`
5. Feche a entrega: `python -m engine.delivery output/<arquivo>.mp4` normaliza para −14 LUFS no lugar e mede de volta; `--medir` só mede. O `engine.pipeline.renderizar` já chama isso — só pule quando o alvo for outro.
6. Para previsualizar antes de renderizar: `npm run media` em um terminal (sobe a mídia em http://127.0.0.1:8017/media) e `npm run dev` em outro (Studio). A composição `Timeline` projeta o project.json; a origem da mídia pode ser trocada com `CLIPMIND_MEDIA_URL`.

## 5. Critérios e parâmetros
- Preset `shorts`: 1080×1920, fps 30/60, ≤ 180 s, H.264 High yuv420p CRF 18 preset slow, GOP 1 s, AAC 192 kbit/s 48 kHz estéreo, bitrate de vídeo alvo 8 / máximo 12 Mbps, áudio alvo −14 LUFS e true peak ≤ −1 dBTP.
- Presets 16:9: `youtube-1080`, `youtube-1440` (16/24 Mbps), `youtube-4k` (45/68 Mbps).
- Zonas seguras do Shorts (pixels, diagrama de anúncio do Google Ads): topo 288, base 672, esquerda 48, direita 192. Título e legenda queimada devem ficar dentro delas.
- A validação do formato bloqueia o render quando resolução/duração não batem; `--force` desbloqueia — só use com justificativa.
- Legendas: a composição lê as faixas subtitle/text do project.json; SRT/VTT são consumidos pelas faixas, não por flag de render.
- Fundo: `settings.background.template` desenha a paleta sob todas as faixas. Os nomes vêm de `src/templates/backgrounds.json`, que o motor lê para validar — um tema fora do catálogo estoura antes de salvar, não vira preto silencioso.

## 6. Erros comuns
- Rodar os scripts fora da raiz do repositório: caminhos relativos e `staticFile` quebram.
- Mídia fora das raízes do servidor: o render falha com 404 da mídia; inclua a pasta em `CLIPMIND_MEDIA_ROOTS` (separador `;`).
- Abrir o Studio sem `npm run media`: o vídeo não aparece porque a página http não lê `file://`.
- Passar valor de opção como se fosse arquivo de saída: `--format shorts` consome o próximo argumento; o arquivo de saída é opcional e tem padrão em `output/`.
- Assumir loudness normalizado: `npm run render:project` sozinho não normaliza — quem fecha o −14 LUFS é `engine.pipeline.renderizar` ou `python -m engine.delivery`. Render direto pelo npm exige a passada de entrega depois.
- Passar `.png` com `renderMedia`: um quadro único é `renderStill` (o script já escolhe sozinho quando recebe `--frame`); forçar `.png` num render de vídeo faz o Remotion recusar o codec.
- Misturar os dois renders: `render_timeline` é o motor FFmpeg legado; o núcleo novo é `npm run render:project`.

## 7. Checklist de qualidade
- [ ] Timeline validada sem erros; avisos avaliados.
- [ ] Settings 1080×1920, fps 30/60, duração ≤ 180 s.
- [ ] Título e legendas dentro das zonas seguras.
- [ ] `npm run render:project` terminou sem erro de formato.
- [ ] Fundo escolhido (paleta do catálogo ou `none`) e conferido num `--frame`.
- [ ] Saída medida: resolução, fps, codecs e duração corretos.
- [ ] Loudness medido no arquivo final; `python -m engine.delivery` passou.

## 8. Validação objetiva
Meça o arquivo final, não o log do render. O caminho curto é `python -m engine.delivery --medir output/<arquivo>.mp4`, que roda as medições abaixo e sai com código 0 quando tudo bate. Na mão:
- `ffprobe -v error -select_streams v:0 -show_entries stream=width,height,r_frame_rate,codec_name -of default=nw=1 output/<arquivo>.mp4` → 1080, 1920, 30/1 ou 60/1, h264.
- `ffprobe -v error -select_streams a:0 -show_entries stream=codec_name,sample_rate,channels -of default=nw=1 ...` → aac, 48000, 2.
- `ffmpeg -i output/<arquivo>.mp4 -vn -af ebur128=peak=true -f null -` → integrated −14 LUFS (±1) e true peak ≤ −1 dBTP.
- Duração dentro de 0,5 s da timeline. Reproduza o arquivo do início ao fim.
- `legenda.srt` sem tela sobreposta: nenhuma cue começa antes de a anterior terminar. O agrupador corta o piso de leitura de 0,45 s no início da próxima, então duas cues juntas indicam arquivo editado à mão ou gerado por versão antiga.

## 9. Limitações atuais do ClipMind
O pipeline prompt → roteiro → voz → render existe (`python -m engine.pipeline`) e normaliza o loudness no fim; com o `qwen/qwen3.8-27b` no LM Studio o gargalo é o passo 1 — ~10 min para um roteiro de 5 cenas. A chamada ao modelo depende de um servidor LLM ligado: sem `CLIPMIND_LLM_API_KEY` quando o LM Studio exige token, a etapa 1 falha com a mensagem de onde habilitar. O roteiro que estoura 1,5× do `--segundos` pedido é recusado antes do TTS, então o alvo precisa ser realista. Não há upload, metadados, thumbnail nem agendamento. Efeito sem equivalente CSS (gamma) só sai no render FFmpeg legado; no Remotion a cor é brightness/contraste/saturação. As paletas de fundo são três (`src/templates/backgrounds.json`); não há biblioteca de templates nem importação de vídeo de terceiros como camada. A animação por cena é a janela de 16 quadros de um módulo destilado: não há keyframes, trajetória nem controle de quadro a quadro sobre o que o modelo moveu. Pedir mais quadros foi medido e recusado: sob V3/ROCm a mesma cena fecha deriva interna 0,066 em 16 e 0,257 em 24 (0,369 no traço digital), acima de `DERIVA_MAXIMA` = 0,25, com o sujeito dissolvendo do segundo bloco em diante; 16 é a janela nativa. A amplitude tem alavanca: `ESCALA_MOVIMENTO` em `engine/visual_ia.py` multiplica o ramo de movimento por um gancho no `proj_out` dos 21 módulos `AnimateDiffTransformer3D` que o `MotionAdapter` monta — o diffusers 0.31.0 não expõe `motion_scale`, mas soma o ramo como `output = hidden_states + residual`. A escala não compra deslocamento e não tem folga para nenhum lado: 1,0 dá Δ 15,57–16,11, 1,15 dá 24,44 sem mover o sujeito, 1,40 vira grão (111,19), 2,0 dá 106,61 com o desenho sumido, e calar o ramo dá 62,23 com 96,2% dos pixels mudando — sem o módulo os 16 quadros são denoises independentes. O mínimo está em 1,0, o padrão sem âncora. **A alavanca era o checkpoint**: o SD1.5 fotográfico com o V3 fecha o quadro em estampa azul-sobre-areia sem personagem (Δ 26,76–37,42 em quatro receitas); a base `frankjoshua/toonyou_beta6` deu Δ 9,57 com o mesmo sujeito nos 16 quadros (7,93–9,53 em 384×672). Por isso `MODELO_VISUAL_ANIMACAO` segue o módulo: o toonyou sob Lightning a 4 passos e guia 1,0 continua recusado (Δ 2,08, retrato que respira), então a porta de imagem fica no SD1.5. O que o toonyou **não** entrega é o verbo: a 25 passos e guia 8, a frase de varrer não faz aparecer a vassoura nem sair da pose — força e escala mudam o quanto o fundo cintila, não o que o personagem faz. A identidade entre cenas é a âncora que resolve, não o checkpoint: `ancora` em `vi.gerar_quadros`, que o pipeline passa no modo `video` desde 2026-12-24 sempre na cauda do clipe da cena 1, com `FORCA_CONDICIONAMENTO` = 0,75 e `ESCALA_CONDICIONAMENTO` = 1,2. Medido no cano entregue, no formato Δ / âncora→q1: 0,60/1,0 → 6,73/0,098 · 0,60/1,5 → 10,38/0,113 · 0,75/1,5 → 12,73/0,179 · 0,90/1,5 → 15,71/0,290 · sem âncora a 1,5 → 21,77/0,385. A curva é monotônica: a âncora freia, a força é o pedal, e 0,90 já estoura a régua. Subir a escala tem teto visual: 1,5 estourou a parede em cacos (Δ 14,45) e a régua marcou 0,038; 1,2 segura o muro (Δ 9,82). **O interpretador decide o módulo**: o `auto` escolhe o V3 (25 passos, guia 8) só onde `torch.version.hip` existe, isto é, no `.venv-rocm/Scripts/python.exe`; no `python` do PATH cai o Lightning destilado a 4 passos e guia 1,0, ~40× mais lento na mesma placa e com 2 passos efetivos de re-denoise, que é o regime em que a cena balança em vez de fazer o gesto pedido — o `montar_visuais` avisa na saída quando é esse o caso. Dois personagens no mesmo quadro: sob Lightning bichos viravam humanos (deriva 0,132→0,177); no V3 fechou Δ 15,01, deriva 0,093. Sem garantia de que o segundo seja o mesmo sujeito de cena a cena. O `engine/qualidade_visual.py` mede movimento e deriva por cena, mas não reconhece personagem nem vê o caco: quem decide são os quadros que você olha. **O codificador corta a 77 tokens**: `gerar_quadros` manda a prosa do roteiro na frente e o traço (`ESTILO_ANIMACAO`, 28 tokens) depois, porque o que passa da borda não entra — no short de 2026-12-24, 11 das 12 cenas estouravam e o pedaço cortado era o verbo, que é por isso que a cena se mexia sem fazer nada. A linha `Visual:` cabe em ~45 tokens com o traço e o engine avisa no stderr quando estoura. Sobreviver ao corte não põe o gesto: Δ 8,5/9,2/9,5 em cabeça/tronco/pernas é fervura; e a espécie pede `anthropomorphic`, não `anthro`. **`--movimento svd` é outro modelo**: still sem condicionamento + SVD-XT em 25 quadros de 576×1024 (o 9:16 exato), âncora virando imagem de partida; 20,8–22,9 s/passo, pico 12,07 GB, ~2 h o short. Segurou: Δ 24,47, faixas 16,6/31,8/25,0 — tronco acima de cabeça e pernas é articulação, não fervura — e os quatro personagens do quadro 1 ao 25.  `MOVIMENTO_TETO` = 40/255 existe porque ruído puro tem paleta estável: o run de escala 2,0 passou com a deriva mais baixa da série (0,119). Calibrado entre o grão (73,27) e o legítimo, hoje 24,47 do SVD; a fração de pixels que mudam não separa (63,3% vs 60,8%). O pedido vai em inglês: o codificador não lê português. O card queimado é cortado em 32 caracteres: a 88 px, o resto desce sobre a legenda.

## 10. Ferramentas e skills relacionadas
Ferramentas: `inspect_edit_project`, `analyze_timeline_clip`, `add_timeline_clip`, `add_timeline_text`, `add_timeline_subtitles`, `trim_timeline_clip`, `set_timeline_clip`, `validate_timeline`. Skills: `youtube-delivery` para loudness e QC de entrega, `short-form-vertical` para ritmo e gancho, `render-diagnostics` para jobs legados com erro, `export-and-delivery` para o fluxo legado.
