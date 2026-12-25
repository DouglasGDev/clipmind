"""
Vídeo gerado por IA, um filme por vez e em fases.

1. **Ficha** de cada personagem e imagem de cada cenário (FLUX.2 klein), desenhadas uma
   vez — numa série elas ficam salvas e voltam em todo episódio.
2. **Quadro** de cada plano, com fichas e cenário como imagens de referência: é o que
   mantém o mesmo personagem de uma cena para a outra.
3. **Movimento**: cada quadro vira um clipe no Wan 2.2 TI2V 5B (LoRA Turbo, 4 passos).
4. **Acabamento**: 1080×1920 (ou 1920×1080), 24 fps, na duração exata da fala, com o
   movimento de câmera da decupagem.

No diálogo, o plano vem da `decupagem` (geral, médio, por cima do ombro, close, reação) e,
onde a boca de quem fala aparece grande, o movimento sai do Wan 2.2 S2V, que ouve o áudio.

As fases não se misturam para a placa trocar de modelo uma vez só. Uma fala maior que um
clipe vira dois ou mais **planos** com enquadramentos diferentes — um corte de verdade,
nunca o mesmo clipe tocado de ida e volta.
"""
from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass, field
from math import ceil
from pathlib import Path
from typing import Callable, Optional
from zlib import crc32

from engine import comfy
from engine import comfy_grafos as grafos
from engine import decupagem

# `geracao` é o tamanho nativo do Wan 5B; `saida` é o quadro entregue.
FORMATOS = {
    "vertical": {
        "geracao": (704, 1280), "saida": (1080, 1920), "composicao": "Vertical composition",
    },
    "horizontal": {
        "geracao": (1280, 704), "saida": (1920, 1080), "composicao": "Wide horizontal composition",
    },
}
LARGURA_FICHA, ALTURA_FICHA = 768, 1024
FPS = grafos.FPS_VIDEO
QUADROS_MIN = 49  # 2 s: abaixo disso o movimento não tem tempo de acontecer
# Até aqui a fala cabe num clipe só, desacelerando no máximo 15%.
ESTICAR_MAX = 1.15
PLANO_MAX = grafos.QUADROS_MAX / FPS * ESTICAR_MAX
MAX_PERSONAGENS = 3
ESTILO_PADRAO = (
    "3D animated feature film style, soft cinematic lighting, rich colors, clean sharp detail"
)
ENQUADRAMENTOS = (
    "",
    "Close-up shot on the face and hands, shallow depth of field.",
    "Wide shot showing the whole place, the subject smaller in frame.",
)
NEGATIVO = "static, frozen, blurry, distorted, extra limbs, text, subtitles, watermark"
# Sincronia labial: o S2V gera menor que o quadro e o acabamento amplia
GERACAO_FALA = {"vertical": (480, 864), "horizontal": (864, 480)}
# Movimento de câmera feito no acabamento: determinístico, sem inventar nada na cena
APROXIMACAO = 0.07


@dataclass
class Plano:
    cena: int
    segundos: float
    pedido_quadro: str
    pedido_movimento: str
    personagens: list = field(default_factory=list)
    cenario: str = ""
    chave: str = ""  # planos com a mesma chave partem do mesmo quadro
    tipo: str = ""  # plano da decupagem (só no diálogo)
    camera: str = ""  # "aproxima", "afasta" ou "desliza", aplicado no acabamento
    boca: bool = False  # a boca de quem fala está grande no quadro: sincronizar com a voz
    anima: bool = True  # falso: lugar vazio, o quadro parado ganha só o movimento de câmera
    orador: str = ""
    inicio: float = 0.0  # onde o plano começa dentro da cena, em segundos
    silencioso: bool = False  # plano sem fala, criado para o vídeo chegar no tempo pedido


def medidas(formato: str = "") -> dict:
    nome = str(formato or "vertical")
    if nome not in FORMATOS:
        raise comfy.ComfyError(f"Formato {nome!r} não existe; use {' ou '.join(FORMATOS)}.")
    return FORMATOS[nome]


def dividir_em_planos(segundos: float) -> list[float]:
    """A fala repartida em planos que um clipe consegue cobrir sem repetir."""
    quantos = max(1, ceil(segundos / PLANO_MAX - 1e-6))
    return [segundos / quantos] * quantos


