# Progresso do editor profissional

Arquivo de acompanhamento. **Feito** = testado; **experimental** = funciona no
fluxo feliz sem suíte de testes; **planejado** = não existe.

Última atualização: 2026-12-05.

## Como verificar

```bash
python -m pytest tests -q     # 1065 passed em ~2 min — 119,7s e 208s medidos na mesma árvore, as provas de mídia variam com o cache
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
