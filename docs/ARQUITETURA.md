# Arquitetura do ClipMind 2.0

O núcleo é o **Remotion**: todo quadro que sai deste repositório é composto em
React e exportado pelo `@remotion/renderer`. O ClipMind clássico (Python +
FFmpeg + LM Studio) deixou de ser o centro e virou **recurso adicional**: ele
continua escrevendo e validando o documento da timeline, e continua sendo o
caminho para efeitos que só existem em filtergraph.

```
prompt ──► engine/llm ──► roteiro JSON ──► Piper TTS ──► WAVs + SRT
                                                     │
                          engine/editor_project ◄────┘   (documento, undo, validação)
                                     │  projects/<id>/project.json
                                     ▼
                    src/timeline/plan.ts ──► camadas React
                                     │
                          scripts/render.ts ──► MP4 (bt709, yuv420p, AAC 48k)
                                     │
                          engine/delivery ──► −14 LUFS / −1 dBTP + etiquetas
                                     │
                              output/<arquivo>.mp4
```

## 1. O contrato é o `project.json`

Nenhuma camada conversa com outra por chamada direta de função quando o assunto
é o estado do vídeo. O documento em `projects/<id>/project.json` é a única
fonte: o motor Python o escreve, o Remotion o projeta em React, o servidor o
entrega como props. O espelho tipado está em
[`src/schema/project.ts`](../src/schema/project.ts) e o cálculo de duração é o
mesmo dos dois lados (`projectDuration`).

Consequência prática: dá para abrir no Studio, editar pela CLI do agente ou
gerar do zero pelo pipeline sem que nenhum dos três precise conhecer os outros.

## 2. Camada de edição — `engine/` (recurso legado vivo)

[`engine/editor_project.py`](../engine/editor_project.py) é o motor
não destrutivo: faixas, clipes com `in`/`out`/`speed`, transformações, cor,
transições, marcadores, regiões, undo/redo, autosave e versões. Ele **nunca**
toca no arquivo de mídia original.

- `store.edit(id, label)` = uma transação: um passo de undo e um save.
- `validate_project` barra sobreposição, fonte ausente e settings inválidas.
- `set_project_settings` só aceita o que o núcleo sabe desenhar. O catálogo de
  fundos vem de `src/templates/backgrounds.json`, lido pelo Python
  (`templates_de_fundo()`), para que um nome exista ou não nos dois lados ao
  mesmo tempo.

O FFmpeg legado continua aqui para o que o CSS não faz
([`engine/editor_render.py`](../engine/editor_render.py)): `render_timeline`,
color grading com curva/gamma, multicâmera, ducking e o QC embutido de jobs.

## 3. Camada visual — `src/` (núcleo)

| Arquivo | Papel |
| --- | --- |
| [`compositions/Timeline.tsx`](../src/compositions/Timeline.tsx) | composição única: `calculateMetadata` tira largura, altura, fps e duração do documento, não de constante |
| [`timeline/plan.ts`](../src/timeline/plan.ts) | project.json → lista de itens com `from`/`durationInFrames`/URL de mídia |
| [`components/ClipLayer.tsx`](../src/components/ClipLayer.tsx) | vídeo na timeline: trim, velocidade, transform, cor, fade |
| [`components/AudioLayer.tsx`](../src/components/AudioLayer.tsx) | trilha com ganho, fades e ducking |
| [`components/TitleLayer.tsx`](../src/components/TitleLayer.tsx) | títulos, na posição que o motor calculou |
| [`components/CaptionLayer.tsx`](../src/components/CaptionLayer.tsx) | legendas por palavra, via `@remotion/captions` |
| [`components/BackgroundLayer.tsx`](../src/components/BackgroundLayer.tsx) | paleta em deriva + vinheta + scrim, sob todas as faixas |
| [`components/SafeZoneGuide.tsx`](../src/components/SafeZoneGuide.tsx) | guia visual do Studio; o render final roda sem ele |
| [`formats/youtube.ts`](../src/formats/youtube.ts) | presets de entrega 2026 e as zonas seguras medidas em pixels |
| [`templates/backgrounds.json`](../src/templates/backgrounds.json) | catálogo de fundos — fonte única entre Python e React |

## 4. Render — `scripts/render.ts`

`npm run render:project <project.json> [saida] [--format shorts]` sobe um
servidor de mídia com Range em porta efêmera (ou usa `CLIPMIND_MEDIA_URL`),
empacota, lê as dimensões do documento e exporta. Dois caminhos:

