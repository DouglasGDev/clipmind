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

`python -m engine.pipeline "ideia"` amarra seis etapas, todas com ferramenta
real e sem placeholder de dados:

1. `gerar_roteiro` — LLM local por HTTP OpenAI-compatível (`engine/llm.py`),
   com a estrutura pedida como JSON Schema, JSON consertado numa segunda ida e
   orçamento de fala conferido: o teto de palavras vai escrito na peça (modelo
   não conta segundos) e o roteiro acima de 1,5× do alvo pedido é recusado antes
   de gastar TTS e render;
2. `gerar_midias` — Piper TTS, um WAV por cena;
3. `gerar_midias` — `legenda.srt` com o timing de palavra dos alinhamentos; o
   piso de leitura de 0,45 s de cada tela é cortado no início da seguinte, então
   nenhuma cue invade a outra;
4. `aplicar_fundo` — paleta estável derivada do prompt (`sha256`, não `hash()`);
5. `montar_timeline` — a1/t1/s1 pelo motor, com o título dentro da zona segura;
6. `renderizar` — render do núcleo, conferência das etiquetas e `normalizar`.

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
| Skills nos agentes | `python -m engine.skills_install` | espelho de `skills/` em `.claude/skills` e `.agents/skills` |
| MCP | `python -m engine.mcp_server` | as 21 ferramentas do agente em stdio, para IDE |

## 10. Estado medido

- `python -m pytest tests -q` → 1065 passed, 1 warning de lib instalada, em ~2 min
  (119,7s e 208s medidos na mesma árvore).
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
