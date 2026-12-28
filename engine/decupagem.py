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
}
# a pose que age sobre o outro: sem ele no quadro, a capa vai parar numa cadeira vazia
_NO_OUTRO = re.compile(r"\b(for|over|behind|off|around|on top of)\s+(her|him|them)\b")
# mexendo no corpo do outro, o por cima do ombro e o plano de perto desenhavam alguém duas vezes
_NO_CORPO = re.compile(  # o verbo importa: "o penacho na cabeça dela" é a própria, não é ofício
    r"\b(cutting|trimming|snipping|combing|brushing|washing|drying|styling|shaving|painting|"
    r"touching|fixing)\b[^.]*\b(her|his|their)\s+(head|hair|feathers|fur|face|beak|neck|"
    r"shoulders)\b"
)
# "a cabeça dela" o modelo de imagem punha no próprio barbeiro: apontar a imagem resolveu
_NA_CABECA = re.compile(r"\b(her|his|their) (head|hair)\b")
# pedir "mãos expressivas" a uma ave dava mão de gente na ponta da asa
_AVE = re.compile(
    r"\b(owl|bird|parrot|toucan|duck|chicken|hen|rooster|penguin|crow|eagle|goose|peacock|"
    r"macaw|parakeet|swan|flamingo|hummingbird|pigeon|dove|seagull|hawk|stork|heron)\b"
)
_SENTADO = re.compile(r"\b(sit|sits|sitting|seated)\b")
_DE_PE = re.compile(r"\b(stand|stands|standing)\b")
# "bem à esquerda" só servia para deixar lugar a quem saiu do quadro
_NO_LADO = re.compile(r"^(far )?(to|on) the (left|right)( side)?( of the frame)?,\s*")
# quem está de capa continua de capa no plano de perto
_DE_CAPA = re.compile(r"\bunder\b[^,]*\bcape\b")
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
# o quadro de partida tem a boca fechada: aberta, o modelo de vídeo a deixa aberta no
# silêncio. Quem abre a boca no tempo da fala é o `boca.py`
BOCA_FECHADA = "mouth (or beak) closed, about to speak"
# no close o modelo de imagem ignora a frase acima e abre um sorriso; esta redação fecha
BOCA_SELADA = "mouth shut, not talking, no teeth and no tongue, serious pensive face"
# sem isto o modelo de imagem repete o personagem no espelho ou no canto do quadro
SOZINHO = (
    "Exactly one character in the whole image: no second character, no copy, no reflection."
)
# só "from the waist up" o modelo de imagem ignorava e desenhava o corpo inteiro
CINTURA = "framed from the waist up, the hips and legs cut off by the bottom edge of the frame"
# vai na frente do pedido: com o ofício primeiro, quem falava olhava para as mãos e a boca sumia
FALA_TRABALHANDO = (
    "The character ({quem}) talks while working, head up and face toward the camera, the mouth "
    "opening wide and closing on every word."
)
# o modelo de fala virava quem ouve de frente, para ter mais um rosto para mexer
OUVINTE = (
    "The other character ({quem}) only listens: it keeps its back to the camera the whole time "
    "and its head never turns."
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
    deve_acao: bool = False  # a cena tem ofício e o plano dele ainda não apareceu
    abriu: str = ""  # quem falou primeiro na cena: é citado primeiro no plano do ofício
    lados: dict = field(default_factory=dict)

    def posicionar(self, presentes: list) -> None:
        """O lado é de quem entra primeiro; só muda se dois do mesmo plano o dividiriam."""
        ocupados: set = set()
        for ident in presentes:
            self.lado(ident)
            vaga = min(self.lados[ident], len(LADOS) - 1)
            if vaga in ocupados:  # elenco grande: o quarto personagem caía em cima do terceiro
                vaga = next((i for i in range(len(LADOS)) if i not in ocupados), vaga)
                self.lados[ident] = vaga
            ocupados.add(vaga)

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


def e_ave(aparencia: str) -> bool:
    return bool(_AVE.search(aparencia))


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
    if _AVE.search(estado.elenco[orador]):
        # bico só se vê de perto: nada de plano aberto, de costas ou cortar para quem ouve
        if _forte(texto) and estado.ultimo != "close":
            return "close"
        giro = ("medio", "close", "baixo")
        tipo = giro[estado.alternancia % len(giro)]
        if tipo == estado.ultimo:
            estado.alternancia += 1
            tipo = giro[estado.alternancia % len(giro)]
        estado.alternancia += 1
        return tipo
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
    ocupado = pose.rstrip(". ")
    if e_ave(estado.elenco[ident]):  # "gesticular com as asas" virava voo
        corpo = "the wings stay folded close to the body"
        corpo = f"while {ocupado}: {corpo}" if ocupado else corpo
        return (
            f"The character ({estado.elenco[ident]}) is speaking to someone off screen with "
            f"energy, {olhar}: lively head nods and tilts, blinking, {corpo}. {PARADO}"
        )
    if ocupado:
        corpo = f"while busy {ocupado}: the hands keep working slowly"
    else:
        corpo = "gentle hand gestures"
    return (
        f"The character ({estado.elenco[ident]}) is talking to someone off screen, {olhar}: "
        "the mouth (or beak) opens and closes with each word, natural head movements, "
        f"{corpo}, blinking. {PARADO}"
    )


def _no_outro(pose: str, alvo: int, onde: str = "") -> str:
    """Quem age na cabeça do outro aponta para ele, senão penteava a si mesmo."""
    if not _NO_CORPO.search(pose):  # "segurando a própria cabeça" não é ofício
        return pose
    return _NA_CABECA.sub(
        f"the head of the character from image {alvo}{onde}, both arms reaching forward and down",
        pose,
    )


def _trabalho(estado: Estado, visiveis: list, acao: str, poses: dict, detalhe: bool) -> tuple:
    """Os pedidos do plano que mostra o ofício acontecendo, com a fala por cima."""
    feitos = [str(poses.get(p) or "").rstrip(". ") for p in visiveis]
    if len(feitos) == 2:  # com três não dá para saber de quem é a cabeça
        feitos = [_no_outro(feito, 2 - i) for i, feito in enumerate(feitos)]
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
        f"{acao} Slow, small and precise movements of the arms and hands. Whatever is held keeps "
        f"its shape and size and stays in the hands. Everyone stays in the same place. {PARADO}"
    )
    return quadro, movimento