- vídeo → `renderMedia` com `codec`, `pixelFormat: yuv420p`, **`colorSpace: bt709`**,
  CRF e bitrate do preset;
- quadro único (`--frame n`) → `renderStill` para `.png`. São APIs diferentes:
  `renderMedia` com saída `.png` e par AAC/H.264 é recusado pelo Remotion, e um
  PNG de um quadro não tem trilha de áudio para validar.

O `colorSpace` não é detalhe: sem ele o Remotion entrega `yuvj420p`, faixa `pc`
e matriz `bt470bg`, e o transcode da plataforma estoura pretos e brancos.

## 5. Entrega — `engine/delivery.py`

Mede e corrige o arquivo final, nunca o log do render:

1. `medir` — `ebur128` (integrado, LRA, threshold, true peak) com o alvo pedido
   na primeira passada;
2. `normalizar` — `loudnorm` de duas passadas com os `measured_*` reais,
   `linear=true` e `offset = alvo − output_i` (a diferença bruta de ganho o
   próprio filtro calcula); vídeo copiado, áudio AAC 192 k 48 kHz;
3. `conferir_entrega` — compara com −14 LUFS ±0,9 e o teto da plataforma de
   −1,0 dBTP; o alvo que o `loudnorm` recebe (`--pico`, −1,5 dBTP) é mais
   conservador que o teto, e o exame é sempre contra o teto;
4. `conferir_video` — ffprobe: h264, `yuv420p`, faixa `tv`, matriz `bt709`,
   AAC 48 kHz e presença de áudio.

O `profile` do H.264 é devolvido, mas não é porta de entrada: quem escolhe o
profile é o x264 a partir do preset (`slow` → High), e o render nunca sobrescreve.

## 6. Criação do zero — `engine/pipeline.py`

`python -m engine.pipeline "ideia"` amarra sete etapas, a sexta opcional, todas
com ferramenta real e sem placeholder de dados:

1. roteiro, por uma de duas portas:
   - `gerar_roteiro` — LLM local por HTTP OpenAI-compatível (`engine/llm.py`),
     com a estrutura pedida como JSON Schema, JSON consertado numa segunda ida e
     orçamento de fala conferido: o teto de palavras vai escrito na peça (modelo
     não conta segundos) e o roteiro acima de 1,5× do alvo pedido é recusado antes
     de gastar TTS e render;
   - `roteiro_de_texto` — o texto do criador vira cenas sem o LLM escrever nada:
     parágrafos separados por linha em branco, itens numerados ou com marcador, e
     um bloco único sem marcador cortado por frase. `# Título` na primeira linha
     vale como título do vídeo; o card de cada cena é a primeira frase da fala
     cortada em 60 caracteres numa fronteira de palavra. Texto começando com `{`
     passa direto por `validar_roteiro`;

   As duas portas convergem em `validar_roteiro`, que mede o orçamento de fala e
   recusa o que não cabe no alvo com o número medido.
2. `gerar_midias` — Piper TTS, um WAV por cena;
3. `gerar_midias` — `legenda.srt` com o timing de palavra dos alinhamentos; o
   piso de leitura de 0,45 s de cada tela é cortado no início da seguinte, então
   nenhuma cue invade a outra;
4. `aplicar_fundo` — paleta estável derivada do prompt (`sha256`, não `hash()`);
5. `montar_timeline` — a1/t1/s1 pelo motor, com o título dentro da zona segura;
6. `montar_visuais` — opcional, ligada por `--visual video|imagem` ou pelo seletor
   da página: animação por cena na GPU AMD (`engine/visual_ia.py`, torch com ROCm ou
   torch-directml + diffusers; AnimateDiff V3 sobre SD1.5 fp16 onde há ROCm,
   Lightning destilado onde é DirectML) montada pelo
   FFmpeg no tempo da fala já gravada em a1, ou a porta leve de imagem + push-in;
   sem a pilha ou sem GPU o `VisualError` sobe
   com a mensagem do que falta e a transação não deixa clipe pela metade;
7. `renderizar` — render do núcleo, conferência das etiquetas e `normalizar`.

