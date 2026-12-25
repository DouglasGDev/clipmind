# ClipMind — instruções para agentes

Motor de vídeo com **Remotion no núcleo** e **IA local no volante**: prompt →
roteiro → voz Piper → legenda por palavra → composição React → MP4 medido no
padrão do YouTube, tudo na máquina do criador. Detalhes de design estão em
[docs/ARQUITETURA.md](docs/ARQUITETURA.md); o estado do projeto em
[docs/PROGRESSO.md](docs/PROGRESSO.md).

## Onde está o quê

| Caminho | O que é |
| --- | --- |
| `src/` | núcleo Remotion: `Timeline.tsx`, `components/`, presets do YouTube em `formats/youtube.ts` |
| `scripts/render.ts` | exportação do núcleo (vídeo, `--frame` único, `--safe-zones`) |
| `engine/` | Python: `pipeline.py`, `editor_*.py`, `llm.py`, `delivery.py`, `timeline_agent.py`, `skills_install.py`, `qualidade_visual.py` |
| `engine/visual_ia.py` | animação (AnimateDiff-Lightning) ou imagem + push-in por cena, na GPU AMD, montada pelo FFmpeg |
| `engine/qualidade_visual.py` | as duas réguas do clipe entregue (movimento e deriva de paleta) que dizem se a animação segurou |
| `skills/` | **fonte** do catálogo — 23 `SKILL.md` versionados |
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
| Short com animação por cena na GPU | `python -m engine.pipeline --roteiro arquivo.txt --visual video` |
| Short por still forte + SVD-XT (25 quadros, ~2 h de placa) | `python -m engine.pipeline --roteiro arquivo.txt --visual video --movimento svd` |
| Rodar a GPU de verdade | `.venv-rocm/Scripts/python.exe` — ver "O interpretador da GPU" |
| Studio no projeto | `npm run dev` (rode `npm run media` junto — página http não lê `file://`) |
| Exportar | `npm run render:project -- projects/<id>/project.json` |
| Conferir um quadro | `npm run render:project -- projects/<id>/project.json qa.png --frame 45` |
| Medir entrega | `python -m engine.delivery output/<arquivo>.mp4 --medir` |
| Editor web + agente | `python -m engine.server`, página `/editor` |
| Servir as ferramentas por MCP | `python -m engine.mcp_server` (`--check` lista as 21) |
| Trocar de servidor/modelo de IA | `python -m engine.ai_provedores --usar <id> [--modelo ...]` (o registro e os presets estão ali; a aba IA de `/editor` faz o mesmo) |
| Ver o que o LLM responde | `python -m engine.llm` |
| Reinstalar as skills nos agentes | `python -m engine.skills_install` |

## O interpretador da GPU

`_resolver_movimento("auto")` escolhe o módulo de movimento pela pilha do processo, não por
configuração: `torch.version.hip` presente → AnimateDiff **V3** sobre o toonyou (25 passos,
guia 8); ausente → **Lightning** sobre o SD1.5 (4 passos, guia 1,0). O `python` do PATH aqui é
torch 2.4.1+cpu + torch-directml, então cai no Lightning — ~40× mais lento na mesma RX 9060 XT
e, medido em 2026-12-24, a cena condicionada balança em vez de fazer o gesto do pedido.

**Toda medição de animação e todo `--visual video` usam `.venv-rocm/Scripts/python.exe`:**

```bash
PYTHONIOENCODING=utf-8 PYTHONPATH=. .venv-rocm/Scripts/python.exe -m engine.pipeline \
  --roteiro arquivo.txt --visual video
```

O `montar_visuais` avisa na saída quando o interpretador não é o ROCm; se o aviso apareceu, o
número daquele run é do Lightning e não descreve o caminho entregue. Gates de teste continuam
no `python` do PATH — neles a GPU falta e o teste pula com o motivo.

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
