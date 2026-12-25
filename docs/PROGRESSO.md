# Progresso do editor profissional

Arquivo de acompanhamento. **Feito** = testado; **experimental** = funciona no
fluxo feliz sem suíte de testes; **planejado** = não existe.

Última atualização: 2026-12-05.

## Como verificar

```bash
python -m pytest tests -q     # 1125 passed em 153,02s — 119,7s e 208s já medidos na mesma árvore, as provas de mídia variam com o cache
                            # (motor, render, análise, skills, instalador, MCP, API, agentes, pipeline, entrega, provedores de IA)
npx vitest run                # 29 passed (presets do YouTube e catálogo de fundos)
npx tsc --noEmit              # limpo
python -m engine.server       # / (ferramentas clássicas) e /editor (timeline)
npm run dev                   # Studio com a composição Timeline
python -m engine.skills_install --check   # 23 skills nos diretórios dos agentes
python -m engine.mcp_server --check       # 21 ferramentas expostas por MCP
```

## Rework: Remotion como núcleo (2026-12)

O ClipMind clássico virou recurso adicional — ver [ARQUITETURA.md](ARQUITETURA.md).

- **Núcleo Remotion** (`src/`): `Timeline.tsx` projeta o `project.json` com
  `calculateMetadata` (quadro, fps e duração vêm do documento), `plan.ts` traduz
  faixas em itens, e as camadas de vídeo, áudio, título, legenda, fundo e guia de
  zona segura são React. Fixtures são JSON real, não mock.
- **Presets 2026** (`src/formats/youtube.ts`): `shorts`, `youtube-1080`,
  `youtube-1440`, `youtube-4k` com bitrate, GOP, AAC 48 kHz, loudness −14 LUFS /
  −1 dBTP e zonas seguras em pixels. 11 testes em `src/formats/youtube.test.ts`.
- **Render programático** (`scripts/render.ts`): servidor de mídia efêmero com
  Range, validação de formato antes de gastar render, `colorSpace: bt709` no
  `renderMedia` e `renderStill` para `--frame`. Corrigido nesta rodada: o
  `--frame` passava `.png` para `renderMedia`, que recusa `.png` com codec de
  vídeo + AAC — a opção existia na ajuda e morria depois do bundle.
- **Entrega** (`engine/delivery.py`): `medir` (duas passadas com o alvo pedido),
  `normalizar` (`offset = alvo − output_i`, vídeo copiado), `conferir_entrega` e
  `conferir_video` (h264, `yuv420p`, faixa `tv`, matriz `bt709`, AAC 48 kHz). O
  `profile` é informativo — quem o escolhe é o x264 a partir do preset.
  30 testes, incluindo o console cp1252 do Windows e a separação alvo/teto do pico.
- **Pipeline do zero** (`engine/pipeline.py`): prompt → roteiro do LLM local →
  WAVs do Piper → SRT com timing de palavra → fundo → a1/t1/s1 → render →
  loudness. 115 testes, do agrupamento de legenda ao protocolo HTTP contra um
  servidor OpenAI-compatível na loopback e o argv de CLI com tokens.
- **Camada de fundo** (`src/templates/`): três paletas em `backgrounds.json`,
  lidas pelo React e pelo motor (`templates_de_fundo()`) para não divergirem.
  O pipeline escolhe por `sha256` do prompt (estável entre execuções, ao
  contrário do `hash()` salgado) e `--tema` sobrepõe. Prova medida do quadro 45:
  média 29,5 com `aurora` contra 3,5 sem a camada, 969 cores distintas na
  amostra, título em 255 e p99 da faixa da legenda em 50/255. 18 testes somam o
  gate de contraste ≥ 4.5:1 por paleta e o de período que fecha a deriva.
- **Skills**: 23 catálogos, com `shorts-pipeline` e `youtube-delivery`
  reescritos para o fluxo novo; as cópias em `.claude/skills` e `.agents/skills`
  são vigiadas byte a byte por teste.

### Apontar a IA para qualquer servidor (medido em 2026-12-05)

O operador escolhe o modelo; o código obedece. [`engine/ai_provedores.py`](../engine/ai_provedores.py)
registra os cinco caminhos prontos (`lmstudio`, `lmstudio-cli`, `ollama`,
`opencode` como CLI e `openrouter`) mais os criados por `--novo`, e a escolha vive
em `state/ai.json` (gitignored) com provedor, modelo e o **nome** da variável do
token — o valor fica só no ambiente do processo.

- O laço de tool calling dos dois agentes saiu do SDK para HTTP
  ([`engine/ai_ferramentas.py`](../engine/ai_ferramentas.py)): roster resolvido uma
  vez por turno, `tools` retirados na última rodada para forçar o resumo, prazo com
  aviso de espera medido. `lmstudio` saiu de `requirements.txt`.
- A API (`GET`/`POST /api/ai/provedores`, `/api/ai/provedor`) nunca devolve o token:
  os gates conferem `token_definido` e o nome da variável. Sondar outro provedor com
  `?probe=` traz o roster dele sem tocar na escolha salva.
- A aba **IA** de `/editor` foi exercitada na página contra o servidor real: com
  OpenCode selecionado o campo de modelo recebeu **442 sugestões de 442** e o
  placeholder `442 modelos`; aplicar gravou
  `{"ativo":"opencode","ajustes":{"opencode":{"modelo":"opencode/claude-fable-5-2"}}}`
  e descartou a conversa veia. O campo é digitável — inclusive quando o servidor não
  responde, caso em que o nome do modelo é sabido mas o roster não.
- **Defeito real achado no teste ao vivo:** as CLIs do npm são `.cmd`
  (`C:\Users\dougl\AppData\Roaming\npm\opencode.CMD`) e o `CreateProcess` do Windows
  só acrescenta `.exe`, não aplica `PATHEXT` — o nome cru morria em
  `FileNotFoundError` com a UI dizendo "CLI indisponível" para uma CLI instalada e
  funcionando. `_executar` resolve por `shutil.which` antes de abrir o processo; o
  gate `test_executar_acha_uma_cli_cmd_no_path_no_windows` escreve um `.cmd` de
  verdade no `PATH` e mede os dois caminhos.
- O que não funciona sem você mexer: com um provedor `cli` ativo, o chat da timeline
  responde que a CLI não devolve `tool_calls` e aponta um servidor
  OpenAI-compatível (isso é o estado do motor, não um bug). A chave da conta do
  OpenCode desta máquina está vencida (`This API key has expired`, medida em
  2026-12-05) e o LM Studio está com token ligado sem
  `CLIPMIND_LLM_API_KEY` no ambiente do servidor — os dois dizem isso na cara da UI
  até serem renovados/definidos por você. Enquanto a chave não estiver no ambiente,
  o caminho do Studio é `lmstudio-cli`: o roteiro do pipeline sai por ela, o chat da
  timeline precisa de um HTTP OpenAI-compatível — o `ollama` local da 11434 atende
  sem token (medido na seção abaixo).

### LM Studio sem token responde — pela CLI (medido em 2026-12-05)

Ordem do dia era "roda pra ver", não "lista o bloqueio". O bloqueio era real:
`CLIPMIND_LLM_API_KEY` medido nos três escopos do Windows dá **`nao`** em
`proc`, `user` e `machine`, e o HTTP da 1234 responde 401 com e sem cabeçalho — o
LM Studio está com autenticação ligada e a chave é decisão do operador. A
medição quase saiu errada: `powershell -Command "[Environment]::GetEnvironmentVariable(...)"`
passado como **texto de argumento** não é avaliado, e o "valor" que eu anotei foi o
comprimento da própria string (`sim(37)`). Entre aspas e fora de expressão,
PowerShell não avalia nada.

A porta que existe é a CLI do próprio Studio: `lms chat <modelo> --reasoning off -p
"<prompt>"` responde **sem token** porque fala com o runtime, não com o servidor
HTTP. Medido no `qwen/qwen3.8-27b`: **7,48 s** com `--reasoning off` contra
**17,05 s** com o raciocínio ligado — o mesmo turno por mais que o dobro do tempo.
Daí o quinto preset `lmstudio-cli` em [`engine/ai_provedores.py`](../engine/ai_provedores.py),
com tokens `{modelo}`/`{prompt}` no `comando` (o argv é montado por `_argv_do_cli`,
[`engine/llm.py`](../engine/llm.py)) e o roster vindo da primeira coluna da tabela
que `lms ls` imprime.

Run completo, `python -m engine.pipeline "três motivos para tomar sol de manhã sem
celular" --segundos 20` com `lmstudio-cli` ativo:

- roteiro: `5 cenas, ~27s de fala` — JSON válido no primeiro round;
- voz: 5 WAVs do Piper — 4,83 + 5,48 + 5,91 + 5,29 + 5,46 s = **26,97 s**;
- legenda: **23 cues**;
- render: **27,10 s** de MP4 **1080×1920 @ 30 fps**, 5.746.371 bytes;
- entrega: **−14,12 LUFS**, **−1,48 dBTP**, LRA 3,5, h264 High / `yuv420p` /
  faixa `tv` / `bt709` + AAC 48 kHz estéreo — `conferir_entrega` **`ok True`**.

Rodar de verdade é o que separa um defeito teórico de um real. Dois apareceram:

- **Na CLI:** o `lms chat` emenda escapes de terminal na mesma linha da resposta, e o
  parser morre no cursor antes de ver o JSON:

  ```
  Expecting value: line 1 column 2 (char 1): '\x1b[K\x1b[?25h{"titulo": ...'
  ```

  `_texto_do_cli` agora raspa ANSI (`_ANCSI`) antes de parsear; o gate
  `test_cli_raspa_os_escapes_de_terminal_antes_de_parsear` injeta o preâmbulo medido
  e exige o objeto. Os gates de suporte são
  `test_roster_de_cli_le_a_primeira_coluna_da_tabela`,
  `test_comando_de_cli_com_tokens_posiciona_modelo_e_prompt` e
  `test_token_de_modelo_vazio_nao_deixa_argumento_solto`, mais
  `test_lmstudio_cli_fala_com_o_estudio_sem_o_servidor_http` no registro. Prova de
  mutação: **7/7** alvos RECUSARAM com o patch revertido e os arquivos voltaram byte
  iguais.
