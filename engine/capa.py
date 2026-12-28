"""
Capa do episódio para postar: um quadro forte do vídeo, o título, o número e o nome da série.

Sem IA no texto (o gerador inventa letras) e sem placa: o texto é composto aqui, com as mesmas
fontes das legendas. O vertical de 1080×1920 serve a Reels, TikTok e Shorts; o que importa fica
dentro da faixa que a grade do perfil não corta.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

LARGURA, ALTURA = 1080, 1920
# a grade dos perfis mostra o meio da capa (3:4): o texto não passa daqui
TOPO_SEGURO, BASE_SEGURA = 260, 1660
FONTES = Path(__file__).resolve().parents[1] / "public" / "fonts"
AMARELO, BRANCO, PRETO = (255, 214, 10), (255, 255, 255), (10, 10, 16)
# quem olha para a câmera de perto prende mais que um plano aberto
_PLANOS_BONS = ("Close", "Contra-plongée", "Plano médio")


class CapaError(RuntimeError):
    """Falta um quadro ou a biblioteca de imagem para montar a capa."""


def candidatos(pasta_do_episodio: Path) -> list[Path]:
    """Os quadros que rendem capa, os de rosto primeiro e na ordem do episódio."""
    cenas = pasta_do_episodio / "cenas"
    try:
        planos = json.loads((cenas / "planos.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    achados, resto = [], []
    for plano in planos:
        arquivo = cenas / plano.get("quadro", "")
        if arquivo.is_file():
            (achados if plano.get("plano") in _PLANOS_BONS else resto).append(arquivo)
    return achados + resto


def _fonte(nome: str, tamanho: int):
    from PIL import ImageFont

    return ImageFont.truetype(str(FONTES / f"{nome}-latin.woff2"), tamanho)


def _linhas(texto: str, fonte, largura: int) -> list[str]:
    linhas: list[str] = []
    for palavra in texto.split():
        tentativa = f"{linhas[-1]} {palavra}" if linhas else palavra
        if linhas and fonte.getlength(tentativa) <= largura:
            linhas[-1] = tentativa
        else:
            linhas.append(palavra)
    return linhas


def montar(imagem: Path, serie: str, numero: int, titulo: str, destino: Path) -> Path:
    """Desenha a capa sobre o quadro e grava o JPEG."""
    try:
        from PIL import Image, ImageDraw, ImageOps
    except ImportError as e:
        raise CapaError("Para a capa é preciso o Pillow: pip install pillow") from e

    fundo = ImageOps.fit(Image.open(imagem).convert("RGB"), (LARGURA, ALTURA), Image.LANCZOS)
    # escurece o pé para o título ler sobre qualquer quadro
    sombra = Image.new("L", (1, ALTURA), 0)
    for y in range(ALTURA):
        sombra.putpixel((0, y), int(225 * min(1.0, max(0.0, (y - 900) / 620))))
    fundo = Image.composite(Image.new("RGB", fundo.size, PRETO), fundo, sombra.resize(fundo.size))
    tela = ImageDraw.Draw(fundo)

    faixa = _fonte("ArchivoBlack", 44)
    nome = serie.upper()
    largura_nome = tela.textlength(nome, font=faixa)
    esquerda = (LARGURA - largura_nome) / 2
    tela.rounded_rectangle(
        [esquerda - 34, TOPO_SEGURO, esquerda + largura_nome + 34, TOPO_SEGURO + 84],
        radius=42, fill=PRETO,
    )
    tela.text((LARGURA / 2, TOPO_SEGURO + 42), nome, font=faixa, fill=AMARELO, anchor="mm")

    texto = titulo.upper()
    tamanho = 176
    while True:
        grande = _fonte("Anton", tamanho)
        linhas = _linhas(texto, grande, LARGURA - 150)
        cabe = len(linhas) <= 3 and all(grande.getlength(l) <= LARGURA - 150 for l in linhas)
        if cabe or tamanho <= 80:
            break
        tamanho -= 8
    passo = int(tamanho * 1.12)
    topo_do_titulo = BASE_SEGURA - 150 - passo * len(linhas)
    for i, linha in enumerate(linhas):
        tela.text(
            (LARGURA / 2, topo_do_titulo + passo * i + passo / 2), linha, font=grande,
            anchor="mm", fill=AMARELO if i == len(linhas) - 1 else BRANCO,
            stroke_width=max(6, tamanho // 18), stroke_fill=PRETO,
        )

    selo = _fonte("ArchivoBlack", 56)
    rotulo = f"EPISÓDIO {numero}"
    meia = tela.textlength(rotulo, font=selo) / 2 + 44
    centro = BASE_SEGURA - 60
    tela.rounded_rectangle(
        [LARGURA / 2 - meia, centro - 52, LARGURA / 2 + meia, centro + 52], radius=52, fill=AMARELO,
    )
    tela.text((LARGURA / 2, centro), rotulo, font=selo, fill=PRETO, anchor="mm")

    destino.parent.mkdir(parents=True, exist_ok=True)
    fundo.save(destino, "JPEG", quality=92)
    return destino


def gerar(
    pasta_do_episodio: Path, serie: str, numero: int, titulo: str, *,
    proxima: bool = False, copia: Optional[Path] = None,
) -> Path:
    """
    A capa em `capa_social.jpg`, na pasta do episódio. `proxima` troca o quadro pelo seguinte
    da fila; `copia` deixa outra ao lado do vídeo, para achar na hora de postar.
    """
    fila = candidatos(pasta_do_episodio)
    if not fila:
        raise CapaError("Este episódio ainda não tem quadros desenhados.")
    registro = pasta_do_episodio / "capa_social.txt"
    try:
        atual = int(registro.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        atual = 0
    atual = (atual + 1 if proxima else atual) % len(fila)
    destino = montar(fila[atual], serie, numero, titulo, pasta_do_episodio / "capa_social.jpg")
    registro.write_text(str(atual), encoding="utf-8")
    if copia:
        copia.parent.mkdir(parents=True, exist_ok=True)
        copia.write_bytes(destino.read_bytes())
    return destino