def quadros_para(segundos: float) -> int:
    """Quadros a gerar: múltiplo de 4 mais 1 (exigência do VAE do Wan), dentro da janela."""
    quadros = max(QUADROS_MIN, ceil(segundos * FPS - 1e-6))
    quadros = (quadros - 1 + 3) // 4 * 4 + 1
    return min(quadros, grafos.QUADROS_MAX)


def fala_disponivel() -> bool:
    """Os pesos da sincronia labial estão ao alcance do ComfyUI?"""
    return comfy.tem_modelo("UNETLoader", "unet_name", grafos.FALA_MODELO) and comfy.tem_modelo(
        "AudioEncoderLoader", "audio_encoder_name", grafos.FALA_OUVIDO
    )


def quadros_de_fala(segundos: float) -> int:
    """Quadros do S2V a 16 fps (4n+1) que cobrem o plano: a fala nunca é esticada."""
    quadros = max(QUADROS_MIN, ceil(segundos * grafos.FALA_FPS - 1e-6))
    return (quadros - 1 + 3) // 4 * 4 + 1


def audio_do_plano(falas: list[dict], inicio: float, segundos: float, destino: Path) -> Path:
    """O som que o plano mostra, a partir de `inicio` na cena, com silêncio onde não há voz."""
    entradas, filtros = [], []
    for fala in falas:
        ini, fim = fala["inicio"], fala["inicio"] + fala["duracao"]
        if fim <= inicio + 1e-3 or ini >= inicio + segundos - 1e-3:
            continue
        n = len(entradas) // 2
        entradas += ["-i", str(fala["audio"])]
        filtros.append(
            f"[{n}:a]atrim=start={max(0.0, inicio - ini):.3f},asetpts=PTS-STARTPTS,"
            f"adelay={max(0, round((ini - inicio) * 1000))}:all=1[a{n}]"
        )
    if not entradas:
        entradas = ["-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono"]
        filtros = ["[0:a]anull[a0]"]
    vozes = "".join(f"[a{i}]" for i in range(len(filtros)))
    filtros.append(
        f"{vozes}amix=inputs={len(filtros)}:normalize=0,apad,atrim=duration={segundos:.4f}[som]"
    )
    destino.parent.mkdir(parents=True, exist_ok=True)
    resultado = subprocess.run(
        ["ffmpeg", "-y", "-v", "error", *entradas, "-filter_complex", ";".join(filtros),
         "-map", "[som]", "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", str(destino)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if resultado.returncode != 0:
        raise comfy.ComfyError(f"Não consegui cortar o áudio de {destino.name}.")
    return destino


def _frase(texto: str) -> str:
    limpo = " ".join(str(texto or "").split()).rstrip(" .")
    return f"{limpo}." if limpo else ""


def _trechos(cena: dict, duracao: float) -> list[tuple[float, str]]:
    """
    Os planos de uma cena como (segundos, quem fala).

    Sem `trechos` a cena é repartida em partes iguais. Com eles (diálogo de uma série), cada
    trecho já vem cortado nas falas e o enquadramento acompanha quem está falando.
    """
    trechos = cena.get("trechos")
    if not trechos:
        return [(segundos, "") for segundos in dividir_em_planos(duracao)]
    saida = []
    for segundos, orador in trechos:
        saida += [(parte, orador) for parte in dividir_em_planos(segundos)]
    return saida


def _lugar(imagem: int, cenario: str, cenarios: dict) -> str:
    if not cenario:
        return ""
    return (
        f"The place from image {imagem} ({cenarios[cenario]}), the same room, furniture "
        "and colors."
    )


def _planos_de_dialogo(
    numero: int, cena: dict, estado: "decupagem.Estado", nomes: list, cenario: str,
    cenarios: dict, composicao: str, estilo: str,
) -> list[Plano]:
    """Um plano por trecho de fala, escolhido pela decupagem de novela."""
    lugar = cenario or (next(iter(cenarios)) if len(cenarios) == 1 else "")
    textos = cena.get("textos") or []
    respiros = cena.get("respiros") or []  # o plano sem fala de cada trecho, ou None
    planos, inicio = [], 0.0
    for posicao, (total, orador) in enumerate(cena["trechos"]):
        orador = orador if orador in estado.elenco else ""
        presentes = list(dict.fromkeys(([orador] if orador else []) + nomes))[:MAX_PERSONAGENS]
        texto = textos[posicao] if posicao < len(textos) else ""
        silencio = respiros[posicao] if posicao < len(respiros) else None
        for parte, segundos in enumerate(dividir_em_planos(total)):
            t = decupagem.respiro(
                estado, silencio, nomes[:MAX_PERSONAGENS], lugar, indice=len(planos) + numero,
                base=cena.get("poses"),
            ) if silencio else decupagem.tomada(
                estado, orador, presentes, texto, lugar, continuacao=parte > 0,
                visual=_frase(cena.get("visual") or ""),
                acao=_frase(cena.get("acao") or ""),
                poses=cena.get("poses"), abre_cena=posicao == 0 and parte == 0,
                parado=bool(cena.get("parado")),
            )
            onde = _lugar(len(t.visiveis) + 1, lugar, cenarios)
            planos.append(Plano(
                cena=numero,
                segundos=segundos,
                pedido_quadro=" ".join(filter(None, [
                    t.pedido_quadro, onde, f"{composicao}, {estilo}. No text.",
                ])),
                pedido_movimento=f"{t.pedido_movimento} Smooth natural motion, {estilo}.",
                personagens=t.visiveis,
                cenario=lugar,
                # mesma câmera, mesmo personagem, mesmo lugar: o mesmo quadro volta, como
                # numa novela gravada em estúdio
                chave=f"{t.tipo}|{'+'.join(t.visiveis)}|{lugar}",
                tipo=t.tipo,
                camera=t.camera,
                boca=t.boca,
                anima=t.anima,
                orador=orador,
                inicio=inicio,
                silencioso=bool(silencio),
            ))
            inicio += segundos
    return planos


def planejar(roteiro: dict, duracoes: list[float]) -> list[Plano]:
    """O storyboard: um ou mais planos por cena, com o pedido do quadro e o do movimento."""
    estilo = str(roteiro.get("estilo") or ESTILO_PADRAO).strip()
    composicao = medidas(roteiro.get("formato"))["composicao"]
    elenco = {p["nome"]: p["descricao"] for p in roteiro.get("personagens") or []}
    cenarios = {c["nome"]: c["descricao"] for c in roteiro.get("cenarios") or []}
    planos: list[Plano] = []
    estado = decupagem.Estado(elenco)
    for numero, (cena, duracao) in enumerate(zip(roteiro["cenas"], duracoes), 1):
        visual = _frase(cena.get("visual") or f"{roteiro['titulo']}: {cena['narracao']}")
        movimento = _frase(cena.get("movimento") or "") or (
            f"{visual} The subject performs the action naturally, the camera slowly pushes in."
        )
        cenario = cena.get("cenario") if cena.get("cenario") in cenarios else ""
        nomes = [n for n in cena.get("personagens") or [] if n in elenco]
        if not nomes:  # o roteiro não listou: vale quem o pedido cita pelo nome
            nomes = [n for n in elenco if n.lower() in visual.lower()]
        if cena.get("trechos"):
            planos += _planos_de_dialogo(
                numero, cena, estado, nomes, cenario, cenarios, composicao, estilo,
            )
            continue
        inicio = 0.0
        for indice, (segundos, _orador) in enumerate(_trechos(cena, duracao)):
            presentes = nomes[:MAX_PERSONAGENS]
            quem = " ".join(
                f"The {nome} from image {i} ({elenco[nome]}), with exactly the same design."
                for i, nome in enumerate(presentes, 1)
            )
            onde = _lugar(len(presentes) + 1, cenario, cenarios)
            enquadramento = ENQUADRAMENTOS[indice % len(ENQUADRAMENTOS)]
            planos.append(Plano(
                cena=numero,
                segundos=segundos,
                pedido_quadro=" ".join(filter(None, [
                    quem, onde, visual, enquadramento,
                    f"{composicao}, {estilo}. No text.",
                ])),
                pedido_movimento=" ".join(filter(None, [
                    movimento, enquadramento, f"Smooth natural motion, {estilo}.",
                ])),
                personagens=presentes,
                cenario=cenario,
                inicio=inicio,
            ))
            inicio += segundos
    return planos


def _duracao(clipe: Path) -> float:
    saida = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of",
         "default=nw=1:nk=1", str(clipe)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    ).stdout.strip()
    try:
        return float(saida)
    except ValueError:
        raise comfy.ComfyError(f"Não consegui medir a duração de {clipe.name}.") from None


def _taxa(clipe: Path) -> float:
    """Quadros por segundo do clipe; na dúvida, a da entrega."""
    saida = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
         "stream=avg_frame_rate", "-of", "default=nw=1:nk=1", str(clipe)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    ).stdout.strip()
    try:
        cima, _, baixo = saida.partition("/")
        return float(cima) / float(baixo or 1)
    except (ValueError, ZeroDivisionError):
        return float(FPS)