- **No exame de entrega:** o laudo reprovaria o arquivo que o próprio comando gerou.
  O `--pico` do [`engine/delivery.py`](../engine/delivery.py) é o *alvo* pedido ao
  `loudnorm` (−1,5 dBTP), e o mesmo número era o *teto* do exame; a mensagem
  formatava em `.0f` e saía "True peak -1.5 dBTP acima de -2 dBTP". Quem reprova é o
  teto da plataforma (−1,0 dBTP): `main` usa `teto = max(args.pico, PICO_TETO_DBTP)`
  e a mensagem agora é `.1f`. Os gates `test_o_alvo_de_normalizacao_nao_e_o_teto_do_exame`
  e `test_a_mensagem_do_pico_cita_a_casa_decimal_do_teto`, em
  [`tests/test_delivery.py`](../tests/test_delivery.py), travam a separação
  alvo/teto.

O chat da timeline também rodou de verdade, por HTTP e sem token, contra o Ollama
local (`qwen2.5:7b`, 11434): o modelo chamou `validate_timeline` e
`add_timeline_marker`, o guarda de colisão recusou dois `move_clip` que se
sobrepunham, e três chamadas aplicadas viraram **três passos de `undo`** até o
estado exato — `self._undo` é por processo, então o histórico da timeline morre com
o servidor; o que sobrevive em disco são as versões do projeto. Um modelo fraco
repete: 10× `validate_timeline` e 11× `add_timeline_marker` antes da última rodada,
quando as ferramentas são retiradas e o resumo sai. Não é bug do laço (o prazo de
turno e o `TETO_ROUNDS=12` seguraram), é o modelo. Nota de ambiente: o payload fixo
do agente mede ~5.183 tokens e uma rodada com `inspect` ~5.573 — com `CONTEXT 8192`
os turnos que carregam skill estouram; `lms load qwen/qwen3.8-27b --context 16384`
é o remédio.

### Run ponta a ponta com o modelo real (medido em 2026-12-04)

`python -m engine.pipeline "por que você esquece o que lê" --segundos 20` rodou
duas vezes contra o `qwen/qwen3.8-27b` carregado no LM Studio (AMD AI Bundle,
porta 1234, token em `CLIPMIND_LLM_API_KEY`). O segundo run — já com as correções
abaixo — mede:

- roteiro: 5 cenas, ~19 s de fala estimada, estrutura imposta por
  `response_format: json_schema` (o log diz qual rung foi aceito);
- voz: 5 WAVs do Piper `pt_BR-faber-medium` — 3,35 + 3,74 + 3,94 + 3,33 + 3,27 s
  = 17,63 s, que é a duração da composição (17,64 s @ 30 fps);
- legenda: 16 cues, última terminando em 17,635 s, **zero sobreposições**;
- fundo: `brasa` — a mesma paleta dos dois runs, porque vem do `sha256` do prompt;
- render: 20,4 s de relógio para 17,64 s de vídeo, 3.912.471 bytes;
- áudio final: −15,6 → −14,0 LUFS pedido; `conferir_video` mede −13,98 LUFS,
  true peak −1,5 dBTP, LRA 2,2, h264 High / `yuv420p` / faixa `tv` / `bt709`,
  AAC 48 kHz estéreo;
- quadro: cinco frames decodificados do MP4 entregue têm 2.436–3.725 cores
  distintas na amostra e luminância 12,7–15,2 na faixa do topo (a camada de fundo
  pinta sob o texto), com as faixas de texto em y≈404–588 (card) e y≈920–984
  (legenda) — ambas dentro da zona segura 288–1248.

### O que o run e a leitura do contrato corrigiram

1. **`response_format` (defeito real, reproduzido):** o cliente mandava
   `{"type": "json_object"}` e este LM Studio responde 400
   `'response_format.type' must be 'json_schema' or 'text'`. `chat_json` agora
   sobe uma escada `json_schema → json_object → text`, memoriza o que o servidor
   aceitou por `BASE_URL` e só gira em 400 que cite `response_format` — um 400
   de verdade continua subindo. O roteiro é pedido com `ESQUEMA_ROTEIRO`
   (gramática do modelo), e `validar_roteiro` segue sendo a barreira final.
   Nenhum teste antigo pegou isso porque o servidor falso aceitava qualquer
   payload; hoje o fixture devolve o 400 no formato do LM Studio.
2. **Cues sobrepostas:** o piso de leitura de 0,45 s empurrava o fim de uma cue
   para depois do início da seguinte (no primeiro run: cue 3 até 3,244 s com a
   cue 4 começando aos 3,193 s). O agrupador corta o piso no início da próxima
   tela — a legenda fica contínua e o `subtitles=` do motor legado (libass) não
   desenha duas cues juntas.
3. **Orçamento de fala sem gate:** `validar_roteiro` só barrava o teto absoluto
   de Shorts, e havia teste afirmando que um roteiro de ~175 s servia para um
   pedido de 60 s. O alvo do criador agora vale: o teto de palavras vai escrito
   na peça do criador (modelo não conta segundos) e a validação recusa acima de
   1,5× o pedido, antes de gastar TTS e render.

Prova de mutação das três: sem o corte de piso, 2 testes de legenda vermelhos;
sem o gate de orçamento, `test_validar_roteiro_barra_o_roteiro_muito_acima_do_pedido`
vermelho; sem o teto de palavras no prompt,
`test_o_orcamento_de_palavras_vai_para_a_peca_do_criador` vermelho.

### Bloqueado com evidência

A cadeia inteira rodou contra o modelo, então não falta mais etapa de pipeline.
O que segue dependente do estado da máquina: o passo 1 é lento com o 27B
carregado — entre o processo abrir (08:17) e o MP4 sair (08:27) foram ~10 min de
relógio, a maior parte deles na geração do roteiro — e o canal do LM Studio com
o `llama-server` travou no meio de uma tentativa; recuperação documentada no
README (`lms unload` + `lms load`).

### Superfície de agente: o catálogo chega nas ferramentas (medido em 2026-12-04)

A proposta é "IDE + OpenCode + Codex + Cursor", mas nenhuma dessas ferramentas
lia o catálogo: `.claude/skills` e `.agents/skills` tinham 2 das 23 skills do
projeto (`shorts-pipeline`, `youtube-delivery`), e o teste de espelho passava
verde porque iterava sobre o que existia no espelho e dava `continue` no que
faltava.

- **`engine/skills_install.py`**: espelha `skills/` em `.claude/skills` e
  `.agents/skills`, arquivo por arquivo. `--check` mede sem escrever e sai 1;
  `--json` dá o relatório para máquina ler. As 14 oficiais do Remotion aparecem
  como `estranhas` e não são tocadas; arquivo que saiu da fonte some da cópia.
- **Instalado e versionado**: o `.gitignore` ignorava `.claude/skills/` e
  `.agents/skills/` inteiros. Agora ignora só `remotion-*/`, então os 46
  arquivos de espelho entram no clone — agente não precisa de passo extra.
  Isso vale a partir do commit que leva os espelhos junto com o rework: na
  árvore atual eles estão presentes no disco e fora do índice (`git add` neles).
- **`AGENTS.md` na raiz, `CLAUDE.md` de ponteiro**: a camada que OpenCode, Codex,
  Cursor e Qoder leem sem configuração, com as duas portas de render, os gates e
  as capacidades que não existem.
- **Gates novos**: `tests/test_skills.py` parametriza os 46 pares (skill ×
  diretório) e `tests/test_skills_install.py` exercita o instalador em árvore
  sintética (12 testes) e o servidor MCP (8 testes). A suíte foi de 887 para 952
  testes.
- **Prova com a ferramenta real**: `opencode debug skill` (OpenCode 1.17.18)
  lista as 23 skills locais, resolvidas em `.agents/skills`, mais as 14
  oficiais; antes do instalador eram 2. Medido pelo `opencode` global da
  máquina, que estava quebrado — `bin/opencode.exe` era o stub do postinstall
  que não rodou — e foi consertado rodando `node postinstall.mjs` no pacote
  global (link do binário real de `node_modules/opencode-ai/node_modules/opencode-windows-x64/bin`,
  479 bytes → 184.048.520, `opencode --version` → `1.17.18`).
- **MCP (`engine/mcp_server.py`)**: as 21 funções de `timeline_agent.TOOLS`
  viram ferramentas MCP em stdio, sem segunda implementação. O registro vai no
  repo — `opencode.json`, `.mcp.json` (Claude Code), `.cursor/mcp.json` (Cursor)
  — e o Codex usa `[mcp_servers.clipmind]` em `~/.codex/config.toml`.
  `mcp>=1.29.0` entrou em `requirements.txt` (a lib só estava aqui de
  carona no `semgrep`).
- **`tests/test_mcp_server.py` (8 testes)**: cliente e servidor reais em
  memória, conferindo `initialize` (nome + instruções), `list_tools` (as 21,
  com a descrição vinda do primeiro parágrafo da docstring) e `call_tool`
  criando projeto e devolvendo o erro do motor como resposta, não como exceção.
- **Prova com a ferramenta real**: `opencode mcp list` →
  `✓ clipmind connected` com o `opencode.json` versionado.
- **Prova de mutação**: tirar uma ferramenta do registro quebra 5 testes do MCP;
  remover a `description` explícita quebra exatamente o teste da docstring; e
  apagar a guarda de callable quebra exatamente o teste da guarda.
- **O que fica de fora da medição**: `codex`, `claude` e `gemini` não estão
  instalados aqui (`command -v` → ausente) e o `cursor` é o launcher do app, sem
  inspeção de contexto por linha de comando — as rotas `.agents/skills` (Codex,
  Cursor) e `AGENTS.md` na raiz vêm da documentação das ferramentas. Medido de
  verdade: OpenCode (`opencode debug skill`, `opencode mcp list`) e o Qoder
  Desktop desta sessão, que passou a carregar `AGENTS.md` como instruções do repo
  e registrou as 23 skills — antes via só as mesmas 2.
- **Prova de mutação**: apagar `.agents/skills/podcast-editing` deixa vermelho
  exatamente o caso `[.agents\skills-podcast-editing]` — o teste antigo passaria
  verde; acrescentar uma linha na cópia `.claude` deixa vermelho
  `[.claude\skills-shorts-pipeline]` e `python -m engine.skills_install` conserta;
  tirar o `unlink` do instalador quebra
  `test_arquivo_apagado_da_fonte_sai_da_copia`, e tirar o `mkdir` recursivo
  quebra 8 testes.

