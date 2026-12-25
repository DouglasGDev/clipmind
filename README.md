<h1 align="center">ClipMind</h1>

<p align="center">
Estúdio de animação e vídeo com IA local: elenco, roteiro, voz, direção de câmera,
animação e montagem, rodando na sua máquina.
</p>

<p align="center">
  <img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="Licença MIT">
  <img src="https://img.shields.io/badge/remotion-4.0.548-ff6b00.svg" alt="Remotion 4.0.548">
  <img src="https://img.shields.io/badge/python-3.10+-3776ab.svg" alt="Python 3.10+">
  <img src="https://img.shields.io/badge/node-22.18+-339933.svg" alt="Node 22.18+">
  <img src="https://img.shields.io/badge/IA-local-8a5cff.svg" alt="IA local">
</p>

<p align="center">
  <img src="docs/img/inicio.jpg" alt="Tela inicial do ClipMind" width="100%">
</p>

## Do texto ao MP4

```mermaid
flowchart LR
    A[Ideia] --> B[Roteiro<br/>LLM local]
    B --> C[Vozes<br/>Piper · Kokoro · Qwen3-TTS]
    C --> D[Decupagem<br/>planos de câmera]
    D --> E[Quadros<br/>FLUX.2 klein]
    E --> F[Movimento e boca<br/>Wan 2.2]
    F --> G[Montagem<br/>FFmpeg + Remotion]
    G --> H[MP4<br/>−14 LUFS]
```

Há duas formas de produzir:

- **Séries**: elenco, cenários e vozes fixos, roteiro que lembra os episódios
  anteriores e vídeo animado por IA.
- **Vídeo avulso**: um comando transforma uma ideia ou um roteiro pronto em um Short
  com narração e legenda por palavra, com ou sem IA de vídeo.

## Um episódio gerado

<table>
<tr>
<td width="30%" align="center">
  <img src="docs/img/episodio.webp" alt="Trecho de um episódio gerado" width="100%">
</td>
<td width="70%" align="center">
  <img src="docs/img/planos.jpg" alt="Planos de um episódio: geral, médio, ombro, close, ação e detalhe" width="100%">
</td>
</tr>
</table>

Os planos são escolhidos a partir do roteiro, como numa novela: geral, médio, por cima
do ombro, contra-plongée, close, reação, ação e detalhe. Cada personagem mantém a
aparência e o lado da tela de um plano para o outro.

## Telas

| Elenco | História |
| :---: | :---: |
| ![Elenco da série](docs/img/elenco.jpg) | ![Memória da história](docs/img/historia.jpg) |
| **Episódio** | **Editor** |
| ![Página do episódio](docs/img/pagina-episodio.jpg) | ![Editor de timeline](docs/img/editor.jpg) |

## Recursos

| Área | O que faz |
| --- | --- |
| Séries | ficha visual, voz e cor por personagem; cenários; memória da história; caixa de ideias |
| Roteiro | um arquivo Markdown por episódio, editável; validação que aponta a linha do erro |
| Direção | decupagem automática, linhas de ação (`Ação:`) e duração definida pelo usuário |
| Voz | Piper, Kokoro e Qwen3-TTS (voz por descrição ou copiada de gravação autorizada) |
| Vídeo | FLUX.2 klein e Wan 2.2; sincronia labial pelo áudio; 1080×1920 ou 1920×1080 a 24 fps |
| Editor | timeline multifaixa não destrutiva, undo/redo, versões, QC e chat com ferramentas |
| Entrega | H.264 BT.709, AAC 48 kHz, −14 LUFS e −1 dBTP medidos no arquivo final |
| Agentes | skills versionadas e servidor MCP com 21 ferramentas |

## Requisitos

| Componente | Necessário para |
| --- | --- |
| Python 3.10+, Node 22.18+, FFmpeg no PATH | tudo |
| LM Studio ou Ollama | escrever roteiros e o chat do editor |
| [ComfyUI](https://github.com/Comfy-Org/ComfyUI), GPU de 16 GB e os [modelos](docs/VIDEO_IA.md#modelos) | vídeo animado por IA |

Testado em Windows 11 com AMD Radeon RX 9060 XT 16 GB (PyTorch ROCm). Outras placas e
sistemas não foram testados.

## Instalação

```bash
git clone https://github.com/DouglasGDev/clipmind
cd clipmind
npm install
pip install -r requirements.txt
pip install kokoro-onnx        # opcional: vozes Kokoro
python -m uvicorn engine.server:app --host 127.0.0.1 --port 8000
```

Abra `http://127.0.0.1:8000`. O servidor é de uso local e não tem autenticação: não o
exponha na rede. Para o vídeo por IA, siga [docs/VIDEO_IA.md](docs/VIDEO_IA.md).

## Linha de comando

```bash
# série: criar, escrever e produzir
python -m engine.serie criar "Minha Série" --premissa "..." --formato vertical
python -m engine.serie personagem minha-serie "Nome" --descricao "appearance in English"
python -m engine.serie roteiro minha-serie "a ideia de hoje" --segundos 45
python -m engine.serie produzir minha-serie ep001 --duracao 2:00

# vídeo avulso
python -m engine.pipeline "3 truques de foco" --segundos 40
python -m engine.pipeline --roteiro roteiro.txt --visual ia

# render e conferência
npm run render:project -- projects/<id>/project.json
python -m engine.delivery output/<arquivo>.mp4 --medir
```

## Desempenho medido

RX 9060 XT 16 GB. A geração é lenta e roda melhor com a placa livre.

| Etapa | Tempo |
| --- | --- |
| Um quadro (FLUX.2 klein) | 20 a 45 s |
| Plano com sincronia labial (Wan 2.2 S2V) | cerca de 2 min 20 s |
| Episódio de 27 s, do zero | cerca de 1 h 30 min |
| Episódio de 2 min (34 planos), com os quadros já desenhados | cerca de 1 h 35 min |

## Limitações

- Roupas, objetos e mãos podem variar ou deformar entre planos; assista antes de publicar.
- A sincronia labial vale só nos planos em que quem fala aparece grande.
- Não há música nem som ambiente gerados: num vídeo alongado, o que não é fala fica
  em silêncio.
- O sotaque de uma voz criada por descrição não é garantido.

## Documentação

| Documento | Conteúdo |
| --- | --- |
| [docs/ARQUITETURA.md](docs/ARQUITETURA.md) | camadas, contratos de dados e fluxo de cada pipeline |
| [docs/VIDEO_IA.md](docs/VIDEO_IA.md) | ComfyUI, modelos, decupagem, sincronia labial, duração e cache |
| [docs/CONFIGURACAO.md](docs/CONFIGURACAO.md) | variáveis de ambiente, provedores de LLM, agentes, MCP e erros comuns |
| [AGENTS.md](AGENTS.md) | regras para agentes de código que mexem no repositório |

## Testes

```bash
python -m pytest tests -q
npx vitest run
npx tsc --noEmit
python -m engine.skills_install --check
python -m engine.mcp_server --check
```

## Licença

[MIT](LICENSE). Os modelos de IA e as vozes têm licenças próprias e não são
distribuídos com o repositório.