Cada etapa chama `_progresso`, que imprime `[pipeline] …` no console e, se
alguém registrou um ouvinte com `definir_ouvinte`, entrega a mesma linha a ele.
O ouvinte vive num `contextvars.ContextVar` de propósito: a página do editor roda
o pipeline em `asyncio.to_thread` e dois jobs simultâneos não podem dividir o
mesmo ouvinte. Nada de progresso estimado — a linha mostrada é a que o pipeline
imprimiu.

## 7. Agente e skills

- [`engine/llm.py`](../engine/llm.py) fala com LM Studio (`:1234/v1`) ou Ollama
  (`:11434/v1`) por `urllib`, sem SDK no meio do caminho — o token vai **só** em
  `CLIPMIND_LLM_API_KEY`, nunca em arquivo versionado — e, quando o provedor é uma
  CLI, fala com o processo no lugar do socket.
- [`engine/ai_provedores.py`](../engine/ai_provedores.py) é quem decide o servidor:
  os presets (LM Studio, a CLI `lms chat`, Ollama, OpenRouter, a CLI `opencode run`)
  mais os provedores registrados por `--novo`, com a escolha ativa em
  `state/ai.json`
  — provedor, modelo e o **nome** da variável do token, nunca o valor. A
  precedência é ambiente → arquivo → preset, e `CLIPMIND_AI_PROVIDER` é o que
  ganha de tudo. A página `/editor` lê e escreve essa escolha por
  `GET`/`POST /api/ai/provedor(es)`, sondando o roster do provedor antes de aplicá-lo.
- Um provedor `cli` é um processo, não um socket: `lms chat` quer o modelo antes do
  texto e o texto depois de `-p`, então o `comando` aceita os tokens `{modelo}` e
  `{prompt}` — sem eles vale a forma `-m <modelo> <prompt>` do `opencode run`. O
  roster vem da primeira coluna (`lms ls` escreve `(1 variant)` e o tamanho na mesma
  linha) e a saída é raspada de escapes ANSI: medido no run real, o `lms chat` cola
  `\x1b[K\x1b[?25h` na frente do JSON e o parse morre no segundo caractere.
- [`engine/ai_ferramentas.py`](../engine/ai_ferramentas.py) é o laço de tool calling
  que os dois agentes compartilham: o roster de ferramentas é resolvido uma vez por
  turno, as rodadas seguem o protocolo OpenAI (`tool_calls` → `role:"tool"`) e a
  última rodada vai sem `tools` para forcar um resumo. Um provedor `cli` não devolve
  `tool_calls` — erro que diz para apontar um servidor OpenAI-compatível.
- O campo `response_format` é onde os servidores locais divergem: o LM Studio
  desta máquina recusa `json_object` com um 400 que cita `json_schema`/`text`.
  `chat_json` tenta a escada (schema estrito → objeto → texto), memoriza o que o
  servidor aceitou por base URL e `formato_em_uso()` devolve o resultado para o
  log — assim dá para saber se a estrutura foi imposta por gramática ou apenas
  pedida no prompt.
- [`engine/timeline_agent.py`](../engine/timeline_agent.py) é o agente de
  conversation→edição com as ferramentas da timeline, `confirm` obrigatório para
  operação destrutiva e histórico da conversa.
- [`skills/`](../skills) é a fonte do catálogo: 23 `SKILL.md` com frontmatter e
  as dez seções obrigatórias. As oficiais do Remotion ficam nas mesmas pastas de
  descoberta e voltam de `npx remotion skills add`.
- A descoberta por ferramenta é o motivo de existir cópia instalada: OpenCode lê
  `.claude/skills` e `.agents/skills`, Codex lê `.agents/skills`, Cursor lê
  `.agents/skills`/`.cursor/skills`, Claude Code lê `.claude/skills`. Nenhuma lê
  `skills/`. [`engine/skills_install.py`](../engine/skills_install.py) espelha a
  fonte nesses dois diretórios — `--check` mede e sai 1 sem escrever, e o
  instalador só toca nas pastas cujo nome existe em `skills/`, preservando as 14
  oficiais (contadas como `estranhas` no relatório).
- O espelhado é versionado, então um clone novo já entrega o catálogo;
  `tests/test_skills.py` parametriza os 46 pares (skill × diretório) e o
  instalador é exercitado em árvore sintética em
  [`tests/test_skills_install.py`](../tests/test_skills_install.py).
- [`AGENTS.md`](../AGENTS.md) na raiz — lido por OpenCode, Codex, Cursor e
  Qoder — e [`CLAUDE.md`](../CLAUDE.md) como ponteiro carregam as regras que o
  agente precisa sem abrir o README: as duas portas de render, os gates, o token
  só em variável de ambiente e as capacidades que não existem.