### Gerar vídeo de qualquer roteiro pela página (medido em 2026-12-22)

O pedido foi gerar um vídeo de IA de qualquer roteiro, com três escolhas do
operador: as duas portas de entrada (roteiro colado e ideia para o LLM), o visual
de cada cena e a superfície — a página `/editor`.

- **Roteiro do criador sem o LLM** (`engine/pipeline.py`): `roteiro_de_texto`
  corta o texto em cenas de forma determinística — parágrafos separados por linha
  em branco, itens numerados ou com marcador, e um bloco único sem marcador vira
  uma cena por frase. `# Título` na primeira linha vale como título; o card de
  cada cena é a primeira frase cortada em 60 caracteres numa fronteira de palavra;
  texto começando com `{` passa direto por `validar_roteiro`. Na CLI é
  `--roteiro arquivo` (`-` lê do stdin). O que não cabe no alvo é recusado com o
  número medido, em vez de cortado em silêncio.
- **Progresso sem inventar linha** (`engine/pipeline.py`): `_progresso` imprime
  `[pipeline] …` e entrega a mesma linha a um ouvinte registrado por
  `definir_ouvinte`. O ouvinte é um `contextvars.ContextVar`, não um global:
  `asyncio.to_thread` copia o contexto, então dois jobs simultâneos não dividem o
  mesmo ouvinte.
- **A rota** (`engine/editor_api.py`): `POST /api/editor/gerar` confere o corpo
  (campos desconhecidos, roteiro e ideia vazios, `formato` só `shorts`, `segundos`
  entre 1 e 300), cria o job e devolve o registro; `GET /api/editor/geracoes`
  lista da mais recente para a mais velha e `GET /api/editor/geracoes/{job_id}`
  devolve o progresso acumulado. O job roda o pipeline em `asyncio.to_thread` e
  broadcasta `editor_geracao` no `/ws`. Não passa pelo `MANAGER` do render legado:
  ele exige um projeto que já existe.
- **A página** (`templates/editor.html`, `static/editor.js`, `static/editor.css`):
  o botão **Criar vídeo** na topbar abre o diálogo com roteiro, ideia e segundos;
  a lista de progresso só mostra linhas que o pipeline imprimiu; o cartão de
  resultado traz duração, cenas, cues, fundo, "Abrir o projeto", "Ver no monitor"
  e o link de download. Um job que ainda está rodando é restaurado depois do
  reload. Voz e tema ficaram de fora do diálogo de propósito: não há rota que
  liste vozes e fundos, e a regra do repo é não mostrar dado que não existe no
  backend.
- **Medido ponta a ponta**: `POST /api/editor/gerar` com 3 cenas e `segundos: 20`
  chega a `done` em 29,5s com 9 linhas de progresso, e o MP4 mede −14,01 LUFS /
  −2,01 dBTP / LRA 2,8. Um segundo run, pela página, de 2 cenas, saiu com 8,65 s
  de vídeo medindo −14,0 LUFS / −1,52 dBTP / LRA 3,9 e 1.707.014 bytes no
  `/download`; o monitor ficou com `readyState 4` na fonte `/preview/…` e o novo id
  apareceu selecionado no seletor depois de "Abrir o projeto".
- **Prova de mutação**: 7 mutações nos gates novos (roteiro não repassado, ouvinte
  não registrado, formato, faixa de segundos, ordem da listagem, contexto contra
  global e entrega da linha) — todas recusadas pelo teste indicado, com cada
  arquivo restaurado byte a byte e o sha256 conferido.
- **O que não foi possível**: o clique do mouse. O Browser embutido não entrega
  eventos de ponteiro nem de teclado à página (`visibilityState: hidden`,
  `attached: false`); um botão que já existia na página falha do mesmo jeito e
  nenhum `click`/`pointerdown`/`keydown` chegou aos escutas de diagnóstico, então
  o fluxo foi percorrido pelos manipuladores da própria página e conferido no DOM.
  O `take_screenshot` saiu `NATIVE_BROWSER_VIEWPORT_UNAVAILABLE`.
- **Gates na árvore final**: `python -m pytest tests -q` → 1093 passed em 151,87s;
  `npx vitest run` → 29 passed; `npx tsc --noEmit` limpo; `node --check
  static/editor.js` ok; `python -m engine.skills_install --check` e
  `python -m engine.mcp_server --check` saem 0.

### O visual de cada cena sai da GPU AMD (medido em 2026-12-23)

O pedido era "clipes de vídeo de IA" por cena, e depois, com razão: *"quero aquele
que faz animação de fato, não foto estática"*. `engine/visual_ia.py` tem duas
portas, cada uma com geração + montagem, e `montar_visuais` escolhe pela flag
`--visual video|imagem` (sozinha vale `video`) ou pelo seletor **Visual por cena**
da página `/editor`.

- **A porta de animação é AnimateDiff-Lightning**: módulo de movimento destilado
  para 4 passos (0,91 GB) sobre SD1.5 fp16, 16 quadros por geração em 384×672,
  `guidance_scale=1.0`. O que sai é desenho animado de fato — as patas da raposa
  mudam de fase entre quadros, medido como diferença média de 11,48 a 46,11 em
  0–255 entre vizinhos. `montar_clipe_de_quadros` fecha o ciclo ida-e-volta na
  duração da fala, então nenhum quadro fica parado no fim da cena.
- **A correção que tornou isso possível**: `UNetMotionModel` não implementa
  `set_attention_slice`, então o `pipe.enable_attention_slicing()` da pipeline não
  instalava nada e cada atenção pedia a matriz inteira de `(quadros·cabeças, seq,
  seq)` — a recusada foi exatamente 4 161 798 144 bytes, o que bate com 384×672×16
  em fp32 (`upcast_attention` é o padrão do SD1.5). `_cano_animacao` desliga
  `upcast_attention`/`upcast_softmax` e chama `Attention.set_attention_slice(8)`
  nos 74 módulos, um por um.
- **A afirmação falsa que rabisso desta rodada**: eu havia escrito que a máquina tem
  4 GB de VRAM e que por isso SDXL não cabe. Não tem. É uma Radeon RX 9060 XT de
  16 GB; o `AdapterRAM` do WMI reporta 4 293 918 720 porque o campo é de 32 bits e
  trunca. Blocos de até 12 GB foram alocados num processo ocioso (13 GB recusado),
  e `torch_directml` não expõe contador de uso — só `gpu_memory()`, que devolve
  zeros. O que limita é o DirectML por alocação, não a placa. SDXL continua sem
  testar: nada nesta máquina depende dele.
- **Tempo medido**: de 166 a 186 s por cena na porta de animação — três corridas de
  384×672×16 a 4 passos deram 166,4 s, 181,0 s e 185,5 s — e 231,4 s a 512×768, que
  também cabe, mas é 2:3 e o corte para 9:16 perde 16% da largura, contra 1,5% de
  384×672. Montar o cano custa de 12 a 20 s uma vez por processo. Na porta de imagem,
  com os pesos em disco, cada quadro sai em ~21 s de amostragem (25 passos).
- **A porta de animação quer a GPU quase só para ela**: a primeira corrida ponta a
  ponta falhou no decoder do VAE com 66 060 288 bytes recusados — depois dos 4
  passos, quando a amostragem inteira coube. A mesma cena gerou sozinha logo depois
  (181,0 s), com e sem o Piper no processo, então o que faltou foi espaço, não a
  pilha. Não medi qual co-residente ocupou a placa.
- **O que a porta de imagem preserva**: SD1.5 fp16 em retrato 512×768 com o decoder
  em tiling — o bloco contíguo de ~1 GB do VAE inteiro é recusado, e o
  `tile_overlap_factor = 0.5` existe porque o overlap padrão de 0.25 deixava uma
  faixa horizontal na imagem (comparação na mesma semente).
- **Defeito achado pela corrida ponta a ponta**: as duas portas arredondavam a
  duração para o número de quadros mais próximo, e 4,91 s viravam 147 quadros =
  4,900 s (`animar_imagem`) ou 4,833 s (`montar_clipe_de_quadros`) — o clipe ficava
  mais curto que a fala e o motor recusava a entrada com
  `Saída 00:00:04 maior que a duração de visual_01.mp4`. `_quadros_na_faixa` arredonda
  para cima agora, e o teste de integração mede o arquivo no ffprobe em vez de
  confiar no `out_point` que a própria timeline pediu.
- **O primeiro conserto não bastava (mesma corrida, 2026-12-23)**: com a conta
  arredondada para cima, o run ainda parou na cena 2 — `visual_01.mp4` fechou em 148
  quadros (4,933 s) para 4,9459 s de fala, `visual_02.mp4` em 130 (4,333 s) para
  4,3886 s e `visual_03.mp4` em 98 (3,267 s) para 3,3205 s. Causa: o `setpts`
  esticava `voltas × duração_do_ciclo`, mas N quadros ocupam N−1 intervalos — o último
  quadro da fonte pousa um intervalo antes da soma e o filtro `fps` fica sem matéria no
  rabo; o `-frames:v` é teto, não piso. Agora o fator vai até `(voltas·N − 1)/nativo`
  mais um quadro de folga e o corte fecha na conta exata: as 9 durações conferidas
  (4,9459 / 4,3886 / 3,3205 / 4,91 / 0,5 / 2 / 3 / 6,7 / 12,34 s) batem o alvo nas duas
  portas. O gate novo parametriza as falas reais recusadas e faz a conta do lado do
  teste, sem importar o helper — com a fórmula antiga ele fica vermelho nos mesmos
  148/149, 130/132 e 98/100 medidos no arquivo.
- **Entrega medida (porta `imagem`)**: 9,02 s de vídeo, 7 cues, 3 visuais; −14,02 LUFS /
  −1,63 dBTP / LRA 1,2; h264 High `yuv420p` `tv` `bt709`, AAC 48 kHz estéreo. O
  quadro 60 do MP4 final mostra o visual da cena com o card e a legenda por palavra
  por cima.
