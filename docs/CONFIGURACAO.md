# Configuração

## Variáveis de ambiente

| Variável | Padrão | Efeito |
| --- | --- | --- |
| `CLIPMIND_PROJECTS` | `./projects` | raiz dos `project.json` |
| `CLIPMIND_MODELS` | `./models` | vozes e modelos locais |
| `CLIPMIND_SERIES` | `./series` | séries, personagens e episódios |
| `CLIPMIND_COMFYUI_DIR` | `../ComfyUI` | instalação do ComfyUI |
| `CLIPMIND_COMFYUI_URL` | porta 8188 local | servidor do ComfyUI |
| `CLIPMIND_COMFYUI_FLAGS` | vazio | flags extras ao subir o ComfyUI |
| `CLIPMIND_QWEN_PYTHON` | `ComfyUI/.venv-tts` | interpretador do Qwen3-TTS |
| `CLIPMIND_QWEN_MODELOS` | `ComfyUI/models/qwen-tts` | pesos do Qwen3-TTS |
| `CLIPMIND_VOZES` | `<series>/.vozes` | vozes criadas |
| `CLIPMIND_AI_PROVIDER` | vazio | força o provedor de LLM neste processo |
| `CLIPMIND_AI_STATE` | `state/ai.json` | arquivo da escolha de provedor |
| `CLIPMIND_LLM_BASE_URL` | `http://127.0.0.1:1234/v1` | endereço do servidor de LLM |
| `CLIPMIND_LLM_MODEL` / `CLIPMIND_MODEL` | vazio | modelo; vazio deixa o servidor escolher |
| `CLIPMIND_LLM_API_KEY` | sem padrão | token Bearer; só em variável de ambiente |
| `CLIPMIND_LLM_TIMEOUT` | `900` | segundos por requisição |
| `CLIPMIND_LLM_LIST_TIMEOUT` | `15` | segundos para listar modelos |
| `CLIPMIND_TURN_TIMEOUT` | `900` | segundos por turno do agente de timeline |
| `CLIPMIND_TOOL_ROUNDS` | `12` | rodadas de ferramenta por turno |
| `CLIPMIND_MEDIA_URL` / `CLIPMIND_MEDIA_PORT` | efêmero / `8017` | servidor de mídia do render |
| `CLIPMIND_MEDIA_ROOTS` | vazio | raízes extras de mídia, separadas por `;` |

## Provedores de LLM

```bash
python -m engine.ai_provedores                        # lista e mostra o ativo
python -m engine.ai_provedores --usar ollama
python -m engine.ai_provedores --usar lmstudio --modelo <id>
python -m engine.ai_provedores --novo lan --nome "LM Studio da LAN" \
    --base-url http://192.168.0.20:1234/v1 --token-env CLIPMIND_LLM_API_KEY
python -m engine.llm                                  # status e modelos do ativo
```

A escolha fica em `state/ai.json`, fora do git. Só o nome da variável do token é
gravado, nunca o valor. A aba **IA** em `/editor` faz o mesmo pela tela.

| Tipo | Exemplos | Roteiro | Chat com ferramentas |
| --- | --- | --- | --- |
| Servidor HTTP compatível com OpenAI | LM Studio, Ollama | sim | sim |
| Linha de comando | `lmstudio-cli`, `opencode` | sim | não |

Por linha de comando o formato de saída não é imposto ao modelo: revise o roteiro
antes de produzir.

Os roteiros das séries têm fila própria (`llm.redatores`): com o `opencode` instalado, usam os
modelos grátis dele mesmo que o provedor ativo seja local, e o modelo do PC fica de reserva. Um
serviço de nuvem escolhido por você (OpenRouter, por exemplo) é respeitado. Os dados do OpenCode
sem login ficam em `state/opencode-gratis`.

## Agentes de código

A fonte das skills é `skills/`. As cópias lidas pelos agentes ficam em
`.claude/skills` e `.agents/skills`:

```bash
python -m engine.skills_install          # atualiza as cópias
python -m engine.skills_install --check  # só confere
npx remotion skills add                  # skills oficiais do Remotion
```

| Ferramenta | Lê |
| --- | --- |
| Claude Code | `.claude/skills`, `CLAUDE.md`, `.mcp.json` |
| OpenCode | `.claude/skills`, `.agents/skills`, `AGENTS.md`, `opencode.json` |
| Codex | `.agents/skills`, `AGENTS.md`, `~/.codex/config.toml` |
| Cursor | `.agents/skills`, `AGENTS.md`, `.cursor/mcp.json` |

### MCP

```bash
python -m engine.mcp_server --check   # lista as ferramentas
python -m engine.mcp_server           # stdio
```

Para o Codex, em `~/.codex/config.toml`:

```toml
[mcp_servers.clipmind]
command = "python"
args = ["-m", "engine.mcp_server"]
```

## Erros comuns

| Mensagem | Saída |
| --- | --- |
| O servidor LLM exigiu autenticação | defina `CLIPMIND_LLM_API_KEY` ou desligue o token no LM Studio |
| O servidor LLM não respondeu a tempo | aumente `CLIPMIND_LLM_TIMEOUT` ou use um modelo menor |
| `Engine protocol predict request failed` (HTTP 400) | o motor interno do LM Studio travou: `lms unload <id>` e carregue de novo |
| Piper não instalado | `pip install piper-tts` |
| Render falha com 404 da mídia | adicione a pasta em `CLIPMIND_MEDIA_ROOTS` |
| Studio abre sem vídeo | rode `npm run media` junto |
| Cores estouradas após o upload | confira com `python -m engine.delivery --medir <arquivo>.mp4` |
