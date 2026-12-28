"""
Pipeline de criação do zero: roteiro → voz → legendas → project.json → render.

O núcleo é o Remotion: este módulo produz um project.json válido e chama
`npm run render:project`, que projeta a timeline nas composições React.

O roteiro entra de dois jeitos, e o criador escolhe qual:

- `python -m engine.pipeline "ideia"` — o LLM local escreve o roteiro;
- `python -m engine.pipeline --roteiro roteiro.txt` (ou `'-'` para stdin) — o texto
  do criador vira cenas sem que ninguém escreva nada por cima.

Etapas (todas reais, sem placeholders):
1. `gerar_roteiro`   — LLM local via `engine.llm` (LM Studio `/v1` ou Ollama), que
                       também escreve a âncora `visual` em inglês de cada cena.
1b. `roteiro_de_texto` — corta o roteiro pronto em cenas (parágrafo, item numerado
                         ou frase), com o card tirado da primeira frase da fala e a
                         linha `Visual:` do bloco como o pedido da GPU.
2. `gerar_midias`    — Piper TTS local (`piper_tts`): um WAV por cena.
3. `gerar_midias`    — legenda.srt com o timing de palavra vindo dos alinhamentos.
4. `aplicar_fundo`   — paleta do catálogo Remotion sob as faixas, estável por prompt.
5. `montar_timeline` — faixas a1 (narração), t1 (títulos) e s1 (legenda) dentro
                       da zona segura do formato, pelo `engine.editor_project`.
5b. `montar_visuais` — o visual de cada cena na faixa v1, no tempo exato da fala:
                       `ia` é vídeo gerado de verdade (FLUX.2 klein + Wan 2.2, em
                       `engine.video_ia`), `imagem` é quadro fixo com push-in.
5c. `controlar_visuais` — as réguas do `engine.qualidade_visual` nos clipes gerados,
                       antes de gastar o render: movimento e deriva por plano.
6. `renderizar`      — subprocess para o script do núcleo Remotion.

`executar()` amarra as etapas; o CLI expõe as duas portas acima.

Configuração por variável de ambiente:
    CLIPMIND_MODELS        pasta dos modelos (padrão: ./models)
    CLIPMIND_LLM_BASE_URL  servidor LLM (padrão: http://127.0.0.1:1234/v1)
    CLIPMIND_LLM_MODEL     modelo preferido
    CLIPMIND_LLM_API_KEY   token Bearer, se o servidor exigir
"""

from __future__ import annotations

import argparse
import contextlib
import contextvars
import hashlib
import json
import os
import re
import subprocess
import time
import sys
import wave
from pathlib import Path
from typing import Any, Callable, Optional

from engine import ai_provedores
from engine import comfy
from engine import delivery
from engine import editor_project as ep
from engine import llm
from engine import qualidade_visual as qv
from engine import traducao
from engine import video_ia
from engine import visual_ia as vi
from engine.editor_project import ProjectError, ProjectStore

RAIZ = Path(__file__).resolve().parents[1]
MODELOS_DIR = Path(os.getenv("CLIPMIND_MODELS", str(RAIZ / "models")))
DIR_VOZES = MODELOS_DIR / "piper"
VOZ_PADRAO = "pt_BR-faber-medium"

# Ritmo médio de fala em pt-BR (usado só para conferir o roteiro antes de gastar
# GPU com TTS; o timing real vem dos arquivos de áudio gerados).
PALAVRAS_POR_SEGUNDO = 2.9
LIMITE_SHORTS = 180.0
# Um roteiro 50% acima do pedido não é o vídeo pedido: o alvo vem do criador e é
# ele que define quantas cenas (e quanta GPU) o run gasta.
ORCAMENTO_TOLERANCIA = 1.5


class PipelineError(RuntimeError):
    """Falha de etapa do pipeline, com mensagem acionável."""


_OUVINTE = contextvars.ContextVar[Optional[Callable[[str], None]]](
    "clipmind_progresso", default=None
)


def definir_ouvinte(fn: Optional[Callable[[str], None]]) -> Any:
    """
    Faz cada linha de progresso chegar a quem está esperando, além do console.

    É `contextvars` de propósito: a página do editor roda o pipeline em outra
    thread e dois jobs simultâneos não podem dividir ouvinte. `asyncio.to_thread`
    copia o contexto, então definir antes da chamada já vale dentro do worker; o
    token devolvido serve para `reset()`.
    """
    return _OUVINTE.set(fn)


def _progresso(texto: str) -> None:
    print(f"[pipeline] {texto}", flush=True)
    ouvinte = _OUVINTE.get()
    if ouvinte is not None:
        ouvinte(texto)


def _console_utf8() -> None:
    """
    Troca o codepage do console para UTF-8.

    O PowerShell/CMD do Windows abre em cp1252 e o texto impresso aqui inclui o
    título que o modelo escolheu: um caractere fora do codepage derrubaria o
    `print` depois de o render já ter terminado.
    """
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")


# ---------------------------------------------------------------- 1. roteiro

SISTEMA_ROTEIRO = """Você é roteirista de Shorts para o YouTube, em português do Brasil.

Responda SOMENTE com um objeto JSON válido, sem markdown e sem comentários, nesta estrutura:
{"titulo": "...", "cenas": [{"texto_tela": "...", "narracao": "...", "visual": "..."}]}

Regras:
- "titulo": até 80 caracteres, sem emoji.
- "cenas": de 3 a 24 cenas, já na ordem do vídeo.
- "texto_tela": até 32 caracteres — é o rótulo grande no topo, não a fala.
- "narracao": o que o locutor fala, de 1 a 3 frases, 8 a 40 palavras, texto corrido sem markdown e sem asteriscos.
- "visual": o pedido para o gerador de imagem da cena, em INGLÊS, de 8 a 25 palavras, sem texto escrito na imagem.
- Em "visual" cada personagem é descrito com as MESMAS palavras em todas as cenas (por exemplo "a stout badger barber with round glasses and a blue apron"); o que muda de cena para cena é a ação e o cenário. Isso é o que segura o padrão do desenho entre cenas. Não use palavra de estampa ("striped", "spotted", "checkered") na descrição do personagem: em SD1.5 a estampa vaza para o quadro inteiro, medido como Δ entre quadros vizinhos subindo de 29,93 ( avental azul ) para 78,47 ( avental listrado ) na mesma semente.
- Cada "visual" traz UM personagem só, em plano médio, olhando para fora do quadro ("looking just past the left edge of the frame" / "right"), alternando o lado de uma cena para a outra. Dois sujeitos no mesmo quadro foi medido: a anatomia até segura, mas os personagens viram figuras genéricas e a identidade se perde. A conversa se resolve cortando de um para o outro (contra-plano), não colocando os dois juntos.
- "texto_tela" é o rótulo grande no topo do quadro, não a fala: até 32 caracteres.
- A primeira cena é o gancho (prende em 2 segundos); a última tem chamada para ação.
- Some as palavras de todas as cenas: o total deve caber no orçamento de palavras informado na peça do criador.
- Não invente números, estatísticas, nomes ou promessas que o pedido não trouxe.
"""