- **Entrega medida (porta `video`, 2026-12-23)**: `--roteiro .tmp/roteiro_anim.txt
  --segundos 12 --visual video` levou 9m31s de ponta a ponta e fechou em 12,800 s /
  382 quadros / 1080×1920 / 30 fps / 18,3 MB com 10 cues e três clipes animados.
  `engine.delivery --medir` no arquivo final: −13,88 LUFS, true peak −1,5 dBTP,
  LRA 1,7, h264 High `yuv420p` `tv` `bt709`, AAC 48 kHz estéreo, `ok: true`. O
  movimento está no MP4 entregue, não só nos PNGs: quatro amostras de 0,3 s dentro da
  cena 1 deram diferença média de 31,0 a 51,3 em 0–255 com bbox cobrindo o quadro
  inteiro (0,0,1080,1920).
- **O que a animação não é**: não é modelo texto-para-vídeo, não há keyframe nem
  auto-reframe. São 16 quadros = 1,33 s de tela a 12 fps repetidos em ciclo
  ida-e-volta; cena mais longa que ~2,7 s repete o movimento. A nitidez é a do
  SD1.5 ampliado para 1080×1920. No quadro 1,60 s do MP4 entregue, visível a olho:
  o upscale de 384 para 1080 deixa banding vertical no fundo liso e o modelo compõe a
  cena com a raposa repetida em dois tamanhos — é o que cabe em 4 passos de amostragem
  numa janela de 16 quadros, não um bug da montagem.
- **Por que a janela para em 16**: 24 e 32 quadros rodam nesta GPU (233,0 s e
  192,4 s, ambos caibem), mas a imagem se desfaz depois do primeiro bloco nativo do
  módulo — a diferença entre vizinhos, 11,5–46,1 com 16, vira 56,5–103,0 com 24 e o
  quadro 17 de 32 já não tem raposa nenhuma. Conferido nos PNGs salvos, não só no
  número.
- **Sem GPU, sem fingimento**: `VisualError` sobe com a mensagem do que falta e a
  transação não deixa clipe pela metade; a geração acontece fora do lock da loja.
  Se o DirectML recusar a janela, a mensagem manda rodar `--visual imagem`. Sem
  `--visual`, o fundo continua a paleta de catálogo.
- **Gates novos**: `tests/test_visual_ia.py` mede o clipe no ffprobe (1080×1920,
  30/1, `yuv420p`, a conta exata de quadros), prova que o quadro se mexe até o fim
  da fala, e as recusas (sem quadros, quadro faltando, sem GPU);
  `tests/test_pipeline.py` confere os dois modos apontando para portas
  diferentes, o modo inexistente, a fala ausente e a GPU fora; `tests/test_api.py`
  confere o repasse do seletor e o 400 no modo inválido.
- **Na página**: o DOM real traz o `<select id="gerar-visual">` com as três opções e
  `static/editor.js` manda o valor no corpo do `POST`; o clique do mouse continua
  sem chegar à página (mesma limitação de 2026-12-22).
- **Gates na árvore final (2026-12-23)**: `python -m pytest tests -q` → 1125 passed,
  0 falhas, 153,02s; `npx vitest run` → 29 passed; `npx tsc --noEmit` limpo;
  `python -m engine.skills_install --check` → 23 locais nos dois diretórios com as 14
  oficiais preservadas; `python -m engine.mcp_server --check` → 21 ferramentas;
  `python -m engine.delivery --medir` no MP4 animado → `ok: true`. O gate de skills
  pegou a própria edição desta rodada: a `description` de `motion-graphics` foi
  reescrita com 175 caracteres e o catálogo corta em 140, então a frase foi encurtada
  (117) antes do verde.

## Rodada do contra-plano (medido em 2026-12-23, noite)

O Short da barbearia entregue às 19:58 foi recusado pelo criador: "ficou tudo
deformado". A causa foi separada em três defeitos independentes e cada um foi medido
antes de mexer.

- **A receita estava fora da receita do módulo.** `_cano_animacao` derivava o nome do
  arquivo do global, então pedir `passos=8` carregava o módulo de 4 e a sonda anterior
  concluiu que "o 8-step é lento e ruim" comparando coisa errada. Agora o número pedido
  escolhe o arquivo (`animatediff_lightning_{passos}step_diffusers.safetensors`) e a
  cache é por `(modelo_base, passos)`; `PASSOS_DISPONIVEIS = (4, 8)` recusa antes da GPU
  um número sem arquivo.
- **Ablação de 4 variantes na RX 9060 XT** (mesma cena, mesma semente 20261223, 16
  quadros, 384×672): A guia 1.0/4 passos 201,1 s · B guia 1.6/4 passos 344,5 s (+71%) ·
  C guia 1.0/8 passos 268,4 s · D guia 1.0/8 passos 512×768 385,2 s. O guia 1.6 comprou
  um quadro *mais parado* (delta 11,23 contra 15,57) por quase o dobro do tempo, e a
  resolução maior piorou a deriva (0,382). Ficou A: `GUIA_ANIMACAO = 1.0`.
- **O controle dos dois sujeitos** (E um personagem 175,1 s, F dois personagens 138,1
  s) respondeu o que a ablação não podia: com dois sujeitos a anatomia segura, mas o
  texugo e o ouriço viraram dois humanos genéricos com uma terceira mancha branca, e a
  deriva interna subiu de 0,132 para 0,177 nos mesmos quadros crus. E≡A byte a byte nas
  duas réguas, o que provou que a pipeline é determinística com semente fixa.
- **A legenda soldada no rosto não era limite do motor.** `add_subtitle_clip` cortava
  `margin_v` em 400 px por teto fixo; o teto agora é a altura do quadro menos a fonte
  (`_margem_maxima`). A pipeline pede `position="inferior"` com `margin_v=672`, que é a
  zona segura de base do Shorts: no MP4 entregue a faixa de texto branco medida vai de
  y=1188 a y=1239, com a borda segura em 1248.
- **Regra nova no roteirista**: `SISTEMA_ROTEIRO` passou a exigir UM personagem por
  `Visual:`, em plano médio, olhando para fora do quadro e alternando o lado — a
  conversa se resolve em contra-plano, não em plano único. Teste no prompt para a regra
  não ser editada fora sem querer.
- **Controle do visual virou etapa do pipeline** (`engine/qualidade_visual.py`,
  `controlar_visuais`, roda antes do render). Duas réguas no clipe entregue, 4 cortes
  por MP4: `movimento` (|Δluma| médio entre vizinhos — pega quadro congelado) e `deriva`
  (paleta do primeiro quadro ao pior dos demais — pega o derretimento). O teto
  `DERIVA_MAXIMA = 0.25` foi calibrado entre as duas pontas medidas na mesma porta: o
  run de contra-plano deu 0,103 / 0,142 / 0,218 / 0,219 e o Short deformado deu 0,279 /
  0,309 / 0,279. A distância de paleta *entre* cenas é informativa e não gateia — o caso
  ruim ficou MAIS parecido entre si (0,490) que o bom (0,511), porque figura genérica é
  parecida com figura genérica. O veredito sai no progresso da página `/editor` e no
  resumo JSON em `controle_visual`.
- **O run de contra-plano entregue**: `python -m engine.pipeline
  --roteiro .tmp/roteiro_contra_plano.txt --visual video --segundos 25` → projeto
  `p_fe370c774e`, 4 cenas, 15 cues, 17,102 s, 138 s de GPU por cena (medido pelos
  mtimes dos MP4). `engine.delivery --medir`: −14,15 LUFS, true peak −1,49 dBTP, LRA 1,9,
  h264 High `yuv420p` `tv` `bt709`, AAC 48 kHz estéreo, `ok: true`.
- **O que ainda não está certo, olhando os quadros**: o traço, a paleta e a anatomia
  seguraram, mas a *identidade* do personagem não — o barbeiro da cena 1 (cabelo azul,
  camisa rosa) não é o da cena 3 (careca, camisa branca). Contra-plano resolve a
  deformação, não a continuidade de personagem. É o próximo passo.
- **Gates da rodada**: `python -m pytest tests -q` → 1153 passed; `npx vitest run` → 29
  passed; `npx tsc --noEmit` limpo; `python -m engine.skills_install --check` → 23 locais
  com as 14 oficiais preservadas; `python -m engine.mcp_server --check` → 21 ferramentas.

## Feito na rodada anterior

- **Curva de pico de áudio por instante** (`editor_analysis.py`, `kind="peaks"`):
  `astats` mede o pico de cada quadro de áudio (≈21 ms a 48 kHz) na janela do
  clipe, recortada com `atrim`/`asetpts` dentro de `-af` — a mesma regra do
  loudness, nunca `-ss` na entrada. `peak_curve` agrupa os quadros por intervalo
  (padrão 0,1 s) guardando o pico de cada faixa, devolve `null` no silêncio
  digital em vez de inventar número e limita a curva a **600 pontos** (o intervalo
  efetivo sobe sozinho em clipes longos). No fixture, o primeiro quadro mede
  **+3,92 dBFS**, o tom contínuo **−0,45 dBFS** e os trechos de 2,0 s e 6,0 s
  voltam `null`.
- **Picos como candidatos revisáveis** (`find_peaks`): mediana dos trechos
  audíveis (acima de −60 dBFS), limite = mediana + `rise` (0–40 dB, padrão 6),
  cada trecho contíguo acima do limite vira um candidato no seu ponto mais alto
  com a duração do trecho, e `min_gap` (0,1–60 s, padrão 1 s) mantém o mais alto
  entre vizinhos. Tempo de timeline e de arquivo respeitam `in` e `speed`; o
  grupo é `picos`, o marcador é `#F97316` e o rótulo é `Pico 3.9 dBFS`.
- **Rota `/analyze`**: aceita `rise`, `min_gap` e `interval` além dos parâmetros
  já existentes; valor fora da faixa devolve 400. Com `apply=true` os picos
  entram num único passo de undo (`annotate`) e a resposta conta o que ficou no
  projeto depois da escrita.
- **Agente**: `analyze_timeline_clip` ganhou `rise` e `min_gap`; a resposta traz
  um resumo da curva (`intervalo_s`, `pontos`, `mediana_dbfs`, `limite_dbfs`) e,
  no máximo, 40 candidatos por chamada. O prompt de sistema lista `peaks` entre
  as medições obrigatórias antes de propor corte. As 21 ferramentas não mudaram
  de nome.
