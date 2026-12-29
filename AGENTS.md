# ClipMind — instruções para agentes

Motor de vídeo com **Remotion no núcleo** e **IA local no volante**: prompt →
roteiro → voz Piper → legenda por palavra → composição React → MP4 medido no
padrão do YouTube, tudo na máquina do criador. Design em
[docs/ARQUITETURA.md](docs/ARQUITETURA.md), vídeo por IA em
[docs/VIDEO_IA.md](docs/VIDEO_IA.md) e ambiente em
[docs/CONFIGURACAO.md](docs/CONFIGURACAO.md).

## Onde está o quê

| Caminho | O que é |
| --- | --- |
| `src/` | núcleo Remotion: `Timeline.tsx`, `components/`, presets do YouTube em `formats/youtube.ts` |
| `scripts/render.ts` | exportação do núcleo (vídeo, `--frame` único, `--safe-zones`) |
| `engine/` | Python: `pipeline.py`, `editor_*.py`, `llm.py`, `delivery.py`, `timeline_agent.py`, `skills_install.py`, `qualidade_visual.py` |
| `engine/visual_ia.py` | porta leve `--visual imagem`: um quadro SD1.5 na GPU e o push-in do FFmpeg |
| `engine/qualidade_visual.py` | as duas réguas do clipe entregue (movimento e deriva de paleta) que dizem se a animação segurou |
| `engine/serie.py`, `engine/serie_api.py` | séries: elenco, cenários, vozes, roteiro padrão, memória da história e a fila da página `/series` |
| `engine/envolvimento.py` | regras que prendem quem assiste e a conferência delas; o redator e o editor de `serie.py` usam as duas |
| `engine/video_ia.py`, `engine/comfy*.py`, `engine/traducao.py` | vídeo por IA (FLUX.2 klein + Wan 2.2; InfiniteTalk nas falas) num ComfyUI local, ao lado do repositório ou em `CLIPMIND_COMFYUI_DIR` |
| `engine/instalar.py`, `engine/modelos.json` | instalação por perfil de máquina: ambientes, modelos conferidos por SHA-256 e diagnóstico |
| `engine/decupagem.py` | que plano de câmera mostra cada fala (geral, médio, ombro, close, reação) e o lado de cada personagem |
| `engine/vozes.py`, `engine/qwen_tts_worker.py` | vozes por personagem: criadas pela descrição (Qwen3-TTS, ambiente `ComfyUI/.venv-tts`), Kokoro e Piper |
| `skills/` | **fonte** do catálogo — 24 `SKILL.md` versionados |
| `.claude/skills/`, `.agents/skills/` | cópias lidas pelos agentes (as suas + as 14 oficiais do Remotion) |
| `templates/`, `static/` | editor web (`/editor`) e a interface clássica |
| `tests/` | `pytest` (Python) e `vitest` (TypeScript) |

## As duas portas de render — não misture

- `npm run render:project -- projects/<id>/project.json [--format shorts]` é o
  núcleo Remotion. É o caminho de material novo e de todo Short criado do zero.
- `render_timeline`, ferramenta do agente, é o motor FFmpeg legado. Só ele faz
  os efeitos sem equivalente CSS (gamma). Um projeto pode sair pelos dois, com
  resultados diferentes.
- Loudness não vem do render: quem fecha −14 LUFS / −1 dBTP é
  `python -m engine.delivery <arquivo>.mp4`. Render direto pelo npm exige a
  passada de entrega depois.

## Comandos

| Fazer | Comando |
| --- | --- |
| Vídeo a partir de um prompt | `python -m engine.pipeline "ideia" --segundos 40` |
| Criar e continuar uma série | página `/series`, ou `python -m engine.serie --help` (skill `serie-episodios`) |
| Short com vídeo por IA em cada cena | `python -m engine.pipeline --roteiro arquivo.txt --visual ia` |
| Short com imagem + push-in (sem ComfyUI) | `python -m engine.pipeline --roteiro arquivo.txt --visual imagem` |
| Studio no projeto | `npm run dev` (rode `npm run media` junto — página http não lê `file://`) |
| Exportar | `npm run render:project -- projects/<id>/project.json` |
| Conferir um quadro | `npm run render:project -- projects/<id>/project.json qa.png --frame 45` |
| Medir entrega | `python -m engine.delivery output/<arquivo>.mp4 --medir` |
| Editor web + agente | `python -m engine.server`, página `/editor` |
| Servir as ferramentas por MCP | `python -m engine.mcp_server` (`--check` lista as 21) |
| Trocar de servidor/modelo de IA | `python -m engine.ai_provedores --usar <id> [--modelo ...]` (o registro e os presets estão ali; a aba IA de `/editor` faz o mesmo) |
| Ver o que o LLM responde | `python -m engine.llm` |
| Reinstalar as skills nos agentes | `python -m engine.skills_install` |

## A GPU

O vídeo por IA (`--visual ia` e as séries) roda no ComfyUI local, no Python dele
(`ComfyUI/.venv`, torch com ROCm), então qualquer `python` chama o pipeline. O
`--visual imagem` roda no próprio processo: ROCm se o interpretador tiver, senão DirectML.
`--visual video` é um apelido de `ia`. Os gates de teste não usam a GPU.

## Gates — todos verdes antes de dizer "pronto"

```bash
python -m pytest tests -q
npx vitest run
npx tsc --noEmit
python -m engine.skills_install --check
python -m engine.mcp_server --check
```

Reporte número medido, nunca o número que estava escrito na última vez. Se uma
ferramenta falta na máquina, o teste pula com o motivo; não aprove em falso.

## Skills

O agente interno do editor (`engine/timeline_agent.py`, 21 ferramentas) lê o
catálogo por `engine/editor_skills.py`. Ferramentas externas leem cópias:
OpenCode e Claude Code em `.claude/skills`, Codex e Cursor em `.agents/skills`
— e todos os quatro pegam `AGENTS.md` da raiz. Por isso `python -m
engine.skills_install` espelha `skills/` nessas duas pastas depois de qualquer
edição; `--check` diz o que está fora do ar sem escrever. As 14 skills
oficiais do Remotion voltam de `npx remotion skills add` e ficam de fora do
git (`skills-lock.json` as descreve) — o instalador nunca as toca.

Cada `SKILL.md` tem frontmatter com `name` e `description` (o mínimo para
descoberta) e dez seções numeradas. A seção 9 diz o que o ClipMind **não**
faz; não invente capacidade ao responder.

Skills ensinam o procedimento; MCP dá as ferramentas. `engine/mcp_server.py`
serve as mesmas 21 funções de `timeline_agent.TOOLS` e o registro já está no
repo: `opencode.json`, `.mcp.json` (Claude Code) e `.cursor/mcp.json` (Cursor).
Codex usa `~/.codex/config.toml` com `[mcp_servers.clipmind]`. Se você mexer em
uma ferramenta do agente, rode `python -m engine.mcp_server --check`: o
`tests/test_mcp_server.py` fala o protocolo de verdade e confere as 21.

## Regras do repositório

- Token do LLM só em `CLIPMIND_LLM_API_KEY`, no ambiente do processo. Nunca em
  arquivo, log, teste ou doc; fixture usa valor visivelmente falso.
- Nenhum dado inventado na UI, na API ou nos testes: se não existe no backend,
  não aparece.
- Sem keyframes de animação, sem auto-reframe, sem beat detection, sem
  transcrição automática, sem faixa `a2`. O que não existe precisa ser dito.
- UX, docs e mensagens de erro em português do Brasil.
- Ao citar `arquivo:linha` em doc, releia o arquivo: o número muda com cada
  edição.
