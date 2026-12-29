"""
O que faz alguém parar de rolar o dedo: as regras do redator e a conferência delas.

`REGRAS` vai em todo pedido de roteiro. `conferir` mede no texto pronto o que dá para medir
sem opinião; o que ela aponta volta para o modelo na rodada de melhoria (`engine/serie.py`).
"""
from __future__ import annotations

import re
import unicodedata

PALAVRAS_NA_ABERTURA = 12
PALAVRAS_NO_FINAL = 14
PALAVRAS_POR_FALA = 18
PALAVRAS_NO_TITULO = 7
SEGUIDAS_DA_MESMA_PESSOA = 3

REGRAS = """- PRENDA QUEM ASSISTE. É vídeo curto: em 2 segundos a pessoa decide se fica.
  1. ABERTURA: a primeira fala é um susto, uma acusação ou uma perda, já no meio do problema, com
     até 12 palavras e terminada em "!" ou "?" ("Onze cortes de graça! Eu tô falido!"). Quem abre
     está fazendo algo com um objeto nas mãos. Nunca "bom dia", apresentação ou narrador.
  2. APOSTA: em duas falas fica claro o que se pode perder hoje.
  3. SUBIDA: cada cena piora o problema ou revela algo, e termina numa piada, num flagra ou numa
     pergunta que obriga a ver a próxima.
  4. MISTÉRIO QUE DEMORA: o episódio RESPONDE uma pergunta pequena e ABRE outra maior. O mistério
     principal da série não se resolve: no máximo uma pista nova sobre ele. Quem sabe a verdade
     foge do assunto com uma desculpa engraçada.
  5. PISTAS: retome um detalhe de episódio antigo (uma fala, um objeto, uma mania) com sentido
     novo, e plante um detalhe discreto que só vai fazer sentido depois.
  6. CARINHO: um momento curto e sincero entre dois personagens, quebrado por uma piada.
  7. FINAL: corta no susto. A última fala é de um personagem, tem até 14 palavras, termina em "!"
     ou "?" e traz um perigo ou uma revelação nova. Nunca narrador, moral, resumo ou despedida.
  8. TÍTULO: uma chamada de 3 a 6 palavras que dá curiosidade sem contar o fim ("Ela Cantou e
     Todo Mundo Fugiu").
  9. HUMOR: resposta seca, contraste e manias que voltam. Não repita piada nem frase que já saiu
     em outro episódio, a não ser para virar o sentido dela.
- Use os lugares da série: mude de cenário quando a história pedir, sem ficar tudo num só.
- As falas têm de fazer sentido juntas: não cite parente, objeto ou fato que ninguém apresentou, e
  não contradiga o que já aconteceu.
"""

_CUMPRIMENTO = re.compile(
    r"^(oi|ola|bom dia|boa tarde|boa noite|tudo bem|e ai|bem vind[oa]s?|meu nome e|eu sou)\b"
)


def _limpo(texto: str) -> str:
    sem_acento = unicodedata.normalize("NFKD", str(texto)).encode("ascii", "ignore").decode()
    return " ".join(re.findall(r"[a-z0-9]+", sem_acento.lower()))


def _palavras(texto: str) -> int:
    return len(str(texto).split())


def _forte(texto: str) -> bool:
    return str(texto).rstrip(" \"'”").endswith(("!", "?"))


def conferir(
    episodio: dict, narrador: str, aves: set[str] = frozenset(),
    anteriores: list[dict] = (), falas_pedidas: int = 0,
) -> list[str]:
    """
    Os defeitos do roteiro que tiram a pessoa do vídeo, cada um com o conserto.

    `aves` são os personagens de bico: quando um deles abre, o plano sai de longe e o começo
    fica fraco. `anteriores` são os episódios já escritos, para não repetir título nem fala.
    """
    falas = [f for c in episodio["cenas"] for f in c["falas"]]
    if not falas:
        return ["O episódio não tem falas."]
    achados = []
    primeira, ultima = falas[0], falas[-1]

    if primeira["quem"] == narrador:
        achados.append("O narrador abre o episódio: comece com um personagem já no problema.")
    elif primeira["quem"] in aves:
        achados.append(
            f"Quem abre é {primeira['quem']}, uma ave, e o plano sai de longe: dê a primeira fala "
            "a um personagem que não é ave, com um objeto nas mãos."
        )
    if _CUMPRIMENTO.match(_limpo(primeira["texto"])):
        achados.append(f"A abertura é um cumprimento ({primeira['texto']!r}): comece no susto.")
    if _palavras(primeira["texto"]) > PALAVRAS_NA_ABERTURA:
        achados.append(f"A primeira fala passa de {PALAVRAS_NA_ABERTURA} palavras: encurte.")
    if not _forte(primeira["texto"]):
        achados.append("A primeira fala não é um susto nem uma pergunta: termine em ! ou ?.")

    if ultima["quem"] == narrador:
        achados.append("O narrador fecha o episódio: corte no susto, na fala de um personagem.")
    if not _forte(ultima["texto"]) or _palavras(ultima["texto"]) > PALAVRAS_NO_FINAL:
        achados.append(
            f"A última fala não deixa vontade de ver o próximo ({ultima['texto']!r}): termine com "
            f"uma revelação ou um perigo de até {PALAVRAS_NO_FINAL} palavras, em ! ou ?."
        )
    if not any(str(g).strip() for g in episodio.get("ganchos") or []):
        achados.append("Falta o `gancho`: o que fica em aberto para o próximo episódio.")

    titulo = str(episodio.get("titulo") or "")
    if _palavras(titulo) > PALAVRAS_NO_TITULO:
        achados.append(f"O título é comprido: use até {PALAVRAS_NO_TITULO - 1} palavras.")
    if _limpo(titulo) in {_limpo(a.get("titulo", "")) for a in anteriores}:
        achados.append(f"O título {titulo!r} já foi usado: crie outro.")

    compridas = [f["texto"] for f in falas if _palavras(f["texto"]) > PALAVRAS_POR_FALA]
    if compridas:
        achados.append(f"Fala comprida demais, quebre em duas: {compridas[0]!r}.")
    # frase curta se repete em qualquer conversa ("Que foi?"); a partir de 5 palavras é cópia
    ditas = {_limpo(f["texto"]) for a in anteriores for c in a.get("cenas", []) for f in c["falas"]}
    copiadas = [f["texto"] for f in falas if _palavras(f["texto"]) >= 5 and _limpo(f["texto"]) in ditas]
    if copiadas:
        achados.append(f"Fala repetida de outro episódio, troque: {copiadas[0]!r}.")
    seguidas = 1
    for antes, depois in zip(falas, falas[1:]):
        seguidas = seguidas + 1 if antes["quem"] == depois["quem"] else 1
        if seguidas > SEGUIDAS_DA_MESMA_PESSOA:
            achados.append(f"{depois['quem']} fala sozinho por muito tempo: ponha alguém respondendo.")
            break
    paradas = [i for i, c in enumerate(episodio["cenas"], 1) if not c.get("acao")]
    if paradas:
        achados.append(f"Cena {paradas[0]} sem `acao`: mostre alguém fazendo alguma coisa.")
    if falas_pedidas and len(falas) < falas_pedidas * 0.8:
        achados.append(f"Só {len(falas)} falas; foram pedidas {falas_pedidas}.")
    return achados