- **Interface**: a lista de análise ganhou **Picos de áudio**, com os campos
  `Acima da mediana (dB)` e `Distância mín. (s)` visíveis só nesse tipo. O painel
  desenha a curva em SVG (até 600 barras, linha tracejada do limite) e mantém os
  botões **Aplicar como candidatos** e **Limpar "picos"**.
- **Defeito pego na verificação ao vivo**: **Medir** recriava o inspetor antes de
  montar o pedido, e o `rise` digitado (3) era trocado pelo padrão (6) na
  releitura dos campos. Corrigido com `state.analysisParams`: os valores são
  lidos antes do re-render, guardados no estado e reaplicados no formulário. Na
  interface, `rise=3` passou a produzir “1 pico acima de 2.5 dBFS” e continuou
  `3` depois do resultado.
- **Status do agente quando o LM Studio exige token**: o ramo de falha de
  autenticação devolvia modelo vazio; passou a devolver `"(auto)"`, como o ramo
  desconectado. Nenhum token é lido ou gravado.
- **Skills**: 14 `SKILL.md` (vídeo, áudio, corte, render, acessibilidade, b-roll,
  documentário, games, podcast, short-form, storytelling, transições, tutorial e
  YouTube) citam `kind="peaks"`, a curva no painel e a limpeza do grupo `picos`;
  a seção de limitações diferencia a curva de análise de uma waveform na
  timeline.
- **Docs**: README (curva no bloco Análise, `peaks`/`rise`/`min_gap`/`interval`
  na rota, 731 testes) e roadmap (2.4 concluído, 2.5/2.6 com picos, §9 apontando
  a Fase 3).

Total: **731 testes em 34 s** nesta execução (`python -m pytest tests -q`), sem
xfail e sem LM Studio; o único aviso é o de depreciação do Starlette/httpx na
própria biblioteca. Novos nesta rodada: `tests/test_analysis.py` 54 → 74 e
`tests/test_analysis_agent.py` 12 → 14.

Verificado no servidor real (`127.0.0.1:8011` com `CLIPMIND_PROJECTS`
descartável, sem tocar no servidor da porta 8000): projeto `p_39b343b1d5`, clipe
`c_d60f625a2c` de `video_com_pausas.mp4` (10 s). `/analyze` com
`kind="peaks", rise=3` devolveu **100 pontos a cada 0,1 s**, mediana
**−0,45 dBFS**, limite **2,55 dBFS**, primeiro ponto **+3,92 dBFS**, `null` em
2,0 s e 6,0 s e **1 candidato em 0,0** com rótulo `Pico 3.9 dBFS`. O `apply`
gravou 1 marcador do grupo `picos` (`#F97316`) gastando um único passo
(`annotate`); o undo removeu e a regravação trouxe de volta.

Na interface `/editor`, o clipe selecionado mostrou a opção **Picos de áudio**,
apenas os dois campos desse tipo, a curva desenhada em SVG (600×48, 62 barras
audíveis e a linha tracejada do limite) e a medição com `rise=3` resumida em
“1 pico(s) acima de 2.5 dBFS”. **Aplicar como candidatos** gravou o marcador e
**Limpar "picos"** removeu. O navegador embutido estava com viewport 0×0
(`visibilityState=hidden`): a verificação foi feita por eventos `pointerdown` e
chamadas da própria página, sem screenshot nem clique humano.

## Rodada anterior (2026-10-25 — análise de conteúdo)

- **Análise de conteúdo por clipe** (`editor_analysis.py`): `scene_cuts` (`scdet`),
  `silence_ranges` (`silencedetect`) e `loudness` (`ebur128`) rodam FFmpeg na
  janela do clipe e os leitores de log viraram a fonte única de verdade — o QC do
  render (`editor_render.validate_render`) passou a usar os mesmos parsers em vez
  de manter regex próprio. Os tempos voltam em **tempo de timeline** e em tempo do
  arquivo, respeitando `in` e `speed`.
- **Candidatos gravados no projeto**: operações `annotate` e `clear_annotations`
  (e `remove_region`), um passo de undo por chamada, agrupadas em `cenas`/`pausas`.
  Reanalisar substitui só o próprio grupo, preservando marcadores e regiões feitos
  à mão; duplicados são pulados, mais de 400 candidatos são recusados e cor
  inválida vira erro em vez de branco silencioso. A análise **não corta nada**.
- **Rota `POST /api/editor/projects/{id}/analyze`** com o FFmpeg em
  `asyncio.to_thread` (o event loop serve o WebSocket da interface). Sem `apply`
  não grava nada; `apply` numa análise sem candidato devolve 400.
- **Interface** — regiões deixaram de ser invisíveis: faixa clicável na timeline
  (o clique leva o playhead ao início), painel de regiões com ir/remover, snap
  encaixando nas bordas das regiões, `I` marca entrada, `O` marca saída e `+` cria
  a região entre elas. O inspetor ganhou o bloco **Análise** (tipo, parâmetros
  por tipo, **Medir**, **Aplicar como candidatos**, **Limpar "grupo"**), que
  funciona sem LM Studio ligado.
- **Agente**: `analyze_timeline_clip` e `clear_timeline_annotations` entraram em
  `TOOLS` (19 → 21 ferramentas) e o prompt de sistema agora obriga a medir antes
  de propor corte. A resposta traz `grupo` para a IA saber o que limpar.
- **Defeito de medição corrigido na raiz**: o true peak saía 0,1 dBFS onde havia
  3,9 dBFS, porque `-ss` na entrada faz o FFmpeg descartar ~21 ms de priming do
  decodificador AAC antes do filtro. A janela de áudio passou a ser recortada com
  `atrim`/`asetpts` dentro de `-af`; confirmado decodificando o fixture para WAV e
  medindo a amostra de pico. Teste travado nos números reais (−4,6 LUFS, 3,0 LU,
  +3,9 dBFS) existe para a regressão não voltar.
- **Dois defeitos pegos pelos testes antes de qualquer commit**: `parse_black_log`
  devolvia faixa de preto com duração zero (parênteses redundantes deslocaram os
  índices dos grupos capturados) e `/analyze` com `apply` estourava
  `KeyError: 'markers'` porque `build_annotations` omitia uma das chaves conforme o
  tipo de análise.
- **Skills**: 16 `SKILL.md` atualizados — `tools:` com as duas ferramentas onde o
  método depende de medir, seção 9 reescrita para dizer o que é medido hoje e o que
  continua não existindo (transcrição, waveform, curva de pico por instante,
  filtros de áudio, LUT, scopes, rastreamento), e frases que afirmavam "não há
  detecção de silêncio/cena" foram corrigidas. `test_skills.py` recusa ferramenta
  inventada, e `accessibility-and-quality-control` ficou só com `analyze_timeline_clip`
  porque seu procedimento não grava candidatos.
- **Docs**: README (21 ferramentas do agente, 22 operações, rota `/analyze`,
  atalhos `I`/`O`, bloco Análise, `editor_analysis.py` na árvore, 709 testes) e
  roadmap (Fase 2 com status por item, §1.2 e §8 corrigidos, regras de continuação).

Total daquela rodada: **709 testes em ~18 s**, sem xfail e sem LM Studio. Novos:
`tests/test_analysis.py` (54) e `tests/test_analysis_agent.py` (12).

Verificado na interface com o servidor real (`/editor`): no projeto
`p_cc3f9bd97c`, o clipe de `video_com_pausas.mp4` iniciado em 6 s devolveu as
pausas em **00:08 → 00:10** e **00:12 → 00:14** (`source_start` 2,0 e 6,0),
**Aplicar como candidatos** escreveu 2 regiões do grupo `pausas` (`#4F8CFF`)
gastando um único passo de undo (`annotate`), **Limpar "pausas"** zerou as faixas
e a regravação as trouxe de volta; clicar na faixa levou o playhead ao início da
região e `I`/`O`/`+` criaram uma região manual de 8 s a 12 s ao lado das medidas.
O loudness do mesmo clipe pela rota deu **−4,6 LUFS integrados, LRA 3,0 LU, true
peak +3,9 dBFS** — os mesmos três números que `tests/test_analysis.py` trava, agora
medidos pelo servidor de verdade, com o pico acima de 0 dBFS que o `-ss` na entrada
escondia.

## Rodada anterior (2026-10-24)

- **Suíte HTTP da API** (`tests/test_api.py`, 83 testes): criar/listar/ativar/apagar
  projeto, cada rota de operação, undo/redo, versões, validação, render, filas,
  cancelamento, QC, mídia, uploads, skills e chat — inclusive os códigos de erro.
- **Endurecimento da camada HTTP**: corpo malformado agora devolve 400 com
  mensagem em `detail` (antes podia virar 500); `create_project` recusa campo
  inesperado em vez de ignorar; e a separação 400/404 foi corrigida — id de
  projeto, clipe ou versão que não existe é recurso ausente, o resto é pedido
  inválido. Nenhuma resposta vaza traceback.
- **Operação sem efeito não consome undo nem versão** (`_assinatura` compara o
  estado ignorando `updated_at`/`recent_operations`).
- **Volume validado nas duas entradas** (`_valida_volume`): `add_clip` aceitava 9
  e `set_clip_properties` cortava em 4, contradizendo as docstrings que o modelo lê.
- **Suíte do agente da timeline** (`tests/test_timeline_agent.py`, 65 testes na
  época; 67 hoje): ferramentas congeladas por nome, varredura provando que todo id
  inexistente volta como `{"ok": false}`, rejeição de colisão/velocidade/volume/cor
  sem gastar undo, exclusão exigindo `confirm`, e o LM Studio **simulado** (ordem
  dos eventos, histórico por projeto, `reset_chat`, token mascarado, timeout de
  turno) com cliente falso.
- **README** com o editor profissional: fluxo, atalhos, endpoints, variáveis
  `CLIPMIND_PROJECTS` e `CLIPMIND_TURN_TIMEOUT`, árvore e seção de testes.