- [`engine/mcp_server.py`](../engine/mcp_server.py) é o braço: registra as
  funções de `timeline_agent.TOOLS` como ferramentas MCP (stdio) e o repo já traz
  o registro em `opencode.json`, `.mcp.json` e `.cursor/mcp.json`; o Codex usa
  `~/.codex/config.toml`. Não há segunda implementação — a IDE chama a mesma
  função que a interface web chama, com a mesma resposta JSON
  (`ok`/`mensagem`/`erro`).

## 8. Configuração por ambiente

| Variável | Efeito |
| --- | --- |
| `CLIPMIND_MODELS` | pasta dos modelos Piper/whisper (padrão `./models`) |
| `CLIPMIND_PROJECTS` | raiz dos `project.json` (padrão `./projects`) |
| `CLIPMIND_AI_PROVIDER` | força qual provedor está ativo neste processo — manda em `state/ai.json` |
| `CLIPMIND_AI_STATE` | caminho do arquivo de escolha (padrão `state/ai.json`, fora do git, sem segredo) |
| `CLIPMIND_LLM_BASE_URL` | sobrescreve o endereço do provedor ativo (LM Studio: `http://127.0.0.1:1234/v1`) |
| `CLIPMIND_LLM_MODEL` / `CLIPMIND_MODEL` | sobrescrevem o modelo do provedor ativo; vazio = a escolha do servidor |
| `CLIPMIND_LLM_API_KEY` | token Bearer. Não tem valor padrão e não se grava |
| `CLIPMIND_LLM_TIMEOUT` | segundos por requisição ao LLM (padrão 900) |
| `CLIPMIND_LLM_LIST_TIMEOUT` | segundos do roster de modelos (padrão 15 — o roster é pequeno, a geração não) |
| `CLIPMIND_TURN_TIMEOUT` | segundos por turno do agente de timeline (padrão 900) |
| `CLIPMIND_TOOL_ROUNDS` | rodadas de ferramenta por turno (padrão 12) |
| `CLIPMIND_MEDIA_URL` | origem HTTP da mídia; ausente = servidor efêmero |
| `CLIPMIND_MEDIA_PORT` | porta do `npm run media` (padrão 8017) |
| `CLIPMIND_MEDIA_ROOTS` | raízes extras do servidor de mídia, separadas por `;` |

## 9. Portas e superfícies

| Superfície | Comando | O que mostra |
| --- | --- | --- |
| Studio | `npm run dev` | composição `Timeline` com o fixture ou o projeto aberto |
| Mídia | `npm run media` | http://127.0.0.1:8017/media com suporte a Range |
| Render | `npm run render:project` | MP4 ou PNG de um quadro |
| Pipeline | `python -m engine.pipeline` | prompt → Short entregue |
| Entrega | `python -m engine.delivery` | JSON medido e o arquivo normalizado |
| Web legado | `python -m engine.server` | editor profissional + catálogo de ferramentas |
| Criar do zero na página | botão **Criar vídeo** em `/editor` | roteiro colado ou ideia → progresso → MP4 medido |
| Skills nos agentes | `python -m engine.skills_install` | espelho de `skills/` em `.claude/skills` e `.agents/skills` |
| MCP | `python -m engine.mcp_server` | as 21 ferramentas do agente em stdio, para IDE |

A criação do zero pela página passa por três rotas de `engine/editor_api.py`:
`POST /api/editor/gerar` cria o job e devolve o registro,
`GET /api/editor/geracoes` lista o histórico da mais recente para a mais velha e
`GET /api/editor/geracoes/{job_id}` devolve o job com o progresso acumulado. O
histórico vive na memória do processo de propósito — o arquivo é o `project.json`
que o pipeline escreve, e reiniciar o servidor não promete recuperar gerações.
O job não passa pelo `MANAGER` do render legado: ele precisa de um projeto que já
existe, e aqui o projeto é criado do zero. O pedido só aceita `shorts`, porque o
pipeline cria 1080×1920 a 30 fps e os presets de mesa recusam esse documento no
render; a recusa vem com o motivo em vez de um render perdido.

## 10. Estado medido

- `python -m pytest tests -q` → 1102 passed, 1 warning de lib instalada, em 119,29s
  (119,29s, 119,7s, 129,24s, 151,87s e 208s medidos na mesma árvore em rodadas
  diferentes).
