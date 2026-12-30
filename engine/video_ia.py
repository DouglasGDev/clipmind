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
onde alguém fala com o rosto à vista, o clipe sai do InfiniteTalk, que desenha a boca a
partir do áudio; o Wan 2.2 S2V anima os outros planos.

As fases não se misturam para a placa trocar de modelo uma vez só. Uma fala maior que um
clipe vira dois ou mais **planos** com enquadramentos diferentes — um corte de verdade,
nunca o mesmo clipe tocado de ida e volta.
"""
from __future__ import annotations

import json
import re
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
# O S2V abre cada clipe borrado (pano e mãos "surgindo"): esses quadros a mais são jogados fora
GUARDA_FALA = 8
BOCA_NA_FALA = " The mouth or beak opens and closes with every word, in time with the voice."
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
    objetos: list = field(default_factory=list)
    chave: str = ""  # planos com a mesma chave partem do mesmo quadro
    tipo: str = ""  # plano da decupagem (só no diálogo)
    camera: str = ""  # "aproxima", "afasta" ou "desliza", aplicado no acabamento
    boca: bool = False  # um rosto à vista, o de quem fala: a boca sai do InfiniteTalk
    anima: bool = True  # falso: lugar vazio, o quadro parado ganha só o movimento de câmera
    orador: str = ""
    inicio: float = 0.0  # onde o plano começa dentro da cena, em segundos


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


def conversa_disponivel() -> bool:
    """Os pesos do InfiniteTalk estão ao alcance do ComfyUI?"""
    return all(comfy.tem_modelo(*item) for item in (
        ("UNETLoader", "unet_name", grafos.CONVERSA_MODELO),
        ("ModelPatchLoader", "name", grafos.CONVERSA_PATCH),
        ("LoraLoaderModelOnly", "lora_name", grafos.CONVERSA_LORA),
        ("AudioEncoderLoader", "audio_encoder_name", grafos.CONVERSA_OUVIDO),
        ("CLIPVisionLoader", "clip_name", grafos.CONVERSA_VISAO),
    ))


def movimento_disponivel() -> bool:
    """O Wan 2.2 5B, que anima quando a máquina não tem o S2V."""
    return comfy.tem_modelo("UNETLoader", "unet_name", grafos.WAN_MODELO)


def quadros_de_conversa(segundos: float) -> int:
    """Quadros do InfiniteTalk a 25 fps (4n+1) que cobrem o plano."""
    quadros = max(QUADROS_MIN, ceil(segundos * grafos.CONVERSA_FPS - 1e-6))
    return (quadros - 1 + 3) // 4 * 4 + 1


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


# o "por cima do ombro" foi escrito para a loja: na rua, "prateleiras" e "mesma sala"
# desenhavam uma parede de casa atrás de quem fala
_AR_LIVRE = re.compile(r"\b(street|sidewalk|square|outdoors?|park|garden|beach|yard)\b", re.I)
_DENTRO = re.compile(r"\b(interior|inside|indoors?)\b", re.I)


def _na_rua(pedido: str, descricao: str) -> str:
    """O mesmo pedido, sem falar de parede e móvel quando o lugar é ao ar livre."""
    if not _AR_LIVRE.search(descricao) or _DENTRO.search(descricao):
        return pedido
    return pedido.replace(
        "framed against the shelves and the window, the wall mirror out of frame",
        "standing outdoors in the open air, framed against the houses and the sky, no walls or "
        "ceiling around them",
    ).replace("the same room, furniture and colors", "the same outdoor place and colors")


def _aderecos(primeira: int, ids: list, objetos: dict) -> str:
    """O pedido que põe cada objeto no quadro, apontando a imagem de referência dele."""
    return " ".join(
        # "bem visível" punha o objeto flutuando na frente do personagem, e em dobro
        f"The object from image {i} ({objetos[ident]}), with exactly the same design, resting "
        "on the counter or a piece of furniture behind the characters, small, not held by anyone, "
        "only one of it."
        for i, ident in enumerate(ids, primeira)
    )


def _planos_de_dialogo(
    numero: int, cena: dict, estado: "decupagem.Estado", nomes: list, cenario: str,
    cenarios: dict, composicao: str, estilo: str, objetos: Optional[dict] = None,
) -> list[Plano]:
    """Um plano por trecho de fala, escolhido pela decupagem de novela."""
    lugar = cenario or (next(iter(cenarios)) if len(cenarios) == 1 else "")
    textos = cena.get("textos") or []
    planos, inicio = [], 0.0
    for posicao, (total, orador) in enumerate(cena["trechos"]):
        orador = orador if orador in estado.elenco else ""
        presentes = list(dict.fromkeys(([orador] if orador else []) + nomes))[:MAX_PERSONAGENS]
        texto = textos[posicao] if posicao < len(textos) else ""
        for parte, segundos in enumerate(dividir_em_planos(total)):
            t = decupagem.tomada(
                estado, orador, presentes, texto, lugar, continuacao=parte > 0,
                visual=_frase(cena.get("visual") or ""),
                acao=_frase(cena.get("acao") or ""),
                poses=cena.get("poses"), abre_cena=posicao == 0 and parte == 0,
                parado=bool(cena.get("parado")),
            )
            onde = _lugar(len(t.visiveis) + 1, lugar, cenarios)
            quadro = t.pedido_quadro
            if t.tipo == "ombro":
                onde, quadro = (_na_rua(p, cenarios.get(lugar, "")) for p in (onde, quadro))
            # no close só cabe o rosto: o objeto fica para os planos abertos
            usados = [] if t.tipo in ("Close", "Contra-plongée") else [
                o for o in cena.get("objetos") or [] if o in (objetos or {})][:2]
            aderecos = _aderecos(len(t.visiveis) + bool(lugar) + 1, usados, objetos or {})
            planos.append(Plano(
                cena=numero,
                segundos=segundos,
                pedido_quadro=" ".join(filter(None, [
                    quadro, onde, aderecos, f"{composicao}, {estilo}. No text.",
                ])),
                pedido_movimento=f"{t.pedido_movimento} Smooth natural motion, {estilo}.",
                personagens=t.visiveis,
                cenario=lugar,
                # mesma câmera, mesmo personagem, mesmo lugar: o mesmo quadro volta, como
                # numa novela gravada em estúdio
                chave=f"{t.tipo}|{'+'.join(t.visiveis)}|{lugar}"
                + (f"|{'+'.join(usados)}" if usados else ""),
                objetos=usados,
                tipo=t.tipo,
                camera=t.camera,
                boca=t.boca,
                anima=t.anima,
                orador=orador,
                inicio=inicio,
            ))
            inicio += segundos
    return planos


def planejar(roteiro: dict, duracoes: list[float]) -> list[Plano]:
    """O storyboard: um ou mais planos por cena, com o pedido do quadro e o do movimento."""
    estilo = str(roteiro.get("estilo") or ESTILO_PADRAO).strip()
    composicao = medidas(roteiro.get("formato"))["composicao"]
    elenco = {p["nome"]: p["descricao"] for p in roteiro.get("personagens") or []}
    cenarios = {c["nome"]: c["descricao"] for c in roteiro.get("cenarios") or []}
    objetos = {o["nome"]: o["descricao"] for o in roteiro.get("objetos") or []}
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
                numero, cena, estado, nomes, cenario, cenarios, composicao, estilo, objetos,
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
            usados = [o for o in cena.get("objetos") or [] if o in objetos][:2]
            aderecos = _aderecos(len(presentes) + bool(cenario) + 1, usados, objetos)
            planos.append(Plano(
                cena=numero,
                segundos=segundos,
                pedido_quadro=" ".join(filter(None, [
                    quem, onde, aderecos, visual, enquadramento,
                    f"{composicao}, {estilo}. No text.",
                ])),
                pedido_movimento=" ".join(filter(None, [
                    movimento, enquadramento, f"Smooth natural motion, {estilo}.",
                ])),
                personagens=presentes,
                cenario=cenario,
                objetos=usados,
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


# sem dizer que é bicho, "a male peacock barber" saía como um homem fantasiado de pavão
_BICHOS = re.compile(
    r"\b(owl|badger|peacock|macaw|parrot|toucan|duck|chicken|hen|rooster|penguin|crow|eagle|goose|"
    r"swan|flamingo|pigeon|dove|seagull|hawk|heron|bird|armadillo|capybara|dog|puppy|cat|kitten|"
    r"fox|wolf|bear|rabbit|bunny|mouse|rat|squirrel|raccoon|otter|sloth|monkey|lion|tiger|jaguar|"
    r"cow|bull|pig|horse|donkey|goat|sheep|deer|frog|toad|turtle|tortoise|lizard|alligator|"
    r"crocodile|snake|elephant|giraffe|hippo|rhino|zebra|koala|panda|hedgehog|porcupine|beaver|"
    r"skunk|mole|bat|fish|octopus|crab|bee|anteater|llama)\b(?!-)",
    re.IGNORECASE,
)
_GENTE = re.compile(r"\b(man|woman|boy|girl|person|human|child|kid)\b", re.IGNORECASE)


def _e_bicho(descricao: str) -> str:
    achado = _BICHOS.search(descricao or "")
    if not achado or _GENTE.search(descricao):
        return ""
    bicho = achado.group(1).lower()
    # ave sem dizer das asas ganha braço e mão de gente (o galo saiu de pé descalço)
    membros = (" Feathered wings instead of arms and bird feet with talons, no human hands or feet."
               if decupagem.e_ave(bicho) else "")
    return (f" An anthropomorphic {bicho}, not a human: the head, face, skin and body of a real "
            f"{bicho}, dressed in clothes.{membros}")


def desenhar_personagem(
    descricao: str, destino: Path, semente: int, estilo: str = ESTILO_PADRAO,
    cache: Optional[Path] = None,
) -> Path:
    """A ficha: corpo inteiro, fundo neutro — a referência que todo quadro recebe."""
    return comfy.rodar(grafos.grafo_imagem(
        f"Full body character design of {descricao}, standing, facing the viewer, plain light "
        f"grey studio background, {estilo}.{_e_bicho(descricao)} No text.",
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


def desenhar_objeto(
    descricao: str, destino: Path, semente: int, estilo: str = ESTILO_PADRAO,
    cache: Optional[Path] = None,
) -> Path:
    """O objeto sozinho, em fundo neutro: a referência que os quadros recebem."""
    return comfy.rodar(grafos.grafo_imagem(
        f"Product picture of {descricao}. A single object, centered, fully visible, on a plain "
        f"light grey studio background, {estilo}. No people, no animals, no hands. No text.",
        largura=LARGURA_FICHA, altura=ALTURA_FICHA, semente=semente,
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


def por_no_cenario(
    arte: Path, objeto: str, destino: Path, semente: int, estilo: str = ESTILO_PADRAO,
    cache: Optional[Path] = None, formato: str = "vertical",
) -> Path:
    """Acrescenta um objeto ao cenário que já existe, mantendo o resto do lugar."""
    largura, altura = medidas(formato)["geracao"]
    return comfy.rodar(grafos.grafo_imagem(
        f"The same place as image 1: keep the walls, furniture, colors, lighting and camera "
        f"angle exactly as they are. Only add one object: {objeto} Put it at one side of the "
        f"room, at eye level. Empty place with no characters and no people, {estilo}. No text.",
        largura=largura, altura=altura, semente=semente, referencias=[comfy.enviar(arte)],
    ), destino, cache=cache)


def _tentativas(pasta: Path) -> tuple[dict[int, int], dict[int, int]]:
    """
    Planos que saíram com defeito e pedem outra tentativa: `tentativas.json`, na pasta das
    cenas. `"16": 1` anima de novo o plano 16; `"q16": 1` redesenha o quadro dele. Só a
    semente do que foi pedido muda, então o resto sai do cache e o defeito não volta.
    """
    animar, desenhar = {}, {}
    try:
        lidas = json.loads((pasta / "tentativas.json").read_text(encoding="utf-8"))
        for chave, vez in lidas.items():
            alvo = desenhar if chave.startswith("q") else animar
            alvo[int(chave.lstrip("q"))] = int(vez)
    except (OSError, ValueError, AttributeError):
        return {}, {}
    return animar, desenhar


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
        pecas: dict[str, str] = {}
        for i, peca in enumerate(roteiro.get("objetos") or [], 1):
            if not any(peca["nome"] in p.objetos for p in planos):
                continue
            arquivo = peca.get("imagem")
            if not arquivo:
                avisar(f"objeto: {peca['nome']}")
                arquivo = desenhar_objeto(
                    peca["descricao"], pasta / f"objeto_{i:02d}.png", semente + 80 + i, estilo, cache,
                )
            pecas[peca["nome"]] = comfy.enviar(arquivo)

        _, redesenhar = _tentativas(pasta)
        quadros: list[Path] = []
        for i, plano in enumerate(planos, 1):
            avisar(f"quadro {i}/{len(planos)} (cena {plano.cena})")
            referencias = [fichas[n] for n in plano.personagens]
            if plano.cenario:
                referencias.append(fundos[plano.cenario])
            referencias += [pecas[o] for o in plano.objetos]
            quadros.append(comfy.rodar(grafos.grafo_imagem(
                plano.pedido_quadro, largura=largura, altura=altura,
                # mesmo personagem no mesmo lugar: mesmo quadro (e o cache reaproveita)
                semente=semente + 100 + (crc32(plano.chave.encode()) % 997 if plano.chave else i)
                + 1000 * redesenhar.get(i, 0),
                referencias=referencias,
            ), pasta / f"quadro_{i:02d}.png", cache=cache))

        som = [roteiro["cenas"][p.cena - 1].get("falas") or [] for p in planos]
        # InfiniteTalk desenha a boca de quem fala; o S2V anima o resto, e é o que menos
        # deforma objetos
        ouve = fala_disponivel()
        conversa = conversa_disponivel()
        falando = [conversa and p.boca and bool(som[i]) for i, p in enumerate(planos)]
        anima = ouve or movimento_disponivel()
        if not anima:
            avisar("sem modelo de animação: cada plano é o quadro parado, com a câmera se movendo")
        elif not conversa and any(p.boca and som[i] for i, p in enumerate(planos)):
            avisar("InfiniteTalk ausente: a boca vai acompanhar mal a fala")
        brutos: list[Path] = [pasta / f"bruto_{i:02d}.mp4" for i in range(1, len(planos) + 1)]
        outra, _ = _tentativas(pasta)
        sementes = [semente + 200 + i + 1000 * outra.get(i, 0) for i in range(1, len(planos) + 1)]
        larg, alt = GERACAO_FALA[roteiro.get("formato") or "vertical"]
        # um modelo de cada vez: trocar entre os dois a cada plano recarrega dezenas de GB
        for feito, i in enumerate(sorted(range(len(planos)), key=lambda i: falando[i]), 1):
            plano, numero = planos[i], i + 1
            rotulo = "fala" if falando[i] else "movimento"
            avisar(f"{rotulo} {feito}/{len(planos)} (cena {plano.cena}, {plano.segundos:.1f}s)")
            if not plano.anima or not (anima or falando[i]):
                quadro_parado(quadros[i], brutos[i], plano.segundos)
                continue
            imagem = comfy.enviar(quadros[i])
            if falando[i]:
                quantos = quadros_de_conversa(plano.segundos)
                audio = audio_do_plano(
                    som[i], plano.inicio, quantos / grafos.CONVERSA_FPS,
                    pasta / f"som_{numero:02d}.wav",
                )
                grafo = grafos.grafo_conversa(
                    imagem, comfy.enviar(audio), plano.pedido_movimento + BOCA_NA_FALA,
                    largura=larg, altura=alt, quadros=quantos, semente=sementes[i],
                )
            elif ouve:
                guarda = GUARDA_FALA / grafos.FALA_FPS
                quantos = quadros_de_fala(plano.segundos + guarda)
                audio = audio_do_plano(
                    som[i], plano.inicio - guarda, quantos / grafos.FALA_FPS,
                    pasta / f"som_{numero:02d}.wav",
                )
                grafo = grafos.grafo_fala(
                    imagem, comfy.enviar(audio), plano.pedido_movimento,
                    largura=larg, altura=alt, quadros=quantos, semente=sementes[i],
                    negativo=NEGATIVO, descarte=GUARDA_FALA,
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