- **Motor e render cobertos por teste**: conversão de tempo/fps,
  add/move/trim/split/delete/duplicate/slip/slide/roll com ripple, colisões,
  velocidade, transform/cor com limites, transição, fades, marcadores, regiões,
  `validate_project`, undo/redo transacional, persistência, versões e restauração;
  render com QC por ffprobe/ebur128/blackdetect, prévia vs. export com mesma
  duração e proporção, cancelamento colhendo o processo no Windows e apagando o
  parcial (`tests/test_project_engine.py`, `tests/test_render.py`).
- **Skills**: 21 catálogos com as 10 seções obrigatórias em ordem, ferramentas
  conferidas contra `timeline_agent.TOOLS`, carga sob demanda com truncamento
  sinalizado (`tests/test_skills.py`).
- Cores deixaram de ser texto livre: `normalize_color` aceita `#RRGGBB`, `0xRRGGBB`
  e nomes PT/EN e devolve erro claro para o resto.

## Pendente (próxima rodada)

- **Janela de animação mais longa**: 16 quadros cobrem 1,33 s de tela e o ciclo
  ida-e-volta repete o movimento em cena longa. Passar disso já cabe na GPU e roda,
  mas degrada — o problema é numérico (fp16 no DirectML depois do bloco nativo do
  módulo), não de memória. Não há correção medida ainda.
- **Custo por cena da porta de animação**: de 308 a 323 s medidos a 384×672×16 com
  `GUIA_ANIMACAO=1.6` (a cena 1 paga o montar do cano: 444 s). Um Short de 8 cenas leva
  ~43 min só de GPU; a guia 1.0 custava de 164 a 188 s porque fazia lote metade, e a
  porta de imagem continua sendo a escolha quando o prazo aperta.
- **Identidade de personagem entre cenas segue aberta**: a âncora de visual (mesmas
  palavras descrevendo o personagem em toda cena) baixou a distância de paleta média de
  0,616 para 0,487 na régua corrigida (`scripts/mede_paleta.py`), mas o design não
  segurou — a cena 2 do teste da raposa saiu mancha e a cena 3 voltou com duas raposas.
  A base de desenho animado foi testada e recusada: `frankjoshua/toonyou_beta6` na mesma
  cena e semente montou o cano em 40,2 s e gastou de 310 a 331 s na cena (contra 368,7 s
  do SD1.5), porém o movimento médio entre quadros caiu de 13,04/255 para 2,08/255 — retrato
  que respira — e a cena de dois personagens virou close de um só. Verbo de ação no pedido
  não acordou a base: o pedido parado deu Δ 1,99 e o cheio de ação deu Δ 1,45. Ficou o SD1.5.
- **Régua de movimento**: `scripts/mede_movimento.py` mede o Δmédio de luminância entre
  quadros consecutivos, que é o número atrás de "tem animação de fato". SD1.5 na cena da
  barbearia deu 13,04 de média com saltos de 44,1 e 30,1 em dois pares — move e troca o
  desenho no meio do clipe, o "zuado" relatado. Faltava as duas coisas, e elas se separam:
  amplitude sobe o Δ (16,11 → 24,44 com a escala 1.15) sem mover o sujeito, e coerência é o
  que falta para o Δ virar deslocamento. Ver a medição de `ESCALA_MOVIMENTO` abaixo.
- **Uma semente para o roteiro inteiro**: `semente_do_roteiro` deriva do título por
  sha256 e `montar_visuais` passa a mesma para todas as cenas; antes cada cena subia com
  ruído inicial próprio, que é metade do desenho. Implementado e testado em
  `tests/test_pipeline.py`; o efeito medido na paleta vem da corrida da barbearia.
- **Cena condicionada na cena anterior, implementado e medido (2026-12-24)**: `ancora` em
  `vi.gerar_quadros` liga o `AnimateDiffVideoToVideoPipeline` (o `Img2Video` que a ideia pedia
  não existe no diffusers 0.31.0) e `montar_visuais` passa o MP4 da cena anterior para as
  seguintes. As medições abaixo têm o backend no nome porque o `auto` decide o módulo pela pilha:
  as cinco primeiras rodaram no `python` do PATH, que é torch 2.4.1+cpu + DirectML, e por isso
  fecharam em Lightning/SD1.5 a 4 passos e guia 1,0 — `int(4 × 0,6)` = 2 passos de denoise, que
  não é o caminho entregue. Na mesma semente e âncora, com o último quadro repetido nos 16
  lugares: 0,45/1,0 dá Δ 1,34; 0,60/1,0 dá Δ 2,64 com âncora→q1 0,103; 0,60/1,5 dá Δ 5,93 a
  0,148; 0,60/1,8 dá Δ 14,21 a 0,223; 0,75/1,5 dá Δ 30,60 a 0,553 e o desenho vira confete.
  Trocar o frame pela **cauda animada** do clipe (16 quadros lidos com `-sseof`) deu Δ 7,54 com
  deriva interna 0,057 e âncora→q1 0,157: +27% de movimento pelo mesmo preço de identidade, e o
  módulo destilado de 8 passos (4 efetivos) deu Δ 6,08 a 0,161 — o mesmo balanço, vassoura ausente.
- **No cano certo a âncora trava o personagem e o formato dela é indiferente (2026-12-24)**: a
  mesma cena no `.venv-rocm` (torch 2.14.0+rocm10.1.0, `em_rocm()` verdadeiro, `auto` → V3 sobre
  o toonyou a 25 passos e guia 8, força 0,6, escala 1,5, 16 quadros) deu **cauda Δ 10,38 · pico
  11,17 · deriva 0,052 · âncora→q1 0,113** contra **quadro único Δ 9,97 · pico 10,80 · deriva
  0,043 · âncora→q1 0,128**. É ~4× o movimento do Lightning na mesma receita e a identidade fica
  bem dentro da régua, mas as duas folhas são o mesmo texugo na mesma pose — mão no bolso, cabeça
  que vira, boca que abre no quadro 12 — sem vassoura. O ganho de cauda sobre quadro único era do
  orçamento de passos (2 efetivos), não do formato: com 15 passos efetivos o módulo já tem de onde
  sair. O que resta é o gesto, e as alavancas são a força do SDEdit e o gancho do módulo.
- **A curva força × escala sob V3/ROCm, medida folha a folha (2026-12-24)**: mesma cena, mesma
  semente, cauda do clipe 1 como âncora, no formato Δ médio / âncora→q1 — 0,60/1,0 (o padrão
  anterior do engine) dá **6,73 / 0,098**; 0,45/1,5 dá 8,57 / 0,081; 0,60/1,5 dá 10,38 / 0,113;
  0,75/1,5 dá **12,73 / 0,179**; 0,60/1,8 dá 17,48 / 0,175; 0,90/1,0 dá 9,44 / 0,248; 0,90/1,5 dá
  15,71 / 0,290; e o controle **sem âncora** a 1,5 dá 21,77 / 0,385. A curva é monotônica dos dois
  lados: a âncora é o freio do movimento e a força é o pedal — o que a sonda 6 não tinha mostrado
  é que a identidade aguenta até ~0,90 aqui, porque 15 passos efetivos re-denoiseiam de verdade,
  coisa que os 2 passos do Lightning não faziam. Olhando as folhas, porém, 0,60/1,8 não é mais
  animado que 0,60/1,5: o Δ extra é a parede virando mosaico com o texugo na mesma pose, e a 0,90
  quem aparece é outro personagem com outra roupa. Ficou **0,75 de força com 1,5 de escala**
  (`FORCA_CONDICIONAMENTO`, `ESCALA_CONDICIONAMENTO`): quase o dobro do movimento do padrão antigo
  com a identidade dentro de `DERIVA_MAXIMA`. O gesto continua problema do modelo, não da
  regulagem — o controle sem âncora é o único quadro em que a vassoura aparece na mão dele.
- **Traço digital entrou, 24 quadros não (2026-12-24)**: quatro casos no V3/ROCm, mesma semente,
  âncora na cauda do clipe 1, dois personagens no pedido, no formato Δ / deriva interna /
  âncora→q1 — 16 quadros com o traço atual dão 12,31 / 0,066 / 0,168; 24 com o atual dão
  15,22 / **0,257** / 0,228; 24 com o digital dão 16,98 / **0,369** / 0,324; 16 com o digital dão
  **15,01 / 0,093 / 0,164**. Os dois casos de 24 quadros estouram `DERIVA_MAXIMA` (0,25) e a
  folha mostra o sujeito dissolvendo em borrão a partir do segundo bloco, que é a assinatura de
  pedir mais quadros que o `n_local_frames` nativo do módulo — o teto de 16 continua teto. O
  digital venceu nos três números e é o novo `ESTILO_ANIMACAO`; ele compra contorno e
  saturação, não cell limpo de estúdio: a pincelada é do checkpoint. E o quadro com dois
  personagens segurou (barbeiro de pé + ouriço no banco, Δ 15,01, régua verde), o que derruba a
  nota antiga de "dois sujeitos não são suportados", medida sob Lightning a guia 1,0.
- **O caco do fundo é da escala condicionada, não da força nem do traço (2026-12-24)**: o short de
  8 cenas entregue com âncora na cena 1 passou nas duas réguas (movimento 10,8–16,7, deriva
  0,027–0,106) e a folha da cena 2 mostra a parede estourada em cacos em todo quadro depois da
  âncora, com a cena 1 sem âncora limpa. Seis casos na mesma semente e na mesma âncora, no
  formato Δ / deriva / âncora→q1: 0,60/1,5 digital → 11,78 / 0,044 / 0,102 · 0,60/1,5 traço
  antigo → 11,73 / 0,041 / 0,102 · 0,75/1,5 digital com "simple background" → 14,45 / 0,038 /
  0,130 · 0,60/1,0 → 8,16 / 0,128 / 0,128 · 0,75/1,2 → **9,82 / 0,062 / 0,133**. Força e prompt
  não movem a agulha do caco; a escala 1,5 → 1,2 move, e a folha de 1,2 está com o muro inteiro.
  `ESCALA_CONDICIONAMENTO` cai para 1,2. A régua de deriva marcou 0,038 no caso quebrado: é a
  mesma cegueira do grão em escala 2,0, caco tem paleta estatisticamente estável, então quem
  julga o fundo é a folha, não o número.