- `npx vitest run` → 29 passed (presets de entrega + catálogo/legibilidade dos fundos).
- `npx tsc --noEmit` → limpo.
- Escolha de IA medida na página (2026-12-05): o roster do OpenCode chega inteiro ao
  seletor — 442 sugestões de 442 — e aplicar grava
  `{"ativo":"opencode","ajustes":{"opencode":{"modelo":"…"}}}` em `state/ai.json`,
  sem token. Com o LM Studio sem `CLIPMIND_LLM_API_KEY` no ambiente do servidor, a
  mesma interface diz "servidor inacessível" e "CLIPMIND_LLM_API_KEY vazio".
- Superfície de agente medida com a ferramenta real: `opencode debug skill`
  (OpenCode 1.17.18) devolve as 23 skills locais do repo, resolvidas em
  `.agents/skills`, mais as 14 oficiais do Remotion; `opencode mcp list` responde
  `✓ clipmind connected` com o `opencode.json` versionado; `python -m
  engine.skills_install --check` e `python -m engine.mcp_server --check` saem 0
  sobre a árvore do repositório.
- Prova visual do fundo: quadro 45 de um Short do zero com `aurora` — média de
  luminância 29,5 do quadro inteiro contra 3,5 do mesmo projeto sem a camada,
  969 cores distintas na amostra, título branco ainda em 255. A faixa da
  legenda fica em p99 = 50/255, o que mantém a legenda branca acima de 4.5:1.
- Ponta a ponta com o modelo local (2026-12-04, `qwen/qwen3.8-27b` no LM Studio):
  5 cenas de ~19 s, 5 WAVs do Piper somando 17,63 s, 16 cues sem sobreposição,
  render de 17,64 s em 20,4 s, −13,98 LUFS e −1,5 dBTP medidos no MP4 entregue
  (h264 High / `yuv420p` / `tv` / `bt709`, AAC 48 kHz). Frames decodificados do
  arquivo final têm 2.436–3.725 cores distintas e texto só dentro da zona segura
  (faixas em y≈404–588 e y≈920–984).
- Ponta a ponta **sem token** pela CLI do Studio (2026-12-05, `lmstudio-cli` com
  `qwen/qwen3.8-27b`): `python -m engine.pipeline "três motivos para tomar sol de
  manhã sem celular" --segundos 20` → 5 cenas de ~27 s, 5 WAVs do Piper somando
  26,97 s, 23 cues, MP4 de 27,10 s (1080×1920 @ 30 fps, 5.746.371 bytes) medindo
  −14,12 LUFS / −1,48 dBTP / LRA 3,5 com `conferir_entrega` `ok True`. Um turno de
  `lms chat` custa 7,48 s com `--reasoning off` contra 17,05 s com ele ligado.
- Chat da timeline com tool calling real por HTTP sem token (2026-12-05, `ollama`
  com `qwen2.5:7b` na 11434): `validate_timeline` e `add_timeline_marker` chamados,
  dois `move_clip` sobrepostos recusados pelo guarda de colisão e três passos de
  `undo` até o estado exato. O histórico de undo vive no processo (`self._undo`); as
  versões do projeto é que estão em disco.
- Roteiro colado pela página (2026-12-22, sem LLM): `POST /api/editor/gerar` com um
  roteiro de 3 cenas e `segundos: 20` chega a `done` em 29,5s, com as 9 linhas de
  progresso que o próprio pipeline imprimiu; o MP4 mede −14,01 LUFS / −2,01 dBTP /
  LRA 2,8 (h264 High / `yuv420p` / `tv` / `bt709`, AAC 48 kHz). Um segundo run,
  desta vez de 2 cenas, saiu com 8,65 s de vídeo medindo −14,0 LUFS / −1,52 dBTP /
  LRA 3,9 e 1.707.014 bytes servidos no `/download`. O clique do mouse não foi
  possível nesta máquina: o Browser embutido não entrega eventos de ponteiro nem de
  teclado à página (`visibilityState: hidden`, `attached: false`) — o mesmo acontece
  com um botão que já existia na página — então o fluxo foi percorrido pelos
  manipuladores da própria página, e o diálogo, a lista de progresso, o cartão de
  resultado, "Ver no monitor" (`readyState 4` na fonte `/preview/…`) e "Abrir o
  projeto" (novo id selecionado no seletor) foram conferidos no DOM real.

