# Arquitetura

O Remotion é o núcleo: todo vídeo sai de uma composição React exportada pelo
`@remotion/renderer`. O motor em Python escreve o documento da timeline, orquestra os
modelos locais e confere a entrega.

```mermaid
flowchart TD
    subgraph Entradas
      T[Ideia ou roteiro]
      S[Série: elenco, cenários, memória]
      U[Mídia do usuário]
    end
    T --> P[engine.pipeline]
    S --> SE[engine.serie]
    U --> ED[engine.editor_project]
    SE --> VI[engine.video_ia]
    P --> VI
    VI <--> C[(ComfyUI)]
    P --> ED
    SE --> ED
    ED --> J[projects/id/project.json]
    J --> R[src/ + scripts/render.ts]
    R --> D[engine.delivery]
    D --> O[output/*.mp4]
```

## 1. Contrato: `project.json`

`projects/<id>/project.json` é a única fonte do estado do vídeo. O motor Python o
escreve e o Remotion o projeta em React. O espelho tipado está em
[`src/schema/project.ts`](../src/schema/project.ts); a duração é calculada igual dos
dois lados. Faixas: `v1`/`v2` vídeo, `a1` áudio, `t1` títulos, `s1` legendas.

## 2. Edição não destrutiva

[`engine/editor_project.py`](../engine/editor_project.py): clipes com entrada, saída
e velocidade, transformações, cor, transições, marcadores, undo/redo, autosave e
versões. A mídia original nunca é alterada. `validate_project` barra sobreposição,
fonte ausente e configuração inválida.

[`engine/editor_render.py`](../engine/editor_render.py) é o render FFmpeg, usado para o
que o CSS não faz (curvas, gamma, multicâmera, ducking).

## 3. Camada visual (`src/`)

| Arquivo | Papel |
| --- | --- |
| [`compositions/Timeline.tsx`](../src/compositions/Timeline.tsx) | composição única; tamanho, fps e duração vêm do documento |
| [`timeline/plan.ts`](../src/timeline/plan.ts) | converte `project.json` em itens com quadro inicial e duração |
| [`components/`](../src/components) | vídeo, áudio, título, legenda por palavra, fundo e guia de zona segura |
| [`formats/youtube.ts`](../src/formats/youtube.ts) | presets de entrega e zonas seguras |
| [`templates/backgrounds.json`](../src/templates/backgrounds.json) | fundos, lidos por Python e React |

## 4. Render e entrega

`npm run render:project -- <project.json> [saída] [--format shorts]` sobe um servidor
de mídia com Range, empacota e exporta com `yuv420p`, `bt709` e o bitrate do preset.
`--frame n` exporta um quadro em PNG.

| Formato | Quadro | FPS | Bitrate alvo/máximo |
| --- | --- | --- | --- |
| `shorts` | 1080×1920 | 30 ou 60 | 8/12 Mbps, GOP 1 s |
| `youtube-1080` | 1920×1080 | 24, 30 ou 60 | 8/12 Mbps, GOP 2 s |
| `youtube-1440` | 2560×1440 | 24, 30 ou 60 | 16/24 Mbps |
| `youtube-4k` | 3840×2160 | 24, 30 ou 60 | 45/68 Mbps |

[`engine/delivery.py`](../engine/delivery.py) mede o arquivo final com `ebur128`,
normaliza com `loudnorm` de duas passadas (−14 LUFS, teto de −1 dBTP) e confere codec,
formato de pixel, faixa, matriz de cor e áudio. Zonas seguras do Shorts: topo 288 px,
base 672, esquerda 48, direita 192.

## 5. Vídeo a partir de texto (`engine/pipeline.py`)

1. **Roteiro**: pelo LLM local (`engine/llm.py`, JSON Schema) ou do texto do usuário
   (`--roteiro`; parágrafos e itens viram cenas, `# Título` vira o título). O orçamento
   de fala é conferido antes de gastar voz e render.
