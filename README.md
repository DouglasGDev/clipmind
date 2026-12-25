# ClipMind

**Motor de vídeo com Remotion no núcleo e IA local no volante.**

Você dá uma ideia em português; o ClipMind escreve o roteiro, fala com voz
local, legenda por palavra, compõe em React e entrega um MP4 medido no padrão
do YouTube — na sua máquina, sem API paga e sem mandar mídia para fora.

![License](https://img.shields.io/badge/license-MIT-blue.svg)
![Remotion](https://img.shields.io/badge/remotion-4.0.548-ff6b00.svg)
![Python](https://img.shields.io/badge/python-3.10+-blue.svg)

O ClipMind clássico (Python + FFmpeg + LM Studio) não foi jogado fora: ele virou
o motor de timeline não destrutiva e o render de efeitos que o CSS não faz. A
separação está em [docs/ARQUITETURA.md](docs/ARQUITETURA.md).

---

## Índice

- [O que ele faz](#o-que-ele-faz)
- [Instalação](#instalação)
- [Primeiro vídeo](#primeiro-vídeo)
- [Superfícies](#superfícies)
- [Padrão YouTube 2026](#padrão-youtube-2026)
- [IA local](#ia-local)
- [Agente e skills](#agente-e-skills)
- [Testes](#testes)
- [Solução de problemas](#solução-de-problemas)
- [Licença](#licença)

---

## O que ele faz

**Criar do zero.** `python -m engine.pipeline "3 truques de foco"` roda seis
etapas encadeadas: roteiro pelo LLM local → narração Piper (um WAV por cena) →
`legenda.srt` com o timing real das palavras → paleta de fundo → timeline
a1/t1/s1 dentro da zona segura → render Remotion → loudness de entrega.

A etapa 1 tem duas portas. Com `--roteiro arquivo.txt` (`-` lê do stdin) o
roteiro é o seu: o texto é cortado em cenas de forma determinística e o LLM não
escreve nada. Sem `--roteiro`, a ideia vai para o LLM local. Na página `/editor`
o botão **Criar vídeo** percorre as duas portas, com o progresso do pipeline
aparecendo linha por linha e o MP4 medido no cartão de resultado.

**Adaptar material existente.** Importe um vídeo, corte pela régua de
silêncio/cenas/peaks medida pelo FFmpeg, ajuste cor, velocidade e volume, queime
legenda e exporte. Nada sobrescreve o arquivo original: a timeline guarda
referência, entrada e saída.

**Compor no Studio.** `npm run dev` abre a composição `Timeline`, que lê
qualquer `project.json` do motor — as dimensões, o fps e a duração vêm do
documento via `calculateMetadata`, não de constante no código.

---

## Instalação

```bash
git clone https://github.com/DouglasGDev/clipmind && cd clipmind
npm install
pip install -r requirements.txt
```

Pré-requisitos fora do repositório:

- **FFmpeg** no PATH (`ffmpeg -version`). Usado para medir, normalizar e para o
  render legado.
- **Node 22.18+**. `scripts/render.ts` roda `.ts` direto no Node — aqui foi
  medido com v24.15.
- **Python 3.10+**.
- **Um servidor LLM local** para o passo de roteiro: LM Studio com a API OpenAI
  ligada (`:1234`) ou Ollama (`:11434`). Sem ele o resto do repositório
  funciona; só a etapa 1 do pipeline falha, com mensagem dizendo o que ligar.
- **Piper** para a narração: `pip install piper-tts` (já está no
  `requirements.txt`). A voz `.onnx` é baixada sozinha na primeira execução, em
  `models/piper/` (~60 MB).

As skills oficiais do Remotion que o agente usa não vão no repositório — elas
são instaladas do catálogo oficial:

```bash
npx remotion skills add
```

O comando grava em `.claude/skills` e `.agents/skills` e fixa o commit de
origem em `skills-lock.json`.

As 23 skills do próprio repo já vêm clonadas nos dois diretórios — o agente não
lê `skills/`, então um clone novo funciona sem passo extra. Depois de editar uma
skill na fonte, reinstale a cópia:

```bash
python -m engine.skills_install          # espelha skills/ nos dois diretórios
python -m engine.skills_install --check  # só mede; sai 1 se algo está fora
```

---

## Primeiro vídeo

```bash
# do zero, 40 s de fala, Short 1080x1920
python -m engine.pipeline "por que você esquece o que lê" --segundos 40
```

Saída medida de um run: o resumo em JSON traz `projeto_id`, `project_json`,
`fundo`, `duracao`, `cenas`, `cues`, `visuais`, `legenda` e `saida`. O MP4 vai para
`output/<titulo>_<formato>.mp4`, com o título eslavado em ASCII — acento vira
`-`, e o mesmo título sobrescreve o run anterior.

Opções reais (`python -m engine.pipeline --help`):

| Flag | Efeito |
| --- | --- |
| `--roteiro ARQ` | roteiro pronto do criador; `-` lê do stdin e a etapa 1 não usa o LLM |
| `--segundos N` | alvo de duração falada; o teto de palavras vai no pedido e o roteiro acima de 1,5× do alvo é recusado antes do TTS |
| `--modelo ID` | modelo no servidor; vazio = escolha automática |
| `--voz NOME` | voz Piper (padrão `pt_BR-faber-medium`) |
| `--formato ID` | `shorts`, `youtube-1080`, `youtube-1440`, `youtube-4k` |
| `--tema NOME` | paleta de fundo; vazio = escolha estável pelo prompt, `none` = preto |
| `--visual [video,imagem]` | animação por cena na GPU AMD (`video`) ou imagem + push-in (`imagem`); sozinha, a flag vale `video` |
| `--movimento [auto,lightning,v3,svd]` | módulo de animação por cena; vazio = `auto`, que escolhe pela pilha do processo e nunca cai no `svd` |
| `--sem-render` | para no `project.json` |
| `--json` | imprime só o resumo |

Roteiro pronto do criador, sem o LLM escrever nada:

```bash
python -m engine.pipeline --roteiro roteiro.txt --segundos 40
```

As cenas saem do texto: parágrafos separados por linha em branco viram uma cena
cada; dentro de um parágrafo, itens numerados ou com marcador também; e um bloco
único sem marcador vira uma cena por frase, que é o ritmo do Shorts. A primeira
linha `# Título` vale como título do vídeo; sem ela o título vem do card da
primeira cena. O card é a primeira frase da fala, cortada em 60 caracteres numa
fronteira de palavra. No quadro queimado ele é cortado de novo em 32
(`CARTAO_QUEIMADO`) com o número avisado na linha de progresso: a 88 px, mais que
isso desce sobre a legenda e cobre o personagem. A fala inteira continua no áudio e
na legenda. Uma linha `Visual:` dentro do bloco é o pedido que vai para a
GPU naquela cena — ela não é falada e vale para todas as cenas cortadas do bloco.
Um JSON com `titulo` e `cenas` também é aceito quando o texto começa com `{`. O que
não cabe no alvo é recusado com o número medido, em vez de ser cortado em silêncio.

Movimento por cena na sua própria GPU:

```bash
python -m engine.pipeline --roteiro roteiro.txt --segundos 40 --visual video
```

`--visual video` escreve animação de verdade por cena na GPU AMD e o FFmpeg fecha o
ciclo na duração da fala já montada em a1. O módulo vem da pilha do processo, não de
configuração: com `torch.version.hip` (o `.venv-rocm`), AnimateDiff **V3** sobre o
`toonyou_beta6`, 25 passos e guia 8 em 384×672; sem ele, o **Lightning** destilado de 4
passos sobre SD1.5 — que é ~40× mais lento na mesma RX 9060 XT e faz a cena balançar em
vez de gesticular. Por isso toda corrida de animação se faz pelo interpretador ROCm. Os
quadros de cada cena vêm do roteiro e o custo por cena foi medido nos dois regimes: ~34 s
de GPU no V3 (16 quadros, 25 passos, 384×672) contra 308–323 s no Lightning, onde a cena 1
paga o montar do cano com 444 s. `--visual imagem` é a porta leve — uma imagem SD1.5
fp16 em 512×768 com tiling de VAE e o push-in do FFmpeg sobre ela, ~21 s de amostragem.
A flag sozinha vale `video`. Na página `/editor` a mesma escolha é o seletor **Visual por
cena**. A primeira execução baixa o módulo de movimento (0,91 GB) e o SD1.5 (~2 GB). Sem
GPU ou sem a pilha instalada, o job para com a mensagem do que falta; sem `--visual`, o
fundo continua a paleta de catálogo. A porta de animação pede a placa quase só para ela:
com outros apps usando a GPU no meio da corrida, o DirectML recusa a alocação e a
mensagem manda voltar para `--visual imagem`.

`--movimento svd` troca de família de modelo: um still forte do toonyou **sem**
condicionamento de vídeo vira a imagem de partida do SVD-XT, que entrega 25 quadros em
576×1024 (o 9:16 exato). Foi o caminho que segurou quatro personagens se mexendo na mesma
folha — Δ 24,47 com o tronco acima da cabeça e das pernas, contra o Δ uniforme e baixo do
módulo, que é fervura de textura sobre uma pose só. Custa: 7 min 56 s de sintonização do
MIOpen no passo 0, ~21 s por passo depois e pico de 12,07 GB, ou perto de 2 h de
placa para um short de 12 cenas. O primeiro `--movimento svd` baixa o SVD-XT (9,3 GB em fp16;
o fp32 do repo é o dobro e não caberia). Nunca vem do `auto`; é pedido. Está em
[docs/ARQUITETURA.md](docs/ARQUITETURA.md) a conta inteira.

O pedido que vai para o modelo é em inglês porque o codificador de texto do SD1.5 só
lê inglês: a narração em português entra como ruído e o desenho perde o padrão de
cena a cena. Com o roteiro do LLM a âncora vem no campo `visual` de cada cena; com
`--roteiro` seu, vem da linha `Visual:`. Dois personagens na mesma cena funcionam
quando cada um é descrito pelas mesmas palavras em todas as cenas — foi assim que a
barbearia saiu com o tatu e o ouriço reconhecíveis —, mas o modelo ainda acrescenta uma
terceira figura de vez em quando. Sem âncora escrita o pipeline avisa na linha de
progresso e manda a fala crua. Uma semente só para o roteiro inteiro
(`semente_do_roteiro`, derivada do título): ruído inicial diferente por cena troca o
traço do personagem.

Sem servidor LLM, mas com mídia sua:

```bash
npm run render:project -- projects/<id>/project.json --format shorts
python -m engine.delivery output/<arquivo>.mp4
```

---

## Superfícies

| O que você quer | Comando |
| --- | --- |
| Ver/editar a composição no Studio | `npm run dev` |
| Servir a mídia para o Studio | `npm run media` (http://127.0.0.1:8017/media) |
| Exportar um MP4 do project.json | `npm run render:project -- projects/<id>/project.json` |
| Conferir um quadro como PNG | `npm run render:project -- projects/<id>/project.json qa.png --frame 45` |
| Ver as zonas seguras desenhadas | `npm run render:project -- projects/<id>/project.json guia.png --safe-zones --frame 45` |
| Prompt → Short entregue | `python -m engine.pipeline "ideia"` |
| Medir/normalizar um arquivo pronto | `python -m engine.delivery arquivo.mp4 [--medir]` |
| Agente de IA no terminal | `python -m engine.editor_agent` — o comando `status` testa o servidor |
| Editor web com o agente de timeline | `python -m engine.server`, página `/editor` |
| Roteiro colado → Short entregue | página `/editor`, botão **Criar vídeo** (servidor no ar) |
| Short com animação por cena na GPU | `python -m engine.pipeline --roteiro arquivo.txt --visual video` |
| Short por still forte + SVD-XT (25 quadros, ~2 h de placa) | `python -m engine.pipeline --roteiro arquivo.txt --visual video --movimento svd` |

---

## Padrão YouTube 2026

Os presets vivem em [`src/formats/youtube.ts`](src/formats/youtube.ts) e são a
mesma fonte do render e da conferência.

| Formato | Quadro | FPS | Loudness | Bitrate (alvo/máx) |
| --- | --- | --- | --- | --- |
| `shorts` | 1080×1920 | 30/60 | −14 LUFS, ≤ −1 dBTP | 8/12 Mbps, GOP 1 s |
| `youtube-1080` | 1920×1080 | 24/30/60 | −14 LUFS, ≤ −1 dBTP | 8/12 Mbps, GOP 2 s |
| `youtube-1440` | 2560×1440 | 24/30/60 | −14 LUFS, ≤ −1 dBTP | 16/24 Mbps |
| `youtube-4k` | 3840×2160 | 24/30/60 | −14 LUFS, ≤ −1 dBTP | 45/68 Mbps |

Todos saem H.264 `yuv420p` em **faixa limitada com matriz BT.709** e AAC 192 k
48 kHz estéreo. Isso é medido no arquivo final por `python -m engine.delivery`,
que também roda o `loudnorm` de duas passadas com os `measured_*` reais.

Zonas seguras do Shorts, em pixels, do diagrama de anúncio do Google Ads:
topo 288, base 672, esquerda 48, direita 192. O motor posiciona o título a
partir daí e o `--safe-zones` desenha o guia.

---

## IA local

Tudo por HTTP OpenAI-compatível, sem SDK no caminho. Qual servidor e qual modelo
é decisão sua, guardada em `state/ai.json` (fora do git, sem segredo nenhum):

| Variável | Padrão |
| --- | --- |
| `CLIPMIND_AI_PROVIDER` | vazio → o provedor salvo em `state/ai.json`; definido → manda no processo |
| `CLIPMIND_AI_STATE` | `state/ai.json` |
| `CLIPMIND_LLM_BASE_URL` | `http://127.0.0.1:1234/v1` |
| `CLIPMIND_LLM_MODEL` / `CLIPMIND_MODEL` | vazio → o servidor escolhe |
| `CLIPMIND_LLM_API_KEY` | **sem padrão** — token só aqui, nunca em arquivo |
| `CLIPMIND_LLM_TIMEOUT` | `900` s por requisição (um 27B carregando leva minutos) |
| `CLIPMIND_LLM_LIST_TIMEOUT` | `15` s para listar modelos |
| `CLIPMIND_TURN_TIMEOUT` | `900` s por turno do agente de timeline |
| `CLIPMIND_TOOL_ROUNDS` | `12` rodadas de ferramenta por turno |
| `CLIPMIND_PROJECTS` | `./projects` |
| `CLIPMIND_MODELS` | `./models` |
| `CLIPMIND_MEDIA_URL` / `CLIPMIND_MEDIA_PORT` | servidor de mídia / `8017` |
| `CLIPMIND_MEDIA_ROOTS` | raízes extras, separadas por `;` |

Se o LM Studio estiver exigindo token, ele vai pedir na mensagem de erro: aba
Developer → API token, ou desative a exigência em Developer → Server Settings.
O token não vai para lugar nenhum além da variável de ambiente.

Os cinco caminhos prontos, o que cada um responde e como apontar para outro:

```bash
python -m engine.ai_provedores                      # o que existe e qual está ativo
python -m engine.ai_provedores --usar ollama         # outro servidor
python -m engine.ai_provedores --usar lmstudio --modelo qwen/qwen3.8-27b
python -m engine.ai_provedores --usar lmstudio-cli    # o mesmo modelo, pela CLI do LM Studio
python -m engine.ai_provedores --novo sala --nome "LM Studio da LAN" \
    --base-url http://192.168.0.20:1234/v1 \
    --token-env CLIPMIND_LLM_API_KEY          # só o NOME da variável vai para arquivo
python -m engine.llm                                  # status + roster do ativo
python -m engine.llm --texto "diga oi"                # um pedido real ao modelo
```

Na aba **IA** de `/editor` o mesmo fica na mão: escolha o provedor, escolha (ou
digite) o modelo e **Aplicar** grava a preferência e descarta a conversa veia, que
veio de outro modelo. Sondar um provedor antes de aplicá-lo não troca nada.

Um provedor `cli` — o `lms chat` ou o `opencode run` — só devolve texto: ele serve
o pipeline de roteiro e os pedidos de texto, e o chat da timeline responde que
precisa de um servidor OpenAI-compatível (LM Studio, Ollama ou `--novo`). O
`lmstudio-cli` está aí por um motivo medido: o mesmo `qwen/qwen3.8-27b` carregado
responde pela CLI em 7,7 s uma frase, enquanto o servidor da 1234 devolve 401 até
haver `CLIPMIND_LLM_API_KEY` no ambiente do processo. Com o Ollama local apontado,
o chat da timeline rodou com tool calling de verdade e sem token: `add_timeline_marker`
chamado, dois cortes sobrepostos recusados e três passos de desfazer até o estado
inicial (medido em 2026-12-05).

---

## Agente e skills

- O agente de timeline ([`engine/timeline_agent.py`](engine/timeline_agent.py))
  conversa em português, chama as 21 ferramentas do motor e exige `confirm`
  para operação destrutiva. Undo/redo e versões são do próprio motor.
- [`skills/`](skills) é a fonte do catálogo: 23 `SKILL.md` com frontmatter
  (`name`, `description`) e as dez seções obrigatórias — as do ClipMind para
  corte, cor, áudio, legenda, motion graphics, QC e diagnóstico, mais o fluxo
  do Short no núcleo Remotion.
- Nenhum agente de fora lê `skills/`. Cada ferramenta tem as suas pastas, e o
  repositório entrega as cópias já instaladas:

  | Ferramenta | O que lê |
  | --- | --- |
  | OpenCode | `.claude/skills`, `.agents/skills`, `AGENTS.md` |
  | Codex | `.agents/skills`, `AGENTS.md` |
  | Cursor | `.agents/skills`, `.cursor/skills`, `AGENTS.md` |
  | Claude Code | `.claude/skills`, `CLAUDE.md` |

  Medido com o OpenCode 1.17.18 desta máquina: `opencode debug skill` lista as
  23 skills locais (resolvidas em `.agents/skills`) e mais as 14 oficiais do
  Remotion que moram nas mesmas pastas.
- Por isso [`engine/skills_install.py`](engine/skills_install.py) existe:
  `python -m engine.skills_install` espelha `skills/` nos dois diretórios e
  `--check` mede a divergência sem escrever, saindo com código 1 quando falta
  pasta. Ele só toca nas skills locais — as 14 oficiais voltam de
  `npx remotion skills add` e ficam de fora do git, descritas em
  `skills-lock.json`.
- Um teste parametriza os 46 pares (skill × diretório) e falha nomeando a
  pasta ausente ou fora de sincronia; `AGENTS.md` na raiz e `CLAUDE.md` como
  ponteiro fecham o contrato para quem abre o repo em outra ferramenta.

### MCP: as ferramentas dentro da IDE

Skills ensinam o procedimento; MCP dá o braço. [`engine/mcp_server.py`](engine/mcp_server.py)
serve as mesmas 21 funções de `timeline_agent.TOOLS` — sem reimplementar nada —
pelo protocolo que Cursor, Codex, Claude Code e OpenCode falam:

```bash
python -m engine.mcp_server --check   # 21 ferramentas registradas
python -m engine.mcp_server           # stdio; o cliente abre o processo
```

O registro já vem no repositório:

| Ferramenta | Onde |
| --- | --- |
| OpenCode | `opencode.json` → `mcp.clipmind` (`type: local`) |
| Claude Code | `.mcp.json` → `mcpServers.clipmind` |
| Cursor | `.cursor/mcp.json` → `mcpServers.clipmind` |
| Codex | `~/.codex/config.toml`, que você adiciona assim: |

```toml
[mcp_servers.clipmind]
command = "python"
args = ["-m", "engine.mcp_server"]
```

Medido com a ferramenta real desta máquina: `opencode mcp list` responde
`✓ clipmind connected`. Para as outras três o formato é o da documentação (nem
`codex` nem `claude` estão instalados aqui) e a superfície exercitada é a mesma
suíte de testes do protocolo — `tests/test_mcp_server.py` abre cliente e
servidor reais em memória e confere `initialize`, `list_tools` e `call_tool`.

---

## Testes

```bash
python -m pytest tests -q   # 1125 passed
npx vitest run              # 29 passed
npx tsc --noEmit            # limpo
python -m engine.skills_install --check   # 23 locais nos dois diretórios
python -m engine.mcp_server --check       # 21 ferramentas MCP
```

O que é exercitado de verdade: FFmpeg real (silêncio, cenas, loudness, peaks,
`ebur128`), Piper real, um servidor OpenAI-compatível na loopback para o
protocolo do LLM — incluindo o 400 que o LM Studio manda para um
`response_format` que ele não aceita — e o `scripts/render.ts` rodando com o
Node, inclusive o quadro único, decodificado pixel a pixel para provar que a
camada de fundo pinta o que o catálogo promete. A cadeia inteira também já
rodou contra o modelo carregado na máquina: prompt → roteiro → voz → legenda →
render → loudness, com o MP4 conferido por fora do pipeline.

Nenhum teste usa dado inventado: se a ferramenta não está na máquina, o teste
pula com o motivo na tela em vez de aprovar em falso. Os números acima valem
para esta máquina, com `test_videos/` (mídia real, ignorada pelo git) e o
`piper-tts` instalados. Em um clone limpo, os testes que precisam de mídia ou de
voz pulam e o resto roda.

---

## Solução de problemas

**"O servidor LLM exigiu autenticação"** — o LM Studio está com token ligado.
Cole-o em `CLIPMIND_LLM_API_KEY` ou desative a exigência em Developer → Server
Settings. O erro diz as duas saídas.

**"O servidor LLM não respondeu em Ns"** — um 27B quantizado leva minutos só
para o primeiro token. Medido nesta máquina: 624 s para um roteiro de 3 cenas com
`qwen/qwen3.8-27b`, que pede 16,52 GiB (`lms load`) num AMD Radeon RX 9060 XT;
um run de 5 cenas levou ~10 min de ponta a ponta (08:17 → 08:27), a maior parte
disso na etapa 1. Aumente `CLIPMIND_LLM_TIMEOUT` ou carregue um modelo menor e
passe `--modelo`.

**`Engine protocol predict request failed: fetch failed` (HTTP 400)** — não é o
ClipMind: é o canal entre o LM Studio e o `llama-server` que trava, e depois
disso todo pedido morre do mesmo jeito (~305 s). Confirma olhando o log do
servidor (`~/.lmstudio/server-logs/<mês>/<data>.log`): se aparecer `Channel Error
... LlamaServerEngineProtocolDriver.streamPrediction`, o sidecar está preso.
Recupera descarregando o modelo (`lms unload <id>`) e carregando de novo; um
pedido de teste de 8 tokens deve voltar em segundos.

**"Piper não instalado"** — `pip install piper-tts`. A voz em si baixa sozinha.

**Render falha com 404 da mídia** — a pasta do arquivo não está nas raízes do
servidor. Use `CLIPMIND_MEDIA_ROOTS` (separador `;`) ou copie para dentro do
projeto.

**Studio abre sem vídeo** — rode `npm run media` junto; página http não lê
`file://`.

**"Render pronto, mas o contêiner não pôde ser conferido"** — FFmpeg/FFprobe não
está no PATH, ou o arquivo não tem trilha de vídeo. A mensagem diz qual.

**Cores estouradas depois do upload** — master fora de faixa limitada/BT.709.
`python -m engine.delivery --medir arquivo.mp4` aponta a etiqueta que falta; o
render do núcleo já grava as certas.

**Console do Windows quebra no meio do pipeline** — os CLIs reconfiguram stdout
para UTF-8; se você redirecionar para outro arquivo, mantenha UTF-8
(`PYTHONIOENCODING=utf-8`).

---

## Estrutura

```
src/            núcleo Remotion: composição, camadas, presets, templates
scripts/        render programático, geração de fixture
engine/         motor de timeline, LLM, pipeline, delivery, superfícies legadas
skills/         skills do projeto (carregadas pelo agente)
projects/       project.json + mídia de cada projeto (ignorado)
output/         MP4/PNG exportados (ignorado)
models/         Piper/whisper baixados (ignorado)
```

---

## Licença

MIT — veja [LICENSE](LICENSE).
