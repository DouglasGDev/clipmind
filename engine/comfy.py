"""
Cliente do ComfyUI local: sobe o servidor quando preciso, roda um grafo e devolve o arquivo.

Só biblioteca padrão. O ComfyUI mora fora do repositório (`CLIPMIND_COMFYUI_DIR`, ou a
pasta `ComfyUI` ao lado dele) e tem o próprio ambiente Python, então este módulo não
importa torch: conversa por HTTP em 127.0.0.1.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Callable, Optional

RAIZ = Path(__file__).resolve().parents[1]
ENDERECO_PADRAO = "http://127.0.0.1:8188"
ESPERA_SUBIDA = 240.0
# Teto de uma geração. Com a placa dividida com outro programa, um plano de vídeo já passou de
# 1 h (2026-12-27); desistir aí joga fora o trabalho feito e derruba o episódio inteiro.
PRAZO_GERACAO = 4 * 3600.0
# Flags para Radeon no Windows: a memória pinada derruba a troca de modelos grandes
# com `HostBuffer.read_file_slice failed` (ComfyUI issue 14250).
FLAGS_PADRAO = ("--disable-auto-launch", "--disable-pinned-memory")
# Reserva mínima para a tela do Windows. Vale para os pesos dos modelos; no pico do cálculo o
# gerador ainda passa dela (medido em 2026-12-29: 16,2 de 17,1 GB em uso com 3 GB reservados).
FOLGA_MINIMA_GB = 3.0
# Traz o freio por temperatura (comfy_nos/nos) sem copiar nada para a pasta do ComfyUI.
NOS_DO_COMFY = Path(__file__).resolve().parent / "comfy_nos" / "caminhos.yaml"


_CANCELAR = threading.Event()


class ComfyError(RuntimeError):
    """Falha do gerador local, com a mensagem que o criador precisa ver."""


class Cancelado(ComfyError):
    """O criador mandou parar."""


def cancelar() -> None:
    """Interrompe o que está rodando na placa; `rearmar` libera o próximo trabalho."""
    _CANCELAR.set()
    try:
        _pedir("/interrupt", {}, timeout=10.0)
    except (urllib.error.URLError, OSError):
        pass


def rearmar() -> None:
    _CANCELAR.clear()


def conferir_cancelamento() -> None:
    if _CANCELAR.is_set():
        raise Cancelado("Geração cancelada.")


def pasta() -> Path:
    return Path(os.getenv("CLIPMIND_COMFYUI_DIR") or RAIZ.parent / "ComfyUI")


def endereco() -> str:
    return (os.getenv("CLIPMIND_COMFYUI_URL") or ENDERECO_PADRAO).rstrip("/")


def _python_do_comfy() -> Path:
    base = pasta() / ".venv"
    return base / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def _pedir(caminho: str, dados: Optional[dict] = None, timeout: float = 30.0) -> bytes:
    corpo = None if dados is None else json.dumps(dados).encode("utf-8")
    pedido = urllib.request.Request(
        endereco() + caminho, data=corpo, headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(pedido, timeout=timeout) as resposta:
        return resposta.read()


def tem_modelo(classe: str, campo: str, nome: str) -> bool:
    """O servidor no ar enxerga este arquivo de pesos?"""
    try:
        dados = json.loads(_pedir(f"/object_info/{classe}", timeout=30.0))
        opcoes = dados[classe]["input"]["required"][campo]
    except (urllib.error.URLError, OSError, ValueError, KeyError):
        return False
    # o ComfyUI descreve a lista de dois jeitos: [[nomes], {...}] ou ["COMBO", {"options"}]
    if opcoes and isinstance(opcoes[0], list):
        return nome in opcoes[0]
    return len(opcoes) > 1 and nome in opcoes[1].get("options", [])


def no_ar() -> bool:
    try:
        _pedir("/system_stats", timeout=3.0)
        return True
    except (urllib.error.URLError, OSError):
        return False


def _placa_ocupada_gb() -> float:
    """Memória de vídeo que os outros programas já usam (só Windows; 0 se não der para medir)."""
    if os.name != "nt":
        return 0.0
    consulta = (
        "(Get-Counter '\\GPU Adapter Memory(*)\\Dedicated Usage').CounterSamples | "
        "Measure-Object CookedValue -Maximum | ForEach-Object { [int64]$_.Maximum }"
    )
    try:
        saida = subprocess.run(
            ["powershell", "-NoProfile", "-Command", consulta], capture_output=True, text=True,
            timeout=60, creationflags=subprocess.CREATE_NO_WINDOW,
        ).stdout.strip()
        return int(saida) / 1e9
    except (OSError, ValueError, subprocess.SubprocessError):
        return 0.0


def reserva_de_vram(extras: list[str]) -> list[str]:
    """
    Guarda para o Windows o que ele já ocupa na placa.

    Sem isso o modelo transborda para a RAM: na RX 9060 XT com 6,8 GB em uso, decodificar um
    plano passou de 10 min; reservando 7 GB o plano inteiro saiu em 6 min (2026-12-25).

    A folga mínima vale mesmo com a placa vazia: a medida é só da subida, e a parte que desenha
    a tela cresce depois.
    """
    if "--reserve-vram" in extras:  # quem passou a opção sabe o que quer
        return []
    ocupada = _placa_ocupada_gb()
    return ["--reserve-vram", f"{min(max(ocupada + 0.5, FOLGA_MINIMA_GB), 8.0):.1f}"]


def folga_no_pico(extras: list[str]) -> list[str]:
    """Pede ao ComfyUI que mantenha 1 GB livre contando os outros programas, se ele souber."""
    try:
        opcoes = (pasta() / "comfy" / "cli_args.py").read_text(encoding="utf-8")
    except OSError:
        return []
    if "--vram-headroom" in extras or "--vram-headroom" not in opcoes:
        return []
    return ["--vram-headroom", "1.0"]


# o servidor que este processo subiu: só ele pode ser derrubado e reaberto
_SERVIDOR: Optional[subprocess.Popen] = None


def reiniciar(avisar: Callable[[str], None] = lambda _t: None) -> bool:
    """Fecha e reabre o gerador que o app subiu. False se o que está no ar não é dele."""
    global _SERVIDOR
    if _SERVIDOR is None:
        return False
    _SERVIDOR.terminate()
    try:
        _SERVIDOR.wait(timeout=30)
    except subprocess.TimeoutExpired:
        _SERVIDOR.kill()
        _SERVIDOR.wait(timeout=30)
    _SERVIDOR = None
    subir(avisar)
    return True


def _placa_travou(mensagem: str) -> bool:
    """Erro de que o servidor não se recupera sozinho: o driver caiu ou o processo morreu."""
    return any(t in mensagem for t in ("CUDA error", "hipError", "caiu no meio"))


def subir(avisar: Callable[[str], None] = lambda _t: None) -> None:
    """Deixa o servidor respondendo; se já houver um no endereço, usa o que está lá."""
    if no_ar():
        return
    python = _python_do_comfy()
    if not (pasta() / "main.py").is_file() or not python.is_file():
        raise ComfyError(
            f"Não achei o ComfyUI em {pasta()} (main.py e .venv). Instale-o ou aponte "
            "CLIPMIND_COMFYUI_DIR para a pasta certa."
        )
    porta = urllib.parse.urlparse(endereco()).port or 8188
    ambiente = dict(os.environ)
    # Sem esta variável o torch ROCm não usa a atenção fundida em gfx1200 e um passo de
    # vídeo pede dezenas de GB.
    ambiente.setdefault("TORCH_ROCM_AOTRITON_ENABLE_EXPERIMENTAL", "1")
    ambiente.setdefault("PYTHONUTF8", "1")
    # O banco do MIOpen guarda os kernels já ajustados; sem ele cada subida ajusta tudo de novo.
    ambiente.setdefault("MIOPEN_USER_DB_PATH", str(pasta() / ".miopen"))
    extras = os.getenv("CLIPMIND_COMFYUI_FLAGS", "").split()
    registro = pasta() / "clipmind-servidor.log"
    avisar(f"subindo o ComfyUI na porta {porta} (log em {registro})")
    opcoes: dict = {}
    if os.name == "nt":
        opcoes["creationflags"] = subprocess.CREATE_NO_WINDOW
    with registro.open("ab") as log:
        processo = subprocess.Popen(
            [str(python), "main.py", "--listen", "127.0.0.1", "--port", str(porta),
             *FLAGS_PADRAO, *reserva_de_vram(extras), *folga_no_pico(extras),
             "--extra-model-paths-config", str(NOS_DO_COMFY), *extras],
            cwd=str(pasta()), env=ambiente, stdout=log, stderr=subprocess.STDOUT, **opcoes,
        )
    limite = time.monotonic() + ESPERA_SUBIDA
    while time.monotonic() < limite:
        if processo.poll() is not None:
            raise ComfyError(
                f"O ComfyUI saiu ao subir (código {processo.returncode}). Veja {registro}."
            )
        if no_ar():
            global _SERVIDOR
            _SERVIDOR = processo
            return
        time.sleep(2.0)
    processo.terminate()
    raise ComfyError(f"O ComfyUI não respondeu em {ESPERA_SUBIDA:.0f}s. Veja {registro}.")


def enviar(arquivo: Path | str) -> str:
    """
    Copia uma imagem para a entrada do ComfyUI e devolve o nome que o grafo usa.

    O nome sai do conteúdo: a mesma imagem gera o mesmo grafo, e o cache reconhece.
    """
    origem = Path(arquivo)
    if not origem.is_file():
        raise ComfyError(f"Não achei a imagem {str(origem)!r}.")
    destino = pasta() / "input" / "clipmind"
    destino.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(origem.read_bytes()).hexdigest()[:20]
    nome = f"{digest}{origem.suffix.lower()}"
    shutil.copyfile(origem, destino / nome)
    return f"clipmind/{nome}"


def liberar() -> None:
    """Descarrega os modelos da placa; o render do Remotion vem depois e precisa dela."""
    try:
        _pedir("/free", {"unload_models": True, "free_memory": True}, timeout=30.0)
    except (urllib.error.URLError, OSError):
        pass


def _erro_do_historico(estado: dict) -> str:
    for tipo, detalhe in estado.get("messages", []):
        if tipo == "execution_error":
            return f"{detalhe.get('node_type')}: {str(detalhe.get('exception_message'))[:400]}"
    return "erro sem detalhe no histórico"


def executar(grafo: dict, timeout: float = PRAZO_GERACAO) -> dict:
    """Roda um grafo no formato de API e devolve as saídas de cada nó, sem baixar nada."""
    conferir_cancelamento()
    try:
        resposta = json.loads(_pedir("/prompt", {"prompt": grafo, "client_id": uuid.uuid4().hex}))
    except urllib.error.HTTPError as e:
        raise ComfyError(
            f"O ComfyUI recusou o grafo: {e.read().decode('utf-8', 'replace')[:600]}"
        ) from None
    except (urllib.error.URLError, OSError) as e:
        raise ComfyError(f"Sem resposta do ComfyUI em {endereco()}: {e}") from None
    ident = resposta["prompt_id"]
    limite = time.monotonic() + timeout
    while time.monotonic() < limite:
        time.sleep(2.0)
        conferir_cancelamento()
        try:
            historico = json.loads(_pedir(f"/history/{ident}"))
        except (urllib.error.URLError, OSError):
            if not no_ar():
                raise ComfyError(
                    "O ComfyUI caiu no meio da geração (em geral falta de memória). "
                    f"Veja {pasta() / 'clipmind-servidor.log'}."
                ) from None
            continue
        if ident not in historico:
            continue
        item = historico[ident]
        estado = item.get("status", {})
        if estado.get("status_str") == "error":
            raise ComfyError(f"A geração falhou — {_erro_do_historico(estado)}")
        return item.get("outputs", {})
    try:
        _pedir("/interrupt", {}, timeout=10.0)  # sem isto o servidor segue ocupando a placa
    except (urllib.error.URLError, OSError):
        pass
    raise ComfyError(
        f"A geração passou de {timeout / 60:.0f} min e foi abandonada. Veja se outro programa "
        "está usando a placa de vídeo e produza de novo: o que já ficou pronto é aproveitado."
    )


def rodar(
    grafo: dict,
    destino: Path | str,
    timeout: float = PRAZO_GERACAO,
    cache: Optional[Path] = None,
) -> Path:
    """
    Executa um grafo e baixa o primeiro arquivo salvo para `destino`.

    Com `cache`, um grafo idêntico (mesmo pedido, semente, tamanho e imagem) já gerado é
    copiado em vez de refeito: um run interrompido retoma de onde parou.
    """
    alvo = Path(destino)
    guardado = None
    if cache is not None:
        chave = hashlib.sha256(json.dumps(grafo, sort_keys=True).encode("utf-8")).hexdigest()
        guardado = Path(cache) / f"{chave[:32]}{alvo.suffix.lower()}"
        if guardado.is_file():
            alvo.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(guardado, alvo)
            return alvo
    try:
        saidas = executar(grafo, timeout)
    except Cancelado:
        raise
    except ComfyError as e:
        # a placa trava de vez em quando no meio de um vídeo longo: reabre e tenta uma vez
        if not _placa_travou(str(e)) or not reiniciar():
            raise
        saidas = executar(grafo, timeout)
    for saida in saidas.values():
        for chave in ("videos", "images", "gifs", "audio"):
            for arquivo in saida.get(chave, []):
                consulta = urllib.parse.urlencode(
                    {k: arquivo.get(k, "") for k in ("filename", "subfolder", "type")}
                )
                alvo.parent.mkdir(parents=True, exist_ok=True)
                alvo.write_bytes(_pedir(f"/view?{consulta}", timeout=300.0))
                if guardado is not None:
                    guardado.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(alvo, guardado)
                return alvo
    raise ComfyError("A geração terminou sem salvar nenhum arquivo.")