def _ate_24(taxa: float) -> str:
    """
    O filtro que leva o clipe a 24 fps.

    Repetir quadro (o S2V sai a 16) deixava um terço dos quadros parado, em cadência irregular,
    e a boca andava aos trancos: abaixo de 24 os quadros do meio são interpolados.
    """
    if taxa >= FPS - 0.5:
        return f"fps={FPS}"
    return (
        f"minterpolate=fps={FPS}:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:me=epzs:vsbmc=1:scd=fdiff"
    )


def quadro_parado(imagem: Path, destino: Path, segundos: float) -> Path:
    """O quadro inicial como clipe: usado onde a IA só teria o que inventar."""
    resultado = subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-loop", "1", "-framerate", str(FPS), "-i", str(imagem),
         "-t", f"{segundos:.3f}", "-c:v", "libx264", "-crf", "16", "-pix_fmt", "yuv420p",
         str(destino)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if resultado.returncode != 0:
        detalhe = (resultado.stderr or "").strip().splitlines()
        raise comfy.ComfyError(
            "O FFmpeg não preparou o quadro parado: " + (detalhe[-1] if detalhe else "sem detalhe")
        )
    return destino


def _camera(movimento: str, quadros: int, largura: int, altura: int) -> str:
    """O filtro do movimento de câmera: aproximar, recuar ou deslizar sobre o clipe pronto."""
    if not movimento:
        return ""
    passo = f"min(on/{max(1, quadros - 1)},1)"
    if movimento == "aproxima":
        zoom = f"1+{APROXIMACAO}*{passo}"
        x = "iw/2-iw/zoom/2"
    elif movimento == "afasta":
        zoom = f"1+{APROXIMACAO}*(1-{passo})"
        x = "iw/2-iw/zoom/2"
    else:  # desliza
        zoom = f"1+{APROXIMACAO}"
        x = f"(iw-iw/zoom)*(0.2+0.6*{passo})"
    # no dobro do tamanho o passo de um pixel do zoompan não treme na entrega
    return (
        f"scale={largura * 2}:{altura * 2}:flags=lanczos,"
        f"zoompan=z='{zoom}':x='{x}':y='ih/2-ih/zoom/2':d=1:s={largura}x{altura}:fps={FPS},"
    )