# A mesma estrutura descrita acima, em JSON Schema. Servidores que suportam
# `response_format: json_schema` restringem a saída pela gramática do modelo, o
# que vale mais que "por favor responda JSON" — `validar_roteiro` continua sendo
# a barreira final (comprimentos, contagem de palavras, limite de Shorts).
ESQUEMA_ROTEIRO = {
    "type": "object",
    "properties": {
        "titulo": {"type": "string"},
        "cenas": {
            "type": "array",
            "minItems": 3,
            "maxItems": 24,
            "items": {
                "type": "object",
                "properties": {
                    "texto_tela": {"type": "string"},
                    "narracao": {"type": "string"},
                    "visual": {"type": "string"},
                },
                "required": ["texto_tela", "narracao", "visual"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["titulo", "cenas"],
    "additionalProperties": False,
}


VISUAL_MAX = 300


def validar_roteiro(dados: Any, segundos: float) -> dict:
    """Confina o JSON do modelo ao contrato do pipeline; erros viram PipelineError."""
    if not isinstance(dados, dict):
        raise PipelineError(f"Roteiro deveria ser um objeto, veio {type(dados).__name__}.")
    titulo = re.sub(r"\s+", " ", str(dados.get("titulo") or "")).strip()
    if not (1 <= len(titulo) <= 90):
        raise PipelineError(f"Título inválido ({len(titulo)} caracteres): {titulo[:60]!r}")

    brutas = dados.get("cenas")
    if not isinstance(brutas, list) or not (1 <= len(brutas) <= 24):
        raise PipelineError("O roteiro precisa de 1 a 24 cenas em 'cenas'.")

    cenas: list[dict] = []
    for i, bruta in enumerate(brutas, 1):
        if not isinstance(bruta, dict):
            raise PipelineError(f"Cena {i} não é um objeto.")
        tela = re.sub(r"\s+", " ", str(bruta.get("texto_tela") or "")).strip()
        fala = _limpar_texto(str(bruta.get("narracao") or ""))
        pedido = re.sub(r"\s+", " ", str(bruta.get("visual") or "")).strip()
        if not (1 <= len(tela) <= 70):
            raise PipelineError(f"Cena {i}: texto_tela fora de 1..70 caracteres.")
        if not (1 <= len(fala) <= 420):
            raise PipelineError(f"Cena {i}: narracao fora de 1..420 caracteres.")
        if len(pedido) > VISUAL_MAX:
            raise PipelineError(
                f"Cena {i}: visual com {len(pedido)} caracteres, o teto é {VISUAL_MAX}. "
                "O pedido para a GPU é uma frase, não um parágrafo."
            )
        cena: dict = {"texto_tela": tela, "narracao": fala}
        if pedido:
            cena["visual"] = pedido
        movimento = re.sub(r"\s+", " ", str(bruta.get("movimento") or "")).strip()
        if movimento:
            cena["movimento"] = movimento[:VISUAL_MAX]
        cenas.append(cena)

    palavras = sum(len(c["narracao"].split()) for c in cenas)
    estimado = palavras / PALAVRAS_POR_SEGUNDO
    if estimado > LIMITE_SHORTS - 5:
        raise PipelineError(
            f"Roteiro estimado em {estimado:.0f}s de fala excede o limite de Shorts "
            f"({LIMITE_SHORTS:.0f}s). Reduza as cenas ou peça um vídeo mais curto."
        )
    teto_orcamento = segundos * ORCAMENTO_TOLERANCIA
    if estimado > teto_orcamento:
        raise PipelineError(
            f"Roteiro estimado em {estimado:.0f}s de fala estoura o alvo de {segundos:.0f}s "
            f"(teto {teto_orcamento:.0f}s): {palavras} palavras contra ~"
            f"{int(segundos * PALAVRAS_POR_SEGUNDO)} no orçamento. Corte cenas ou aumente --segundos."
        )
    return {"titulo": titulo, "cenas": cenas, "estimado": round(estimado, 1)}


def _limpar_texto(texto: str) -> str:
    """Remove markdown que modelos colocam na fala e normaliza espaços."""
    limpo = re.sub(r"[*_`#]", "", texto)
    return re.sub(r"\s+", " ", limpo).strip()


def gerar_roteiro(prompt: str, segundos: float = 40.0, modelo: str = "") -> dict:
    """Etapa 1: roteiro estruturado do LLM local."""
    tema = (prompt or "").strip()
    if not tema:
        raise PipelineError(
            "Descreva o vídeo no prompt (ex: '3 dicas de foco para quem estuda') ou "
            "passe o roteiro pronto com --roteiro arquivo.txt."
        )
    try:
        prov = llm.provedor()
    except ai_provedores.ProvedorError as e:
        raise PipelineError(str(e)) from None
    _progresso(
        f"roteiro via {prov.id} em {llm.onde(prov)} "
        f"(modelo: {modelo or prov.modelo or 'o primeiro do servidor'})"
    )
    alvo = min(segundos, LIMITE_SHORTS - 10)
    orcamento = int(alvo * PALAVRAS_POR_SEGUNDO)
    bruto = llm.chat_json(
        system=SISTEMA_ROTEIRO,
        user=(
            f"Peça do criador: {tema}\n"
            f"Tempo total de fala alvo: {alvo:.0f} segundos, o que dá no máximo "
            f"{orcamento} palavras somando todas as cenas (~{alvo / 3:.0f} por cena)."
        ),
        modelo=modelo,
        temperatura=0.7,
        schema=ESQUEMA_ROTEIRO,
        nome_schema="roteiro",
    )
    roteiro = validar_roteiro(bruto, alvo)
    _progresso(
        f"roteiro pronto: {len(roteiro['cenas'])} cenas, "
        f"~{roteiro['estimado']:.0f}s de fala, título: {roteiro['titulo'][:60]} "
        f"[{llm.formato_em_uso() or 'sem response_format'}]"
    )
    return roteiro


# ------------------------------------------- 1b. roteiro pronto do criador

CARTAO_MAX = 60

# O que cabe queimado no quadro: a 88 px em 1080 de largura são ~10 caracteres por
# linha, e o card de 60 descia cinco linhas até a legenda — no `Corte às sete` medido,
# os dois blocos cobriam o personagem. Trinta e dois caracteres são três linhas.
CARTAO_QUEIMADO = 32
TITULO_MAX = 80
_FRASE = re.compile(r"(?<=[.!?])\s+")
_ITEM = re.compile(r"^\s*(?:\d+[.)]|[-*\u2022])\s+")
_MARCADOR_QUEBRA = re.compile(r"\n(?=\s*(?:\d+[.)]|[-*\u2022])\s+)")
# `Visual:` no bloco não é fala: é o pedido que vai para a GPU, a mesma chave `visual`
# do roteiro do LLM. `imagem:` é aceito porque é o nome que a flag `--visual imagem`
# já usa na boca do criador.
_VISUAL_LINHA = re.compile(r"^\s*(?:visual|imagem)\s*[:=]\s*(?P<pedido>.*?)\s*$",
                           re.IGNORECASE)
_MOVIMENTO_LINHA = re.compile(r"^\s*movimento\s*[:=]\s*(?P<pedido>.*?)\s*$", re.IGNORECASE)


def _rachar_visual(item: str, padrao: re.Pattern = _VISUAL_LINHA) -> tuple[str, str]:
    """Tira a linha `Visual:` (ou `Movimento:`) do bloco: volta (pedido, fala sem ela)."""
    linhas = item.splitlines()
    for n, linha in enumerate(linhas):
        achado = padrao.match(linha)
        if achado:
            resto = " ".join(linhas[:n] + linhas[n + 1:]).strip()
            return achado.group("pedido"), resto
    return "", item


def _cartao_da_fala(fala: str) -> str:
    """O card da cena é a primeira frase da própria fala, cortada em palavra inteira."""
    frase = _FRASE.split(fala.strip(), maxsplit=1)[0]
    if len(frase) <= CARTAO_MAX:
        return frase
    corte = frase[:CARTAO_MAX]
    if " " in corte:
        corte = corte.rsplit(" ", 1)[0]
    return corte.rstrip(" ,;:-")


def _blocos_de_cena(texto: str) -> list[tuple[str, str, str]]:
    """
    Parágrafos em branco são cenas; item numerado ou com marcador também.

    Texto num bloco único vira uma cena por frase: roteiro colado sem formatação
    costuma chegar como um parágrafo só, e uma cena por frase é o ritmo do Shorts.
    Volta (pedido para a GPU, movimento, fala) por cena; as linhas `Visual:` e
    `Movimento:` valem para todas as cenas cortadas do mesmo bloco, porque o bloco é que
    foi escrito com elas.
    """
    blocos = [b.strip() for b in re.split(r"\n\s*\n", texto) if b.strip()]
    cenas: list[tuple[str, str, str]] = []
    for bloco in blocos:
        itens = [i.strip() for i in _MARCADOR_QUEBRA.split(bloco) if i.strip()]
        itens = [_ITEM.sub("", i) for i in itens]
        for item in itens:
            movimento, resto = _rachar_visual(item, _MOVIMENTO_LINHA)
            pedido, fala = _rachar_visual(resto)
            if len(blocos) == 1 and len(itens) == 1:
                cenas.extend(
                    (pedido, movimento, f.strip()) for f in _FRASE.split(fala) if f.strip()
                )
            else:
                cenas.append((pedido, movimento, fala))
    return cenas


def roteiro_de_texto(texto: str, segundos: float = 40.0) -> dict:
    """
    Etapa 1 sem LLM: o roteiro do criador vira cenas.

    Nada é escrito por ninguém. O texto dele é cortado em cenas, cada uma com a
    própria fala e um card tirado da primeira frase dela; um `# Título` na primeira
    linha vale como título do vídeo e uma linha `Visual:` dentro do bloco vale como o
    pedido que vai para a GPU naquela cena. O que não cabe no alvo é recusado com o
    número medido, em vez de ser cortado em silêncio.
    """
    bruto = (texto or "").strip()
    if not bruto:
        raise PipelineError(
            "Não há roteiro: informe o texto (--roteiro arquivo.txt, '-' para stdin) "
            "ou passe só a ideia no prompt."
        )
    if bruto.startswith("{"):
        try:
            dados = json.loads(bruto)
        except json.JSONDecodeError as e:
            raise PipelineError(f"O roteiro informado não é um JSON válido: {e}") from None
        return validar_roteiro(dados, segundos)

    linhas = bruto.splitlines()
    titulo = ""
    primeira = linhas[0].strip() if linhas else ""
    if primeira.startswith("#"):
        titulo = primeira.lstrip("#").strip()[:TITULO_MAX]
        linhas = linhas[1:]
    cenas: list[dict] = []
    for pedido, movimento, bloco in _blocos_de_cena("\n".join(linhas).strip()):
        fala = _limpar_texto(bloco)
        cena: dict = {"texto_tela": _cartao_da_fala(fala), "narracao": fala}
        if pedido:
            cena["visual"] = re.sub(r"\s+", " ", pedido).strip()
        if movimento:
            cena["movimento"] = movimento
        cenas.append(cena)
    titulo_escrito = titulo
    if not titulo:
        titulo = cenas[0]["texto_tela"] if cenas else ""
    _progresso(
        f"roteiro do criador: {len(cenas)} cenas cortadas do texto, sem o LLM escrever"
    )
    roteiro = validar_roteiro({"titulo": titulo, "cenas": cenas}, segundos)
    # O card tirado da própria fala repetia a legenda por cima dela. No roteiro do criador
    # só o título escrito (`# Título`) vira card, na primeira cena.
    for i, cena in enumerate(roteiro["cenas"]):
        cena["card"] = titulo_escrito if i == 0 else ""
    return roteiro


def ler_roteiro(fonte: str) -> str:
    """Lê o roteiro do disco ou do stdin (`'-'`); o texto vem sempre em UTF-8."""
    if fonte == "-":
        return sys.stdin.read()
    caminho = Path(fonte)
    if not caminho.is_file():
        raise PipelineError(f"Não achei o arquivo de roteiro {str(caminho)!r}.")
    try:
        return caminho.read_text(encoding="utf-8")
    except UnicodeDecodeError as e:
        raise PipelineError(
            f"O roteiro {str(caminho)!r} não é UTF-8 (grave o arquivo em UTF-8). Detalhe: {e}"
        ) from None


# -------------------------------------------------------------------- 2. voz

def caminho_da_voz(voz: str) -> Path:
    """Resolve o .onnx da voz, baixando-o do repositório oficial do Piper se faltar."""
    onnx = DIR_VOZES / f"{voz}.onnx"
    if onnx.is_file():
        return onnx
    DIR_VOZES.mkdir(parents=True, exist_ok=True)
    _progresso(f"baixando voz Piper {voz} (primeira vez, ~60 MB)")
    try:
        from piper_tts.download_voices import download_voice

        download_voice(voz, DIR_VOZES)
    except Exception as e:  # rede, nome de voz, HTTP
        raise PipelineError(
            f"Não consegui baixar a voz {voz!r} em {DIR_VOZES}. Detalhe: {e}"
        ) from None
    if not onnx.is_file():
        raise PipelineError(f"Download terminou sem criar {onnx}.")
    return onnx


_VOZES: dict[str, Any] = {}


def _voz_carregada(onnx: Path) -> Any:
    chave = str(onnx)
    if chave not in _VOZES:
        try:
            from piper_tts import PiperVoice
        except ImportError as e:
            raise PipelineError(
                "Piper não instalado. Rode: pip install piper-tts"
            ) from e

        _VOZES[chave] = PiperVoice.load(chave, include_alignments=True)
    return _VOZES[chave]


def sintetizar(
    texto: str, destino: Path, voz: str = VOZ_PADRAO, ritmo: float = 1.0
) -> dict:
    """
    Etapa 2: narração real em WAV + timing por palavra.

    O timing vem dos alinhamentos fonema-áudio do próprio Piper (o número de
    amostras por fonema bate com os frames do WAV), então a legenda casa com o
    áudio que foi gerado — não com estimativa.
    """
    onnx = caminho_da_voz(voz)
    engine_voz = _voz_carregada(onnx)
    destino.parent.mkdir(parents=True, exist_ok=True)

    opcoes: dict = {"include_alignments": True}
    if ritmo != 1.0:
        from piper_tts import SynthesisConfig

        opcoes["syn_config"] = SynthesisConfig(length_scale=1.0 / ritmo)
    with wave.open(str(destino), "wb") as wav:
        alinhamentos = engine_voz.synthesize_wav(texto, wav, **opcoes)
    if not alinhamentos:
        raise PipelineError(f"O Piper devolveu {destino.name} sem alinhamentos.")

    with wave.open(str(destino), "rb") as wav:
        taxa = wav.getframerate()
        frames = wav.getnframes()
        duracao = frames / float(taxa) if taxa else 0.0
    if duracao <= 0:
        raise PipelineError(f"Narração vazia: {destino}")

    palavras = _palavras_alinhadas(texto, alinhamentos, taxa, frames)
    return {
        "path": destino,
        "duracao": round(duracao, 3),
        "palavras": palavras,
    }


def _palavras_alinhadas(texto: str, alinhamentos: list, taxa: int, frames: int) -> list[dict]:
    """Agrupa os fonemas alinhados em palavras e devolve início/fim em segundos."""
    texto_limpo = _limpar_texto(texto)
    alvo = texto_limpo.split()

    grupos: list[list[int]] = [[]]
    for al in alinhamentos:
        amostras = int(getattr(al, "num_samples", 0) or 0)
        fonema = str(getattr(al, "phoneme", ""))
        if fonema == " " and grupos[-1]:
            grupos[-1].append(amostras)
            grupos.append([])
        else:
            grupos[-1].append(amostras)
    grupos = [g for g in grupos if g]

    if len(grupos) == len(alvo):
        acumulo = 0
        saida: list[dict] = []
        for grupo, palavra in zip(grupos, alvo):
            total = sum(grupo)
            saida.append({
                "texto": palavra,
                "inicio": round(acumulo / taxa, 3),
                "fim": round((acumulo + total) / taxa, 3),
            })
            acumulo += total
        # Sanidade: a soma dos fonemas deve bater com o arquivo de áudio.
        if abs(acumulo - frames) <= max(taxa // 10, 1):
            return saida

    # O phonemizador agrupou diferente do texto (pontuação, contração): cai para
    # distribuição proporcional a caracteres — contínua e honesta sobre a origem.
    duracao = frames / float(taxa)
    pesos = [max(1, len(p)) for p in alvo]
    soma = sum(pesos) or 1
    saida = []
    acumulo = 0.0
    for palavra, peso in zip(alvo, pesos):
        inicio, fim = acumulo, acumulo + duracao * peso / soma
        acumulo = fim
        saida.append({"texto": palavra, "inicio": round(inicio, 3), "fim": round(fim, 3)})
    return saida


# ---------------------------------------------------------------- 3. legendas

_PONTUACAO = ".,;:!?…¡¿\"'“”‘’()[]{}«»"


def agrupar_legendas(palavras: list[dict], max_chars: int = 26, max_seg: float = 1.7) -> list[dict]:
    """Agrupa palavras em cues de legenda legíveis (2–4 palavras por tela)."""
    cues: list[dict] = []
    atual: list[dict] = []

    def fechar() -> None:
        if not atual:
            return
        texto = " ".join(_sem_puntuacao(p["texto"]) for p in atual).strip()
        if texto:
            cues.append({
                "inicio": atual[0]["inicio"],
                "fim": max(atual[-1]["fim"], atual[0]["inicio"] + 0.45),
                "texto": texto,
            })
        atual.clear()

    for p in palavras:
        nu = _sem_puntuacao(p["texto"])
        if not nu:
            continue
        chars = sum(len(_sem_puntuacao(x["texto"])) for x in atual) + len(atual) + len(nu)
        dur = p["fim"] - (atual[0]["inicio"] if atual else p["inicio"])
        if atual and (chars > max_chars or dur > max_seg):
            fechar()
        atual.append(p)
        if re.search(r"[.!?…]$", p["texto"]):
            fechar()
    fechar()
    # O piso de 0,45 s nunca pode invadir a tela seguinte: duas cues sobrepostas
    # mostram texto antes da palavra ser falada — o `find` do CaptionLayer pega
    # só a primeira e o libass do motor legado desenha as duas. Cortar no início
    # da próxima mantém a legenda contínua (a tela vazia some).
    for atual, proxima in zip(cues, cues[1:]):
        if atual["fim"] > proxima["inicio"]:
            atual["fim"] = proxima["inicio"]
    return cues


def _sem_puntuacao(palavra: str) -> str:
    return palavra.strip(_PONTUACAO)


def _tempo_srt(segundos: float) -> str:
    total_ms = max(0, int(round(segundos * 1000)))
    h, resto = divmod(total_ms, 3600_000)
    m, resto = divmod(resto, 60_000)
    s, ms = divmod(resto, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def escrever_srt(cues: list[dict], destino: Path) -> Path:
    """SRT com tempo absoluto na timeline; é o arquivo que o CaptionLayer lê."""
    destino.parent.mkdir(parents=True, exist_ok=True)
    linhas = []
    for i, c in enumerate(cues, 1):
        linhas.append(str(i))
        linhas.append(f"{_tempo_srt(c['inicio'])} --> {_tempo_srt(c['fim'])}")
        linhas.append(c["texto"])
        linhas.append("")
    destino.write_text("\n".join(linhas), encoding="utf-8")
    return destino


# ---------------------------------------------------- 4. mídia


def gerar_midias(roteiro: dict, pasta: Path, voz: str = VOZ_PADRAO) -> dict:
    """Etapas 2 e 3: um WAV por cena e o legenda.srt com o timing real das palavras."""
    cenas: list[dict] = []
    palavras: list[dict] = []
    t = 0.0
    for i, cena in enumerate(roteiro["cenas"], 1):
        wav = pasta / f"narracao_{i:02d}.wav"
        fala = sintetizar(cena["narracao"], wav, voz=voz)
        palavras += [
            {
                "texto": p["texto"],
                "inicio": round(p["inicio"] + t, 3),
                "fim": round(p["fim"] + t, 3),
            }
            for p in fala["palavras"]
        ]
        cenas.append({"numero": i, "texto_tela": cena["texto_tela"], "wav": str(wav)})
        if "card" in cena:
            cenas[-1]["card"] = cena["card"]
        _progresso(f"voz cena {i}/{len(roteiro['cenas'])}: {fala['duracao']:.2f}s")
        t += fala["duracao"]

    cues = agrupar_legendas(palavras)
    srt = escrever_srt(cues, pasta / "legenda.srt")
    return {"cenas": cenas, "cues": len(cues), "srt": srt, "total": round(t, 3)}


# ---------------------------------------------------- 5. project.json

# Zona segura do Shorts (src/formats/youtube.ts): topo 288 px, base 672 px.
# O título entra logo abaixo do topo. A legenda fica na borda da zona de base —
# `bottom: 672` é exatamente a linha onde o app do YouTube começa a cobrir, e é o
# mais baixo que se pode ir sem sumir atrás do canal e do CTA. Em "centro" ela caía
# em y≈960, em cima da cara do personagem, porque o modelo enquadra o sujeito no
# meio do quadro; o que libera o rosto é descer a legenda, não encurtar o card.
TITULO_X = 48
TITULO_Y = 360
FONTE_TITULO = 88
FONTE_LEGENDA = 60
LEGENDA_MARGIN_V = 672
LEGENDA_POSICAO = "inferior"


def tema_do_prompt(prompt: str) -> str:
    """
    Paleta de fundo escolhida pela ideia: o mesmo prompt sempre cai no mesmo tema.

    O `hash()` embutido não serve como semente — o CPython sala o hash de string
    por processo, então a escolha mudaria a cada execução do pipeline.
    """
    nomes = ep.templates_de_fundo()
    digest = hashlib.sha256(prompt.strip().lower().encode("utf-8")).digest()
    return nomes[int.from_bytes(digest[:4], "big") % len(nomes)]


def aplicar_fundo(store: ProjectStore, project_id: str, tema: str) -> Optional[str]:
    """
    Grava `settings.background` pelo motor, que valida o nome contra o catálogo do
    núcleo. `'none'` limpa o campo; um nome desconhecido estoura antes de salvar.
    """
    with store.edit(project_id, f"pipeline: fundo {tema}") as vivo:
        ep.set_project_settings(vivo, background=tema)
        fundo = (vivo.get("settings", {}).get("background") or {}).get("template")
    return fundo


def _card_queimado(texto: str, cena_numero: int) -> str:
    """
    O card do roteiro reduzido ao que cabe queimado, com o número medido avisado.

    Não é censura do texto: a fala inteira continua em a1 e na legenda. É o limite do
    desenho — a 88 px, o resto desceria sobre a legenda e cobriria o personagem.
    """
    if len(texto) <= CARTAO_QUEIMADO:
        return texto
    corte = texto[:CARTAO_QUEIMADO]
    if " " in corte:
        corte = corte.rsplit(" ", 1)[0]
    queimado = corte.rstrip(" ,;:-")
    _progresso(
        f"cena {cena_numero}: card de {len(texto)} caracteres queimado em "
        f"{len(queimado)} — a {FONTE_TITULO} px o resto desceria sobre a legenda."
    )
    return queimado


def montar_timeline(
    store: ProjectStore,
    project_id: str,
    cenas: list[dict],
    srt_path: Path,
) -> float:
    """
    Narração (a1), títulos (t1) e legenda (s1) em um único passo de undo.

    Os clipes de áudio entram sem `start`: o motor encadeia na faixa e devolve
    os tempos já arredondados que viram a régua dos títulos. Reimpor as
    durações calculadas aqui criaria colisão de arredondamento entre cenas.
    """
    with store.edit(project_id, "pipeline: narração, títulos e legenda") as vivo:
        for numero, cena in enumerate(cenas, 1):
            audio = ep.add_clip(vivo, track_id="a1", source=str(Path(cena["wav"]).resolve()))
            card = cena.get("card", cena["texto_tela"])
            if not card:
                continue
            titulo = ep.add_text_clip(
                vivo,
                track_id="t1",
                text=_card_queimado(card, numero),
                start=float(audio["start"]),
                duration=ep.clip_duration(audio),
                font_size=FONTE_TITULO,
                color="white",
                position="personalizado",
                background=True,
            )
            titulo["text"]["x"] = TITULO_X
            titulo["text"]["y"] = TITULO_Y
        ep.add_subtitle_clip(
            vivo,
            track_id="s1",
            subtitle_path=str(srt_path),
            start=0,
            font_size=FONTE_LEGENDA,
            color="white",
            position=LEGENDA_POSICAO,
            margin_v=LEGENDA_MARGIN_V,
        )
        return ep.project_duration(vivo)


def _visual_imagem(
    prompt: str, destino: Path, segundos: float, semente: Optional[int] = None
) -> Path:
    """A porta leve: uma imagem na GPU e o push-in do FFmpeg sobre ela."""
    png = vi.gerar_imagem(prompt, destino.with_suffix(".png"), semente=semente)
    return vi.animar_imagem(png, destino, segundos)


def semente_do_roteiro(roteiro: dict) -> int:
    """
    Uma semente só para todas as cenas do roteiro.

    Com sementes independentes cada cena parte de um ruído diferente e o traço troca.
    Derivar do título pelo sha256 (não o `hash()`, que o CPython sala por processo) repete o
    mesmo roteiro com o mesmo resultado.
    """
    chave = str(roteiro.get("titulo") or "").strip().lower()
    digest = hashlib.sha256(chave.encode("utf-8")).digest()
    return int.from_bytes(digest[:4], "big")


def _pedido_visual(roteiro: dict, cena: dict) -> str:
    """
    A âncora da cena quando existe; a prosa do roteiro quando não.

    O codificador de texto do SD1.5 (porta `imagem`) lê inglês: a narração em português
    entra como ruído e o desenho perde o padrão de cena a cena — medido em 2026-12-23 com a régua
    corrigida (`scripts/mede_paleta.py`), distância de paleta média 0,616 entre cenas vizinhas
    contra 0,487 com a âncora escrita em inglês. Por isso o caminho é `visual` e a fala
    é o plano B.
    """
    pedido = str(cena.get("visual") or "").strip()
    return pedido or f"{roteiro['titulo']}: {cena['narracao']}"


def pasta_cache_ia() -> Path:
    return RAIZ / "state" / "cache_ia"


def _visuais_ia(roteiro: dict, duracoes: list[float], pasta: Path, semente: int) -> list[Path]:
    """
    Vídeo gerado de verdade (FLUX.2 klein + Wan 2.2), todas as cenas de uma vez: a placa
    troca de modelo uma vez só. O que estiver em português vai traduzido.
    """
    cenas = [
        {
            "narracao": cena["narracao"],
            "visual": _pedido_visual(roteiro, cena),
            "movimento": cena.get("movimento") or "",
        }
        for cena in roteiro["cenas"]
    ]
    comfy.subir(_progresso)
    linhas = [c[campo] for c in cenas for campo in ("visual", "movimento")]
    traduzidas = iter(traducao.para_ingles(linhas, _progresso))
    for cena in cenas:
        cena["visual"], cena["movimento"] = next(traduzidas), next(traduzidas)
    return video_ia.gerar_filme(
        {"titulo": roteiro["titulo"], "cenas": cenas}, duracoes, pasta, semente,
        _progresso, pasta_cache_ia(),
    )


def _visual_ia(
    prompt: str, destino: Path, segundos: float, semente: Optional[int] = None
) -> Path:
    """Uma cena só pelo gerador novo, para quem chama cena a cena."""
    cena = {"narracao": "", "visual": prompt}
    pronto = _visuais_ia(
        {"titulo": "cena", "cenas": [cena]}, [segundos], destino.parent / destino.stem,
        semente or 0,
    )[0]
    pronto.replace(destino)
    return destino


GERADORES_VISUAL: dict[str, Callable[..., Path]] = {
    "ia": _visual_ia,
    "imagem": _visual_imagem,
}
# `video` era o nome da animação antiga; quem ainda pede por ele recebe o vídeo por IA.
APELIDOS_VISUAL = {"video": "ia"}


def normalizar_visual(modo: str) -> str:
    """O nome do modo que existe hoje para o que o criador pediu."""
    return APELIDOS_VISUAL.get(modo, modo)


def modo_de_visual_padrao() -> str:
    """O que `--visual` sozinho faz: o gerador novo quando o ComfyUI está instalado."""
    return "ia" if (comfy.pasta() / "main.py").is_file() else vi.MODOS_VISUAL[0]


def montar_visuais(
    store: ProjectStore,
    project_id: str,
    pasta: Path,
    roteiro: dict,
    modo: str = "ia",
    gerador: Optional[Callable[[str, Path, float], Path]] = None,
) -> int:
    """
    O visual de cada cena na faixa de vídeo (v1), no tempo exato da fala.

    O tempo de cada clipe vem da fala que já está montada em a1: o visual cobre a
    cena sem somar durações por conta própria — quem arredonda é o motor. A
    geração acontece fora da transação, porque `store.edit` segura o lock da loja
    inteiro e a GPU leva minutos por cena; `VisualError` e `ComfyError` sobem com a
    mensagem do que falta. Uma semente só para o roteiro inteiro. No modo `ia` as cenas
    vão todas de uma vez, para a placa trocar de modelo uma vez só.
    """
    modo = normalizar_visual(modo)
    if modo not in GERADORES_VISUAL:
        raise PipelineError(
            f"Modo de visual {modo!r} não existe; use {' ou '.join(GERADORES_VISUAL)}."
        )
    gera = gerador or GERADORES_VISUAL[modo]
    projeto = store.get(project_id)
    faixas = {faixa["id"]: faixa for faixa in projeto["tracks"]}
    if "v1" not in faixas:
        raise PipelineError("O projeto não tem a faixa de vídeo v1 para receber o visual.")
    falas = faixas["a1"]["clips"]
    if len(falas) < len(roteiro["cenas"]):
        raise PipelineError(
            f"A timeline tem {len(falas)} clipes de fala para "
            f"{len(roteiro['cenas'])} cenas; o visual não tem onde encostar."
        )
    # A geração é lenta e `store.edit` segura o lock da loja: os clipes nascem fora
    # da transação, que entra só no fim, para escrever as referências.
    sem_ancora = sum(1 for c in roteiro["cenas"] if not str(c.get("visual") or "").strip())
    semente = semente_do_roteiro(roteiro)
    if sem_ancora and modo == "imagem":
        _progresso(
            f"{sem_ancora} de {len(roteiro['cenas'])} cenas sem âncora de visual: vai a "
            "prosa em português, que o modelo lê como ruído, e o padrão entre cenas se "
            "perde. Escreva uma linha `Visual:` no roteiro ou deixe o LLM roteirizar."
        )
    prontos = []
    em_lote = modo == "ia" and gerador is None
    if em_lote:
        duracoes = [ep.clip_duration(f) for f in falas[:len(roteiro["cenas"])]]
        for fala, duracao, clipe in zip(falas, duracoes, _visuais_ia(roteiro, duracoes, pasta, semente)):
            prontos.append((float(fala["start"]), duracao, Path(clipe).resolve()))
    for i, cena in enumerate([] if em_lote else roteiro["cenas"], 1):
        fala = falas[i - 1]
        duracao = ep.clip_duration(fala)
        clipe = Path(gera(
            _pedido_visual(roteiro, cena),
            pasta / f"visual_{i:02d}.mp4",
            duracao,
            semente=semente,
        )).resolve()
        prontos.append((float(fala["start"]), duracao, clipe))
        _progresso(
            f"cena {i}/{len(roteiro['cenas'])} em {modo} na GPU, "
            f"clipe de {duracao:.2f}s na faixa de vídeo"
        )
    with store.edit(project_id, "pipeline: visuais das cenas") as vivo:
        for inicio, duracao, origem in prontos:
            ep.add_clip(
                vivo,
                track_id="v1",
                source=str(origem),
                start=inicio,
                in_point=0.0,
                out_point=duracao,
            )
    return len(prontos)


# ---------------------------------------------------- 5b. controle do visual


def controlar_visuais(pasta: Path, quantidade: int, modo: str = "") -> Optional[dict]:
    """
    Mede os clipes que a GPU acabou de entregar e diz se o padrão segurou.

    Rodeia o run, não o substitui: o número sai no progresso e no resumo JSON, e o
    veredito fica registrado no projeto. Um plano que congela, ou cuja paleta derrete,
    aparece aqui, com o nome do arquivo. No modo `ia` medem-se os planos crus
    (`bruto_NN.mp4`), porque o `visual_NN.mp4` de cada cena já vem com cortes, e o
    teto de movimento não vale: foi calibrado em outro gerador.
    """
    if normalizar_visual(modo) == "ia":
        existentes, teto = sorted(pasta.glob("bruto_*.mp4")), None
    else:
        clipes = [pasta / f"visual_{i:02d}.mp4" for i in range(1, quantidade + 1)]
        existentes, teto = [c for c in clipes if c.is_file()], qv.MOVIMENTO_TETO
    if not existentes:
        _progresso(f"controle visual pulado: nenhum clipe para medir em {pasta}")
        return None
    relatorio = qv.medir(existentes, teto=teto)
    _progresso(qv.resumo(relatorio))
    for aviso in relatorio["avisos"]:
        _progresso(aviso)
    return relatorio


# -------------------------------------------------------------- 6. render

def _nome_saida(titulo: str, formato: str) -> str:
    """Mesmo nome que scripts/render.ts monta quando a saída não é informada."""
    return re.sub(r"[^\w-]+", "-", titulo, flags=re.ASCII) + f"_{formato}.mp4"


TENTATIVAS_DE_RENDER = 3


def _rodar_render(args: list[str], espera: float = 10.0) -> subprocess.CompletedProcess:
    """
    O render do Remotion, repetido se cair.

    Ele já caiu por a rede do Windows mudar no meio e ao abrir o navegador, sem nada errado
    no projeto: depois de horas gerando os planos, vale tentar de novo.
    """
    for tentativa in range(1, TENTATIVAS_DE_RENDER + 1):
        processo = subprocess.run(args, cwd=str(RAIZ))
        if processo.returncode == 0 or tentativa == TENTATIVAS_DE_RENDER:
            break
        _progresso(
            f"o render caiu (código {processo.returncode}); "
            f"tentativa {tentativa + 1} de {TENTATIVAS_DE_RENDER}"
        )
        time.sleep(espera)
    return processo


def _publicar(novo: Path, destino: Path, tentativas: int = 6, espera: float = 2.0) -> Path:
    """
    Põe o vídeo novo no lugar do anterior e devolve onde ele ficou.

    No Windows não dá para substituir um arquivo aberto, e basta o episódio anterior
    estar no player para isso acontecer. Nesse caso o novo sai com outro nome, em vez
    de se perder depois de horas de produção.
    """
    for tentativa in range(tentativas):
        try:
            os.replace(novo, destino)
            return destino
        except PermissionError:
            if tentativa + 1 < tentativas:
                time.sleep(espera)
    numero = 2
    while (alternativo := destino.with_name(f"{destino.stem}_v{numero}{destino.suffix}")).exists():
        numero += 1
    os.replace(novo, alternativo)
    _progresso(f"{destino.name} está aberto em um player; o vídeo novo ficou em {alternativo.name}")
    return alternativo


def renderizar(
    project_json: Path,
    formato: str = "shorts",
    saida: Optional[Path] = None,
    normalizar: bool = True,
) -> Path:
    """
    Etapa 6: delega ao núcleo Remotion (`npm run render:project`) e entrega no
    loudness do YouTube.

    A normalização vem depois do render porque o alvo (−14 LUFS) é do arquivo
    publicado, e o YouTube não normaliza upload.
    """
    npm = "npm.cmd" if os.name == "nt" else "npm"
    if not (RAIZ / "node_modules").is_dir():
        raise PipelineError("Dependências do núcleo ausentes. Rode: npm install")
    if not project_json.is_file():
        raise PipelineError(f"Projeto não existe: {project_json}")
    if saida is None:
        titulo = json.loads(project_json.read_text(encoding="utf-8")).get("name", "")
        saida = RAIZ / "output" / _nome_saida(str(titulo), formato)
    destino, saida = saida, saida.with_name(f"{saida.stem}.novo{saida.suffix}")
    saida.unlink(missing_ok=True)
    args = [npm, "run", "render:project", "--", str(project_json), "--format", formato, str(saida)]
    _progresso(f"render {formato} -> {destino.name}")
    processo = _rodar_render(args)
    if processo.returncode != 0:
        raise PipelineError(
            f"O render do núcleo Remotion falhou (código {processo.returncode}). "
            "Veja o log acima; para diagnóstico, rode o render direto com o script."
        )
    if not saida.is_file():
        raise PipelineError(f"O render terminou mas não criou {saida}.")
    try:
        estrutura = delivery.conferir_video(saida)
    except delivery.EntregaError as e:
        raise PipelineError(f"Render pronto, mas o contêiner não pôde ser conferido: {e}") from None
    if estrutura["erros"]:
        raise PipelineError(
            f"{saida.name} saiu do render fora do padrão de upload: "
            + " ".join(estrutura["erros"])
        )
    if normalizar:
        _progresso("normalizando o áudio para -14 LUFS")
        try:
            entrega = delivery.normalizar(saida)
        except delivery.EntregaError as e:
            _publicar(saida, destino)
            raise PipelineError(f"Render pronto, mas a entrega falhou: {e}") from None
        _progresso(
            f"{entrega['antes']['lufs']:.1f} -> {entrega['depois']['lufs']:.1f} LUFS, "
            f"true peak {entrega['depois']['true_peak_dbtp']:.1f} dBTP"
        )
    return _publicar(saida, destino)


# ---------------------------------------------------------------------- CLI

def executar(
    prompt: str = "",
    segundos: float = 40.0,
    modelo: str = "",
    voz: str = VOZ_PADRAO,
    formato: str = "shorts",
    render: bool = True,
    store: Optional[ProjectStore] = None,
    tema: str = "",
    roteiro_texto: str = "",
    visual: str = "",
) -> dict:
    """
    Roda o pipeline completo e devolve um resumo do que existe em disco.

    Com `roteiro_texto` o vídeo sai do texto do criador sem o LLM escrever nada;
    sem ele, o `prompt` é uma ideia e o LLM escreve o roteiro (comportamento antigo).
    `visual` é o modo da cena gerada na GPU: `ia` gera vídeo de verdade (FLUX.2 klein +
    Wan 2.2), `imagem` é a porta leve com push-in, e vazio deixa o fundo do catálogo
    como estava.
    """
    visual = normalizar_visual(visual)
    loja = store or ProjectStore()
    if roteiro_texto.strip():
        roteiro = roteiro_de_texto(roteiro_texto, segundos)
    else:
        # com vídeo por IA a placa é do gerador: o modelo de roteiro sai dela depois
        cuidado = llm.sem_ocupar_a_placa() if visual == "ia" else contextlib.nullcontext()
        with cuidado:
            roteiro = gerar_roteiro(prompt, segundos=segundos, modelo=modelo)

    quadros = video_ia.FPS if visual == "ia" else 30  # o clipe do Wan nasce a 24
    projeto = loja.create(roteiro["titulo"][:80], 1080, 1920, quadros)
    pid = projeto["id"]
    pasta = loja.project_dir(pid) / "midia"

    fundo = aplicar_fundo(loja, pid, tema or tema_do_prompt(prompt or roteiro_texto))
    _progresso(f"fundo {fundo or 'preto'} sob as faixas")

    midia = gerar_midias(roteiro, pasta, voz=voz)
    _progresso(f"{midia['cues']} cues de legenda em {midia['srt'].name}")

    duracao_total = montar_timeline(loja, pid, midia["cenas"], midia["srt"])
    visuais = (
        montar_visuais(loja, pid, pasta, roteiro, visual)
        if visual
        else 0
    )
    controle = controlar_visuais(pasta, visuais, visual) if visuais else None
    project_json = loja.project_dir(pid) / "project.json"
    alvo = None
    if render:
        alvo = renderizar(project_json, formato=formato)
    return {
        "projeto_id": pid,
        "titulo": roteiro["titulo"],
        "project_json": str(project_json),
        "fundo": fundo,
        "duracao": duracao_total,
        "cenas": len(midia["cenas"]),
        "cues": midia["cues"],
        "visuais": visuais,
        "controle_visual": controle,
        "legenda": str(midia["srt"]),
        "saida": str(alvo) if alvo else None,
    }


def _parser(argv: Optional[list[str]] = None) -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m engine.pipeline",
        description="Roteiro (do criador ou do LLM) -> voz -> project.json -> render Remotion.",
    )
    p.add_argument(
        "prompt",
        nargs="?",
        default="",
        help="ideia do vídeo, em português; vazio quando vier --roteiro",
    )
    p.add_argument(
        "--roteiro",
        default="",
        help="arquivo com o roteiro pronto do criador; '-' lê do stdin (não usa o LLM)",
    )
    p.add_argument("--segundos", type=float, default=40.0, help="alvo de duração falada")
    p.add_argument("--modelo", default="", help="id do LLM no servidor (vazio = auto)")
    p.add_argument("--voz", default=VOZ_PADRAO, help="voz Piper (ex: pt_BR-faber-medium)")
    p.add_argument("--formato", default="shorts", help="preset de saída (shorts, youtube-1080...)")
    p.add_argument(
        "--tema",
        default="",
        help="paleta de fundo (vazio = escolha pelo prompt; 'none' = preto)",
    )
    p.add_argument("--sem-render", action="store_true", help="para no project.json")
    p.add_argument(
        "--visual",
        type=normalizar_visual,
        choices=list(GERADORES_VISUAL),
        nargs="?",
        const=modo_de_visual_padrao(),
        default="",
        help=(
            "visual por cena na GPU: `ia` gera vídeo de verdade (FLUX.2 klein + Wan 2.2 no "
            "ComfyUI; é o valor de --visual sozinho quando ele está instalado, e `video` "
            "vale como o mesmo pedido), `imagem` é imagem fixa com push-in; sem a flag, o "
            "fundo fica na paleta de catálogo. Escreva uma linha `Visual:` por cena no "
            "--roteiro, em inglês, com o personagem descrito pelas mesmas palavras em "
            "todas; no `ia` a linha `Movimento:` diz o que se mexe"
        ),
    )
    p.add_argument("--json", action="store_true", help="imprime só o resumo em JSON")
    return p


def main(argv: Optional[list[str]] = None) -> int:
    _console_utf8()
    args = _parser(argv).parse_args(argv)
    try:
        roteiro_texto = ler_roteiro(args.roteiro) if args.roteiro else ""
        resumo = executar(
            args.prompt,
            segundos=args.segundos,
            modelo=args.modelo,
            voz=args.voz,
            formato=args.formato,
            render=not args.sem_render,
            tema=args.tema,
            roteiro_texto=roteiro_texto,
            visual=args.visual,
        )
    except (
        PipelineError, llm.LlError, ProjectError, ai_provedores.ProvedorError, vi.VisualError,
        comfy.ComfyError,
    ) as e:
        print(f"[pipeline] ERRO: {e}", file=sys.stderr)
        return 1
    print(json.dumps(resumo, ensure_ascii=False, indent=2 if not args.json else None))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