## 11. Limites conhecidos

O still do `--frame` é render de navegador: custa segundos, não milissegundos.
Não há upload, metadados, thumbnail nem agendamento no YouTube. O pipeline do
zero depende de um LLM alcançável — servidor HTTP (`lmstudio`, `ollama`, `--novo`)
ou CLI (`lmstudio-cli`, `opencode`) — e de `piper-tts` instalado. Correção de
cor no Remotion é brightness/contraste/saturação — curva e gamma só no render
FFmpeg legado. As paletas de fundo são três, definidas em catálogo, não geradas.
A escolha de provedor vale para os agentes do ClipMind (o chat do editor e o
pipeline); o modelo que OpenCode, Codex ou Cursor usam é decisão de cada ferramenta,
e o MCP só entrega as 21 funções. Um provedor `cli` não faz tool calling: o chat da
timeline recusa e aponta um servidor OpenAI-compatível. Medido nesta máquina em
2026-12-05: sem `CLIPMIND_LLM_API_KEY` em nenhum escopo de ambiente o LM Studio da
1234 responde 401 — o caminho do Studio para gerar é a CLI (`lmstudio-cli`, que roda
o roteiro ponta a ponta), e o chat da timeline roda contra qualquer HTTP
OpenAI-compatível sem token, como o `ollama` local da 11434. Ou seja: a HTTP do
Studio é que depende da chave no ambiente do processo; o tool calling não depende de
nuvem.