def _abertura(estado: Estado, orador: str, outros: list, poses: dict) -> str:
    """O começo do pedido de movimento de quem fala trabalhando."""
    frases = [FALA_TRABALHANDO.format(quem=estado.elenco[orador])]
    frases += [
        OUVINTE.format(quem=estado.elenco[p])
        for p in outros
        if not _SENTADO.search(str(poses.get(p) or ""))  # sentado de costas não vira
    ]
    return " ".join(frases)


def _quem_aparece_junto(orador: str, outros: list, poses: dict) -> list:
    """
    Quem entra no plano de quem fala trabalhando: sai quem só ouve em pé.

    O modelo de fala virava a cabeça dele, às vezes com outra cara. Se o ofício é nele, fica.
    """
    feito = str(poses.get(orador) or "")
    if _NO_CORPO.search(feito) or _NO_OUTRO.search(feito):
        return outros
    return [p for p in outros if not _DE_PE.search(str(poses.get(p) or ""))]


def _sozinho_trabalhando(estado: Estado, orador: str, poses: dict) -> tuple:
    """Os pedidos de quem fala trabalhando sem mais ninguém no quadro."""
    pose = _NO_LADO.sub("", _sem_espelho(str(poses.get(orador) or "").rstrip(". "))) or "working"
    # da cintura para cima: de corpo inteiro ele saía em pé em cima do móvel do cenário
    quadro = (
        "Waist-up medium shot of the work in progress, the hands and what they hold in frame, the "
        "legs out of frame. Facing the camera, in sharp focus, "
        f"{_quem(estado, orador, 1)}, {pose}, the face clearly visible, head held up and level, "
        f"eyes on the viewer and not down at the hands, {BOCA_FECHADA}. {SOZINHO} "
        "Correct anatomy, two arms or wings each."
    )
    movimento = (
        f"{FALA_TRABALHANDO.format(quem=estado.elenco[orador])} The character is {pose}. "
        "Slow, small and precise movements of the arms and hands. Whatever is held keeps its "
        f"shape and size and stays in the hands. {PARADO}"
    )
    return quadro, movimento


def _trabalho_falando(estado: Estado, orador: str, outros: list, poses: dict) -> str:
    """
    Quem fala trabalha de frente; quem ouve aparece de costas.

    Com dois rostos de frente o modelo de fala mexia a boca dos dois.
    """
    pose = _sem_espelho(str(poses.get(orador) or "").rstrip(". "))
    if len(outros) == 1:
        pose = _no_outro(pose, 2, ", the one in the foreground")
    costas = " ".join(
        f"In the near foreground, {_quem(estado, p, i)}, "
        f"{'sitting in the chair' if _SENTADO.search(str(poses.get(p) or '')) else 'standing'} "
        "with the back turned to the camera: only the back of the head and the shoulders, the "
        "face is not visible."
        for i, p in enumerate(outros, 2)
    )
    return (
        "Over-the-shoulder medium shot of the work in progress. Facing the camera, in sharp focus, "
        f"{_quem(estado, orador, 1)}, {pose or 'working'}, the face clearly visible, head held "
        f"up and level, eyes on the viewer and not down at the hands, {BOCA_FECHADA}. {costas} "
        "Each character appears exactly once, correct anatomy, two arms "
        "or wings each."
    )


