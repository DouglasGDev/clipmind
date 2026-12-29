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
    A[Ideia] --> B[Roteiro<br/>OpenCode grátis ou LLM local]
    B --> C[Vozes<br/>Chatterbox · Piper · Kokoro · Qwen3-TTS]
    C --> D[Decupagem<br/>planos de câmera]
    D --> E[Quadros<br/>FLUX.2 klein]
    E --> F[Movimento e fala<br/>Wan 2.2 · InfiniteTalk]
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
| Direção | decupagem automática, linhas de ação (`Ação:`) e roteiro dimensionado pelo tempo escolhido |
| Voz | Chatterbox pt-BR (fala mais natural, copia timbre), Piper, Kokoro e Qwen3-TTS (voz por descrição) |
| Som | ambiente leve, música num rádio em cena e sons das ações (Stable Audio 3) |
| Vídeo | FLUX.2 klein e Wan 2.2; sincronia labial pelo áudio; 1080×1920 ou 1920×1080 a 24 fps |
| Editor | timeline multifaixa não destrutiva, undo/redo, versões, QC e chat com ferramentas |
| Entrega | H.264 BT.709, AAC 48 kHz, −14 LUFS e −1 dBTP medidos no arquivo final |
| Agentes | skills versionadas e servidor MCP com 21 ferramentas |

## Instalação

```bash
git clone https://github.com/DouglasGDev/clipmind
cd clipmind
python -m engine.instalar          # no Windows, ou dois cliques em instalar.bat
python -m uvicorn engine.server:app --host 127.0.0.1 --port 8765
```

O instalador lê a placa de vídeo e a memória, mostra o que vai baixar e as licenças, e só
continua depois da sua confirmação. Antes dele: Git, Python 3.10 a 3.12, Node e FFmpeg (ele
diz o comando do que faltar). Download interrompido continua de onde parou.

| Perfil | Máquina | O que entrega | Modelos |
| --- | --- | --- | --- |
| completo | placa de 16 GB e 32 GB de RAM | vídeo animado, boca acompanhando a fala, som do lugar | cerca de 63 GB |
| leve | placa de 8 a 12 GB | vídeo animado sem sincronia labial, som do lugar | cerca de 33 GB |
| parado | placa de 6 GB | quadros parados com movimento de câmera | cerca de 9 GB |
| editor | sem placa compatível | editor, cortes, legendas e vozes | cerca de 0,3 GB |

`python -m engine.instalar --diagnostico` confere o que falta. Só o perfil completo foi
testado, em Windows 11 com AMD Radeon RX 9060 XT 16 GB; NVIDIA, Linux e os perfis menores
não foram testados. Escrever roteiros por IA precisa do LM Studio ou do Ollama.

Abra `http://127.0.0.1:8765`. O servidor é de uso local e não tem autenticação: não o
exponha na rede.

## Linha de comando

```bash
# série: criar, escrever e produzir
python -m engine.serie criar "Minha Série" --premissa "..." --formato vertical
python -m engine.serie personagem minha-serie "Nome" --descricao "appearance in English"
python -m engine.serie roteiro minha-serie "a ideia de hoje" --segundos 45
python -m engine.serie alongar minha-serie ep001 --duracao 1:00   # mais falas
python -m engine.serie produzir minha-serie ep001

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
| Um som (Stable Audio 3, até 60 s) | 2 a 10 s |
| Fala de 3 s com a boca (InfiniteTalk) | 5 a 8 min |
| Plano sem fala (Wan 2.2 S2V) | cerca de 2 min 20 s |
| Episódio de 27 s, do zero | cerca de 1 h 30 min |
| Animação e montagem de um episódio de 67 s, com os quadros prontos | 74 min |

## Limitações

- Roupas, objetos e mãos podem variar ou deformar entre planos; assista antes de publicar.
- A boca acompanha a fala quando há um rosto à vista; com dois de frente, não.
- O som do lugar é gerado sem conferência: ouça antes de publicar.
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