2. **Narração**: um WAV por cena.
3. **Legenda**: SRT com o tempo de cada palavra.
4. **Fundo**: paleta estável derivada do pedido.
5. **Timeline**: áudio, título e legenda dentro da zona segura.
6. **Visual** (opcional): `--visual ia` (ver [VIDEO_IA.md](VIDEO_IA.md)) ou `--visual
   imagem`, um quadro SD1.5 com aproximação de câmera
   ([`engine/visual_ia.py`](../engine/visual_ia.py)).
7. **Render e entrega**.

A tela `/editor` roda o mesmo pipeline pelo botão **Criar vídeo** e mostra as linhas
de progresso que ele imprime.

## 6. Séries (`engine/serie.py`)

```
series/<serie>/
├── serie.json            elenco, cenários, estilo, rumo, ideias e memória
├── personagens/          ficha visual e amostra de voz
├── cenarios/             imagem de cada lugar
└── episodios/
    ├── ep001.md          roteiro, editável à mão
    └── ep001/            vozes, quadros, planos e resultado.json
```

A pasta `series/` é do usuário e fica fora do git.

| Etapa | Módulo |
| --- | --- |
| escrever o episódio com a memória da série | `engine/serie.py` |
| voz por personagem e narrador | [`engine/vozes.py`](../engine/vozes.py) |
| plano de câmera de cada fala | [`engine/decupagem.py`](../engine/decupagem.py) |
| quadros, movimento e boca | [`engine/video_ia.py`](../engine/video_ia.py) |
| instalação por tipo de máquina | [`engine/instalar.py`](../engine/instalar.py), [`engine/modelos.json`](../engine/modelos.json) |
| ambiente, rádio e sons das ações | [`engine/som.py`](../engine/som.py) |
| qualidade: planos parados ou com deriva de cor | [`engine/qualidade_visual.py`](../engine/qualidade_visual.py) |
| fila e API da tela `/series` | [`engine/serie_api.py`](../engine/serie_api.py) |

A produção roda em uma fila de um trabalho por vez, com progresso consultável em
`GET /api/series/trabalhos`.

## 7. Agentes, LLM e ferramentas

- [`engine/llm.py`](../engine/llm.py) fala com servidores compatíveis com a API da
  OpenAI por `urllib`, ou com um processo de linha de comando.
- [`engine/ai_provedores.py`](../engine/ai_provedores.py) escolhe o provedor:
  ambiente, depois `state/ai.json`, depois o preset.
- [`engine/ai_ferramentas.py`](../engine/ai_ferramentas.py) é o laço de tool calling.
- [`engine/timeline_agent.py`](../engine/timeline_agent.py) define as 21 ferramentas da
  timeline; operação destrutiva exige `confirm`.
- [`engine/mcp_server.py`](../engine/mcp_server.py) expõe as mesmas funções por MCP.

## 8. Superfícies

| Superfície | Comando ou endereço |
| --- | --- |
| Início, Séries, Editor, Ferramentas | `python -m engine.server`: `/`, `/series`, `/editor`, `/ferramentas` |
| Studio do Remotion | `npm run dev` com `npm run media` |
| Pipeline e séries por CLI | `python -m engine.pipeline`, `python -m engine.serie` |
| MCP | `python -m engine.mcp_server` |

## 9. Limites

- Sem keyframes, auto-reframe, detecção de batida ou transcrição na timeline.
- Transição na timeline é só fade; o título é estático.
- A correção de cor no Remotion é brilho, contraste e saturação.
- Undo/redo vive na memória do processo; o que sobrevive são as versões em disco.
- A escrita de roteiro depende de um LLM acessível.
- Sem upload, metadados ou agendamento no YouTube.
- O servidor é local: não tem autenticação, aceita caminhos absolutos da máquina e o
  upload não valida tamanho nem tipo.
