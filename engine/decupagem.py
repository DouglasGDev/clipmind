"""
Decupagem de novela: que plano de câmera mostra cada fala.

Conversa não é um close atrás do outro. A cena abre num plano geral quando o lugar muda,
alterna plano médio, contra-plongée e por cima do ombro, guarda o close para a frase forte,
mostra a reação de quem ouve numa fala longa e fecha a narração com um recuo de câmera.
Cada personagem tem um lado fixo da tela (regra dos 180°): os olhares se cruzam como numa
conversa, em vez de todo mundo falar para a lente.

Quem tem ofício aparece trabalhando: a cena abre no plano da ação (ou num detalhe das mãos) com a
fala por cima, e os planos de fala continuam com o personagem na mesma pose e de mãos ocupadas.

Aqui só se decide o plano e se escreve o pedido; quem gera é o `video_ia`.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

# nome do plano na tela
TIPOS = {
    "geral": "Plano geral",
    "medio": "Plano médio",
    "baixo": "Contra-plongée",
    "ombro": "Por cima do ombro",
    "close": "Close",
    "reacao": "Reação",
    "acao": "Ação",
    "detalhe": "Detalhe das mãos",
    "objeto": "Detalhe do cenário",
}
CAMERAS_DE_RESPIRO = ("aproxima", "desliza", "afasta")
# a pose que age sobre o outro: sem ele no quadro, a capa vai parar numa cadeira vazia
_NO_OUTRO = re.compile(r"\b(for|over|behind|off|around|on top of)\s+(her|him|them)\b")
# o gerador punha mãos de gente, trocava o avental de dono e inventava rótulos
SO_ELES = "No humans and no human hands anywhere. Each character wears only its own clothes."
# (onde fica, para onde olha, borda oposta)
LADOS = (
    ("on the left half of the frame",
     "turned three-quarters toward the right side of the image, both eyes visible", "right"),
    ("on the right half of the frame",
     "turned three-quarters toward the left side of the image, both eyes visible", "left"),
    ("in the middle of the frame", "turned slightly to the side, both eyes visible", "left"),
)
# o quadro de partida tem a boca fechada: aberta, o modelo de sincronia a deixa aberta
BOCA_FECHADA = "mouth (or beak) closed, about to speak"
# no close o modelo de imagem ignora a frase acima e abre um sorriso; esta redação fecha
BOCA_SELADA = "mouth shut, not talking, no teeth and no tongue, serious pensive face"
# sem isto o modelo de imagem repete o personagem no espelho ou no canto do quadro
SOZINHO = (
    "Exactly one character in the whole image: no second character, no copy, no reflection."
)
PARADO = (
    "The camera is completely static, the background does not move, nothing appears, "
    "disappears or changes shape, every character keeps the same design from start to end."
)


@dataclass
class Tomada:
    tipo: str
    orador: str  # quem está falando; "" = narrador
    visiveis: list  # ids na ordem em que o pedido os cita (image 1, image 2...)
    pedido_quadro: str  # sem o lugar, a composição e o estilo, que o gerador acrescenta
    pedido_movimento: str
    camera: str = ""  # "" | "aproxima" | "afasta" | "desliza": feito no acabamento
    boca: bool = False  # uma boca só, grande, e é de quem fala: sincronizar com o áudio
    anima: bool = True  # falso: não há o que animar, o quadro parado ganha só a câmera


@dataclass
class Estado:
    """O que a decupagem lembra de um plano para o outro, no episódio inteiro."""
    elenco: dict  # id -> aparência, na ordem de entrada
    lugar: str = ""
    ultimo: str = ""  # tipo do plano anterior
    alternancia: int = 0
    aberturas: int = 0  # cenas com ação já abertas, para alternar ação e detalhe
    lados: dict = field(default_factory=dict)

    def lado(self, ident: str) -> tuple[str, str, str]:
        if ident not in self.lados:
            self.lados[ident] = len(self.lados)
        return LADOS[min(self.lados[ident], len(LADOS) - 1)]


def _sem_espelho(pose: str) -> str:
    """"Se admira no espelho" num plano de uma pessoa só desenha um segundo personagem."""
    return re.sub(r"\s*\b(in|at|into) the mirror\b", "", pose)


def _quem(estado: Estado, ident: str, imagem: int) -> str:
    return (
        f"the character from image {imagem} ({estado.elenco[ident]}), with exactly the same "
        "design"
    )


def _forte(texto: str) -> bool:
    return str(texto).rstrip().endswith(("!", "?!"))


def _escolher(
    estado: Estado, orador: str, presentes: list, texto: str, continuacao: bool, novo_lugar: bool,
) -> str:
    acompanhado = any(p != orador for p in presentes)
    if novo_lugar and len(presentes) > 1:
        return "geral"
    if not orador:
        return "geral"
    if continuacao:  # fala longa: corta para quem ouve, a voz continua por cima
        return "reacao" if acompanhado and estado.ultimo != "reacao" else "medio"
    if _forte(texto) and estado.ultimo != "close":
        return "close"
    giro = ("ombro", "medio", "ombro", "baixo") if acompanhado else ("medio", "baixo")
    tipo = giro[estado.alternancia % len(giro)]
    estado.alternancia += 1
    return tipo


def _falando(estado: Estado, ident: str, pose: str = "") -> str:
    _onde, olhar, _borda = estado.lado(ident)
    corpo = (
        f"while busy {pose.rstrip('. ')}: the hands keep working the whole time" if pose
        else "gentle hand gestures"
    )
    return (
        f"The character ({estado.elenco[ident]}) is talking to someone off screen, {olhar}: "
        "the mouth (or beak) opens and closes with each word, natural head movements, "
        f"{corpo}, blinking. {PARADO}"
    )


def _trabalho(estado: Estado, visiveis: list, acao: str, poses: dict, detalhe: bool) -> tuple:
    """Os pedidos do plano que mostra o ofício acontecendo, com a fala por cima."""
    feitos = [str(poses.get(p) or "").rstrip(". ") for p in visiveis]
    elenco = " ".join(
        f"{_quem(estado, p, i).capitalize()}, is {feito}." if feito
        else f"{_quem(estado, p, i).capitalize()}."
        for i, (p, feito) in enumerate(zip(visiveis, feitos), 1)
    )
    quantos = "one single character" if len(visiveis) == 1 else f"{len(visiveis)} characters"
    cabeca = f"Exactly {quantos} and nobody else, no copies. {elenco}"
    # cada um é citado uma vez só: a frase da ação repetindo "a coruja" desenhava duas
    if not all(feitos):
        cabeca = f"{cabeca} What happens between them, with nobody new: {acao}"
    if detalhe:
        # "só as mãos" desenhava um segundo par em primeiro plano: a câmera chega perto, só isso
        quadro = (
            "Close shot of the work, camera near the hands and what they are doing, shallow "
            f"depth of field. {cabeca} Each one has only two hands or wings, no extra paws."
        )
    else:
        quadro = (
            f"Medium wide shot of the work in progress, the whole action clearly visible. {cabeca} "
            "Correct anatomy with two arms or wings each, mouths shut."
        )
    movimento = (
        f"{acao} The action happens clearly and repeatedly: the arms and hands move, the tools "
        "work, the body leans into the task. The camera is static, the background does not "
        "change, every character keeps the same design."
    )
    return quadro, movimento


def respiro(
    estado: Estado, plano: dict, presentes: list, cenario: str = "", indice: int = 0,
    base: dict | None = None,
) -> Tomada:
    """
    Um plano sem fala do `improviso`: o que se vê até a próxima fala chegar.

    `base` é a pose de cada um na cena: o plano a mantém (senão a cliente some da cadeira) e
    soma o gesto pequeno que o improviso inventou.
    """
    poses = plano.get("poses") or {}
    base = base or {}
    o_que = str(plano.get("o_que") or "").rstrip(". ")
    movimento = str(plano.get("movimento") or "").rstrip(". ")
    camera = CAMERAS_DE_RESPIRO[indice % len(CAMERAS_DE_RESPIRO)]
    for ident in presentes:
        estado.lado(ident)
    estado.lugar = cenario
    visiveis = [p for p in presentes if p in poses] or list(presentes)
    if any(_NO_OUTRO.search(str(t)) for t in poses.values()):
        visiveis += [p for p in presentes if p not in visiveis]
    posturas = {
        p: ", and now ".join(str(t).rstrip(". ") for t in (base.get(p), poses.get(p)) if t)
        for p in visiveis
    }
    if plano.get("tipo") == "objeto" or not visiveis:
        estado.ultimo = "objeto"
        return Tomada(
            "objeto", "", [],
            "Close detail shot inside the room, no characters, no people, no animals, no hands: "
            f"{o_que}. Shallow depth of field. Plain objects and blank labels, no lettering.",
            f"Calm detail shot. {PARADO}", camera=camera, anima=False,
        )
    if plano.get("tipo") == "reacao":
        # reage quem o plano cita primeiro, e só a posição de sentado vem junto: a de quem
        # trabalha desenhava uma segunda vassoura ou uma capa sem cliente
        ouvinte = next((p for p in poses if p in visiveis), visiveis[0])
        onde, olhar, _ = estado.lado(ouvinte)
        if not str(base.get(ouvinte) or "").startswith("sitting"):
            posturas[ouvinte] = str(poses.get(ouvinte) or "").rstrip(". ")
        estado.ultimo = "reacao"
        return Tomada(
            "reacao", "", [ouvinte],
            f"Reaction shot, medium close-up of {_quem(estado, ouvinte, 1)}, "
            f"{_sem_espelho(posturas[ouvinte])}, {onde}, {olhar}, mouth closed. "
            f"{SOZINHO} {SO_ELES}",
            f"The character ({estado.elenco[ouvinte]}) reacts in silence with the mouth closed, "
            f"blinks, the expression changes. {movimento or o_que}. {PARADO}",
            camera=camera,
        )
    tipo = "detalhe" if plano.get("tipo") == "detalhe" else "acao"
    estado.ultimo = tipo
    quadro, _ = _trabalho(estado, visiveis, f"{o_que}.", posturas, tipo == "detalhe")
    _, mexe = _trabalho(estado, visiveis, f"{movimento or o_que}.", posturas, tipo == "detalhe")
    if tipo == "detalhe" and len(visiveis) == 1:  # "perto das mãos" de um só virava mão de gente
        quadro = (
            f"Medium close-up of {_quem(estado, visiveis[0], 1)}, {posturas[visiveis[0]]}. "
            f"{SOZINHO}"
        )
    return Tomada(
        tipo, "", visiveis, f"{quadro} {SO_ELES}", f"{mexe} Nobody talks, mouths closed.",
        camera=camera,
    )


def tomada(
    estado: Estado, orador: str, presentes: list, texto: str = "", cenario: str = "",
    continuacao: bool = False, visual: str = "", acao: str = "", poses: dict | None = None,
    abre_cena: bool = False, parado: bool = False,
) -> Tomada:
    """O plano de um trecho de diálogo (uma fala, ou um pedaço de fala longa)."""
    poses = poses or {}
    for ident in presentes:
        estado.lado(ident)  # o lado é de quem entra primeiro, e não muda mais
    novo_lugar = cenario != estado.lugar or not estado.ultimo
    estado.lugar = cenario
    if acao and presentes and (abre_cena or continuacao):
        # o ofício aparece: a cena abre nele, e a fala longa corta para as mãos
        detalhe = continuacao or (not novo_lugar and estado.aberturas % 2 == 1)
        estado.aberturas += 1 if abre_cena else 0
        tipo = "detalhe" if detalhe else "acao"
        estado.ultimo = tipo
        visiveis = list(presentes)
        quadro, movimento = _trabalho(estado, visiveis, acao, poses, detalhe)
        if orador and not detalhe:  # boca de longe, sem sincronia: ao menos não fica calada
            movimento = f"{movimento} The character ({estado.elenco[orador]}) talks while working."
        # `Movimento: parado` no roteiro: o quadro está bom e animar só deformaria
        return Tomada(
            tipo, orador, visiveis, quadro, movimento, camera="aproxima", anima=not parado
        )
    tipo = _escolher(estado, orador, presentes, texto, continuacao, novo_lugar)
    outros = [p for p in presentes if p != orador]
    if tipo in ("medio", "baixo") and outros and _NO_OUTRO.search(str(poses.get(orador) or "")):
        tipo = "ombro"  # quem age sobre o outro não pode aparecer sozinho
    estado.ultimo = tipo

    if tipo == "geral" and not presentes:  # narração sobre o lugar vazio
        return Tomada(
            tipo, orador, [],
            f"Wide shot of the empty room, no characters and no people at all. {visual}",
            f"Calm scene of an empty room, gentle ambient motion. {PARADO}",
            camera="afasta", anima=False,
        )
    if tipo == "geral":
        visiveis = ([orador] if orador else []) + outros
        postos = " ".join(
            f"{_quem(estado, p, i).capitalize()}, stands {estado.lado(p)[0]}."
            for i, p in enumerate(visiveis, 1)
        )
        quadro = (
            "Wide establishing shot of the whole room, camera far away, full bodies visible "
            f"from head to feet. {postos} They face each other, as in a conversation. Only these "
            "characters, each one appears exactly once, the mirror reflects nobody."
        )
        fala = (
            f"The character ({estado.elenco[orador]}) talks with small gestures, the others "
            "listen." if orador else "Everyone stays in place with mouths closed."
        )
        return Tomada(
            tipo, orador, visiveis, quadro,
            f"Calm scene. {fala} Breathing and blinking, gentle ambient motion. {PARADO}",
            camera="aproxima" if orador else "afasta",
        )

    if tipo == "reacao":
        ouvinte = outros[0]
        onde, olhar, _ = estado.lado(ouvinte)
        return Tomada(
            tipo, orador, [ouvinte],
            f"Reaction shot, medium close-up of {_quem(estado, ouvinte, 1)}, {onde}, {olhar}, "
            f"listening with the mouth closed and a surprised face. {SOZINHO}",
            f"The character ({estado.elenco[ouvinte]}) listens with the mouth closed, blinks, "
            f"the expression changes a little. {PARADO}",
            camera="aproxima",
        )

    onde, olhar, borda = estado.lado(orador)
    visiveis = [orador]
    camera = ""
    pose = _sem_espelho(str(poses.get(orador) or "").rstrip(". "))
    ocupado = f" {pose}," if pose else ""
    if tipo == "ombro":
        ouvinte = outros[0]
        visiveis.append(ouvinte)
        quadro = (
            f"Over-the-shoulder shot of a conversation. In the near foreground at the {borda} "
            "edge, seen from behind and out of focus, only the shoulder and the back of the "
            f"head of {_quem(estado, ouvinte, 2)}. Beyond, in sharp focus, "
            f"{_quem(estado, orador, 1)},{ocupado} {onde}, {olhar}, {BOCA_FECHADA}. Each "
            "character appears exactly once, framed against the shelves and the window, the wall "
            "mirror out of frame."
        )
    elif tipo == "close":
        quadro = (
            f"Tight close-up on the face of {_quem(estado, orador, 1)}, face large and centered, {olhar}, strong "
            f"expression in the eyes, {BOCA_SELADA}, shallow depth of field. {SOZINHO}"
        )
        camera = "aproxima"
    elif tipo == "baixo":
        quadro = (
            f"Low angle shot, camera below looking up at {_quem(estado, orador, 1)}, from the "
            f"knees up,{ocupado} {onde}, {olhar}, confident pose, {BOCA_FECHADA}. {SOZINHO}"
        )
        camera = "desliza"
    else:
        quadro = (
            f"Medium shot from the waist up, three-quarter view of {_quem(estado, orador, 1)}, "
            f"{ocupado} {onde}, {olhar}, {BOCA_FECHADA}, expressive hands. {SOZINHO}"
        )
        camera = "desliza"
    return Tomada(
        tipo, orador, visiveis, quadro, _falando(estado, orador, pose), camera, boca=True
    )