As cenas do pipeline do zero recebem uma paleta de catálogo como fundo, card e
legenda por palavra; com `--visual` cada cena ganha movimento na GPU AMD e clipe na
faixa de vídeo (`engine/visual_ia.py`), por duas portas. `--visual video` gera 16
quadros com AnimateDiff em 384×672 fp16 — módulo e base saem da pilha
(`_resolver_movimento`): V3 não-destilado onde há ROCm (25 passos, guia 8,0) sobre o
toonyou, que é o checkpoint que segura desenho (o SD1.5 fotográfico, a guia 8, fecha o quadro
em estampa — medido em 2026-12-24) — ou Lightning destilado para 4 passos onde é DirectML
(0,91 GB) sobre SD1.5 — e o FFmpeg fecha o ciclo ida-e-volta na
duração da fala; `--visual imagem` gera um quadro em 512×768 e dá a ele o push-in
do `zoompan`. O contêiner fecha em `_quadros_na_faixa`, que arredonda para cima: um
clipe mais curto que a fala faz o motor recusar o `out_point` da faixa v1. Arredondar
para cima não basta — o `setpts` da porta animada tem que esticar o ciclo até o vão
real da fonte, `(voltas·N − 1)/nativo`, porque N quadros ocupam N−1 intervalos.
Esticar até a soma das voltas deixa o filtro `fps` sem matéria no rabo e o clipe sai
de 1 a 3 quadros curtos: 4,39 s de fala viraram 4,33 s medidos no arquivo.
`gerar_quadros` fecha o pedido com `ESTILO_ANIMACAO` ("clean digital 2D animation,
flat cel colors, crisp vector lines, bright saturated palette, smooth shading, no painterly
texture"): sem a âncora o SD1.5 lê a narração como foto e o
resultado não é desenho animado. O traço vai DEPOIS da prosa porque o `text_encoder` é CLIP e
trava em 77 tokens — o que passa da borda é descartado, e prefixar 28 tokens de estilo
derrubava o verbo das cenas mais longas (11 de 12 no roteiro de 2026-12-24). O pedido é em inglês porque o codificador de texto
do SD1.5 só lê inglês, e vem do campo `visual` da cena — escrito pelo LLM no roteiro
ou pela linha `Visual:` do roteiro do criador; sem âncora vai a prosa em português e
o pipeline avisa. Medido em 2026-12-23 com a mesma cena e a mesma semente: a 135,7 s
com `guidance_scale=1.0` e sem prompt negativo o sujeito sai duplicado no quadro e a
paleta não casa com a cena vizinha; a 286,7 s com `GUIA_ANIMACAO=1.6` e
`NEGATIVO_ANIMACAO` o desenho do personagem se segura. O guia acima de 1.0 dobra o
lote — é esse o preço. Oito passos no lugar de quatro custaram 551,4 s e pioraram: o
corpo da raposa virou mancha laranja solta voando sobre uma raposa sentada congelada,
então `PASSOS_ANIMACAO` fica em 4 (o módulo é destilado para essa conta). Dois sujeitos
no mesmo pedido também saem deformados — "raposa e um pássaro na fila" fez o modelo
pintar os dois; um sujeito por cena é a regra que segura o desenho. Medido nesta máquina
em 2026-12-23 com `GUIA_ANIMACAO=1.6`: de 308 a 323 s por cena na porta de animação
pelas `mtime` dos clipes entregues (a cena 1 marcou 444 s porque paga o montar do cano;
17m54s para as três) — contra os 164 a 188 s da mesma porta a guia 1.0, que era lote
metade. E
~21 s de amostragem na porta de imagem em 25 passos. A 512×768 a animação também
cabe, mas custa 231,4 s e é retrato 2:3: o corte para 9:16 perde 16% da largura,
contra 1,5% de 384×672.

**Condicionamento entre cenas** (`ancora` em `gerar_quadros`, `FORCA_CONDICIONAMENTO`): no
modo `video`, a cena 1 nasce do texto e cada cena seguinte nasce do clipe que a anterior
entregou. O `AnimateDiffImg2VideoPipeline` que a ideia pedia não existe no diffusers 0.31.0;
o que existe é o `AnimateDiffVideoToVideoPipeline`, que codifica os quadros no latente,
embaralha até o timestep `passos × força` e re-denoiseia do ponto — SDEdit. Por isso a âncora
aceita imagem PIL, caminho de PNG, lista de frames ou o MP4 da cena: no MP4 ela entra pela
cauda (`quadros_da_cauda`, FFmpeg `-sseof` + `-fps_mode passthrough` — o `-vsync` foi removido
no FFmpeg 9), e não por um frame só. O frame único repetido nos 16 lugares foi medido no
Lightning (DirectML, 2 passos efetivos) e é o estado "cena parada": a paleta segura (âncora→q1
0,148 a escala 1,5) e o personagem balança em vez de fazer o gesto. No V3 sobre ROCm as duas
formas empatam — cauda Δ 10,38 / âncora→q1 0,113 contra quadro único Δ 9,97 / 0,128 —, então a
cauda é o que o engine manda (nunca perde para o frame), mas quem trava a pose é a `forca`, não
o formato da âncora. A curva medida (Δ / âncora→q1, mesma semente) é 0,60/1,0 → 6,73/0,098,
0,60/1,5 → 10,38/0,113, 0,75/1,5 → 12,73/0,179, 0,90/1,5 → 15,71/0,290 e sem âncora 21,77/0,385:
o condicionamento compra identidade devolvendo movimento, por isso o padrão é
`FORCA_CONDICIONAMENTO` 0,75 com `ESCALA_CONDICIONAMENTO` 1,2. A escala é o teto duro do fundo,
não do número: medida na mesma âncora do short de 2026-12-24, 1,5 deu Δ 14,45 com a parede
estourada em cacos em todo quadro depois da âncora e 1,2 deu Δ 9,82 com o muro inteiro, enquanto a
`DERIVA_MAXIMA` marcava 0,038 no caso quebrado — a mesma cegueira do grão de escala 2,0. A força
não move esse agulheiro (0,60/1,5 → Δ 11,78 com o caco igual) e o prompt também não ("simple
background" não salvou). O degrau acima de 0,75 é recusado porque a folha mostra outro
personagem. Os dois canos não cabem na
placa (~2,1 GB de pesos cada, 5,70 GB de pico na geração), então `_aposentar` desmonta o ramo não
usado antes de montar o pedido — o preço é um remontar de ~20 s quando o pipeline alterna.

**Still forte → SVD** (`movimento="svd"`, `_quadros_svd`): o outro caminho não é um ajuste do
AnimateDiff, é outro modelo, e ele existe porque a conta do AnimateDiff foi fechada por medida. O
Δ uniforme fatiando o quadro em faixas — cabeça 8,5 / tronco 9,2 / pernas 9,5 na cena 1 do short de
2026-12-24 — é fervura de textura sobre uma pose só, não articulação; e o MESMO `toonyou_beta6` sem
condicionamento de vídeo (25 passos, guia 8, semente 4242, 1024×576) entregou quatro personagens
num cenário com balcão, prateleira e navalha em 48 s com pico de 5,40 GB. Logo, o `still` nasce de
um `StableDiffusionPipeline` puro (`_cano_still`) e o movimento nasce do `StableVideoDiffusionPipeline`
(`_cano_svd`, `variant="fp16"` — os blobs fp32 do repo são o dobro do peso e não caberiam). A
`ancora` muda de papel aqui: não é material de vídeo-para-vídeo, é a **imagem de partida** do still
com `strength=forca`, que é SDEdit numa imagem só — o texugo se repete sem arrastar a fervura do
clipe anterior. A janela é outra por natureza: 25 quadros em 576×1024, que é o 9:16 exato, contra os
16 quadros em 384×672 do módulo. O cano do SVD não tem `guidance_scale` (a conta dele é
`min_guidance_scale`/`max_guidance_scale`) e o `decode_chunk_size` de 4 existe porque o VAE come os
25 quadros inteiros. `svd` **nunca sai do `auto`** — trocar de família de modelo tem que ser pedido —
e recusa o DirectML na mensagem, porque o UNet3D manda um tensor de 5 dimensões que aquele backend
não executa. O preço medido em 2026-12-24: 7 min 56 s de sintonização do MIOpen no passo 0 e
**20,75–22,93 s por passo** no regime quente — 16 min 23 s os 25 passos de uma cena, sendo 8 min 27 s
depois da sintonização, o que dá ~1 h 48 min para um short de 12 cenas — com **pico de 12,07 GB** nos
16 GB da placa. O resultado, na mesma semente 4242 do still, medido na folha de 25 quadros: Δ médio **24,47** (min 22,81 / max 25,35)
e faixas **topo 16,6 / meio 31,8 / base 25,0**. É o oposto do Δ uniforme do módulo: o tronco se move
mais que a cabeça e mais que as pernas, que é o que articulação faz, e os quatro personagens continuam
quatro do primeiro ao último quadro com o balcão no lugar. O que a folha também mostra é o limite:
o enquadramento abre um pouco no quadro 21, e nenhuma das réguas de `qualidade_visual.py` vê
personagem — quem confirma a composição são os quadros olhados. O still e o SVD se aposentam um ao
outro na mesma lógica dos dois canos de cima: 2,1 GB + 9,3 GB de pesos residentes não deixam espaço
para o decoder.

A placa é uma Radeon RX 9060 XT de 16 GB — o campo `AdapterRAM` do WMI reporta
4 293 918 720 porque é de 32 bits, truncado, e não é a VRAM. O gargalo não é o
tamanho da placa, é a conta de memória do DirectML: blocos de até 12 GB foram
alocados num processo ocioso (13 GB recusado), mas cada atenção do UNet pede um
bloco só de `(quadros·cabeças, seq, seq)`, e o `upcast_attention` que é o padrão do
SD1.5 faz essa matriz em fp32. `UNetMotionModel` não implementa
`set_attention_slice`, então o `pipe.enable_attention_slicing()` da pipeline não
instala nada: a 384×672×16 a alocação recusada foi exatamente 4 161 798 144 bytes,
a matriz inteira. `_cano_animacao` resolve os dois pontos à mão — desliga
`upcast_attention`/`upcast_softmax` e chama `Attention.set_attention_slice(8)` em
cada um dos 74 módulos de atenção, o que instala o processador que divide a matriz
(~300 MB por bloco). Na porta de imagem, o decoder inteiro do VAE pede ~1 GB
contíguo e o DirectML recusa, então o tiling fica ligado com
`tile_overlap_factor = 0.5`, porque o overlap padrão de 0.25 deixava uma faixa
horizontal na imagem. A primeira execução baixa o SD1.5 (~2 GB) e o módulo de
movimento; com os pesos em disco, montar o cano de animação leva de 12 a 20 s.

O que a animação não é: não há keyframe, nem auto-reframe, nem modelo de vídeo
texto-para-vídeo. A janela é a nativa do módulo — 16 quadros, 1,33 s de tela a
12 fps — e `montar_clipe_de_quadros` a repete em ciclo ida-e-volta até cobrir a
fala, então uma cena de 5 s mostra o mesmo movimento duas vezes. Ampliar a janela
não é questão de memória: 24 e 32 quadros rodam nesta GPU (233,0 s e 192,4 s) e a
imagem se desfaz depois do primeiro bloco — a diferença entre quadros vizinhos, que
é 11,5–46,1 em 0–255 com 16, vira 56,5–103,0 com 24. A nitidez é a do SD1.5
ampliado para 1080×1920.
