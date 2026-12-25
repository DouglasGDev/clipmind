"""
Catálogo de vozes em português: uma por personagem, sempre a mesma.

Três motores locais:

- **Qwen3-TTS** — a voz criada a partir de uma descrição (`qwen:nome`). Fica guardada como
  uma gravação de referência em `series/.vozes/` e é repetida em todo episódio. Roda na placa,
  num ambiente separado (`ComfyUI/.venv-tts`), por `engine/qwen_tts_worker.py`.
- **Piper** — todo `.onnx` em `models/piper/`. Entrega o tempo de cada palavra. CPU.
- **Kokoro** — `models/kokoro/` + o pacote `kokoro-onnx`; traz a voz feminina que o Piper
  não tem em pt-BR. Não informa o tempo das palavras, então a legenda reparte a duração
  da fala pelo tamanho de cada palavra. CPU.

`tom` (semitons) e `ritmo` (1,0 = normal) diferenciam personagens que dividem a mesma voz.
O identificador é `motor:nome`; um nome sem prefixo é do Piper.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import wave
from pathlib import Path
from typing import Any, Callable, Optional

from engine import comfy
from engine import pipeline as pl

DIR_KOKORO = pl.MODELOS_DIR / "kokoro"
MODELO_KOKORO = DIR_KOKORO / "kokoro-v1.0.onnx"
VOZES_KOKORO = DIR_KOKORO / "voices-v1.0.bin"
# As três vozes pt-BR do Kokoro 1.0: a letra depois do "p" é o gênero.
KOKORO_PT = {"pf_dora": "f", "pm_alex": "m", "pm_santa": "m"}
# Os modelos do Piper não dizem o gênero: os femininos em português ficam listados aqui.
PIPER_FEMININAS = {"pt_BR-helena-medium"}
NARRADOR_PADRAO = f"piper:{pl.VOZ_PADRAO}"
TOM_MAX = 8.0
RITMO_MIN, RITMO_MAX = 0.7, 1.4
# Ordem de preferência na hora de escolher voz para um personagem novo.
_PREFERENCIA = (
    "piper:pt_BR-helena-medium", "kokoro:pf_dora", "kokoro:pm_alex", "piper:pt_BR-cadu-medium", "piper:pt_BR-jeff-medium",
    "kokoro:pm_santa", "piper:pt_BR-faber-medium",
)

_KOKORO: Any = None
_WORKER = Path(__file__).with_name("qwen_tts_worker.py")
QWEN_CRIAR = "Qwen3-TTS-12Hz-1.7B-VoiceDesign"
QWEN_REPETIR = "Qwen3-TTS-12Hz-1.7B-Base"
# O que a voz nova lê ao nascer: vira a referência que todos os episódios repetem.
# o modelo puxa para o sotaque de Portugal; texto coloquial daqui ajuda a segurar o do Brasil
FRASE_DE_REFERENCIA = (
    "Olha só, gente, hoje o dia tá puxado, viu? Tô com a agenda cheia e o café já acabou. "
    "Mas pode sentar aí que a gente resolve isso rapidinho, tá bom?"
)
# Sotaques do Brasil: (nome na tela, expressões para o roteirista, pronúncia para o modelo)
SOTAQUES = {
    "neutro": ("Brasil (neutro)", "você, a gente, tá, pra, né", "neutral Brazilian accent"),
    "paulista": ("São Paulo", "meu, tipo, da hora, firmeza, cê",
                 "Sao Paulo (paulistano) Brazilian accent, direct and quick"),
    "carioca": ("Rio de Janeiro", "cara, caraca, maneiro, parada, tranquilão",
                "Rio de Janeiro (carioca) Brazilian accent, relaxed and musical"),
    "mineiro": ("Minas Gerais", "uai, sô, trem, nó, cê, bão demais",
                "Minas Gerais (mineiro) Brazilian accent, soft drawn-out vowels, short word endings"),
    "nordestino": ("Nordeste", "oxe, visse, arretado, massa, avexado",
                   "Northeastern Brazilian (nordestino) accent, open vowels, sing-song rhythm"),
    "gaucho": ("Rio Grande do Sul", "bah, tchê, barbaridade, guri, capaz",
               "Southern Brazilian (gaucho) accent, firm marked intonation"),
}
GRAVACAO_MIN, GRAVACAO_MAX = 3.0, 20.0  # segundos de referência para copiar uma voz
GRAVACAO_MAX_BYTES = 15 * 1024 * 1024
WHISPER = pl.MODELOS_DIR / "whisper" / "ggml-small-q5_1.bin"


def validar_sotaque(sotaque: str) -> str:
    """"" (herda o da série) ou um id de `SOTAQUES`."""
    ident = str(sotaque or "").strip().lower()
    if ident and ident not in SOTAQUES:
        raise VozError(f"Sotaque {sotaque!r} não existe; use {', '.join(SOTAQUES)}.")
    return ident


def pronuncia(sotaque: str = "") -> str:
    ouvido = SOTAQUES[validar_sotaque(sotaque) or "neutro"][2]
    return f"Native of Brazil speaking Brazilian Portuguese, {ouvido}; never European Portuguese."


class VozError(RuntimeError):
    """Voz que não existe ou não sintetizou, com a mensagem que o criador precisa ver."""


def _kokoro_instalado() -> bool:
    if not (MODELO_KOKORO.is_file() and VOZES_KOKORO.is_file()):
        return False
    try:
        import kokoro_onnx  # noqa: F401
    except ImportError:
        return False
    return True


# ------------------------------------------------------------ Qwen3-TTS

def python_qwen() -> Path:
    escolhido = os.environ.get("CLIPMIND_QWEN_PYTHON")
    if escolhido:
        return Path(escolhido)
    interno = "Scripts/python.exe" if os.name == "nt" else "bin/python"
    return comfy.pasta() / ".venv-tts" / interno


def dir_qwen() -> Path:
    return Path(os.environ.get("CLIPMIND_QWEN_MODELOS") or comfy.pasta() / "models" / "qwen-tts")


def qwen_instalado() -> bool:
    return python_qwen().is_file() and all(
        (dir_qwen() / m / "model.safetensors").is_file() for m in (QWEN_CRIAR, QWEN_REPETIR)
    )


def dir_criadas() -> Path:
    """Onde ficam as vozes criadas: junto das séries, fora do git."""
    escolhido = os.environ.get("CLIPMIND_VOZES")
    if escolhido:
        return Path(escolhido)
    series = os.environ.get("CLIPMIND_SERIES") or Path(__file__).resolve().parent.parent / "series"
    return Path(series) / ".vozes"


def _ficha_da_voz(nome: str) -> dict:
    try:
        ficha = json.loads((dir_criadas() / f"{nome}.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        ficha = {}
    if not ficha or not (dir_criadas() / f"{nome}.wav").is_file():
        raise VozError(f"A voz criada {nome!r} não está mais em {dir_criadas()}.")
    return ficha


def referencia(voz: str) -> Path:
    """A gravação que define uma voz criada."""
    nome = normalizar_id(voz).partition(":")[2]
    _ficha_da_voz(nome)
    return dir_criadas() / f"{nome}.wav"


def criadas() -> list[dict]:
    if not qwen_instalado():
        return []
    saida = []
    for arquivo in sorted(dir_criadas().glob("*.json")):
        try:
            ficha = _ficha_da_voz(arquivo.stem)
        except VozError:
            continue
        saida.append({
            "id": f"qwen:{arquivo.stem}", "genero": ficha.get("genero") or "",
            "descricao": ficha.get("descricao", ""),
        })
    return saida


def _rodar_qwen(
    tarefa: str, itens: list[dict], avisar: Callable[[str], None] = lambda _t: None,
) -> None:
    """Carrega o modelo uma vez, gera todos os itens e sai, devolvendo a placa."""
    if not qwen_instalado():
        raise VozError(
            f"O Qwen3-TTS não está instalado: espero {python_qwen()} e os modelos em {dir_qwen()}."
        )
    if comfy.no_ar():
        comfy.liberar()
    modelo = QWEN_CRIAR if tarefa == "desenhar" else QWEN_REPETIR
    ambiente = {
        **os.environ, "PYTHONUTF8": "1", "TORCH_ROCM_AOTRITON_ENABLE_EXPERIMENTAL": "1",
    }
    # sem o banco do MIOpen em disco, cada execução re-sintoniza as convoluções do zero
    ambiente.setdefault("MIOPEN_USER_DB_PATH", str(comfy.pasta() / ".miopen"))
    with tempfile.TemporaryDirectory(prefix="clipmind_voz_") as pasta:
        pedido = Path(pasta) / "pedido.json"
        pedido.write_text(json.dumps(
            {"tarefa": tarefa, "modelo": str(dir_qwen() / modelo), "itens": itens},
            ensure_ascii=False,
        ), encoding="utf-8")
        registro = Path(pasta) / "erros.log"
        with registro.open("w", encoding="utf-8") as erros:
            processo = subprocess.Popen(
                [str(python_qwen()), str(_WORKER), str(pedido)], stdout=subprocess.PIPE,
                stderr=erros, stdin=subprocess.DEVNULL, text=True, encoding="utf-8",
                errors="replace", env=ambiente,
            )
            try:
                feitos = 0
                for linha in processo.stdout:
                    if linha.startswith("feito "):
                        feitos += 1
                        avisar(f"voz {feitos}/{len(itens)}")
                    comfy.conferir_cancelamento()
                codigo = processo.wait()
            finally:
                if processo.poll() is None:
                    processo.kill()
        if codigo != 0:
            detalhe = registro.read_text(encoding="utf-8", errors="replace").strip()[-600:]
            raise VozError(f"O Qwen3-TTS falhou (código {codigo}): {detalhe}")


def desenhar_voz(
    nome: str, descricao: str, genero: str = "", semente: int = 0,
    avisar: Callable[[str], None] = lambda _t: None, instrucao: str = "", sotaque: str = "",
) -> str:
    """
    Cria (ou refaz) uma voz pela descrição e devolve o id `qwen:nome`.

    `instrucao` é a descrição em inglês que o modelo lê; `descricao` é a que fica guardada.
    """
    nome = re.sub(r"[^a-z0-9_-]+", "-", str(nome).lower()).strip("-")
    descricao = " ".join(str(descricao or "").split())[:600]
    instrucao = " ".join(str(instrucao or "").split())[:600] or descricao
    if not nome or not descricao:
        raise VozError("Para criar a voz preciso de um nome e da descrição de como ela soa.")
    destino = dir_criadas() / f"{nome}.wav"
    destino.parent.mkdir(parents=True, exist_ok=True)
    nova = destino.with_name(f"{nome}.nova.wav")
    _rodar_qwen("desenhar", [{
        "texto": FRASE_DE_REFERENCIA, "saida": str(nova), "semente": semente,
        "descricao": f"{instrucao.rstrip('. ')}. {pronuncia(sotaque)}",
    }], avisar)
    nova.replace(destino)
    destino.with_suffix(".json").write_text(json.dumps(
        {"descricao": descricao, "genero": genero, "texto": FRASE_DE_REFERENCIA},
        ensure_ascii=False, indent=2,
    ), encoding="utf-8")
    return f"qwen:{nome}"


def transcrever(wav: Path) -> str:
    """O que a gravação diz, pelo whisper do FFmpeg (no processador)."""
    if not WHISPER.is_file():
        raise VozError(f"Falta o modelo de transcrição em {WHISPER}.")
    # o filtro não aceita "C:" no caminho do modelo: roda na pasta dele
    r = subprocess.run(
        ["ffmpeg", "-hide_banner", "-v", "error", "-i", str(Path(wav).resolve()), "-af",
         f"aresample=16000,whisper=model={WHISPER.name}:language=pt:queue=30:use_gpu=false"
         ":destination=-:format=text", "-f", "null", "-"],
        cwd=str(WHISPER.parent), capture_output=True, text=True, encoding="utf-8",
        errors="replace",
    )
    if r.returncode != 0:
        raise VozError("Não consegui transcrever a gravação: " + (r.stderr or "").strip()[-200:])
    return " ".join(r.stdout.split())


def gravar_voz(nome: str, conteudo: bytes, genero: str = "", descricao: str = "") -> str:
    """
    Uma gravação enviada vira a referência de uma voz: o modelo copia timbre e sotaque dela.

    Só o começo conta (até `GRAVACAO_MAX` s); o silêncio das pontas sai.
    """
    if not qwen_instalado():
        raise VozError("Para copiar uma voz é preciso o Qwen3-TTS instalado.")
    nome = re.sub(r"[^a-z0-9_-]+", "-", str(nome).lower()).strip("-")
    if not nome or not conteudo:
        raise VozError("Envie um arquivo de áudio com a fala.")
    if len(conteudo) > GRAVACAO_MAX_BYTES:
        raise VozError("Arquivo grande demais: envie de 10 a 20 segundos de fala.")
    silencio = "silenceremove=start_periods=1:start_threshold=-45dB"
    with tempfile.TemporaryDirectory(prefix="clipmind_voz_") as pasta:
        cru, limpo = Path(pasta) / "envio", Path(pasta) / "limpo.wav"
        cru.write_bytes(conteudo)
        r = subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-i", str(cru), "-vn", "-af",
             f"{silencio},areverse,{silencio},areverse,loudnorm=I=-18:TP=-2",
             "-t", str(GRAVACAO_MAX), "-ac", "1", "-ar", "24000", "-c:a", "pcm_s16le", str(limpo)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        if r.returncode != 0 or not limpo.is_file():
            raise VozError("Não consegui ler esse arquivo como áudio.")
        with wave.open(str(limpo), "rb") as audio:
            segundos = audio.getnframes() / audio.getframerate()
        if segundos < GRAVACAO_MIN:
            raise VozError(f"A gravação precisa de pelo menos {GRAVACAO_MIN:.0f} segundos de fala.")
        texto = transcrever(limpo)
        if not texto:
            raise VozError("Não entendi nenhuma fala nessa gravação.")
        destino = dir_criadas() / f"{nome}.wav"
        destino.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(limpo, destino)
    destino.with_suffix(".json").write_text(json.dumps(
        {"descricao": descricao or "gravação enviada", "genero": genero, "texto": texto,
         "origem": "gravação"}, ensure_ascii=False, indent=2,
    ), encoding="utf-8")
    return f"qwen:{nome}"


def catalogo() -> list[dict]:
    """As vozes que existem nesta máquina agora, com o gênero de cada uma."""
    vozes = [
        {"id": f"piper:{arquivo.stem}",
         "genero": "f" if arquivo.stem in PIPER_FEMININAS else "m"}
        for arquivo in sorted(pl.DIR_VOZES.glob("pt_*.onnx"))
    ]
    if _kokoro_instalado():
        vozes += [{"id": f"kokoro:{nome}", "genero": g} for nome, g in KOKORO_PT.items()]
    ordem = {voz: i for i, voz in enumerate(_PREFERENCIA)}
    return criadas() + sorted(vozes, key=lambda v: ordem.get(v["id"], len(ordem)))


def normalizar_id(voz: str) -> str:
    voz = str(voz or "").strip()
    if not voz:
        return NARRADOR_PADRAO
    return voz if ":" in voz else f"piper:{voz}"


def validar(voz: str) -> str:
    ident = normalizar_id(voz)
    existentes = [v["id"] for v in catalogo()]
    if ident not in existentes:
        raise VozError(
            f"A voz {voz!r} não está instalada. Disponíveis: {', '.join(existentes) or 'nenhuma'}."
        )
    return ident


def sortear(usadas: list[tuple[str, float]], genero: str = "") -> tuple[str, float]:
    """
    Voz e tom para um personagem novo, sem repetir a combinação de ninguém.

    Primeiro as vozes livres do gênero pedido; acabaram, repete uma com outro tom.
    """
    # voz criada é de quem a pediu: nunca é sorteada para outro personagem
    disponiveis = [v for v in catalogo() if not v["id"].startswith("qwen:")]
    if not disponiveis:
        raise VozError("Nenhuma voz instalada em models/piper ou models/kokoro.")
    do_genero = [v["id"] for v in disponiveis if not genero or v["genero"] == genero]
    candidatas = do_genero or [v["id"] for v in disponiveis]
    # Sem voz do gênero pedido, o tom aproxima: mais agudo para "f", mais grave para "m".
    base = 0.0 if do_genero else (4.0 if genero == "f" else -3.0)
    ocupadas = {voz for voz, _ in usadas}
    for voz in candidatas:
        if voz not in ocupadas:
            return voz, base
    combinadas = {(voz, round(tom, 1)) for voz, tom in usadas}
    for desvio in (-3.0, 3.0, -5.0, 5.0, -1.5, 1.5):
        for voz in candidatas:
            if (voz, round(base + desvio, 1)) not in combinadas:
                return voz, base + desvio
    return candidatas[0], base


def _mudar_tom(origem: Path, destino: Path, tom: float) -> None:
    """Sobe ou desce o tom sem mexer na duração, para a legenda continuar casada."""
    fator = 2 ** (tom / 12.0)
    resultado = subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", str(origem), "-af",
         f"rubberband=pitch={fator:.5f}:formant=shifted:pitchq=quality",
         "-c:a", "pcm_s16le", str(destino)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if resultado.returncode != 0:
        raise VozError(f"O FFmpeg não mudou o tom: {(resultado.stderr or '').strip()[-300:]}")


def _kokoro(texto: str, destino: Path, nome: str, ritmo: float) -> None:
    global _KOKORO
    if not _kokoro_instalado():
        raise VozError(
            "O Kokoro não está instalado: faltam os arquivos em models/kokoro ou o pacote "
            "kokoro-onnx."
        )
    import numpy as np
    import onnxruntime as ort
    from kokoro_onnx import Kokoro

    if _KOKORO is None:
        # CPU explícita: com o onnxruntime-directml instalado o pacote escolhe o DirectML,
        # que falha no `ConvTranspose` do modelo ("Parâmetro incorreto", 2026-12-24).
        sessao = ort.InferenceSession(str(MODELO_KOKORO), providers=["CPUExecutionProvider"])
        _KOKORO = Kokoro.from_session(sessao, str(VOZES_KOKORO))
    amostras, taxa = _KOKORO.create(texto, voice=nome, speed=ritmo, lang="pt-br")
    pcm = (np.clip(amostras, -1.0, 1.0) * 32767).astype("<i2")
    with wave.open(str(destino), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(int(taxa))
        wav.writeframes(pcm.tobytes())


def _conferir(texto: str, tom: float, ritmo: float) -> str:
    if not -TOM_MAX <= tom <= TOM_MAX:
        raise VozError(f"O tom vai de -{TOM_MAX:.0f} a {TOM_MAX:.0f} semitons; veio {tom}.")
    if not RITMO_MIN <= ritmo <= RITMO_MAX:
        raise VozError(f"O ritmo vai de {RITMO_MIN} a {RITMO_MAX}; veio {ritmo}.")
    limpo = re.sub(r"\s+", " ", texto).strip()
    if not limpo:
        raise VozError("Fala vazia.")
    return limpo


def _medir(destino: Path, texto: str, palavras: Optional[list[dict]]) -> dict:
    with wave.open(str(destino), "rb") as wav:
        taxa, quadros = wav.getframerate(), wav.getnframes()
    duracao = quadros / float(taxa) if taxa else 0.0
    if duracao <= 0:
        raise VozError(f"Narração vazia: {destino.name}")
    if palavras is None:
        palavras = pl._palavras_alinhadas(texto, [], taxa, quadros)
    return {"path": destino, "duracao": round(duracao, 3), "palavras": palavras}


def _acabar_qwen(cru: Path, destino: Path, tom: float, ritmo: float) -> None:
    """Corta o silêncio das pontas e aplica tom e ritmo, que o modelo não recebe."""
    filtros = [
        "silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.05",
        "areverse", "silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.12",
        "areverse",
    ]
    if tom:
        filtros.append(f"rubberband=pitch={2 ** (tom / 12.0):.5f}:formant=shifted:pitchq=quality")
    if ritmo != 1.0:
        filtros.append(f"atempo={ritmo:.3f}")
    resultado = subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", str(cru), "-af", ",".join(filtros),
         "-c:a", "pcm_s16le", "-ac", "1", str(destino)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if resultado.returncode != 0:
        raise VozError(f"O FFmpeg não acabou a voz: {(resultado.stderr or '').strip()[-300:]}")


def _chave_da_fala(pedido: dict) -> str:
    """Tudo o que muda o som de uma fala; o arquivo de uma voz criada entra pelo conteúdo."""
    ident = normalizar_id(pedido.get("voz", ""))
    partes = [pedido["texto"], ident, float(pedido.get("tom", 0.0)), float(pedido.get("ritmo", 1.0))]
    if ident.startswith("qwen:"):
        partes.append(hashlib.sha256(referencia(ident).read_bytes()).hexdigest())
    return hashlib.sha256(json.dumps(partes, ensure_ascii=False).encode("utf-8")).hexdigest()


def _fala_guardada(destino: Path, chave: str) -> Optional[dict]:
    try:
        ficha = json.loads(destino.with_suffix(".json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if ficha.get("chave") != chave or not destino.is_file():
        return None
    return {"path": destino, "duracao": ficha["duracao"], "palavras": ficha["palavras"]}


def sintetizar_lote(
    pedidos: list[dict], avisar: Callable[[str], None] = lambda _t: None,
    reaproveitar: bool = False,
) -> list[dict]:
    """
    Várias falas de uma vez, na ordem. Cada pedido: `{texto, destino, voz, tom, ritmo}`.

    As vozes criadas vão juntas para um só carregamento do modelo na placa.

    Com `reaproveitar`, a fala que já está no destino com o mesmo texto e a mesma voz é
    mantida. A Piper nunca repete o som, e um som novo obrigaria a refazer o vídeo da boca.
    """
    chaves: dict[int, str] = {}
    guardadas: dict[int, dict] = {}
    if reaproveitar:
        for i, pedido in enumerate(pedidos):
            chaves[i] = _chave_da_fala(pedido)
            pronta = _fala_guardada(Path(pedido["destino"]), chaves[i])
            if pronta:
                guardadas[i] = pronta

    criados: dict[int, tuple[str, Path, Path]] = {}
    for i, pedido in enumerate(pedidos):
        if i in guardadas:
            continue
        motor, _, nome = normalizar_id(pedido.get("voz", "")).partition(":")
        if motor != "qwen":
            continue
        texto = _conferir(pedido["texto"], pedido.get("tom", 0.0), pedido.get("ritmo", 1.0))
        _ficha_da_voz(nome)
        destino = Path(pedido["destino"])
        destino.parent.mkdir(parents=True, exist_ok=True)
        criados[i] = (texto, destino, destino.with_name(f"{destino.stem}_cru.wav"))
    if criados:
        itens = []
        for i, (texto, _destino, cru) in criados.items():
            ident = normalizar_id(pedidos[i]["voz"])
            ficha = _ficha_da_voz(ident.partition(":")[2])
            semente = int(hashlib.sha256(f"{ident}|{texto}".encode()).hexdigest()[:8], 16)
            itens.append({
                "texto": texto, "saida": str(cru), "referencia": str(referencia(ident)),
                "texto_da_referencia": ficha["texto"], "semente": semente,
            })
        _rodar_qwen("falar", itens, avisar)

    saida = []
    for i, pedido in enumerate(pedidos):
        if i in guardadas:
            saida.append(guardadas[i])
            continue
        if i in criados:
            texto, destino, cru = criados[i]
            _acabar_qwen(cru, destino, pedido.get("tom", 0.0), pedido.get("ritmo", 1.0))
            cru.unlink(missing_ok=True)
            pronta = _medir(destino, texto, None)
        else:
            pronta = sintetizar(
                pedido["texto"], pedido["destino"], voz=pedido.get("voz", ""),
                tom=pedido.get("tom", 0.0), ritmo=pedido.get("ritmo", 1.0),
            )
        if reaproveitar:
            Path(pedido["destino"]).with_suffix(".json").write_text(json.dumps(
                {"chave": chaves[i], "duracao": pronta["duracao"], "palavras": pronta["palavras"]},
                ensure_ascii=False,
            ), encoding="utf-8")
        saida.append(pronta)
    return saida


def amostra(voz: str, destino: Path, texto: str, tom: float = 0.0, ritmo: float = 1.0) -> Path:
    """Para ouvir antes. Uma voz criada sem texto próprio toca a referência, sem usar a placa."""
    ident = normalizar_id(voz)
    destino = Path(destino)
    if ident.startswith("qwen:") and not texto:
        destino.parent.mkdir(parents=True, exist_ok=True)
        if tom or ritmo != 1.0:
            _acabar_qwen(referencia(ident), destino, tom, ritmo)
        else:
            shutil.copyfile(referencia(ident), destino)
        return destino
    sintetizar(
        texto or "Oi! Essa é a minha voz.", destino, voz=ident, tom=tom, ritmo=ritmo,
    )
    return destino


def sintetizar(
    texto: str, destino: Path, voz: str = "", tom: float = 0.0, ritmo: float = 1.0,
) -> dict:
    """WAV da fala na voz do personagem, com a duração e o tempo de cada palavra."""
    ident = normalizar_id(voz)
    motor, _, nome = ident.partition(":")
    if motor == "qwen":
        return sintetizar_lote(
            [{"texto": texto, "destino": destino, "voz": ident, "tom": tom, "ritmo": ritmo}]
        )[0]
    limpo = _conferir(texto, tom, ritmo)
    destino = Path(destino)
    destino.parent.mkdir(parents=True, exist_ok=True)
    cru = destino.with_name(f"{destino.stem}_cru.wav") if tom else destino

    palavras: Optional[list[dict]] = None
    if motor == "piper":
        palavras = pl.sintetizar(limpo, cru, voz=nome, ritmo=ritmo)["palavras"]
    elif motor == "kokoro":
        _kokoro(limpo, cru, nome, ritmo)
    else:
        raise VozError(f"Motor de voz desconhecido: {motor!r} (use qwen, piper ou kokoro).")

    if tom:
        _mudar_tom(cru, destino, tom)
        cru.unlink(missing_ok=True)
    return _medir(destino, limpo, palavras)