def tomada(
    estado: Estado, orador: str, presentes: list, texto: str = "", cenario: str = "",
    continuacao: bool = False, visual: str = "", acao: str = "", poses: dict | None = None,
    abre_cena: bool = False, parado: bool = False,
) -> Tomada:
    """O plano de um trecho de diálogo (uma fala, ou um pedaço de fala longa)."""
    poses = poses or {}
    estado.posicionar(presentes)
    novo_lugar = cenario != estado.lugar or not estado.ultimo
    estado.lugar = cenario
    if abre_cena:
        estado.deve_acao = bool(acao)
        estado.abriu = orador
    ave = bool(orador) and bool(_AVE.search(estado.elenco[orador]))
    if acao and presentes and not ave and (estado.deve_acao or continuacao):
        # o ofício aparece na primeira fala que não é de ave. Mãos de perto só na narração: o
        # desenho sempre mostra o rosto, e quem fala num plano desses ficava de boca fechada
        detalhe = not orador and (continuacao or (not novo_lugar and estado.aberturas % 2 == 1))
        estado.aberturas += 1 if estado.deve_acao else 0
        estado.deve_acao = False
        tipo = "detalhe" if detalhe else "acao"
        estado.ultimo = tipo
        # quem abriu a cena vem primeiro, mesmo que o ofício caia na fala seguinte
        visiveis = sorted(presentes, key=lambda p: p != estado.abriu)
        quadro, movimento = _trabalho(estado, visiveis, acao, poses, detalhe)
        fala = bool(orador)
        if fala:
            outros = [p for p in visiveis if p != orador]
            junto = _quem_aparece_junto(orador, outros, poses)
            if outros and not junto:
                quadro, movimento = _sozinho_trabalhando(estado, orador, poses)
                visiveis = [orador]
            else:
                movimento = f"{_abertura(estado, orador, junto, poses)} {movimento}"
                if junto:
                    quadro = _trabalho_falando(estado, orador, junto, poses)
                    visiveis = [orador, *junto]
        # `Movimento: parado` no roteiro: o quadro está bom e animar só deformaria
        return Tomada(
            tipo, orador, visiveis, quadro, movimento, camera="aproxima", boca=fala,
            anima=not parado,
        )
    tipo = _escolher(estado, orador, presentes, texto, continuacao, novo_lugar)
    outros = [p for p in presentes if p != orador]
    feito = str(poses.get(orador) or "")
    if tipo in ("medio", "baixo") and outros and (_NO_OUTRO.search(feito) or _NO_CORPO.search(feito)):
        tipo = "ombro"  # quem age sobre o outro não pode aparecer sozinho: mexia em si mesmo
    if tipo == "ombro" and _NO_CORPO.search(str(poses.get(orador) or "")):
        estado.ultimo = "acao"
        _quadro, movimento = _trabalho(estado, list(presentes), acao, poses, False)
        movimento = f"{_abertura(estado, orador, outros, poses)} {movimento}"
        return Tomada(
            "acao", orador, [orador, *outros], _trabalho_falando(estado, orador, outros, poses),
            movimento, camera="aproxima", boca=True, anima=not parado,
        )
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
    if tipo == "close" and (_NO_OUTRO.search(pose) or _NO_CORPO.search(pose)):
        pose = ""  # no close só há quem fala: "jogando a capa nela" vestia a capa nele
    ocupado = f" {pose}," if pose else ""
    if ave and tipo in ("medio", "baixo"):
        # do peito para cima e sem citar a cadeira: "sentada" + um lado da tela desenhava outra
        capa = (  # "wearing a cape" deixava a barra esgarçada, com pena atravessando
            " wrapped from the neck down in a plain white hairdressing cape that hides the whole "
            "body and both wings,"
            if _DE_CAPA.search(pose) else ""
        )
        angulo = (
            f"Low angle medium close-up, camera below looking up at {_quem(estado, orador, 1)},"
            if tipo == "baixo"
            else f"Medium close-up, three-quarter view of {_quem(estado, orador, 1)},"
        )
        quadro = (
            f"{angulo} from the chest up, face large in the frame,{capa} {olhar}, {BOCA_FECHADA}, "
            f"wings folded, no hands, the room softly out of focus behind. {SOZINHO}"
        )
        return Tomada(
            tipo, orador, [orador], quadro, _falando(estado, orador), "desliza", boca=True
        )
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
            f"expression in the eyes, {BOCA_FECHADA if ave else BOCA_SELADA}, shallow depth of "
            f"field. {SOZINHO}"
        )
        camera = "aproxima"
    elif tipo == "baixo":
        # com as pernas no quadro ele saía em pé em cima da cadeira, ou com duas vassouras
        quadro = (
            f"Low angle medium shot, camera below looking up at {_quem(estado, orador, 1)}, "
            f"{CINTURA},{ocupado} {onde}, {olhar}, confident pose, {BOCA_FECHADA}. {SOZINHO}"
        )
        camera = "desliza"
    else:
        gestos = (
            "wings folded calmly at the sides, no hands" if _AVE.search(estado.elenco[orador])
            else "expressive hands"
        )
        quadro = (
            f"Medium shot, three-quarter view of {_quem(estado, orador, 1)}, {CINTURA},"
            f"{ocupado} {onde}, {olhar}, {BOCA_FECHADA}, {gestos}. {SOZINHO}"
        )
        camera = "desliza"
    return Tomada(
        tipo, orador, visiveis, quadro, _falando(estado, orador, pose), camera, boca=True
    )
