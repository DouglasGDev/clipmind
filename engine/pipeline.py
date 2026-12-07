"""
Pipeline de criação do zero: prompt → roteiro → voz → legendas → project.json → render.

O núcleo é o Remotion: este módulo produz um project.json válido e chama
`npm run render:project`, que projeta a timeline nas composições React.

Etapas (todas reais, sem placeholders):
1. `gerar_roteiro`   — LLM local via `engine.llm` (LM Studio `/v1` ou Ollama).
2. `gerar_midias`    — Piper TTS local (`piper_tts`): um WAV por cena.
3. `gerar_midias`    — legenda.srt com o timing de palavra vindo dos alinhamentos.
4. `aplicar_fundo`   — paleta do catálogo Remotion sob as faixas, estável por prompt.
5. `montar_timeline` — faixas a1 (narração), t1 (títulos) e s1 (legenda) dentro
                       da zona segura do formato, pelo `engine.editor_project`.
6. `renderizar`      — subprocess para o script do núcleo Remotion.

`executar()` amarra as seis; o CLI expõe `python -m engine.pipeline "ideia"`.

Configuração por variável de ambiente:
    CLIPMIND_MODELS        pasta dos modelos (padrão: ./models)
    CLIPMIND_LLM_BASE_URL  servidor LLM (padrão: http://127.0.0.1:1234/v1)
    CLIPMIND_LLM_MODEL     modelo preferido
    CLIPMIND_LLM_API_KEY   token Bearer, se o servidor exigir
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import wave
from pathlib import Path
from typing import Any, Optional

from engine import ai_provedores
from engine import delivery
from engine import editor_project as ep
from engine import llm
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


def _progresso(texto: str) -> None:
    print(f"[pipeline] {texto}", flush=True)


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
{"titulo": "...", "cenas": [{"texto_tela": "...", "narracao": "..."}]}

Regras:
- "titulo": até 80 caracteres, sem emoji.
- "cenas": de 3 a 24 cenas, já na ordem do vídeo.
- "texto_tela": até 60 caracteres, é o card que aparece grande na tela.
- "narracao": o que o locutor fala, de 1 a 3 frases, 8 a 40 palavras, texto corrido sem markdown e sem asteriscos.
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
                },
                "required": ["texto_tela", "narracao"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["titulo", "cenas"],
    "additionalProperties": False,
}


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
        if not (1 <= len(tela) <= 70):
            raise PipelineError(f"Cena {i}: texto_tela fora de 1..70 caracteres.")
        if not (1 <= len(fala) <= 420):
            raise PipelineError(f"Cena {i}: narracao fora de 1..420 caracteres.")
        cenas.append({"texto_tela": tela, "narracao": fala})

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
        raise PipelineError("Descreva o vídeo no prompt (ex: '3 dicas de foco para quem estuda').")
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


def sintetizar(texto: str, destino: Path, voz: str = VOZ_PADRAO) -> dict:
    """
    Etapa 2: narração real em WAV + timing por palavra.

    O timing vem dos alinhamentos fonema-áudio do próprio Piper (o número de
    amostras por fonema bate com os frames do WAV), então a legenda casa com o
    áudio que foi gerado — não com estimativa.
    """
    onnx = caminho_da_voz(voz)
    engine_voz = _voz_carregada(onnx)
    destino.parent.mkdir(parents=True, exist_ok=True)

    with wave.open(str(destino), "wb") as wav:
        alinhamentos = engine_voz.synthesize_wav(texto, wav, include_alignments=True)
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
        _progresso(f"voz cena {i}/{len(roteiro['cenas'])}: {fala['duracao']:.2f}s")
        t += fala["duracao"]

    cues = agrupar_legendas(palavras)
    srt = escrever_srt(cues, pasta / "legenda.srt")
    return {"cenas": cenas, "cues": len(cues), "srt": srt, "total": round(t, 3)}


# ---------------------------------------------------- 5. project.json

# Zona segura do Shorts (src/formats/youtube.ts): topo 288 px, base 672 px.
# O título entra logo abaixo do topo e a legenda fica centrada, porque a base
# de um 1080x1920 é coberta por título, canal e CTA do app.
TITULO_X = 48
TITULO_Y = 360
FONTE_TITULO = 88
FONTE_LEGENDA = 60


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
        for cena in cenas:
            audio = ep.add_clip(vivo, track_id="a1", source=str(Path(cena["wav"]).resolve()))
            titulo = ep.add_text_clip(
                vivo,
                track_id="t1",
                text=cena["texto_tela"],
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
            position="centro",
        )
        return ep.project_duration(vivo)


# -------------------------------------------------------------- 6. render

def _nome_saida(titulo: str, formato: str) -> str:
    """Mesmo nome que scripts/render.ts monta quando a saída não é informada."""
    return re.sub(r"[^\w-]+", "-", titulo, flags=re.ASCII) + f"_{formato}.mp4"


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
    args = [npm, "run", "render:project", "--", str(project_json), "--format", formato, str(saida)]
    _progresso(f"render {formato} -> {saida.name}")
    processo = subprocess.run(args, cwd=str(RAIZ))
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
            raise PipelineError(f"Render pronto, mas a entrega falhou: {e}") from None
        _progresso(
            f"{entrega['antes']['lufs']:.1f} -> {entrega['depois']['lufs']:.1f} LUFS, "
            f"true peak {entrega['depois']['true_peak_dbtp']:.1f} dBTP"
        )
    return saida


# ---------------------------------------------------------------------- CLI

def executar(
    prompt: str,
    segundos: float = 40.0,
    modelo: str = "",
    voz: str = VOZ_PADRAO,
    formato: str = "shorts",
    render: bool = True,
    store: Optional[ProjectStore] = None,
    tema: str = "",
) -> dict:
    """Roda o pipeline completo e devolve um resumo do que existe em disco."""
    loja = store or ProjectStore()
    roteiro = gerar_roteiro(prompt, segundos=segundos, modelo=modelo)

    projeto = loja.create(roteiro["titulo"][:80], 1080, 1920, 30)
    pid = projeto["id"]
    pasta = loja.project_dir(pid) / "midia"

    fundo = aplicar_fundo(loja, pid, tema or tema_do_prompt(prompt))
    _progresso(f"fundo {fundo or 'preto'} sob as faixas")

    midia = gerar_midias(roteiro, pasta, voz=voz)
    _progresso(f"{midia['cues']} cues de legenda em {midia['srt'].name}")

    duracao_total = montar_timeline(loja, pid, midia["cenas"], midia["srt"])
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
        "legenda": str(midia["srt"]),
        "saida": str(alvo) if alvo else None,
    }


def _parser(argv: Optional[list[str]] = None) -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m engine.pipeline",
        description="Prompt -> roteiro -> voz -> project.json -> render Remotion.",
    )
    p.add_argument("prompt", help="ideia do vídeo, em português")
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
    p.add_argument("--json", action="store_true", help="imprime só o resumo em JSON")
    return p


def main(argv: Optional[list[str]] = None) -> int:
    _console_utf8()
    args = _parser(argv).parse_args(argv)
    try:
        resumo = executar(
            args.prompt,
            segundos=args.segundos,
            modelo=args.modelo,
            voz=args.voz,
            formato=args.formato,
            render=not args.sem_render,
            tema=args.tema,
        )
    except (PipelineError, llm.LlError, ProjectError, ai_provedores.ProvedorError) as e:
        print(f"[pipeline] ERRO: {e}", file=sys.stderr)
        return 1
    print(json.dumps(resumo, ensure_ascii=False, indent=2 if not args.json else None))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