def acabar(
    brutos: list[tuple[Path, float]], destino: Path, segundos: float,
    saida: tuple[int, int] = FORMATOS["vertical"]["saida"],
    cameras: Optional[list[str]] = None,
) -> Path:
    """
    Junta os planos da cena no quadro de entrega a 24 fps, na duração da fala.

    Clipe mais curto que o plano desacelera (nunca mais que `ESTICAR_MAX`, garantido pela
    divisão em planos); mais longo é cortado no fim. O total arredonda para cima, porque o
    motor recusa um `out_point` além do fim do arquivo.
    """
    largura, altura = saida
    totais = ceil(segundos * FPS - 1e-6)
    filtros, entradas, usados = [], [], 0
    for i, (clipe, parte) in enumerate(brutos):
        quadros = totais - usados if i == len(brutos) - 1 else round(parte * FPS)
        usados += quadros
        fator = max(1.0, (quadros / FPS) / _duracao(clipe))
        entradas += ["-i", str(clipe)]
        filtros.append(
            # desacelerado, o clipe também fica abaixo de 24
            f"[{i}:v]setpts=PTS*{fator:.5f},{_ate_24(_taxa(clipe) / fator)},"
            f"scale={largura}:{altura}:force_original_aspect_ratio=increase"
            f":flags=lanczos,crop={largura}:{altura},"
            f"tpad=stop_mode=clone:stop_duration=0.5,trim=end_frame={quadros},"
            f"{_camera((cameras or [])[i] if cameras else '', quadros, largura, altura)}"
            # numera de novo: o minterpolate deixa um buraco antes do quadro repetido pelo tpad
            f"setpts=N/{FPS}/TB,setsar=1[v{i}]"
        )
    juntar = "".join(f"[v{i}]" for i in range(len(brutos)))
    filtros.append(f"{juntar}concat=n={len(brutos)}:v=1:a=0,unsharp=5:5:0.4:5:5:0.0[fim]")
    destino.parent.mkdir(parents=True, exist_ok=True)
    resultado = subprocess.run(
        ["ffmpeg", "-y", "-v", "error", *entradas, "-filter_complex", ";".join(filtros),
         "-map", "[fim]", "-r", str(FPS), "-c:v", "libx264", "-preset", "slow", "-crf", "16",
         "-pix_fmt", "yuv420p", "-an", str(destino)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if resultado.returncode != 0:
        detalhe = (resultado.stderr or "").strip().splitlines()
        raise comfy.ComfyError(
            "O FFmpeg não fechou a cena: " + (detalhe[-1] if detalhe else "sem detalhe")
        )
    return destino


def desenhar_personagem(
    descricao: str, destino: Path, semente: int, estilo: str = ESTILO_PADRAO,
    cache: Optional[Path] = None,
) -> Path:
    """A ficha: corpo inteiro, fundo neutro — a referência que todo quadro recebe."""
    return comfy.rodar(grafos.grafo_imagem(
        f"Full body character design of {descricao}, standing, facing the viewer, plain light "
        f"grey studio background, {estilo}. No text.",
        largura=LARGURA_FICHA, altura=ALTURA_FICHA, semente=semente,
    ), destino, cache=cache)


def padronizar_personagem(
    arte: Path, descricao: str, destino: Path, semente: int, estilo: str = ESTILO_PADRAO,
    cache: Optional[Path] = None,
) -> Path:
    """A arte do criador redesenhada como ficha: mesmo personagem, limpo e de corpo inteiro."""
    return comfy.rodar(grafos.grafo_imagem(
        f"Full body character design of the character from image 1 ({descricao}). Keep the "
        "same face, body proportions, colors and clothes. Standing, facing the viewer, plain "
        f"light grey studio background, {estilo}. No text.",
        largura=LARGURA_FICHA, altura=ALTURA_FICHA, semente=semente,
        referencias=[comfy.enviar(arte)],
    ), destino, cache=cache)


def desenhar_cenario(
    descricao: str, destino: Path, semente: int, estilo: str = ESTILO_PADRAO,
    cache: Optional[Path] = None, formato: str = "vertical",
) -> Path:
    """O cenário vazio, no quadro do vídeo, para voltar igual em outras cenas."""
    quadro = medidas(formato)
    largura, altura = quadro["geracao"]
    return comfy.rodar(grafos.grafo_imagem(
        f"{_frase(descricao)} Empty place with no characters and no people, "
        f"{quadro['composicao'].lower()}, {estilo}. No text.",
        largura=largura, altura=altura, semente=semente,
    ), destino, cache=cache)


def gerar_filme(
    roteiro: dict,
    duracoes: list[float],
    pasta: Path,
    semente: int,
    avisar: Callable[[str], None] = lambda _t: None,
    cache: Optional[Path] = None,
) -> list[Path]:
    """
    Um MP4 por cena, na ordem.

    Personagem ou cenário com `imagem` no roteiro usa o arquivo salvo (série); sem ela, é
    desenhado agora. `cache` reaproveita o que já saiu igual num run anterior.
    """
    comfy.subir(avisar)
    pasta = Path(pasta)
    planos = planejar(roteiro, duracoes)
    pasta.mkdir(parents=True, exist_ok=True)
    # o storyboard da tela: quais arquivos são de qual cena, desde o começo
    (pasta / "planos.json").write_text(json.dumps([
        {"cena": p.cena, "quadro": f"quadro_{i:02d}.png", "clipe": f"bruto_{i:02d}.mp4",
         "plano": decupagem.TIPOS.get(p.tipo, ""), "parado": not p.anima}
        for i, p in enumerate(planos, 1)
    ]), encoding="utf-8")
    elenco = roteiro.get("personagens") or []
    lugares = roteiro.get("cenarios") or []
    estilo = str(roteiro.get("estilo") or ESTILO_PADRAO).strip()
    quadro_video = medidas(roteiro.get("formato"))
    largura, altura = quadro_video["geracao"]
    try:
        fichas: dict[str, str] = {}
        for i, pessoa in enumerate(elenco, 1):
            arquivo = pessoa.get("imagem")
            if not arquivo:
                avisar(f"ficha {i}/{len(elenco)}: {pessoa['nome']}")
                arquivo = desenhar_personagem(
                    pessoa["descricao"], pasta / f"ficha_{i:02d}.png", semente + i,
                    estilo, cache,
                )
            fichas[pessoa["nome"]] = comfy.enviar(arquivo)
        fundos: dict[str, str] = {}
        for i, lugar in enumerate(lugares, 1):
            if not any(p.cenario == lugar["nome"] for p in planos):
                continue
            arquivo = lugar.get("imagem")
            if not arquivo:
                avisar(f"cenário: {lugar['nome']}")
                arquivo = desenhar_cenario(
                    lugar["descricao"], pasta / f"cenario_{i:02d}.png", semente + 50 + i,
                    estilo, cache, roteiro.get("formato") or "vertical",
                )
            fundos[lugar["nome"]] = comfy.enviar(arquivo)

        quadros: list[Path] = []
        for i, plano in enumerate(planos, 1):
            avisar(f"quadro {i}/{len(planos)} (cena {plano.cena})")
            referencias = [fichas[n] for n in plano.personagens]
            if plano.cenario:
                referencias.append(fundos[plano.cenario])
            quadros.append(comfy.rodar(grafos.grafo_imagem(
                plano.pedido_quadro, largura=largura, altura=altura,
                # mesmo personagem no mesmo lugar: mesmo quadro (e o cache reaproveita)
                semente=semente + 100 + (crc32(plano.chave.encode()) % 997 if plano.chave else i),
                referencias=referencias,
            ), pasta / f"quadro_{i:02d}.png", cache=cache))

        som = [roteiro["cenas"][p.cena - 1].get("falas") or [] for p in planos]
        sincronizar = [p.boca and bool(som[i]) for i, p in enumerate(planos)]
        if any(sincronizar) and not fala_disponivel():
            avisar("modelo de sincronia labial ausente: a boca vai mexer sem acompanhar a voz")
            sincronizar = [False] * len(planos)
        brutos: list[Path] = [pasta / f"bruto_{i:02d}.mp4" for i in range(1, len(planos) + 1)]
        # a semente dos planos de fala não muda quando entram planos sem fala entre eles: o
        # que já foi gerado sai do cache
        sementes, falados = [], 0
        for plano in planos:
            falados += not plano.silencioso
            sementes.append(semente + (
                500 + crc32(plano.pedido_quadro.encode()) % 997 if plano.silencioso
                else 200 + falados
            ))
        # os planos com fala primeiro: a placa troca de modelo uma vez só
        for i in sorted(range(len(planos)), key=lambda i: not sincronizar[i]):
            plano, numero = planos[i], i + 1
            rotulo = "boca" if sincronizar[i] else "movimento"
            avisar(f"{rotulo} {numero}/{len(planos)} (cena {plano.cena}, {plano.segundos:.1f}s)")
            if not plano.anima:
                quadro_parado(quadros[i], brutos[i], plano.segundos)
                continue
            imagem = comfy.enviar(quadros[i])
            if sincronizar[i]:
                quantos = quadros_de_fala(plano.segundos)
                audio = audio_do_plano(
                    som[i], plano.inicio, quantos / grafos.FALA_FPS,
                    pasta / f"som_{numero:02d}.wav",
                )
                larg, alt = GERACAO_FALA[roteiro.get("formato") or "vertical"]
                grafo = grafos.grafo_fala(
                    imagem, comfy.enviar(audio), plano.pedido_movimento,
                    largura=larg, altura=alt, quadros=quantos, semente=sementes[i],
                    negativo=NEGATIVO,
                )
            else:
                grafo = grafos.grafo_video(
                    imagem, plano.pedido_movimento, largura=largura, altura=altura,
                    quadros=quadros_para(plano.segundos), semente=sementes[i],
                    negativo=NEGATIVO,
                )
            comfy.rodar(grafo, brutos[i], cache=cache)
    finally:
        comfy.liberar()

    cenas: list[Path] = []
    for numero, duracao in enumerate(duracoes, 1):
        da_cena = [(b, p) for b, p in zip(brutos, planos) if p.cena == numero]
        destino = pasta / f"visual_{numero:02d}.mp4"
        cenas.append(acabar(
            [(b, p.segundos) for b, p in da_cena], destino, duracao, quadro_video["saida"],
            [p.camera for _b, p in da_cena],
        ))
    return cenas
