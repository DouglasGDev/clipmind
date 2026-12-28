"""
Instala o que o ClipMind precisa para rodar neste computador.

    python -m engine.instalar                 # detecta a máquina, mostra o plano e instala
    python -m engine.instalar --diagnostico   # só confere o que falta
    python -m engine.instalar --perfil leve --simular

O perfil sai da memória da placa de vídeo e da RAM. Cada arquivo é conferido por tamanho
e SHA-256, e um download interrompido continua de onde parou. Só a biblioteca padrão:
este módulo precisa rodar antes de qualquer dependência.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

RAIZ = Path(__file__).resolve().parent.parent
MANIFESTO = Path(__file__).with_name("modelos.json")
COMFYUI_REPO = "https://github.com/Comfy-Org/ComfyUI.git"
COMFYUI_VERSAO = "v0.50.0"  # a versão com que os grafos foram testados
TORCH_AMD = "https://stable.repo.amd.com/rocm/whl-next/"
TORCH_NVIDIA = "https://download.pytorch.org/whl/cu130"
PYPI = "https://pypi.org/simple"


@dataclass(frozen=True)
class Perfil:
    nome: str
    vram: float  # GB de placa de vídeo, no mínimo
    ram: float
    grupos: tuple[str, ...]
    entrega: str


# do mais completo ao mais simples: vale o primeiro que a máquina atende
PERFIS = (
    Perfil("completo", 15.5, 31.0, ("imagem", "texto", "vae-21", "movimento", "fala", "som", "vozes", "voz-natural"),
           "vídeo animado, boca acompanhando a fala, som do lugar e vozes"),
    Perfil("leve", 7.5, 15.0, ("imagem", "texto", "movimento-leve", "som", "vozes", "voz-natural"),
           "vídeo animado sem sincronia labial, som do lugar e vozes"),
    Perfil("parado", 5.5, 15.0, ("imagem", "vozes"),
           "quadros parados com movimento de câmera e vozes"),
    Perfil("editor", 0.0, 0.0, ("vozes",),
           "editor, cortes, legendas e vozes; sem gerar vídeo de série nesta máquina"),
)

PASTA_DO_GRUPO_VOZES = RAIZ / "models" / "piper"

LICENCAS = """Os modelos têm licenças próprias, que valem para os vídeos que você publicar:
  - FLUX.2 klein 4B   https://huggingface.co/black-forest-labs/FLUX.2-klein-4b-fp8
  - Wan 2.2 e Wan 2.1 https://huggingface.co/Comfy-Org/Wan_2.2_ComfyUI_Repackaged
  - InfiniteTalk      https://huggingface.co/Comfy-Org/Wan_2.1_ComfyUI_repackaged
  - Stable Audio 3    https://huggingface.co/Comfy-Org/stable-audio-3  (Stability AI Community
                      License: grátis para quem fatura menos de US$ 1 milhão por ano)
  - Vozes Piper       https://huggingface.co/rhasspy/piper-voices
  - Voz Helena        https://huggingface.co/brunodbarros/piper-tts-pt_BR-helena-medium
  - Chatterbox pt-BR  https://huggingface.co/ResembleAI/Chatterbox-Multilingual-pt-br  (MIT;
                      o áudio leva uma marca inaudível que o identifica como feito por IA)"""


# --------------------------------------------------------------------- máquina

@dataclass
class Placa:
    nome: str
    vram: float  # GB
    fabricante: str  # "amd", "nvidia" ou ""


def _fabricante(nome: str) -> str:
    baixo = nome.lower()
    if "nvidia" in baixo or "geforce" in baixo or "quadro" in baixo or "rtx" in baixo:
        return "nvidia"
    if "amd" in baixo or "radeon" in baixo:
        return "amd"
    return ""


def _placas_nvidia() -> list[Placa]:
    try:
        saida = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=30, check=True,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    placas = []
    for linha in saida.splitlines():
        nome, _, mib = linha.partition(",")
        if mib.strip().isdigit():
            placas.append(Placa(nome.strip(), int(mib) / 1024, "nvidia"))
    return placas


def _placas_windows() -> list[Placa]:
    import winreg

    base = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
    placas = []
    for i in range(16):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, rf"{base}\{i:04d}") as chave:
                nome = winreg.QueryValueEx(chave, "DriverDesc")[0]
                # o valor de 32 bits para em 4 GB; o de 64 é o que vale
                memoria = winreg.QueryValueEx(chave, "HardwareInformation.qwMemorySize")[0]
        except OSError:
            continue
        placas.append(Placa(nome, int(memoria) / 1024**3, _fabricante(nome)))
    return placas


def _placas_linux() -> list[Placa]:
    placas = []
    for placa in Path("/sys/class/drm").glob("card[0-9]/device"):
        try:
            bytes_ = int((placa / "mem_info_vram_total").read_text())
        except (OSError, ValueError):
            continue  # só o driver da AMD publica este arquivo
        placas.append(Placa("AMD Radeon", bytes_ / 1024**3, "amd"))
    return placas


def melhor_placa() -> Optional[Placa]:
    placas = _placas_nvidia()
    placas += _placas_windows() if os.name == "nt" else _placas_linux()
    uteis = [p for p in placas if p.fabricante]
    return max(uteis, key=lambda p: p.vram) if uteis else None


def ram_total() -> float:
    if os.name == "nt":
        import ctypes

        class Memoria(ctypes.Structure):
            _fields_ = [("tamanho", ctypes.c_ulong), ("carga", ctypes.c_ulong),
                        ("total", ctypes.c_ulonglong), *((f"x{i}", ctypes.c_ulonglong) for i in range(6))]

        estado = Memoria()
        estado.tamanho = ctypes.sizeof(estado)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(estado))
        return estado.total / 1024**3
    return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1024**3


def escolher_perfil(vram: float, ram: float) -> Perfil:
    return next(p for p in PERFIS if vram >= p.vram and ram >= p.ram)


def extra_amd(nome: str) -> str:
    """O pacote do torch para a placa: cada família da AMD tem o seu."""
    baixo = nome.lower()
    for modelos, arquitetura in (
        (("9070",), "gfx1201"), (("9060",), "gfx1200"), (("7900",), "gfx1100"),
        (("7800", "7700"), "gfx1101"), (("7600",), "gfx1102"),
    ):
        if any(m in baixo for m in modelos):
            return f"device-{arquitetura}"
    return "device-all"


# -------------------------------------------------------------------- arquivos

def arquivos(perfil: Perfil) -> list[dict]:
    todos = json.loads(MANIFESTO.read_text(encoding="utf-8"))
    return [a for a in todos if a["grupo"] in perfil.grupos]


def destino_de(arquivo: dict, pasta_modelos: Path) -> Path:
    nome = arquivo["caminho"].rsplit("/", 1)[-1]
    if arquivo["pasta"] == "piper":
        return PASTA_DO_GRUPO_VOZES / nome
    if arquivo["pasta"] == "chatterbox-ptbr":
        # a voz natural é procurada sempre dentro do gerador (engine/vozes.py)
        return pasta_comfyui() / "models" / "chatterbox-ptbr" / nome
    return pasta_modelos / arquivo["pasta"] / nome


def pastas_de_modelos(pasta: Path, escolhida: Path) -> list[Path]:
    """Onde o ComfyUI já procura modelos: a escolhida, a dele e as do `extra_model_paths.yaml`."""
    pastas = [escolhida, pasta / "models"]
    arquivo = pasta / "extra_model_paths.yaml"
    if arquivo.is_file():
        for linha in arquivo.read_text(encoding="utf-8").splitlines():
            chave, _, valor = linha.strip().partition(":")
            if chave == "base_path" and valor.strip():
                base = Path(valor.strip().strip("\"'"))
                pastas.append(base if base.is_absolute() else pasta / base)
    return list(dict.fromkeys(pastas))


def presente(arquivo: dict, *pastas: Path) -> bool:
    for pasta in pastas:
        destino = destino_de(arquivo, pasta)
        if destino.is_file() and destino.stat().st_size == arquivo["bytes"]:
            return True
    return False


def _sha256(caminho: Path) -> str:
    h = hashlib.sha256()
    with caminho.open("rb") as f:
        for bloco in iter(lambda: f.read(1 << 22), b""):
            h.update(bloco)
    return h.hexdigest()


def baixar(arquivo: dict, destino: Path, abrir=urllib.request.urlopen, espera: float = 5.0) -> None:
    """Baixa com retomada e confere; o arquivo só ganha o nome final depois de conferido."""
    url = f"https://huggingface.co/{arquivo['repo']}/resolve/main/{arquivo['caminho']}"
    total = arquivo["bytes"]
    parcial = destino.with_name(destino.name + ".parcial")
    destino.parent.mkdir(parents=True, exist_ok=True)
    marco = -1
    for tentativa in range(1, 11):
        feito = parcial.stat().st_size if parcial.is_file() else 0
        if feito >= total:
            break
        pedido = urllib.request.Request(url, headers={"Range": f"bytes={feito}-"} if feito else {})
        try:
            with abrir(pedido, timeout=60) as resposta:
                continua = feito and getattr(resposta, "status", 200) == 206
                if not continua:
                    feito = 0
                with parcial.open("ab" if continua else "wb") as saida:
                    while bloco := resposta.read(1 << 20):
                        saida.write(bloco)
                        feito += len(bloco)
                        if int(feito * 20 / total) > marco:
                            marco = int(feito * 20 / total)
                            print(f"    {destino.name}: {marco * 5}%", flush=True)
        except OSError as erro:
            print(f"    conexão caiu ({erro}); tentativa {tentativa} de 10", flush=True)
            time.sleep(espera)
    feito = parcial.stat().st_size if parcial.is_file() else 0
    if feito != total:
        raise SystemExit(
            f"Não terminei de baixar {destino.name} ({feito} de {total} bytes). "
            "Rode o instalador de novo: ele continua de onde parou."
        )
    if arquivo["sha256"] and _sha256(parcial) != arquivo["sha256"]:
        parcial.unlink()
        raise SystemExit(f"{destino.name} chegou corrompido e foi apagado. Rode o instalador de novo.")
    os.replace(parcial, destino)


# ------------------------------------------------------------------ instalação

def pasta_comfyui() -> Path:
    return Path(os.getenv("CLIPMIND_COMFYUI_DIR") or RAIZ.parent / "ComfyUI")


def _python_de(venv: Path) -> Path:
    return venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def _rodar(*comando: str, onde: Optional[Path] = None) -> None:
    print("  >", " ".join(comando), flush=True)
    subprocess.run(list(comando), cwd=str(onde) if onde else None, check=True)


FERRAMENTAS = (
    ("git", "winget install Git.Git"),
    ("node", "winget install OpenJS.NodeJS.LTS"),
    ("npm", "winget install OpenJS.NodeJS.LTS"),
    ("ffmpeg", "winget install Gyan.FFmpeg"),
    ("ffprobe", "winget install Gyan.FFmpeg"),
)


def ferramentas_faltando() -> list[tuple[str, str]]:
    return [(nome, como) for nome, como in FERRAMENTAS if not shutil.which(nome)]


def instalar_gerador(placa: Placa, pasta: Path) -> None:
    """ComfyUI num ambiente próprio, com o torch da fabricante da placa."""
    if not (pasta / "main.py").is_file():
        _rodar("git", "clone", "--depth", "1", "--branch", COMFYUI_VERSAO, COMFYUI_REPO, str(pasta))
    venv = pasta / ".venv"
    if not _python_de(venv).is_file():
        _rodar(sys.executable, "-m", "venv", str(venv))
    pip = [str(_python_de(venv)), "-m", "pip", "install"]
    if placa.fabricante == "amd":
        extra = extra_amd(placa.nome)
        _rodar(*pip, "--index-url", TORCH_AMD, "--extra-index-url", PYPI,
               f"torch[{extra}]==2.14.0+rocm10.1.0", f"torchvision[{extra}]==0.29.0a0+rocm10.1.0")
    else:
        _rodar(*pip, "--index-url", TORCH_NVIDIA, "--extra-index-url", PYPI,
               "torch==2.14.0", "torchvision")
    _rodar(*pip, "-r", str(pasta / "requirements.txt"))


# o pacote da voz pede versões antigas de torch e numpy: entra sem puxar dependências, e
# as que ele usa de verdade vêm na segunda linha
VOZ_SEM_DEPENDENCIAS = ("chatterbox-tts==0.1.7", "s3tokenizer", "torchaudio")
VOZ_DEPENDENCIAS = (
    "conformer==0.3.2", "diffusers==0.29.0", "librosa==0.11.0", "transformers==5.2.0",
    "resemble-perth", "pyloudnorm", "omegaconf", "soundfile", "onnx", "setuptools<81",
)


def instalar_voz_natural(pasta: Path) -> None:
    """Ambiente da voz pt-BR: o mesmo torch da placa que o gerador, com pacotes próprios."""
    venv = pasta / ".venv-chatterbox"
    if not _python_de(venv).is_file():
        _rodar(sys.executable, "-m", "venv", str(venv))
    do_gerador = subprocess.run(
        [str(_python_de(pasta / ".venv")), "-c",
         "import sysconfig; print(sysconfig.get_paths()['purelib'])"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    proprios = subprocess.run(
        [str(_python_de(venv)), "-c",
         "import sysconfig; print(sysconfig.get_paths()['purelib'])"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    (Path(proprios) / "_comfy.pth").write_text(do_gerador + "\n", encoding="utf-8")
    pip = [str(_python_de(venv)), "-m", "pip", "install"]
    _rodar(*pip, "--no-deps", *VOZ_SEM_DEPENDENCIAS)
    _rodar(*pip, *VOZ_DEPENDENCIAS)


def apontar_modelos(pasta: Path, pasta_modelos: Path) -> None:
    """Diz ao ComfyUI onde ficam os modelos quando eles moram fora dele."""
    if pasta_modelos.resolve() == (pasta / "models").resolve():
        return
    arquivo = pasta / "extra_model_paths.yaml"
    atual = arquivo.read_text(encoding="utf-8") if arquivo.is_file() else ""
    if pasta_modelos.as_posix() in atual:
        return
    pastas = ("diffusion_models", "loras", "vae", "audio_encoders", "checkpoints", "text_encoders",
              "model_patches", "clip_vision")
    bloco = [f"clipmind_modelos:", f"    base_path: {pasta_modelos.as_posix()}/",
             *(f"    {p}: {p}/" for p in pastas)]
    arquivo.write_text(atual + "\n".join(bloco) + "\n", encoding="utf-8")


def diagnostico(perfil: Perfil, pasta_modelos: Path) -> list[tuple[str, bool, str]]:
    """O que esta máquina já tem, item a item: (nome, está pronto, como resolver)."""
    faltam = dict(ferramentas_faltando())
    itens = [(nome, nome not in faltam, faltam.get(nome, "")) for nome in ("git", "node", "ffmpeg")]
    if "imagem" in perfil.grupos:
        pasta = pasta_comfyui()
        pronto = (pasta / "main.py").is_file() and _python_de(pasta / ".venv").is_file()
        itens.append(("gerador (ComfyUI)", pronto, "python -m engine.instalar"))
    if "voz-natural" in perfil.grupos:
        pronto = _python_de(pasta_comfyui() / ".venv-chatterbox").is_file()
        itens.append(("voz natural (ambiente)", pronto, "python -m engine.instalar"))
    pastas = pastas_de_modelos(pasta_comfyui(), pasta_modelos)
    faltando = [a for a in arquivos(perfil) if not presente(a, *pastas)]
    gigas = sum(a["bytes"] for a in faltando) / 1e9
    itens.append((
        f"modelos ({len(faltando)} arquivo(s), {gigas:.1f} GB faltando)" if faltando else "modelos",
        not faltando, "python -m engine.instalar",
    ))
    return itens


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Instala o ClipMind neste computador.")
    parser.add_argument("--perfil", choices=[p.nome for p in PERFIS], help="força um perfil")
    parser.add_argument("--modelos", help="pasta dos modelos (padrão: a do ComfyUI)")
    parser.add_argument("--diagnostico", action="store_true", help="só confere o que falta")
    parser.add_argument("--simular", action="store_true", help="mostra o plano sem instalar")
    parser.add_argument("--sim", action="store_true", help="não pergunta antes de baixar")
    args = parser.parse_args(argv)

    placa = melhor_placa()
    ram = ram_total()
    vram = placa.vram if placa else 0.0
    perfil = next(p for p in PERFIS if p.nome == args.perfil) if args.perfil else escolher_perfil(vram, ram)
    pasta = pasta_comfyui()
    pasta_modelos = Path(args.modelos) if args.modelos else pasta / "models"

    print(f"Placa de vídeo: {f'{placa.nome}, {vram:.0f} GB' if placa else 'nenhuma AMD ou NVIDIA'}")
    print(f"Memória RAM: {ram:.0f} GB")
    print(f"Perfil: {perfil.nome} — {perfil.entrega}")

    if args.diagnostico:
        itens = diagnostico(perfil, pasta_modelos)
        for nome, pronto, como in itens:
            print(f"  [{'ok' if pronto else 'FALTA'}] {nome}" + ("" if pronto else f"  ->  {como}"))
        return 0 if all(pronto for _n, pronto, _c in itens) else 1

    pastas = pastas_de_modelos(pasta, pasta_modelos)
    faltando = [a for a in arquivos(perfil) if not presente(a, *pastas)]
    gigas = sum(a["bytes"] for a in faltando) / 1e9
    print(f"Para baixar: {len(faltando)} arquivo(s), {gigas:.1f} GB, em {pasta_modelos}")
    print(LICENCAS)

    faltam = ferramentas_faltando()
    if faltam:
        print("\nInstale antes, depois abra um terminal novo e rode de novo:")
        for comando in dict.fromkeys(como for _nome, como in faltam):
            print("  ", comando)
        if not args.simular:
            return 1
    if not (3, 10) <= sys.version_info[:2] <= (3, 12):
        print("Use o Python 3.10, 3.11 ou 3.12.")
        return 1
    if args.simular:
        for a in faltando:
            print(f"  {a['bytes'] / 1e9:6.2f} GB  {destino_de(a, pasta_modelos)}")
        return 0

    alvo = pasta_modelos
    while not alvo.exists():
        alvo = alvo.parent
    livre = shutil.disk_usage(alvo).free / 1e9
    if livre < gigas + 15:
        print(f"Há {livre:.0f} GB livres e preciso de uns {gigas + 15:.0f} GB. "
              "Libere espaço ou use --modelos apontando para outro disco.")
        return 1
    if not args.sim and input("\nContinuar, aceitando as licenças acima? [s/N] ").strip().lower() != "s":
        return 1

    _rodar(sys.executable, "-m", "pip", "install", "-r", str(RAIZ / "requirements.txt"))
    _rodar(shutil.which("npm") or "npm", "ci", onde=RAIZ)
    if placa and "imagem" in perfil.grupos:
        instalar_gerador(placa, pasta)
        apontar_modelos(pasta, pasta_modelos)
        if "voz-natural" in perfil.grupos:
            instalar_voz_natural(pasta)
    for i, a in enumerate(faltando, 1):
        destino = destino_de(a, pasta_modelos)
        print(f"[{i}/{len(faltando)}] {destino.name} ({a['bytes'] / 1e9:.2f} GB)", flush=True)
        baixar(a, destino)

    print("\nPronto. Para abrir:  python -m uvicorn engine.server:app --host 127.0.0.1 --port 8765")
    return 0


if __name__ == "__main__":
    sys.exit(main())