- **Identidade de espécie no pedido (2026-12-24)**: "the stout badger barber with grey fur"
  renderiza HUMANO de avental com brasão de texugo; "anthropomorphic badger, black and white
  striped head, white snout" na mesma semente e no mesmo cano sem âncora deu Δ 10,92 / deriva
  0,095 com as duas figuras animalizadas e o fundo limpo. A palavra que decide é `anthropomorphic`.
- **O codificador cortava o verbo (2026-12-24)**: o `text_encoder` do SD1.5 é CLIP e trava em 77
  tokens — o que passa da borda não vira ruído, não entra. O `gerar_quadros` prefixava
  `ESTILO_ANIMACAO` (28 tokens medidos com o `CLIPTokenizer` do `openai/clip-vit-large-patch14`) e
  as linhas `Visual:` do roteiro de 12 cenas tinham 50–58, somando 77–85: **11 das 12 estouravam e
  o trecho cortado era o final da frase, que é onde mora a ação**. É a causa mecânica do "não tá
  animado" que a régua de movimento não pega: o Δ vem do fundo, o gesto nunca foi pedido. A ordem
  agora é pedido → traço, e `_avisa_corte_do_codificador` escreve no stderr quando estoura. Com a
  identidade em 17 tokens ("the anthro badger barber with grey striped head, round glasses, blue
  apron") e a ação na frente, as 12 cenas fecham em 60–67 tokens, folga de 10.
- **O verbo sobreviveu e o gesto ainda não veio (2026-12-24)**: o short de 12 cenas no V3/ROCm
  com a ordem pedido → traço e `ESCALA_CONDICIONAMENTO = 1,2` não imprimiu nenhum aviso de corte
  (0 linhas "corta em 77" em `.tmp/short_60_v3.log`) e as 12 folhas seguraram o fundo — sem cacos,
  `controle visual` entre mov 7,2–10,4 e deriva 0,054–0,142. Duas coisas não seguraram:
  (1) a espécie, porque o roteiro usou "the anthro badger barber" e a palavra que decide, medida
  acima, é `anthropomorphic` — a folha mostra humano de cabelo verde, não texugo; (2) o gesto, e
  aí a régua mente: fatiando o quadro em faixas, o Δ é quase igual na cabeça, no tronco e nas
  pernas (c1 8,5/9,2/9,5; c3 10,2/12,5/11,7; c12 7,4/9,4/9,0). Movimento articulado concentraria o
  Δ no tronco e deixaria as pernas paradas; Δ uniforme é fervura de textura sobre a mesma pose.
  `MOVIMENTO_PISO = 0,5` não separa as duas coisas — quem julga continua sendo a folha.
- **Still forte → SVD ligado no engine (2026-12-24)**: `MOVIMENTOS` ganhou `"svd"` e o caminho é
  `_cano_still` (toonyou puro, sem módulo) → `_cano_svd` (`StableVideoDiffusionPipeline`,
  `variant="fp16"` do cache) → 25 quadros em 576×1024, que é o 9:16 exato. A âncora deixa de ser
  material de vídeo-para-vídeo e vira a **imagem de partida** do still com `strength=forca`
  (SDEdit numa imagem só). Motivo medido: o Δ uniforme por faixa do corpo é fervura, e o mesmo
  checkpoint sem condicionamento de vídeo entregou quatro personagens e um cenário inteiro (48 s,
  pico 5,40 GB, semente 4242). Custo na placa: 7 min 56 s de sintonização do MIOpen no passo 0 e
  **20,9–22,9 s/passo** no regime quente, ~9,5 min de denoise por cena a 25 passos — perto de 2 h
  para 12 cenas. `svd` não sai do `auto` e recusa o DirectML na mensagem (UNet3D, tensor 5D). O cano
  do SVD não aceita `guidance_scale` — a conta dele é `min_guidance_scale`/`max_guidance_scale`, e
  pedir a outra derruba a chamada. `.gitignore` ganhou `.venv-*/`: o venv ROCm é multi-GB e estava
  à mostra no `git status`.
- **O SVD segurou a composição com movimento (2026-12-24)**: a sonda (`.tmp/sonda_svd.py`,
  still do toonyou reaproveitado → SVD-XT fp16, 25 quadros de 576×1024, `motion_bucket_id` 180,
  25 passos) fechou **pico 12,07 GB** na RX 9060 XT — cabe nos 16 GB. Δ médio **24,47**
  (min 22,81 / max 25,35) contra 7,2–10,4 do AnimateDiff, e o que decide é a divisão por faixa:
  **topo 16,6 · meio 31,8 · base 25,0**. O tronco se mexe mais que a cabeça e mais que as pernas,
  que é a assinatura de articulação; o V3 dava as três faixas praticamente iguais, que é fervura.
  Na folha os quatro personagens continuam quatro do quadro 1 ao 25, com avental azul, óculos e o
  balcão da barbearia no lugar, e os braços mudam de posição entre quadros. Custo medido do trecho
  de vídeo: 16 min 23 s os 25 passos, sendo 7 min 56 s só no passo 0 (sintonização do MIOpen) e
  **20,75–22,93 s/passo** no regime quente. O que a folha não esconde: o enquadramento abre um
  pouco no quadro 21 e a régua de deriva continua cega a personagem — quem confirmou os quatro
  foram os quadros olhados, não o `controle visual`.
- **O negativo proibia o que o roteiro pede**: `extra animals, two animals` estavam em
  `NEGATIVO_ANIMACAO` para matar o fantasma da raposa e brigavam com cena de dois
  personagens conversando. Saiu do padrão; `duplicate subject` fica.
- **Há alavanca de amplitude, e ela não compra animação**: o diffusers 0.31.0 não expõe
  `motion_scale`, mas o `AnimateDiffTransformer3D` que o `MotionAdapter` monta soma o ramo
  de movimento como `output = hidden_states + residual` logo depois do `proj_out`. Um
  `register_forward_hook` naquele `proj_out` é o controle (21 sítios medidos), exposto em
  `ESCALA_MOVIMENTO`. Medido em 2026-12-23 com semente e guia fixos: 1.0 dá Δ 16,11/255,
  1.15 dá Δ 24,44 e 2.0 dá Δ 106,61 com o desenho desaparecido — grão colorido sem cena,
  que passou no controle visual pela deriva mais baixa da série (0,119) e é o que obrigou o
  teto de movimento. A folha de quadros de 1.15 mostra por que subir a escala não é
  animar: a pose do texugo é a mesma do primeiro ao último quadro e o que oscila são a cor
  do avental, a do chapéu e o espelho, que vira mancha. A sonda que cala o ramo (escala
  1e-9) fecha o diagnóstico e inverte a suspeita: Δ sobe para 62,23 com 96,2% dos pixels
  mudando e deriva 0,428 — sem o módulo, os 16 quadros são denoises independentes do mesmo
  prompt e a cena se desfaz. O Δ é em U com mínimo exatamente em 1.0 (0 → 62,23 · 1.0 →
  15,57 · 1.15 → 24,44 · 1.40 → 111,19): o módulo é o que segura a coerência, e congelar é
  o que ele faz bem. Verbo de ação na base embarcada também não resolveu — o texugo
  empurrando a porta deu Δ 17,89 contra 15,57, e a folha mostra um texugo ajoelhado que não
  abre porta nenhuma do quadro 3 ao 8. Animação de personagem precisa de modelo treinado em
  vídeo, não de ajuste neste.
- **O gargalo do modelo treinado em vídeo era o backend, não a VRAM**: o SVD-XT carrega no
  DirectML em 15,0 s e morre na execução com `RuntimeError: the dimesion of at::Tensor must
  be 4 or lower, but got 5` — medido em 6×256×256×6 passos e 14×320×576×10 passos. O UNet3D
  trabalha em 5D do começo ao fim, então o cano nunca rodou ali, e pelo mesmo mecanismo Wan,
  LTX, Hunyuan e CogVideoX caem igual. O índice da AMD (`https://stable.repo.amd.com/rocm/
  whl-next/`) tem wheels `win_amd64` para `gfx1200`, que é a RX 9060 XT, inclusive `cp310` —
  o mesmo Python 3.10.11 do repo, sem migrar de versão. Instalação em `.venv-rocm` com
  `--system-site-packages` (torch 115 MB + kernels `amd_torch_device_gfx1200` 51 MB +
  `rocm_sdk_device_gfx1200` 378 MB) e o resultado é o que o DirectML nunca deu: `torch
  2.14.0+rocm10.1.0`, `torch.version.hip 7.16.26385`, `torch.cuda.is_available() True`,
  `torch.cuda.get_device_name(0) == "AMD Radeon RX 9060 XT"`. O venv sombreia o torch só
  para si; o stack DirectML global continua o de antes.
- **A VRAM de 16 GB estourava por causa do backend de atenção, não do modelo**: sem
  `TORCH_ROCM_AOTRITON_ENABLE_EXPERIMENTAL=1`, o torch 2.14 em gfx1200 reporta flash e
  mem-efficient indisponíveis e o `scaled_dot_product_attention` cai no caminho math, que
  materializa `(lote·cabeças, seq, seq)`. Medido direto na matriz: `seq 40960` pediu
  **50,00 GiB** e deu OOM; no cano do SVD a mesma conta apareceu como uma alocação única de
  **15,82 GiB** em `attention_processor.py:2383`. Com a flag, `flash/mem_efficient/math/cudnn`
  ficam `True` (`is_flash_attention_available() True`, `is_ck_sdpa_available() False` — o CK
  SDPA não suporta gfx1200) e o mesmo `seq 40960` custa **0,08 GB em 0,08 s**. No regime do
  SD1.5 em 512², 4 passos: **0,35 → 0,12 s/passo** e pico **5,00 → 3,04 GB**, contra os
  ~4,84 s/quadro·passo medidos no DirectML na mesma placa (**~40×**). Consequência prática: os
  knobs de emergência do engine — `set_attention_slice(8)` e o `enable_model_cpu_offload` —
  deixam de ser o que viabiliza o modelo; o que viabiliza é a flag.
- **O primeiro pedido de cada processo não é o tempo de regime**: o MIOpen desta instalação
  não traz banco de kernels (zero arquivos `.fdb.txt` em `_rocm_sdk_libraries/bin/`, e o log
  avisa `File is unreadable: ...gfx120020.HIP.fdb.txt`), então ele sintoniza cada convolução
  na hora. Medido: SD1.5 17,8 s no iter 1 contra 1,4 s no iter 3, e o primeiro passo do SVD
  74,04 s contra 1–2 s nos seguintes. Comparar o número frio com outro run é erro de medição;
  a mitigação é um `MIOPEN_USER_DB_PATH` persistente fora do repo
  (`%LOCALAPPDATA%/miopen-clipmind`), para o banco não virar lixo de git.
- **A porta `video` escolhe o módulo de movimento pela pilha** (`_resolver_movimento` em
  `engine/visual_ia.py`): onde `torch.version.hip` existe vai o AnimateDiff V3
  (`guoyww/animatediff-motion-adapter-v1-5-3`, fp16, 20 sítios `AnimateDiffTransformer3D`,
  `proj_in (320, 320)`), com a receita não-destilada `PASSOS_V3 = 25` e `GUIA_V3 = 8.0`; onde
  é DirectML continua o Lightning destilado em 4 passos e guia 1.0, porque os passos do V3 não
  têm arquivo destilado ali. O `_preparar_rocm()` acende a flag da atenção fundida e aponta o
  banco do MIOpen de dentro do motor — nada de lancador — e a fatia de atenção
  (`set_attention_slice(8)`) ficou só no DirectML: os probes de V3 rodaram sem ela em 5,70 GB
  de pico. Medido no Short do texugo (3 cenas, 384×672, 16 quadros): **34 s e 35 s por cena**
  de GPU+montagem (`mtime` 05:38:31 → 05:39:06 → 05:39:40, 1,14 s/iteração em 26 iterações) e
  **4min00s do roteiro ao MP4 entregue**, contra os 17m54s das mesmas três cenas sob DirectML.
- **O controle por escala é o que prova o módulo no circuito**: no mesmo processo, mesma
  semente e mesmo prompt, zerar o ramo de movimento leva o Δ da região do boneco de **45,16
  para 106,27** e não mexe no fundo (83,26 → 80,93) — ou seja, o que o V3 faz é segurar o
  personagem, e o custo dele é **+16,7 s** por clipe de 16 quadros.
- **Palavra de estampa no pedido vira zebra no quadro inteiro**: "striped apron" com a âncora
  `ESTILO_ANIMACAO` ("flat colors, thick outlines") levou o Δ entre quadros vizinhos de **29,93
  (avental azul) a 78,47 (listrado)**, com o fundo listrado junto. A regra de roteiro do
  `engine/pipeline.py` agora proíbe estampa na descrição do personagem e pede as MESMAS
  palavras em todas as cenas.
- **A alavanca da qualidade era o checkpoint, não o aspecto nem o guia**: seis casos medidos em
  2026-12-24 na mesma semente (512×512, 25 passos, guia 8, âncora e negativo do engine) — com o
  SD1.5 fotográfico o V3 fecha o quadro em estampa azul-sobre-areia sem personagem em guia 8
  (Δ 37,42), guia 4 (33,78), prosa com objeto na mão (26,76) e sem âncora (35,02); a sonda de
  aspecto provou que o formato não é a causa (384×672 Δ 55,44, 512×512 Δ 37,42, 512×768 Δ 42,48
  — todos listra). Trocando **só o checkpoint** para `frankjoshua/toonyou_beta6`, a mesma receita
  deu Δ 9,57 com o mesmo sujeito nos 16 quadros, e em 384×672 (retrato do engine) Δ 7,93 / 8,93 /
  9,53 em ~32 s por cena. Por isso `MODELO_VISUAL_ANIMACAO` entra seguindo o módulo: o toonyou
  tinha sido recusado em 2026-12-23 sob Lightning a 4 passos e guia 1,0 (Δ 2,08, retrato que
  respira), então a porta de imagem fica no SD1.5.
- **O que o toonyou entrega e o que ele ainda não entrega**: o sujeito coerente valia DENTRO da
  cena, não entre cenas — com a mesma semente e a mesma frase de identidade, a cena da porta
  desenhou uma moça de cabelo verde e a da navalha um homem de óculos escuros, e a paleta das duas
  não casava. Isso a âncora resolveu (medido na sonda 6: âncora→q1 0,113 e deriva interna 0,052 no
  V3 sobre ROCm, e as três folhas mostram o mesmo sujeito). O que o checkpoint não entrega é o
  **verbo** do pedido: com 25 passos, guia 8 e CFG ligado, a frase "sweeping the floor in wide
  strokes, the broom moving" não faz aparecer a vassoura nem sair da pose — as alavancas do engine
  (força 0,45→0,75, escala 1,0→1,8) mudam o quanto o fundo cintila, não o que o personagem faz.
- **Waveform na timeline e curva do projeto inteiro**: a curva existe no painel
  de análise, por clipe medido; não é uma faixa de waveform contínua e não tem
  cache.
- **Transcrição com timestamps (2.1)** e edição pelo texto (2.2): exige instalar um
  ASR no LM Studio, decisão do usuário. Nada instalado hoje.
- Validar tamanho e tipo do `POST /upload` no servidor (hoje o filtro é só o
  `accept` da interface) e listar os uploads por projeto.
- Fase 3: cadeia de áudio por faixa (EQ, compressor, limiter, ducking), cor com
  LUT/scopes e keyframes.
- Presets de plataforma e reenquadramento 9:16 assistido — Fase 4.
- Fila com retomada, cache de análise por hash do arquivo, proxies e aceleração por
  hardware — Fase 5.

## Limitações conhecidas

Ver seção 8 de `docs/ROADMAP_PROFESSIONAL_EDITOR.md` (keyframes, transições,
cor, áudio, transcrição, waveform, reenquadramento, undo em memória, custo de
cada medição, tempo do modelo local).

## Retirada da animação antiga (2026-12-24)

As duas rotas de `--visual video` saíram de `engine/visual_ia.py`, do pipeline, do editor e
dos testes, junto com `--movimento`:

- **AnimateDiff (V3 e Lightning)**: pela própria medição registrada acima, o movimento era
  fervura de textura sobre uma pose só.
- **Still + SVD-XT**: quase não se mexia, custava ~2 h de placa por short e o still do SD1.5
  ainda transformou o texugo em pessoas.

O que ficou: `--visual imagem`, as réguas de `engine/qualidade_visual.py` (agora com
`teto=None` para o vídeo por IA) e `--visual video` como apelido de `ia` (FLUX.2 klein +
Wan 2.2). O código retirado é recuperável do commit `c8129e7`.

## Decupagem de novela e sincronia labial (2026-12-25)

- `engine/decupagem.py` escolhe o plano de cada fala: geral quando o lugar muda, médio,
  contra-plongée e por cima do ombro alternados, close na exclamação, reação na fala longa.
- Planos com rosto grande usam o Wan 2.2 S2V 14B (480×864, 16 fps, 4 passos), que mexe a
  boca pelo áudio. A boca só acompanha se o quadro inicial estiver de boca fechada; no close
  o FLUX só fechou com a redação `BOCA_SELADA`. A abertura é discreta, sobretudo no bico.
- Medido na RX 9060 XT, episódio 1 (26,5 s, 11 planos, 9 com boca): 94,4 min do zero e
  21,3 min refazendo três closes com o resto vindo do cache.
- Consertos achados assistindo ao vídeo: o Remotion deixava um frame preto entre clipes
  encostados (`clipFrames` em `src/timeline/plan.ts`); animar a sala vazia inventava um bicho
  (agora é o quadro parado com movimento de câmera); a Piper gera um som diferente a cada
  vez, o que refazia todos os planos com boca (a fala gravada passou a ser reaproveitada).
- Verificações: 1224 testes pytest, 30 vitest, tsc, skills e MCP.

## Ação em cena e voz da coruja (2026-12-25)

- A decupagem descartava o `Visual:`/`Movimento:` em toda cena com diálogo: os personagens só
  conversavam. O roteiro ganhou `Ação:` e `Ação <personagem>:`; a cena abre no trabalho (ou num
  detalhe das mãos) e os planos de fala mantêm a pose.
- Citar um personagem de novo na frase da ação fazia o FLUX.2 klein desenhar dois dele. Com a
  pose de todos, o pedido do quadro leva só as poses, uma menção por personagem.
- Para a ação, o Wan 2.2 5B mexe as mãos e as ferramentas (diferença média entre quadros 14,4);
  o S2V quase não mexe (2,0). Os planos de trabalho saem sem sincronia labial.
- Sem `--reserve-vram` o gerador transbordava com o Windows usando 6,8 GB da placa; o motor
  agora reserva o que já está ocupado ao subir o ComfyUI.
- Dona Coruja passou para a voz Piper `pt_BR-helena-medium` (MIT, huggingface.co/brunodbarros;
  a página não informa a origem da gravação de treino). A `pf_dora` soava de Portugal.
- `Movimento: parado` numa cena usa o quadro de abertura sem animar: o S2V quase não mexe e o
  5B deformou a mão da coruja no espelho em duas tentativas.
- Episódio 1 com ação: 26,5 s, 11 planos, −14,0 LUFS, −1,4 dBTP, nenhum frame preto; 39,5 min
  com os quadros já no cache e ~13 min para refazer dois planos.
- Verificações: 1229 testes pytest, 30 vitest, tsc, skills e MCP.

## Movimento sem trancos e tempo de vídeo definido (2026-12-25)

- Os planos com boca saem a 16 fps e eram levados a 24 repetindo quadro: 34% dos quadros
  ficavam parados. Agora o `minterpolate` cria os quadros do meio (0 a 15%, ~6 s por plano).
- `Duração:` no episódio (tela, roteiro ou `--duracao`): o que passar das falas vira planos
  sem fala antes de cada uma (`engine/improviso.py`), inventados pelo LLM local e guardados
  em `improviso.json`; sem LLM, um rodízio da própria cena.
- A semente dos planos de fala não depende mais dos planos sem fala ao redor, para o cache.
- Ensaio com o episódio 1 em 2 min: 120,0 s, 23 planos sem fala. Nenhum vídeo de 2 min foi
  renderizado ainda.
- Episódio 1 remontado do cache em 2,8 min: quadros quase parados de 20 para 4 em 636, sem
  frame preto. Verificações: 1247 testes pytest, 30 vitest, tsc, skills e MCP.

