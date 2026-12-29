"""
Série: tudo que precisa continuar igual de um episódio para o outro.

    series/<id>/
      serie.json             premissa, formato, estilo, estrutura, narrador,
                             personagens (voz, tom, cor) e cenários
      personagens/<id>/
        ficha.png            a referência de todo quadro (gerada ou a sua arte)
        original.png         a arte que você enviou, intocada
        voz.wav              amostra da voz
      cenarios/<id>/
        imagem.png           o lugar, que volta igual
        original.png
      episodios/ep001.md     o roteiro no formato padrão, editável à mão
      episodios/ep001/       falas, cenas e resultado.json da produção
      lixeira/               o que você removeu (nada é apagado)

Formato do episódio (`Visual:`, `Ação:` e `Movimento:` em inglês, falas em português).
`Ação:` é o trabalho que se vê na cena; `Ação <personagem>:` é o que cada um faz enquanto isso:

    # Título
    Resumo: uma frase do que acontece — é o que o próximo episódio lê.
    Gancho: o fio que fica solto para depois.
    Ideia: a sua ideia que este episódio usou.
    Evolução: Dona Coruja — admite que gostou do corte.

    ## Cena: barbearia
    Visual: the badger barber sweeps the wooden floor at sunrise
    Ação: the badger sweeps cut hair into a pile with a wide broom
    Ação texugo: holding the broom with both paws, sweeping
    Movimento: wide sweeping strokes, the camera slowly pushes in
    Em cena: texugo

    NARRADOR: Seis da manhã e a luz já está acesa.
    TEXUGO: Cliente que chega cedo senta primeiro.

Uso: `python -m engine.serie --help`.
"""
from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
import unicodedata
from pathlib import Path
from typing import Any, Callable, Iterator, Optional

from engine import ai_provedores
from engine import comfy
from engine import decupagem
from engine import editor_project as ep
from engine import capa
from engine import envolvimento
from engine import llm
from engine import pipeline as pl
from engine import qualidade_visual as qv
from engine import som
from engine import traducao
from engine import video_ia
from engine import vozes
from engine.editor_project import ProjectError, ProjectStore

RAIZ = pl.RAIZ
VERSAO = 1
FPS = video_ia.FPS
IDEIAS_POR_EPISODIO = 3
SEGUNDOS_TITULO = 2.2
PAUSA_FALA = 0.05
FOLGA_CENA = 0.25
ESPACO_MINIMO_GB = 5  # clipes, quadros e o MP4 de um episódio
SEGUNDOS_POR_FALA = 2.5  # fala curta com a pausa: o tempo pedido vira esta conta
# medido no episódio 1: 173 palavras, 54 s de voz e 57 s de vídeo
PALAVRAS_POR_SEGUNDO_DE_FALA = 3.2
PALAVRAS_POR_SEGUNDO_DE_VIDEO = 3.0  # contando as pausas entre as falas
# Um plano novo quando quem fala muda e o atual já tem este tanto.
NARRADOR = "narrador"
PASTAS = {"personagem": "personagens", "cenario": "cenarios", "objeto": "objetos"}
# Entra na descrição do cenário que tem música: o som precisa de onde sair
RADIO_EM_CENA = "A small vintage wooden radio sits on a shelf, clearly visible."
SEM_SOM = ("nenhum", "silencio", "desligado", "none", "silence", "off")
CORES = ("#FFD60A", "#4CC9F0", "#FF70A6", "#80ED99", "#FF9F1C", "#C3A6FF")
LADO_MAX_ARTE = 1536
ARTE_MAX_BYTES = 25 * 1024 * 1024
ESTILOS = {
    "animacao-3d": ("Animação 3D", video_ia.ESTILO_PADRAO),
    "desenho-2d": (
        "Desenho 2D",
        "2D cartoon animation style, clean bold outlines, flat vibrant colors, cel shading",
    ),
    "anime": ("Anime", "anime style, crisp line art, cel shading, detailed painted background"),
    "massinha": (
        "Massinha (stop motion)",
        "claymation stop motion style, handmade clay textures, soft studio lighting",
    ),
    "livro-ilustrado": (
        "Livro ilustrado",
        "children's storybook watercolor illustration, soft textures, warm colors",
    ),
    "realista": (
        "Realista",
        "photorealistic cinematic photography, natural lighting, 35mm lens, fine detail",
    ),
}
# Como o quadro é entregue: preset do núcleo Remotion, legenda e título.
ENTREGA = {
    "vertical": {
        "preset": "shorts", "limite": pl.LIMITE_SHORTS, "fonte": 72,
        # no topo da zona segura e menor: a 360 px e 88 px o título tampava os olhos na abertura
        "margem": pl.LEGENDA_MARGIN_V, "titulo": (pl.TITULO_X, 290, 72),
    },
    "horizontal": {
        "preset": "youtube-1080", "limite": None, "fonte": 56,
        "margem": 96, "titulo": (96, 80, 72),
    },
}
ESTRUTURA_PADRAO = [
    "Gancho: a primeira fala prende em 2 segundos",
    "Situação: o que o personagem quer hoje",
    "Complicação: algo atrapalha",
    "Virada: a solução ou a surpresa",
    "Fechamento: piada ou frase final e chamada para o próximo episódio",
]


class SerieError(RuntimeError):
    """Erro de série ou de roteiro, com a mensagem que o criador precisa ver."""


def raiz_series() -> Path:
    return Path(os.getenv("CLIPMIND_SERIES") or RAIZ / "series")


def chave(texto: str) -> str:
    """Nome sem acento, caixa ou pontuação: `Dona Coruja` e `dona-coruja` são o mesmo."""
    limpo = unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", limpo.lower()).strip("-")


def semente(*partes: str) -> int:
    return int.from_bytes(hashlib.sha256("|".join(partes).encode("utf-8")).digest()[:4], "big")


class Serie:
    def __init__(self, pasta: Path, dados: dict):
        self.pasta = Path(pasta)
        self.dados = dados

    # -------------------------------------------------------------- disco

    @classmethod
    def criar(
        cls, nome: str, premissa: str = "", estilo: str = "", narrador: str = "",
        formato: str = "vertical",
    ) -> "Serie":
        ident = chave(nome)
        if not ident:
            raise SerieError("A série precisa de um nome com letras ou números.")
        pasta = raiz_series() / ident
        if (pasta / "serie.json").is_file():
            raise SerieError(f"A série {ident!r} já existe em {pasta}.")
        serie = cls(pasta, {
            "versao": VERSAO,
            "id": ident,
            "nome": nome.strip(),
            "premissa": premissa.strip(),
            "formato": _formato(formato),
            "estilo": resolver_estilo(estilo),
            "estrutura": list(ESTRUTURA_PADRAO),
            "narrador": {
                "voz": vozes.validar(narrador), "tom": 0.0, "ritmo": 1.0, "cor": "#FFFFFF",
            },
            "personagens": {},
            "cenarios": {},
            "objetos": {},
        })
        for sub in ("personagens", "cenarios", "objetos", "episodios"):
            (pasta / sub).mkdir(parents=True, exist_ok=True)
        serie.salvar()
        return serie

    @classmethod
    def abrir(cls, nome: str) -> "Serie":
        pasta = raiz_series() / chave(nome)
        arquivo = pasta / "serie.json"
        if not arquivo.is_file():
            existentes = ", ".join(listar()) or "nenhuma"
            raise SerieError(f"Não achei a série {nome!r}. Existentes: {existentes}.")
        try:
            dados = json.loads(arquivo.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            raise SerieError(f"{arquivo} não é um JSON válido: {e}") from None
        if dados.get("versao") != VERSAO:
            raise SerieError(f"{arquivo} é da versão {dados.get('versao')!r}; esperada {VERSAO}.")
        dados.setdefault("objetos", {})  # série criada antes de existirem objetos
        return cls(pasta, dados)

    def salvar(self) -> None:
        self.pasta.mkdir(parents=True, exist_ok=True)
        temporario = self.pasta / "serie.json.tmp"
        temporario.write_text(
            json.dumps(self.dados, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        os.replace(temporario, self.pasta / "serie.json")

    # ----------------------------------------------------------- ajustes

    def ajustar(
        self, *, nome: str = "", premissa: Optional[str] = None, estilo: str = "",
        formato: str = "", estrutura: Optional[list[str]] = None,
        narrador: Optional[dict] = None, arco: Optional[str] = None,
        sotaque: Optional[str] = None,
    ) -> None:
        if sotaque is not None:
            self.dados["sotaque"] = vozes.validar_sotaque(sotaque)
        if arco is not None:
            self.historia["arco"] = arco.strip()[:2000]
        if nome.strip():
            self.dados["nome"] = nome.strip()
        if premissa is not None:
            self.dados["premissa"] = premissa.strip()
        if estilo.strip():
            self.dados["estilo"] = resolver_estilo(estilo)
        if formato:
            self.dados["formato"] = _formato(formato)
        if estrutura is not None:
            passos = [" ".join(str(p).split()) for p in estrutura if str(p).strip()]
            self.dados["estrutura"] = passos or list(ESTRUTURA_PADRAO)
        if narrador:
            atual = self.dados["narrador"]
            voz = vozes.validar(narrador.get("voz") or atual["voz"])
            tom = float(narrador.get("tom", atual.get("tom", 0.0)))
            ritmo = float(narrador.get("ritmo", atual.get("ritmo", 1.0)))
            _conferir_voz(tom, ritmo)
            cor = ep.normalize_color(narrador.get("cor") or atual["cor"], "cor do narrador")
            proprio = vozes.validar_sotaque(narrador.get("sotaque", atual.get("sotaque", "")))
            self.dados["narrador"] = {
                **atual, "voz": voz, "tom": tom, "ritmo": ritmo, "cor": cor, "sotaque": proprio,
            }
        self.salvar()

    # ----------------------------------------------------------- história

    @property
    def historia(self) -> dict:
        """Para onde a série vai (`arco`) e a caixa de ideias."""
        dados = self.dados.setdefault("historia", {})
        dados.setdefault("arco", "")
        dados.setdefault("ideias", [])
        return dados

    def adicionar_ideia(self, texto: str) -> dict:
        texto = " ".join(str(texto or "").split())[:400]
        if not texto:
            raise SerieError("Escreva a ideia.")
        for ideia in self.historia["ideias"]:
            if ideia["texto"] == texto and not ideia["usada_em"]:
                return ideia
        ideia = {
            "id": f"i_{hashlib.sha256(f'{texto}|{time.time_ns()}'.encode()).hexdigest()[:8]}",
            "texto": texto, "criada_em": int(time.time()), "usada_em": None,
        }
        self.historia["ideias"].append(ideia)
        self.salvar()
        return ideia

    def remover_ideia(self, ident: str) -> None:
        antes = self.historia["ideias"]
        self.historia["ideias"] = [i for i in antes if i["id"] != ident]
        if len(self.historia["ideias"]) == len(antes):
            raise SerieError("Não achei essa ideia.")
        self.salvar()

    def marcar_ideias(self, ids: list[str], episodio: Optional[str]) -> None:
        for ideia in self.historia["ideias"]:
            if ideia["id"] in ids:
                ideia["usada_em"] = episodio
        self.salvar()

    def liberar_ideias(self, episodio: str) -> None:
        """Episódio removido: o que ele tinha usado volta para a caixa."""
        usadas = [i["id"] for i in self.historia["ideias"] if i["usada_em"] == episodio]
        if usadas:
            self.marcar_ideias(usadas, None)

    # ------------------------------------------------------------- elenco

    def pasta_de(self, tipo: str, ident: str) -> Path:
        return self.pasta / PASTAS[tipo] / ident

    def ficha(self, ident: str) -> Path:
        return self.pasta_de("personagem", ident) / "ficha.png"

    def imagem_cenario(self, ident: str) -> Path:
        return self.pasta_de("cenario", ident) / "imagem.png"

    def referencia(self, tipo: str, ident: str) -> Path:
        return self.ficha(ident) if tipo == "personagem" else self.pasta_de(tipo, ident) / "imagem.png"

    def original(self, tipo: str, ident: str) -> Path:
        return self.pasta_de(tipo, ident) / "original.png"

    def _itens(self, tipo: str) -> dict:
        if tipo not in PASTAS:
            raise SerieError(f"Tipo desconhecido: {tipo!r}.")
        return self.dados[PASTAS[tipo]]

    def item(self, tipo: str, ident: str) -> dict:
        achado = self._itens(tipo).get(chave(ident))
        if achado is None:
            raise SerieError(f"Não existe {tipo} {ident!r} na série.")
        return achado

    def adicionar_personagem(
        self, ident: str, descricao: str = "", *, nome: str = "", papel: Optional[str] = None,
        genero: str = "", voz: str = "", tom: Optional[float] = None,
        ritmo: Optional[float] = None, cor: str = "", sotaque: Optional[str] = None,
    ) -> dict:
        """Cria ou altera: o que vier vazio mantém o que o personagem já tinha."""
        ident = chave(ident)
        if not ident or ident == NARRADOR:
            raise SerieError("O personagem precisa de um nome que não seja 'narrador'.")
        anterior = self.dados["personagens"].get(ident, {})
        descricao = " ".join((descricao or anterior.get("descricao", "")).split())
        if not descricao:
            raise SerieError(f"Descreva a aparência de {ident!r} (em inglês rende melhor).")
        outros = [p for i, p in self.dados["personagens"].items() if i != ident]
        usadas = [(p["voz"], p.get("tom", 0.0)) for p in [self.dados["narrador"], *outros]]
        if voz:
            voz = vozes.validar(voz)
            tom = anterior.get("tom", 0.0) if tom is None else tom
        elif anterior and not genero:
            voz = anterior["voz"]
            tom = anterior.get("tom", 0.0) if tom is None else tom
        else:
            voz, sugerido = vozes.sortear(usadas, genero)
            tom = sugerido if tom is None else tom
        ritmo = anterior.get("ritmo", 1.0) if ritmo is None else ritmo
        _conferir_voz(float(tom), float(ritmo))
        if cor:
            cor = ep.normalize_color(cor, "cor do personagem")
        ocupadas = {p.get("cor") for p in outros}
        livres = [c for c in CORES if c not in ocupadas] or list(CORES)
        pessoa = {
            **anterior,  # o que este método não mexe (voz_descricao, tentativas) continua
            "sotaque": (anterior.get("sotaque", "") if sotaque is None
                        else vozes.validar_sotaque(sotaque)),
            "nome": (nome or anterior.get("nome") or ident.replace("-", " ").title()).strip(),
            "descricao": descricao,
            "papel": (anterior.get("papel", "") if papel is None else papel).strip(),
            "voz": voz,
            "tom": float(tom),
            "ritmo": float(ritmo),
            "cor": cor or anterior.get("cor") or livres[0],
            "semente": anterior.get("semente") or semente(self.dados["id"], ident),
        }
        self.dados["personagens"][ident] = pessoa
        self.salvar()
        return pessoa

    def adicionar_cenario(
        self, ident: str, descricao: str = "", *, ambiente: Optional[str] = None,
        radio: Optional[str] = None,
    ) -> dict:
        """`ambiente` é como o lugar soa; `radio`, a música que toca ali (vazio: sem rádio)."""
        ident = chave(ident)
        anterior = self.dados["cenarios"].get(ident, {})
        descricao = " ".join((descricao or anterior.get("descricao", "")).split())
        if not ident or not descricao:
            raise SerieError("O cenário precisa de um nome e de uma descrição do lugar.")
        lugar = {
            "descricao": descricao,
            "semente": anterior.get("semente") or semente(self.dados["id"], "cenario", ident),
        }
        for campo, valor in (("ambiente", ambiente), ("radio", radio)):
            valor = anterior.get(campo, "") if valor is None else " ".join(valor.split())
            if valor:
                lugar[campo] = valor
        if anterior.get("radio_na_arte") and lugar.get("radio"):
            lugar["radio_na_arte"] = True
        self.dados["cenarios"][ident] = lugar
        self.salvar()
        return lugar

    def adicionar_objeto(self, ident: str, descricao: str = "", *, nome: str = "") -> dict:
        """Um objeto que volta igual e puxa a história: a tesoura da sorte, o troféu."""
        ident = chave(ident)
        anterior = self.dados["objetos"].get(ident, {})
        descricao = " ".join((descricao or anterior.get("descricao", "")).split())
        if not ident or not descricao:
            raise SerieError("O objeto precisa de um nome e de uma descrição.")
        peca = {
            "nome": (nome or anterior.get("nome") or ident.replace("-", " ").title()).strip(),
            "descricao": descricao,
            "semente": anterior.get("semente") or semente(self.dados["id"], "objeto", ident),
        }
        self.dados["objetos"][ident] = peca
        self.salvar()
        return peca

    def objeto_citado(self, nome: str) -> str:
        """O id do objeto que o roteiro cita pelo id ou pelo nome; vazio se não existe."""
        alvo = chave(nome)
        for ident, peca in self.dados["objetos"].items():
            if alvo in (ident, chave(peca["nome"])):
                return ident
        return ""

    def remover(self, tipo: str, ident: str) -> Path:
        """Tira da série e guarda a pasta na lixeira; nada é apagado."""
        ident = chave(ident)
        dados = self.item(tipo, ident)
        destino = self.pasta / "lixeira" / f"{time.strftime('%Y%m%d-%H%M%S')}-{tipo}-{ident}"
        destino.parent.mkdir(parents=True, exist_ok=True)
        origem = self.pasta_de(tipo, ident)
        if origem.is_dir():
            shutil.move(str(origem), str(destino))
        else:
            destino.mkdir()
        (destino / "dados.json").write_text(
            json.dumps(dados, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        del self._itens(tipo)[ident]
        self.salvar()
        return destino

    # --------------------------------------------------------------- arte

    def importar_arte(self, tipo: str, ident: str, conteudo: bytes) -> Path:
        """A sua imagem vira a referência; o original fica guardado ao lado."""
        ident = chave(ident)
        self.item(tipo, ident)
        original = self.original(tipo, ident)
        converter_arte(conteudo, original)
        referencia = self.referencia(tipo, ident)
        shutil.copyfile(original, referencia)
        self._sem_radio_na_arte(tipo, ident)
        return referencia

    def usar_original(self, tipo: str, ident: str) -> Path:
        ident = chave(ident)
        self.item(tipo, ident)
        original = self.original(tipo, ident)
        if not original.is_file():
            raise SerieError("Este item não tem arte enviada.")
        referencia = self.referencia(tipo, ident)
        shutil.copyfile(original, referencia)
        return referencia

    def gerar_arte(
        self, tipo: str, ident: str, modo: str = "novo",
        avisar: Callable[[str], None] = lambda _t: None,
    ) -> Path:
        """
        Gera a referência de novo. `novo` desenha a partir da descrição, com outra semente;
        `padronizar` redesenha a sua arte como ficha limpa de corpo inteiro; `radio` põe o
        rádio no cenário que já existe, sem mudar o resto.
        """
        ident = chave(ident)
        dados = self.item(tipo, ident)
        referencia = self.referencia(tipo, ident)
        if modo == "padronizar":
            if tipo != "personagem" or not self.original(tipo, ident).is_file():
                raise SerieError("Padronizar precisa de um personagem com arte enviada.")
        elif modo == "radio":
            if tipo != "cenario" or not referencia.is_file():
                raise SerieError("Só um cenário com imagem recebe o rádio.")
        elif modo != "novo":
            raise SerieError(f"Modo desconhecido: {modo!r} (use novo, padronizar ou radio).")
        comfy.subir(avisar)
        if referencia.is_file() or modo == "padronizar":
            dados["semente"] += 1
            self.salvar()
        estilo, cache = self.dados["estilo"], pasta_cache()
        temporario = referencia.with_name("nova.png")
        descricao = (traducao.personagem_para_ingles(dados["descricao"], avisar) if tipo == "personagem"
                     else traducao.para_ingles([dados["descricao"]], avisar)[0])
        if modo == "padronizar":
            avisar(f"redesenhando a sua arte de {dados['nome']}")
            video_ia.padronizar_personagem(
                self.original(tipo, ident), descricao, temporario,
                dados["semente"], estilo, cache,
            )
        elif tipo == "personagem":
            avisar(f"desenhando a ficha de {dados['nome']}")
            video_ia.desenhar_personagem(
                descricao, temporario, dados["semente"], estilo, cache
            )
        elif tipo == "objeto":
            avisar(f"desenhando o objeto {dados['nome']}")
            video_ia.desenhar_objeto(descricao, temporario, dados["semente"], estilo, cache)
        elif modo == "radio":
            avisar(f"pondo o rádio no cenário {ident}")
            video_ia.por_no_cenario(
                referencia, RADIO_EM_CENA, temporario, dados["semente"], estilo, cache,
                self.dados.get("formato", "vertical"),
            )
            shutil.copyfile(referencia, referencia.with_name("sem_radio.png"))
        else:
            avisar(f"desenhando o cenário {ident}")
            if dados.get("radio"):
                descricao = f"{descricao.rstrip('. ')}. {RADIO_EM_CENA}"
            video_ia.desenhar_cenario(
                descricao, temporario, dados["semente"], estilo, cache,
                self.dados.get("formato", "vertical"),
            )
        os.replace(temporario, referencia)  # só troca depois que a nova existe
        if tipo == "cenario" and dados.get("radio"):
            dados["radio_na_arte"] = True
            self.salvar()
        else:
            self._sem_radio_na_arte(tipo, ident)
        return referencia

    def _sem_radio_na_arte(self, tipo: str, ident: str) -> None:
        if self.item(tipo, ident).pop("radio_na_arte", None):
            self.salvar()

    def desenhar(
        self, personagens: list[str], cenarios: list[str],
        avisar: Callable[[str], None] = lambda _t: None, objetos: list[str] = (),
    ) -> None:
        """Desenha só o que ainda não tem imagem; o que existe é a identidade da série."""
        for ident in objetos:
            if not self.referencia("objeto", ident).is_file():
                self.gerar_arte("objeto", ident, avisar=avisar)
        for ident in personagens:
            if not self.ficha(ident).is_file():
                self.gerar_arte("personagem", ident, avisar=avisar)
        for ident in cenarios:
            lugar = self.item("cenario", ident)
            if not self.imagem_cenario(ident).is_file():
                self.gerar_arte("cenario", ident, avisar=avisar)
            elif (lugar.get("radio") and not lugar.get("radio_na_arte")
                  and not self.original("cenario", ident).is_file()):
                # arte enviada por você não é redesenhada sozinha: há um botão para isso
                self.gerar_arte("cenario", ident, "radio", avisar=avisar)

    def amostra_de_voz(self, ident: str, texto: str = "") -> Path:
        """Um WAV curto na voz do personagem (ou do narrador), para ouvir antes."""
        if ident == NARRADOR:
            voz, nome = self.dados["narrador"], "o narrador"
            destino = self.pasta / "narrador.wav"
        else:
            voz = self.item("personagem", ident)
            nome = voz["nome"]
            destino = self.pasta_de("personagem", chave(ident)) / "voz.wav"
        pedido = texto.strip()[:300]
        if not pedido and not voz["voz"].startswith("qwen:"):
            pedido = f"Oi! Eu sou {nome}. Essa é a minha voz."
        return vozes.amostra(
            voz["voz"], destino, pedido, tom=voz.get("tom", 0.0), ritmo=voz.get("ritmo", 1.0),
        )

    def criar_voz(
        self, ident: str, descricao: str, genero: str = "",
        avisar: Callable[[str], None] = lambda _t: None,
    ) -> str:
        """Uma voz só deste personagem (ou do narrador), criada pela descrição."""
        if ident != NARRADOR:
            ident = chave(ident)
            self.item("personagem", ident)
        alvo = self.dados["narrador"] if ident == NARRADOR else self.dados["personagens"][ident]
        descricao = " ".join(descricao.split())
        if not descricao:
            raise SerieError("Descreva a voz: idade, timbre, jeito de falar.")
        instrucao = descricao
        if traducao.parece_portugues(descricao):
            comfy.subir(avisar)
            instrucao = traducao.para_ingles([descricao], avisar)[0]
        # refazer tenta outra voz: a semente anda a cada pedido
        tentativa = int(alvo.get("voz_tentativa", 0)) + 1
        avisar("criando a voz na placa (o modelo leva um tempo para carregar)")
        nova = vozes.desenhar_voz(
            f"{self.dados['id']}-{ident}", descricao, genero,
            semente(self.dados["id"], f"voz-{ident}-{tentativa}"), avisar, instrucao,
            sotaque=self.sotaque_de(ident),
        )
        alvo.update(voz=nova, tom=0.0, ritmo=1.0, voz_descricao=descricao, voz_tentativa=tentativa)
        self.salvar()
        return nova

    def gravar_voz(self, ident: str, conteudo: bytes, genero: str = "") -> str:
        """A voz copiada de uma gravação enviada: timbre e sotaque de quem falou."""
        if ident != NARRADOR:
            ident = chave(ident)
            self.item("personagem", ident)
        alvo = self.dados["narrador"] if ident == NARRADOR else self.dados["personagens"][ident]
        nova = vozes.gravar_voz(f"{self.dados['id']}-{ident}", conteudo, genero)
        alvo.update(voz=nova, tom=0.0, ritmo=1.0, voz_descricao="")
        self.salvar()
        return nova

    def sotaque_de(self, quem: str) -> str:
        """O sotaque de quem fala: o dele, senão o da série, senão o neutro."""
        alvo = (self.dados["narrador"] if quem == NARRADOR
                else self.dados["personagens"].get(quem, {}))
        return alvo.get("sotaque") or self.dados.get("sotaque") or "neutro"

    def falante(self, quem: str) -> str:
        """O id de quem a linha `NOME:` cita: aceita o id ou o nome do personagem."""
        alvo = chave(quem)
        if alvo == NARRADOR:
            return NARRADOR
        for ident, pessoa in self.dados["personagens"].items():
            if alvo in (ident, chave(pessoa["nome"])):
                return ident
        return ""

    # ----------------------------------------------------------- episódios

    def episodios(self) -> list[Path]:
        return sorted((self.pasta / "episodios").glob("ep*.md"))

    def caminho_episodio(self, ref: str) -> Path:
        """Aceita `3`, `ep003`, `ep003.md` ou o caminho do arquivo."""
        texto = str(ref).strip()
        if Path(texto).is_file():
            return Path(texto)
        numero = re.fullmatch(r"(?:ep)?0*(\d+)(?:\.md)?", texto, re.IGNORECASE)
        if numero:
            alvo = self.pasta / "episodios" / f"ep{int(numero.group(1)):03d}.md"
            if alvo.is_file():
                return alvo
        existentes = ", ".join(p.stem for p in self.episodios()) or "nenhum"
        raise SerieError(f"Não achei o episódio {ref!r}. Existentes: {existentes}.")

    def proximo_episodio(self) -> Path:
        numeros = [int(m.group(1)) for p in self.episodios() if (m := re.match(r"ep(\d+)", p.stem))]
        return self.pasta / "episodios" / f"ep{max(numeros, default=0) + 1:03d}.md"


def resolver_estilo(estilo: str) -> str:
    """Aceita o id de um estilo pronto ou o texto em inglês do seu próprio estilo."""
    texto = " ".join(str(estilo or "").split())
    if not texto:
        return video_ia.ESTILO_PADRAO
    return ESTILOS[texto][1] if texto in ESTILOS else texto


def _formato(formato: str) -> str:
    nome = str(formato or "vertical")
    if nome not in ENTREGA:
        raise SerieError(f"Formato {nome!r} não existe; use {' ou '.join(ENTREGA)}.")
    return nome


def _conferir_voz(tom: float, ritmo: float) -> None:
    if not -vozes.TOM_MAX <= tom <= vozes.TOM_MAX:
        raise SerieError(f"O tom vai de -{vozes.TOM_MAX:.0f} a {vozes.TOM_MAX:.0f} semitons.")
    if not vozes.RITMO_MIN <= ritmo <= vozes.RITMO_MAX:
        raise SerieError(f"O ritmo vai de {vozes.RITMO_MIN} a {vozes.RITMO_MAX}.")


def converter_arte(conteudo: bytes, destino: Path) -> Path:
    """PNG/JPEG/WEBP do criador → PNG opaco, com no máximo `LADO_MAX_ARTE` de lado."""
    if len(conteudo) > ARTE_MAX_BYTES:
        raise SerieError(f"A imagem passa de {ARTE_MAX_BYTES // (1024 * 1024)} MB.")
    assinatura = (
        conteudo.startswith(b"\x89PNG\r\n\x1a\n") or conteudo.startswith(b"\xff\xd8\xff")
        or (conteudo[:4] == b"RIFF" and conteudo[8:12] == b"WEBP")
    )
    if not assinatura:
        raise SerieError("Envie uma imagem PNG, JPG ou WEBP.")
    destino.parent.mkdir(parents=True, exist_ok=True)
    bruto = destino.with_name("enviado.bin")
    bruto.write_bytes(conteudo)
    lado = LADO_MAX_ARTE
    # Fundo cinza claro por baixo: transparência viraria preto na referência.
    filtro = (
        f"[0:v]scale=w='min({lado},iw)':h='min({lado},ih)':force_original_aspect_ratio=decrease,"
        "format=rgba,split[arte][base];[base]drawbox=c=0xE6E6E6:t=fill:replace=1[fundo];"
        "[fundo][arte]overlay=format=auto,format=rgb24"
    )
    try:
        resultado = subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-i", str(bruto), "-filter_complex", filtro,
             "-frames:v", "1", str(destino)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
        )
    finally:
        bruto.unlink(missing_ok=True)
    if resultado.returncode != 0 or not destino.is_file():
        raise SerieError("Não consegui ler a imagem enviada; salve como PNG e tente de novo.")
    return destino


def listar() -> list[str]:
    base = raiz_series()
    return sorted(p.parent.name for p in base.glob("*/serie.json")) if base.is_dir() else []


def pasta_cache() -> Path:
    return RAIZ / "state" / "cache_ia"


# ------------------------------------------------------------------ formato

_CENA = re.compile(r"^##\s*cena\b\s*\d*\s*[:\-–—]?\s*(?P<cenario>.*?)\s*$", re.IGNORECASE)
_CAMPO = re.compile(
    r"^(?P<campo>visual|movimento|som|ambiente|r[aá]dio|a[cç][aã]o(?:[ \t]+[^:]{1,40}?)?|em cena|objetos|resumo|gancho|ideia"
    r"|evolu[cç][aã]o|dura[cç][aã]o)\s*:\s*(?P<valor>.*)$",
    re.IGNORECASE,
)
_CAMPOS_DO_TOPO = ("resumo", "gancho", "ideia", "evolucao", "duracao")
DURACAO_MIN, DURACAO_MAX = 10, 600
_FALA = re.compile(r"^(?P<quem>[^:#]{1,40}):\s*(?P<texto>.+)$")


def _anotar_topo(episodio: dict, campo: str, valor: str, serie: Serie) -> None:
    """Resumo, ganchos, ideias usadas e evolução dos personagens: a memória da história."""
    if not valor:
        return
    if campo == "resumo":
        episodio["resumo"] = valor
    elif campo == "gancho":
        episodio["ganchos"].append(valor)
    elif campo == "ideia":
        episodio["ideias"].append(valor)
    elif campo == "duracao":
        # o topo é lido mesmo com o roteiro pela metade: tempo ilegível só vale zero aqui
        try:
            episodio["duracao"] = ler_duracao(valor)
        except SerieError:
            episodio["duracao"] = 0
    else:
        partes = re.split(r"\s*(?:—|–|:| - )\s*", valor, maxsplit=1)
        quem = serie.falante(partes[0]) if len(partes) == 2 else ""
        if quem and quem != NARRADOR:
            episodio["evolucao"].append({"quem": quem, "texto": partes[1]})


def ler_duracao(valor) -> int:
    """`2:00`, `2 min`, `1min30`, `90` ou `90 s` em segundos; vazio ou `auto` = só as falas."""
    texto = str(valor or "").strip().lower()
    if texto in ("", "auto", "0"):
        return 0
    relogio = re.fullmatch(r"(\d+):([0-5]\d)", texto)
    minutos = re.fullmatch(r"(\d+)\s*(?:min|m|minutos?)\s*(?:e?\s*(\d{1,2})\s*(?:s|seg)?)?", texto)
    segundos = re.fullmatch(r"(\d+)\s*(?:s|seg|segundos?)?", texto)
    if relogio or minutos:
        partes = (relogio or minutos).groups()
        total = int(partes[0]) * 60 + int(partes[1] or 0)
    elif segundos:
        total = int(segundos.group(1))
    else:
        raise SerieError(f"Não entendi o tempo {valor!r}; escreva como 2:00, 90 s ou 2 min.")
    if not DURACAO_MIN <= total <= DURACAO_MAX:
        raise SerieError(
            f"O tempo do vídeo vai de {DURACAO_MIN} s a {DURACAO_MAX // 60} minutos."
        )
    return total


def relogio(segundos: int) -> str:
    return f"{segundos // 60}:{segundos % 60:02d}"


def definir_duracao(serie: "Serie", ref: str, valor) -> int:
    """Grava (ou apaga) a linha `Duração:` do episódio; devolve os segundos."""
    segundos = ler_duracao(valor)
    limite = ENTREGA[serie.dados.get("formato", "vertical")]["limite"]
    if limite and segundos > limite:
        raise SerieError(
            f"Vídeo vertical de Shorts vai até {relogio(int(limite))}. Para passar disso, mude "
            "o formato da série para horizontal."
        )
    arquivo = serie.caminho_episodio(ref)
    linhas = [
        linha for linha in arquivo.read_text(encoding="utf-8").splitlines()
        if not re.match(r"\s*dura[cç][aã]o\s*:", linha, re.IGNORECASE)
    ]
    if segundos:
        posicao = next((i for i, l in enumerate(linhas) if l.startswith("# ")), -1) + 1
        linhas.insert(posicao, f"Duração: {relogio(segundos)}")
    arquivo.write_text("\n".join(linhas) + "\n", encoding="utf-8")
    return segundos


def ler_cabecalho(texto: str, serie: Serie) -> dict:
    """Só o topo do episódio; vale mesmo com o roteiro ainda pela metade."""
    topo: dict = {
        "titulo": "", "resumo": "", "ganchos": [], "ideias": [], "evolucao": [], "duracao": 0,
    }
    for linha in texto.splitlines():
        linha = linha.strip()
        if _CENA.match(linha):
            break
        if linha.startswith("# ") and not topo["titulo"]:
            topo["titulo"] = linha[2:].strip()
        campo = _CAMPO.match(linha)
        if campo and chave(campo.group("campo")) in _CAMPOS_DO_TOPO:
            _anotar_topo(topo, chave(campo.group("campo")), campo.group("valor").strip(), serie)
    return topo


def memoria(serie: Serie, sem: str = "") -> dict:
    """O que os episódios já contaram: a linha do tempo e a evolução de cada um."""
    linha_do_tempo, personagens = [], {i: [] for i in serie.dados["personagens"]}
    for arquivo in serie.episodios():
        if arquivo.stem == sem:  # quem está sendo reescrito não é passado
            continue
        topo = ler_cabecalho(arquivo.read_text(encoding="utf-8"), serie)
        linha_do_tempo.append({"id": arquivo.stem, **topo})
        for item in topo["evolucao"]:
            personagens.setdefault(item["quem"], []).append(
                {"episodio": arquivo.stem, "texto": item["texto"]}
            )
    abertos = [g for ep_ in linha_do_tempo[-3:] for g in ep_["ganchos"]]
    return {"episodios": linha_do_tempo, "personagens": personagens, "ganchos_abertos": abertos}


def ler_episodio(texto: str, serie: Serie) -> dict:
    """O Markdown do episódio vira estrutura; qualquer erro aponta a linha."""
    episodio: dict = {
        "titulo": "", "resumo": "", "ganchos": [], "ideias": [], "evolucao": [], "cenas": [],
        "duracao": 0,
    }
    cena: Optional[dict] = None
    for n, linha in enumerate(texto.splitlines(), 1):
        linha = linha.strip()
        if not linha or linha.startswith("<!--"):
            continue
        if linha.startswith("# ") and cena is None:
            episodio["titulo"] = linha[2:].strip()
            continue
        inicio = _CENA.match(linha)
        if inicio:
            lugar = chave(inicio.group("cenario"))
            if lugar and lugar not in serie.dados["cenarios"]:
                raise SerieError(
                    f"Linha {n}: o cenário {lugar!r} não está na série. Cadastre com "
                    f"`cenario` ou deixe a linha como `## Cena`. Existentes: "
                    f"{', '.join(serie.dados['cenarios']) or 'nenhum'}."
                )
            cena = {"cenario": lugar, "visual": "", "acao": "", "poses": {}, "movimento": "",
                    "som": "", "ambiente": "", "radio": "", "em_cena": [], "objetos": [], "falas": []}
            episodio["cenas"].append(cena)
            continue
        campo = _CAMPO.match(linha)
        if campo:
            nome, valor = chave(campo.group("campo")), campo.group("valor").strip()
            if nome in _CAMPOS_DO_TOPO:
                if cena is not None:
                    raise SerieError(f"Linha {n}: `{campo.group('campo')}:` vai antes das cenas.")
                if nome == "duracao":
                    ler_duracao(valor)  # no roteiro, tempo mal escrito aponta o erro
                _anotar_topo(episodio, nome, valor, serie)
                continue
            if cena is None:
                raise SerieError(f"Linha {n}: `{nome}:` antes da primeira `## Cena`.")
            if nome == "em-cena":
                for item in filter(None, (v.strip() for v in valor.split(","))):
                    quem = serie.falante(item)
                    if not quem or quem == NARRADOR:
                        raise SerieError(f"Linha {n}: {item!r} não é personagem da série.")
                    cena["em_cena"].append(quem)
            elif nome == "objetos":
                for item in filter(None, (v.strip() for v in valor.split(","))):
                    peca = serie.objeto_citado(item)
                    if not peca:
                        raise SerieError(
                            f"Linha {n}: o objeto {item!r} não está na série. Existentes: "
                            f"{', '.join(serie.dados['objetos']) or 'nenhum'}."
                        )
                    cena["objetos"].append(peca)
            elif nome.startswith("acao-"):  # `Ação texugo:` é o que aquele personagem faz
                citado = campo.group("campo").split(None, 1)[1].strip()
                quem = serie.falante(citado)
                if not quem or quem == NARRADOR:
                    raise SerieError(f"Linha {n}: {citado!r} não é personagem da série.")
                cena["poses"][quem] = valor
            else:
                cena[nome] = valor
            continue
        if cena is None:
            raise SerieError(f"Linha {n}: texto antes da primeira `## Cena`: {linha[:60]!r}")
        fala = _FALA.match(linha)
        quem = serie.falante(fala.group("quem")) if fala else ""
        if not quem:
            nomes = ", ".join(["NARRADOR", *(i.upper() for i in serie.dados["personagens"])])
            raise SerieError(f"Linha {n}: comece a fala com NOME: ({nomes}). Veio {linha[:60]!r}.")
        cena["falas"].append({"quem": quem, "texto": fala.group("texto").strip()})

    if not episodio["titulo"]:
        raise SerieError("Falta o título: a primeira linha é `# Título do episódio`.")
    if not episodio["cenas"]:
        raise SerieError("O episódio não tem nenhuma `## Cena`.")
    for i, cena in enumerate(episodio["cenas"], 1):
        if not cena["visual"]:
            raise SerieError(f"Cena {i}: falta a linha `Visual:` (em inglês, o que aparece).")
        if not cena["falas"]:
            raise SerieError(f"Cena {i}: não tem nenhuma fala.")
    palavras = sum(len(f["texto"].split()) for c in episodio["cenas"] for f in c["falas"])
    estimado = palavras / PALAVRAS_POR_SEGUNDO_DE_FALA
    limite = ENTREGA[serie.dados.get("formato", "vertical")]["limite"]
    if limite and estimado > limite - 5:
        raise SerieError(
            f"~{estimado:.0f}s de fala passa do limite de Shorts ({limite:.0f}s). Corte falas "
            "ou mude o formato da série para horizontal."
        )
    episodio["estimado"] = round(estimado, 1)
    falas = sum(len(c["falas"]) for c in episodio["cenas"])
    episodio["estimado_video"] = round(
        estimado + PAUSA_FALA * falas + FOLGA_CENA * len(episodio["cenas"]), 1
    )
    return episodio


def escrever_episodio(episodio: dict, serie: Serie) -> str:
    """O inverso de `ler_episodio`: o que o LLM escreve sai no formato editável."""
    linhas = [f"# {episodio['titulo']}"]
    if episodio.get("duracao"):
        linhas.append(f"Duração: {relogio(int(episodio['duracao']))}")
    if episodio.get("resumo"):
        linhas.append(f"Resumo: {episodio['resumo']}")
    linhas += [f"Gancho: {g}" for g in episodio.get("ganchos") or []]
    linhas += [f"Ideia: {i}" for i in episodio.get("ideias") or []]
    for item in episodio.get("evolucao") or []:
        nome = serie.dados["personagens"].get(item["quem"], {}).get("nome", item["quem"])
        linhas.append(f"Evolução: {nome} — {item['texto']}")
    for i, cena in enumerate(episodio["cenas"], 1):
        lugar = f": {cena['cenario']}" if cena.get("cenario") else ""
        linhas += ["", f"## Cena {i}{lugar}", f"Visual: {cena['visual']}"]
        if cena.get("acao"):
            linhas.append(f"Ação: {cena['acao']}")
        linhas += [f"Ação {q}: {o}" for q, o in (cena.get("poses") or {}).items()]
        if cena.get("movimento"):
            linhas.append(f"Movimento: {cena['movimento']}")
        if cena.get("som"):
            linhas.append(f"Som: {cena['som']}")
        if cena.get("ambiente"):
            linhas.append(f"Ambiente: {cena['ambiente']}")
        if cena.get("radio"):
            linhas.append(f"Rádio: {cena['radio']}")
        if cena.get("em_cena"):
            linhas.append(f"Em cena: {', '.join(cena['em_cena'])}")
        if cena.get("objetos"):
            linhas.append(f"Objetos: {', '.join(cena['objetos'])}")
        linhas.append("")
        linhas += [f"{f['quem'].upper()}: {f['texto']}" for f in cena["falas"]]
    return "\n".join(linhas) + "\n"


def modelo_de_episodio(serie: Serie, titulo: str = "") -> str:
    """Esqueleto com a estrutura da série, para escrever à mão."""
    personagens = list(serie.dados["personagens"])
    quem = personagens[0] if personagens else NARRADOR
    lugar = next(iter(serie.dados["cenarios"]), "")
    cenas = [
        {
            "cenario": lugar,
            "visual": "describe in English what appears in this scene",
            "acao": "describe in English the visible work the hands are doing",
            "movimento": "describe in English what moves and how the camera moves",
            "som": "describe in English the sounds these actions make",
            "em_cena": personagens[:1],
            "falas": [{"quem": quem, "texto": passo}],
        }
        for passo in serie.dados["estrutura"]
    ]
    topo = f"# {titulo or 'Título do episódio'}\nResumo: \nGancho: \n"
    corpo = escrever_episodio({"titulo": "x", "cenas": cenas}, serie)
    return topo + corpo.split("\n", 1)[1]


# -------------------------------------------------------------------- LLM

GUIA_SECRETO = "historia_secreta.md"  # opcional, na pasta da série: a verdade por trás do mistério
GUIA_MAX = 6000
EPISODIOS_NA_MEMORIA = 30
FALAS_DE_EXEMPLO = 40
_FALAS_DO_TEXTO = re.compile(r"(?m)^([A-ZÀ-Ý][A-ZÀ-Ý0-9-]*): (.+)$")


def _esquema(serie: Serie, por_cena: int = 4) -> dict:
    ids = list(serie.dados["personagens"])
    texto = {"type": "string"}

    def objeto(campos: dict) -> dict:
        return {"type": "object", "properties": campos, "required": list(campos),
                "additionalProperties": False}

    fala = objeto({"quem": {"type": "string", "enum": [NARRADOR, *ids]}, "texto": texto})
    fazendo = objeto({"quem": {"type": "string", "enum": ids or [""]}, "o_que": texto})
    cena = objeto({
        "cenario": {"type": "string", "enum": ["", *serie.dados["cenarios"]]},
        "visual": texto,
        "acao": texto,
        "fazendo": {"type": "array", "maxItems": 3, "items": fazendo},
        "movimento": texto,
        "som": texto,
        "ambiente": texto,
        "radio": {"type": "string", "enum": ["", "off"]},
        "em_cena": {"type": "array", "items": {"type": "string", "enum": ids or [""]}},
        "objetos": {"type": "array", "maxItems": 2,
                    "items": {"type": "string", "enum": list(serie.dados["objetos"]) or [""]}},
        "falas": {"type": "array", "minItems": 1, "maxItems": por_cena, "items": fala},
    })
    evolucao = objeto({"quem": {"type": "string", "enum": ids or [""]}, "texto": texto})
    return objeto({
        "titulo": texto,
        "resumo": texto,
        "gancho": texto,
        "evolucao": {"type": "array", "maxItems": 3, "items": evolucao},
        "cenas": {"type": "array", "minItems": 3, "maxItems": 12, "items": cena},
    })


def _biblia(serie: Serie, sem: str = "", enxuta: bool = False) -> str:
    """
    Tudo que o roteirista precisa lembrar para a história seguir de onde parou.

    `enxuta` é a do modelo deste PC, que tem pouco contexto.
    """
    guia_max, quantos, exemplo = (1800, 8, 14) if enxuta else (
        GUIA_MAX, EPISODIOS_NA_MEMORIA, FALAS_DE_EXEMPLO)
    d = serie.dados
    lembrancas = memoria(serie, sem)
    depois = [e for e in lembrancas["episodios"] if sem and e["id"] > sem]
    if depois:  # reescrevendo um do meio: o que vem adiante não é passado
        passado = [e for e in lembrancas["episodios"] if e["id"] < sem]
        lembrancas = {
            "episodios": passado,
            "personagens": {q: [m for m in itens if m["episodio"] < sem]
                            for q, itens in lembrancas["personagens"].items()},
            "ganchos_abertos": [g for e in passado[-3:] for g in e["ganchos"]],
        }
    partes = [f"Série: {d['nome']}."]
    if d.get("premissa"):
        partes.append(f"Premissa: {d['premissa']}")
    if serie.historia["arco"]:
        partes.append(f"Para onde a história vai: {serie.historia['arco']}")
    segredo = serie.pasta / GUIA_SECRETO
    if segredo.is_file():
        partes.append(
            "Guia secreto do mistério (só para você manter a coerência; nunca entregue nas falas):\n"
            + segredo.read_text(encoding="utf-8").strip()[:guia_max]
        )
    narrador = serie.sotaque_de(NARRADOR)
    if narrador != "neutro":
        partes.append(
            f"O narrador fala como gente de {vozes.SOTAQUES[narrador][0]} "
            f"(ex.: {vozes.SOTAQUES[narrador][1]})."
        )
    partes.append("Personagens (use o id em `quem` e `em_cena`):")
    for ident, p in d["personagens"].items():
        papel = f" Jeito: {p['papel']}." if p.get("papel") else ""
        regiao = serie.sotaque_de(ident)
        fala = (f" Fala como gente de {vozes.SOTAQUES[regiao][0]} (ex.: {vozes.SOTAQUES[regiao][1]})."
                if regiao != "neutro" else "")
        partes.append(f"- {ident}: {p['nome']}. Aparência: {p['descricao']}.{papel}{fala}")
        partes += [
            f"    em {m['episodio']}: {m['texto']}"
            for m in lembrancas["personagens"].get(ident, [])[-6:]
        ]
    if d["cenarios"]:
        partes.append("Cenários (use o id em `cenario`, ou vazio para outro lugar):")
        partes += [f"- {i}: {c['descricao']}" for i, c in d["cenarios"].items()]
    if d.get("objetos"):
        partes.append("Objetos da série (use o id em `objetos`):")
        partes += [f"- {i}: {o['nome']}. {o['descricao']}" for i, o in d["objetos"].items()]
    partes.append("Estrutura de todo episódio, nesta ordem:")
    partes += [f"{n}. {passo}" for n, passo in enumerate(d["estrutura"], 1)]
    if lembrancas["episodios"]:
        partes.append("O que já aconteceu (continue daqui, sem repetir):")
        partes += [
            f"- {e['id']}: {e['titulo']}. {e['resumo']}" for e in lembrancas["episodios"][-quantos:]
        ]
    if lembrancas["ganchos_abertos"]:
        partes.append("Fios soltos (retome pelo menos um):")
        partes += [f"- {g}" for g in lembrancas["ganchos_abertos"]]
    if lembrancas["episodios"]:
        ultimo = serie.caminho_episodio(lembrancas["episodios"][-1]["id"])
        falas = _FALAS_DO_TEXTO.findall(ultimo.read_text(encoding="utf-8").split("## Cena", 1)[-1])
        if falas:
            partes.append(
                f"Como {ultimo.stem} soa (siga o tom e continue daqui, sem copiar as falas):"
            )
            partes += [f"{quem}: {texto}" for quem, texto in falas[-exemplo:]]
    if depois:
        partes.append("O que vem DEPOIS deste episódio (não contradiga e não adiante):")
        partes += [f"- {e['id']}: {e['titulo']}. {e['resumo']}" for e in depois[:3]]
    return "\n".join(partes)


_FALA_DE_GENTE = """- O português é o do BRASIL FALADO no dia a dia, nunca o de Portugal nem o de redação:
  "você" ou "cê", "a gente", "tá", "tô", "pra", "né", "peraí", "bora", "fala sério"; "vou voltar" em
  vez de "voltarei"; "tá fechado" em vez de "estamos fechados". Proibido "diria eu", "estou a
  fazer", "tu vais", "rapariga", "fixe" e ênclise como "digo-te".
- Se a bíblia disser de onde alguém é, as falas dele usam o vocabulário e o jeito de lá, com
  naturalidade: no máximo uma ou duas expressões por fala, sem virar caricatura.
- É CONVERSA, não texto decorado: cada fala responde à anterior. Vale interromper, hesitar,
  teimar, mudar de assunto e reagir curto ("Ué!", "Peraí.", "Hum..."). Varie o tamanho: umas
  com duas palavras, outras com dez. Ninguém explica o que já se está vendo, e nem toda fala
  é piada ou frase de efeito."""

_FORMATO_E_REGRAS = """Responda somente com um JSON neste formato, sem mais nada:
{"titulo": "...", "resumo": "...", "gancho": "...",
"evolucao": [{"quem": "id", "texto": "..."}], "cenas": [{"cenario": "id ou vazio",
"visual": "...", "acao": "...", "fazendo": [{"quem": "id", "o_que": "..."}],
"movimento": "...", "som": "...", "ambiente": "", "radio": "", "em_cena": ["id"], "objetos": [],
"falas": [{"quem": "narrador ou id", "texto": "..."}]}]}

Regras:
- Respeite a bíblia da série: mesmos personagens, mesmo jeito de falar, mesma estrutura.
- O elenco pode ser grande: use só quem a história deste episódio pede. Ninguém entra só para
  aparecer, e cada cena tem no máximo 3 em `em_cena`.
- Um episódio tem várias cenas, nunca uma só: siga a estrutura passo a passo, com conversa
  de verdade (um fala, o outro responde) e um final que fecha a piada.
- A história continua: lembre o que já aconteceu, retome os fios soltos e encaixe as ideias
  do criador no rumo da série, sem atropelar nem repetir.
- Aprofunde os personagens: cada um quer algo, reage do seu jeito e muda um pouco.
- `falas`: frases curtas (até 18 palavras). Use `narrador` para narração.
""" + envolvimento.REGRAS + _FALA_DE_GENTE + """
- `visual`: em INGLÊS, de 10 a 30 palavras: o que aparece no quadro e o que cada personagem
  está fazendo. Cite os personagens pelo id. Sem texto escrito na imagem.
- `acao`: em INGLÊS, uma frase com o trabalho ou a ação física que se VÊ na cena, com as mãos
  e os objetos (ex.: "the badger cuts the owl's head feathers with scissors and a comb while
  she sits in the barber chair under a white cape"). Toda cena mostra o ofício ou a situação
  acontecendo: nunca dois personagens só parados conversando. A ação avança de cena em cena.
  Movimentos pequenos e lentos: nada de jogar, voar, pular, correr ou bater asas, e nada solto
  no ar (penas, fios, respingos, sopro, vapor, fumaça): a IA de vídeo deforma essas coisas.
- `fazendo`: para cada personagem visível, em INGLÊS, o que o corpo e as mãos dele fazem nessa
  ação (ex.: "standing right behind her chair, cutting the feathers on top of her head with
  silver scissors"). Aqui o outro personagem é só "her", "him" ou "them", nunca o bicho nem o
  nome: citado de novo, o gerador desenha dois dele. Preencha para todos os visíveis.
- `movimento`: em INGLÊS, como essa ação se mexe, numa frase; sem explosões nem câmera se
  mexendo muito.
- `som`: em INGLÊS, o que se ouve das coisas que se veem ou acontecem NESTA cena (vassoura,
  tesoura, capa, porta). Nada de som sem origem na cena, sem vozes e sem música. Vazio se nada
  soa.
- `ambiente`: vazio; só quando a cena soa diferente do lugar (noite, chuva, amanhecer), e aí em
  INGLÊS.
- `radio`: quase sempre VAZIO (o rádio do lugar segue tocando). "off" só com a loja fechada,
  de madrugada ou num momento muito sério.
- `em_cena`: ids dos personagens visíveis, no máximo 3.
- `objetos`: ids de até 2 objetos da série que aparecem na cena, ou vazio. Use objeto para
  prender: algo que some, muda de mão, guarda um segredo ou que o público fica de olho.
- `resumo`: uma frase em português com o que aconteceu.
- `gancho`: uma frase com o que fica em aberto para o próximo episódio.
- `evolucao`: o que se descobriu ou mudou em cada personagem neste episódio (até 3 itens).
- Não invente personagens novos com fala."""

_SISTEMA = (
    "Você é roteirista-chefe de uma série animada, em português do Brasil.\n" + _FORMATO_E_REGRAS
)

_SISTEMA_MELHORAR = """Você é o editor-chefe de uma série animada, em português do Brasil. Recebe a
bíblia da série e um roteiro, e devolve o MESMO episódio mais envolvente, inteiro.
Antes de escrever, dê por dentro uma nota de 0 a 10 para a abertura, a subida de cena em cena, a
virada, o humor, o carinho e o final. Reescreva com força o que tirou menos de 9. Fala que já
prende ou já faz rir volta IGUAL, palavra por palavra: não troque por trocar. A história, os
personagens e o número de cenas continuam.
Não mostre as notas.
""" + _FORMATO_E_REGRAS


def tamanho_do_roteiro(segundos: float, passos: int) -> tuple[int, int]:
    """Quantas cenas e quantas falas enchem o tempo pedido: tempo é conversa, não silêncio."""
    falas = max(4, round(segundos / SEGUNDOS_POR_FALA))
    cenas = min(max(passos, 1), max(3, int(segundos // 4)))
    return min(12, max(cenas, round(falas / 5))), falas


# a API troca por quem sabe da fila: escrever no PC durante um vídeo derruba os dois
placa_ocupada: Callable[[], bool] = lambda: False


def _perguntar(
    serie: Serie, system: str, user: str, esquema: dict, nome: str, modelo: str,
    avisar: Callable[[str], None], sem: str = "",
) -> Any:
    """
    Pede ao redator; se um modelo falha, passa ao próximo da fila de `llm.redatores`.

    Acabou o uso grátis de todos: assume o modelo deste PC, se a placa estiver livre.
    """
    ultimo: Optional[llm.LlError] = None
    fila = llm.redatores(modelo)
    na_nuvem = not llm.na_maquina(fila[0])
    for provedor in _com_reserva(fila, avisar) if na_nuvem else fila:
        if llm.na_maquina(provedor) and comfy.no_ar():
            comfy.liberar()  # o LLM precisa da placa mais que o gerador parado
        pedido = user
        if na_nuvem and provedor not in fila:
            pedido = user.replace(_biblia(serie, sem), _biblia(serie, sem, enxuta=True))
        try:
            with llm.sem_ocupar_a_placa(provedor):
                return llm.chat_json(
                    system=system, user=pedido, temperatura=0.8, schema=esquema, nome_schema=nome,
                    p=provedor,
                )
        except llm.LlError as e:
            ultimo = e
            if na_nuvem and provedor in fila:
                llm.descansar(provedor)
                avisar(f"{provedor.modelo.rsplit('/', 1)[-1]} não respondeu: {str(e)[:120]}")
    espera = " A placa está fazendo um vídeo, então o modelo deste PC não entrou." if (
        na_nuvem and placa_ocupada()) else ""
    raise llm.LlError(
        f"Nenhum modelo do redator respondeu; tente de novo mais tarde.{espera} Último erro: {ultimo}"
    )


def _com_reserva(fila: list, avisar: Callable[[str], None]) -> Iterator[Any]:
    """
    A fila da nuvem e, só depois que ela inteira falhou, o modelo deste PC.

    Se todos falharam há pouco, o PC vai direto: insistir custaria minutos em cada etapa.
    """
    cansados = all(llm.descansando(p) for p in fila) and not placa_ocupada()
    if not cansados:
        yield from fila
    if placa_ocupada():
        return
    local = llm.reserva_local()
    if local is not None:
        avisar(f"nenhum grátis respondeu; escrevendo com o modelo deste PC ({local.modelo})")
        yield local
    if cansados:
        yield from fila


def _quem_e(serie: Serie, nome: Any) -> str:
    """O personagem que o modelo quis dizer, mesmo com uma letra trocada ("texurgo"); ou vazio."""
    certo = serie.falante(str(nome or ""))
    if certo:
        return certo
    perto = difflib.get_close_matches(
        chave(str(nome or "")), [NARRADOR, *serie.dados["personagens"]], n=1, cutoff=0.8)
    return perto[0] if perto else ""


def _arrumar(bruto: Any, serie: Serie) -> dict:
    """A resposta do modelo no formato do episódio; recusa o que a produção não aceitaria."""
    if not isinstance(bruto, dict) or not bruto.get("cenas"):
        raise SerieError("O LLM não devolveu cenas; tente de novo ou escreva em branco.")
    linha = lambda valor: " ".join(str(valor or "").split())  # noqa: E731
    cenas = []
    for crua in bruto["cenas"]:
        if not isinstance(crua, dict):
            continue
        cena = {campo: linha(crua.get(campo))
                for campo in ("cenario", "visual", "movimento", "acao", "som", "ambiente", "radio")}
        if chave(cena["cenario"]) not in serie.dados["cenarios"]:
            cena["cenario"] = ""  # lugar inventado: a cena sai pelo que o `visual` descreve
        presentes = [_quem_e(serie, i) for i in crua.get("em_cena") or []]
        cena["em_cena"] = [i for i in dict.fromkeys(presentes) if i and i != NARRADOR][:3]
        cena["objetos"] = [i for i in crua.get("objetos") or [] if i in serie.dados["objetos"]][:2]
        cena["poses"] = {
            _quem_e(serie, f.get("quem")): linha(f["o_que"])
            for f in crua.get("fazendo") or []
            if isinstance(f, dict) and f.get("o_que")
            and _quem_e(serie, f.get("quem")) not in ("", NARRADOR)
        }
        cena["falas"] = [
            {"quem": _quem_e(serie, f.get("quem")) or linha(f.get("quem")),
             "texto": linha(f.get("texto"))}
            for f in crua.get("falas") or [] if isinstance(f, dict) and linha(f.get("texto"))
        ]
        cenas.append(cena)
    gancho = linha(bruto.get("gancho"))
    episodio = {
        "titulo": linha(bruto.get("titulo")), "resumo": linha(bruto.get("resumo")),
        "ganchos": [gancho] if gancho else [], "ideias": [], "duracao": 0, "cenas": cenas,
        "evolucao": [
            {"quem": e["quem"], "texto": linha(e["texto"])}
            for e in bruto.get("evolucao") or []
            if isinstance(e, dict) and e.get("quem") in serie.dados["personagens"] and e.get("texto")
        ],
    }
    ler_episodio(escrever_episodio(episodio, serie), serie)
    return episodio


def _defeitos(episodio: dict, serie: Serie, sem: str = "", falas: int = 0) -> list[str]:
    """O que `envolvimento.conferir` acha neste roteiro, comparado com os outros da série."""
    anteriores = []
    for arquivo in serie.episodios():
        if arquivo.stem != sem:
            try:
                anteriores.append(ler_episodio(arquivo.read_text(encoding="utf-8"), serie))
            except SerieError:
                continue  # rascunho com erro não serve de comparação
    aves = {i for i, p in serie.dados["personagens"].items() if decupagem.e_ave(p["descricao"])}
    return envolvimento.conferir(episodio, NARRADOR, aves, anteriores, falas)


def _melhorar(
    episodio: dict, serie: Serie, biblia: str, esquema: dict, modelo: str,
    avisar: Callable[[str], None], *, sem: str = "", falas: int = 0, rodadas: int = 2,
) -> tuple[dict, bool]:
    """
    O editor relê o roteiro e reescreve; a versão nova só fica se não tiver mais defeitos.

    A primeira rodada acontece sempre, porque humor e tensão não se medem por regra; a segunda,
    só se ainda sobrar defeito. Devolve o melhor roteiro e se ele mudou.
    """
    defeitos, mudou = _defeitos(episodio, serie, sem, falas), False
    for rodada in range(rodadas):
        if rodada and not defeitos:
            break
        avisar(
            f"o editor está melhorando o roteiro ({len(defeitos)} ponto(s) para corrigir)"
            if defeitos else "o editor está deixando o roteiro mais envolvente"
        )
        atuais = sum(len(c["falas"]) for c in episodio["cenas"])
        pedido = [
            biblia, "", "O roteiro a melhorar:", "", escrever_episodio(episodio, serie), "",
            f"Devolva {len(episodio['cenas'])} cenas e perto de {max(atuais, falas)} falas.",
        ]
        if defeitos:
            pedido += ["Corrija sem falta:", *(f"- {d}" for d in defeitos)]
        try:
            novo = _arrumar(
                _perguntar(serie, _SISTEMA_MELHORAR, "\n".join(pedido), esquema, "revisao", modelo,
                           avisar, sem),
                serie,
            )
        except (SerieError, llm.LlError) as e:
            avisar(f"fiquei com a versão anterior: {str(e)[:160]}")
            break
        sobraram = _defeitos(novo, serie, sem, falas)
        encolheu = sum(len(c["falas"]) for c in novo["cenas"]) < atuais * 0.7
        if encolheu or len(sobraram) > len(defeitos):
            continue
        novo.update(ideias=episodio["ideias"], duracao=episodio["duracao"])
        episodio, defeitos, mudou = novo, sobraram, True
    if defeitos:
        avisar("vale conferir: " + " ".join(defeitos))
    return episodio, mudou


def escrever_com_llm(
    serie: Serie, ideia: str = "", segundos: float = 45.0, modelo: str = "",
    ideias: Optional[list[str]] = None, avisar: Callable[[str], None] = lambda _t: None,
) -> Path:
    """
    Escreve o próximo episódio a partir do que a série já contou e salva como `epNNN.md`.

    São duas etapas: o redator escreve e o editor melhora. `ideia` entra na caixa e neste
    episódio. `ideias` são os ids escolhidos da caixa; sem eles entram as pendentes mais antigas.
    """
    if not serie.dados["personagens"]:
        raise SerieError("Cadastre ao menos um personagem antes de pedir roteiro.")
    nova = serie.adicionar_ideia(ideia) if ideia.strip() else None
    pendentes = [i for i in serie.historia["ideias"] if not i["usada_em"]]
    if ideias is None:
        escolhidas = pendentes[:IDEIAS_POR_EPISODIO]
    else:
        escolhidas = [i for i in pendentes if i["id"] in ideias]
    if nova and nova["id"] not in [i["id"] for i in escolhidas]:
        escolhidas.append(nova)
    biblia = _biblia(serie)
    pedido = [biblia, ""]
    if escolhidas:
        pedido.append("Ideias do criador para ESTE episódio:")
        pedido += [f"- {i['texto']}" for i in escolhidas]
    else:
        pedido.append("Sem ideia nova: continue a história de onde parou.")
    quantas, falas = tamanho_do_roteiro(segundos, len(serie.dados["estrutura"]))
    por_cena = math.ceil(falas / quantas)
    palavras = int(segundos * PALAVRAS_POR_SEGUNDO_DE_VIDEO)
    pedido.append(
        f"Escreva {quantas} cenas, na ordem da estrutura, cada uma com {max(1, por_cena - 1)} a "
        f"{por_cena + 1} falas, {falas} falas no total. Some perto de {palavras} palavras de "
        f"fala ({segundos:.0f} segundos de vídeo)."
    )
    esquema = _esquema(serie, max(4, por_cena + 2))
    avisar("o redator está escrevendo o episódio")
    episodio: Optional[dict] = None
    recusa: Optional[SerieError] = None
    for _tentativa in range(2):
        bruto = _perguntar(serie, _SISTEMA, "\n".join(pedido), esquema, "episodio", modelo, avisar)
        try:
            episodio = _arrumar(bruto, serie)
        except SerieError as e:
            recusa = e
            pedido.append(f"A resposta anterior não serviu ({e}). Refaça o episódio inteiro.")
            continue
        if len(episodio["cenas"]) >= min(3, quantas):
            break
        # a CLI não recebe o schema: sem este retorno o episódio sai com uma cena só
        pedido.append(
            f"A resposta anterior veio com {len(episodio['cenas'])} cena(s). "
            f"Refaça o episódio inteiro, com {quantas} cenas."
        )
    if episodio is None:
        raise recusa or SerieError("O redator não devolveu um episódio; tente de novo.")
    episodio["ideias"] = [i["texto"] for i in escolhidas]
    episodio, _mudou = _melhorar(episodio, serie, biblia, esquema, modelo, avisar, falas=falas)
    destino = serie.proximo_episodio()
    destino.write_text(escrever_episodio(episodio, serie), encoding="utf-8")
    serie.marcar_ideias([i["id"] for i in escolhidas], destino.stem)
    return destino


def melhorar_com_llm(
    serie: Serie, ref: str, modelo: str = "", avisar: Callable[[str], None] = lambda _t: None,
) -> Path:
    """
    Deixa um episódio já escrito mais envolvente, sem contradizer os vizinhos.

    O texto anterior fica em `epNNN.bak`, ao lado.
    """
    arquivo = serie.caminho_episodio(ref)
    original = arquivo.read_text(encoding="utf-8")
    episodio = ler_episodio(original, serie)
    por_cena = max(len(c["falas"]) for c in episodio["cenas"])
    novo, mudou = _melhorar(
        episodio, serie, _biblia(serie, arquivo.stem), _esquema(serie, por_cena + 2), modelo,
        avisar, sem=arquivo.stem,
    )
    if not mudou:
        raise SerieError("A versão nova não ficou melhor; o roteiro continua como estava.")
    arquivo.with_suffix(".bak").write_text(original, encoding="utf-8")
    arquivo.write_text(escrever_episodio(novo, serie), encoding="utf-8")
    return arquivo


_SISTEMA_ALONGAR = """Você é roteirista de uma série animada, em português do Brasil, e vai
deixar um episódio mais longo com mais CONVERSA. Responda somente com este JSON:
{"cenas": [{"falas": [{"quem": "narrador ou id", "texto": "..."}]}]}

Regras:
- As mesmas cenas, na mesma ordem e na mesma quantidade. O que se vê em cada uma não muda:
  as falas combinam com a ação daquela cena.
- Mantenha as falas que já existem, na ordem (pode mudar de leve), e desenvolva a conversa em
  volta delas até chegar nelas: a pessoa conta, pergunta, desconfia, o outro responde.
- A história é a mesma, com o mesmo começo e o mesmo final; não invente personagem com fala.
""" + _FALA_DE_GENTE


def alongar_com_llm(
    serie: Serie, ref: str, segundos: float = 0, modelo: str = "",
    avisar: Callable[[str], None] = lambda _t: None,
) -> Path:
    """
    Escreve mais falas num episódio até o tempo pedido, sem mexer no que se vê.

    O texto anterior fica em `epNNN.bak`, ao lado.
    """
    arquivo = serie.caminho_episodio(ref)
    original = arquivo.read_text(encoding="utf-8")
    episodio = ler_episodio(original, serie)
    segundos = segundos or episodio["duracao"]
    if not segundos:
        raise SerieError("Escolha o tempo do vídeo antes de escrever mais falas.")
    if episodio["estimado_video"] >= segundos * 0.9:
        raise SerieError(
            f"O roteiro já tem fala para ~{episodio['estimado_video']:.0f}s; escolha um tempo maior."
        )
    cenas = episodio["cenas"]
    antes = sum(len(c["falas"]) for c in cenas)
    _quantas, falas = tamanho_do_roteiro(segundos, len(cenas))
    por_cena = math.ceil(falas / len(cenas))
    fala = {"type": "object", "additionalProperties": False, "required": ["quem", "texto"],
            "properties": {"quem": {"type": "string",
                                    "enum": [NARRADOR, *serie.dados["personagens"]]},
                           "texto": {"type": "string"}}}
    cena = {"type": "object", "additionalProperties": False, "required": ["falas"],
            "properties": {"falas": {"type": "array", "minItems": 1,
                                     "maxItems": por_cena + 2, "items": fala}}}
    esquema = {"type": "object", "additionalProperties": False, "required": ["cenas"],
               "properties": {"cenas": {"type": "array", "minItems": len(cenas),
                                        "maxItems": len(cenas), "items": cena}}}
    pedido = [
        _biblia(serie, arquivo.stem), "", "O episódio a alongar:", "", original, "",
        f"Devolva as {len(cenas)} cenas com {max(1, por_cena - 1)} a {por_cena + 1} falas cada, "
        f"{falas} falas no total, perto de {int(segundos * PALAVRAS_POR_SEGUNDO_DE_VIDEO)} "
        f"palavras ({segundos:.0f} segundos de vídeo). Hoje são {antes} falas.",
    ]
    novas: list[list[dict]] = []
    for _tentativa in range(2):
        bruto = _perguntar(
            serie, _SISTEMA_ALONGAR, "\n".join(pedido), esquema, "falas", modelo, avisar, arquivo.stem,
        )
        lista = bruto.get("cenas") if isinstance(bruto, dict) else None
        tentativa = [
            [
                {"quem": serie.falante(str(f.get("quem") or "")),
                 "texto": " ".join(str(f.get("texto") or "").split())}
                for f in (c.get("falas") or []) if isinstance(f, dict)
            ]
            for c in (lista or []) if isinstance(c, dict)
        ]
        tentativa = [[f for f in c if f["quem"] and f["texto"]] for c in tentativa]
        total = sum(map(len, tentativa))
        if len(tentativa) == len(cenas) and all(tentativa) and total > sum(map(len, novas)):
            novas = tentativa
        if sum(map(len, novas)) >= falas * 0.7:
            break
        pedido.append(
            f"A resposta anterior veio com {len(tentativa)} cena(s) e {total} fala(s). "
            f"São {len(cenas)} cenas e {falas} falas."
        )
    if sum(map(len, novas)) <= antes:
        raise SerieError("O LLM não escreveu mais falas; tente de novo ou escreva à mão.")
    for cena_, linhas in zip(cenas, novas):
        cena_["falas"] = linhas
    episodio["duracao"] = int(segundos)
    texto = escrever_episodio(episodio, serie)
    ler_episodio(texto, serie)
    arquivo.with_suffix(".bak").write_text(original, encoding="utf-8")
    arquivo.write_text(texto, encoding="utf-8")
    return arquivo


# ----------------------------------------------------------------- produção

def marcar_tempos(episodio: dict, duracoes: list[list[float]]) -> list[dict]:
    """
    Onde cada fala e cada cena começam, e os trechos de plano de cada cena.

    Um trecho acaba quando quem fala muda (cada um tem o próprio close) ou quando o próximo
    passaria do que um clipe cobre.
    """
    t, cenas = 0.0, []
    for cena, falas in zip(episodio["cenas"], duracoes):
        inicio, marcas, cortes = t, [], []  # corte: (começo, quem fala)
        for fala, duracao in zip(cena["falas"], falas):
            marcas.append({**fala, "inicio": round(t, 3), "duracao": duracao})
            quem = fala["quem"]
            if (
                not cortes or cortes[-1][1] != quem
                or t + duracao - cortes[-1][0] > video_ia.PLANO_MAX
            ):
                cortes.append((t, quem))
            t += duracao + PAUSA_FALA
        t = round(t - PAUSA_FALA + FOLGA_CENA, 3)

        limites = [c[0] for c in cortes[1:]] + [t]
        trechos = [
            (round(fim - desde, 3), "" if orador == NARRADOR else orador)
            for (desde, orador), fim in zip(cortes, limites)
        ]
        textos = [
            " ".join(m["texto"] for m in marcas if desde - 1e-3 <= m["inicio"] < fim - 1e-3)
            for (desde, _quem), fim in zip(cortes, limites)
        ]
        cenas.append({"inicio": round(inicio, 3), "duracao": round(t - inicio, 3),
                      "falas": marcas, "trechos": trechos, "textos": textos})
    return cenas


def _voz_de(serie: Serie, quem: str) -> dict:
    return serie.dados["narrador"] if quem == NARRADOR else serie.dados["personagens"][quem]


def _elenco_da_cena(serie: Serie, cena: dict) -> list[str]:
    visual = f"-{chave(cena['visual'])}-{chave(cena.get('acao') or '')}-"
    citados = [
        i for i, p in serie.dados["personagens"].items()
        if f"-{i}-" in visual or f"-{chave(p['nome'])}-" in visual
    ]
    falam = [f["quem"] for f in cena["falas"] if f["quem"] != NARRADOR]
    ocupados = list(cena.get("poses") or {})
    # sem corte aqui: quem fala não pode sumir; o limite por plano é da decupagem
    return list(dict.fromkeys([*cena["em_cena"], *falam, *ocupados, *citados]))


def _em_ingles(serie: Serie, roteiro: dict, avisar: Callable[[str], None]) -> None:
    """O gerador entende inglês: traduz aparências e, com o elenco por contexto, as cenas."""
    for item in roteiro["personagens"]:
        item["descricao"] = traducao.personagem_para_ingles(item["descricao"], avisar)
    lugares_pt = [i["descricao"] for i in roteiro["cenarios"]]
    for item, ingles in zip(roteiro["cenarios"], traducao.para_ingles(lugares_pt, avisar)):
        item["descricao"] = ingles
    pecas = roteiro.get("objetos") or []
    for item, ingles in zip(pecas, traducao.para_ingles([p["descricao"] for p in pecas], avisar)):
        item["descricao"] = ingles
    elenco = "\n".join(
        f"- {serie.dados['personagens'][p['nome']]['nome']}: {p['descricao']}"
        for p in roteiro["personagens"]
    )
    lugares = roteiro["cenarios"]
    linhas = [
        texto for c in roteiro["cenas"]
        for texto in (c["visual"], c["movimento"], c["acao"], c["som"], c["ambiente"],
                      c["radio"], *c["poses"].values())
    ] + [lugar[campo] for lugar in lugares for campo in ("ambiente", "radio")]
    traduzidas = iter(traducao.para_ingles(linhas, avisar, elenco))
    for cena in roteiro["cenas"]:
        cena["visual"], cena["movimento"] = next(traduzidas), next(traduzidas)
        cena["acao"], cena["som"] = next(traduzidas), next(traduzidas)
        cena["ambiente"], cena["radio"] = next(traduzidas), next(traduzidas)
        cena["poses"] = {quem: next(traduzidas) for quem in cena["poses"]}
    for lugar in lugares:
        lugar["ambiente"], lugar["radio"] = next(traduzidas), next(traduzidas)
        if lugar["radio"]:  # o rádio que toca tem de aparecer no quadro
            lugar["descricao"] = f"{lugar['descricao'].rstrip('. ')}. {RADIO_EM_CENA}"


def capa_do_episodio(serie: "Serie", ep_id: str, proxima: bool = False) -> Path:
    """A capa para postar; `proxima` troca o quadro. Sai também ao lado do vídeo."""
    arquivo = serie.pasta / "episodios" / f"{ep_id}.md"
    if not arquivo.is_file():
        raise SerieError(f"Não achei o episódio {ep_id}.")
    linhas = arquivo.read_text(encoding="utf-8").splitlines()
    titulo = next((l[2:].strip() for l in linhas if l.startswith("# ")), ep_id)
    try:
        registro = json.loads((arquivo.with_suffix("") / "resultado.json").read_text(encoding="utf-8"))
        video = Path(registro["saida"])
    except (OSError, ValueError, KeyError, TypeError):
        video = None
    return capa.gerar(
        arquivo.with_suffix(""), serie.dados["nome"], int(re.sub(r"\D", "", ep_id) or 1), titulo,
        proxima=proxima, copia=video.with_name(f"{video.stem}_capa.jpg") if video else None,
    )


def tirar_capa(video: Path, destino: Path, instante: float = 1.2) -> None:
    """O pôster do episódio; sem ele a galeria mostra o primeiro quadro."""
    destino.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-ss", str(instante), "-i", str(video),
         "-frames:v", "1", "-vf", "scale=540:-2", "-q:v", "3", str(destino)],
        capture_output=True, timeout=120,
    )


def produzir(
    serie: Serie,
    ref: str,
    *,
    store: Optional[ProjectStore] = None,
    render: bool = True,
    avisar: Callable[[str], None] = print,
) -> dict:
    """Vozes → fichas que faltam → vídeo por IA → project.json → render."""
    comeco = time.monotonic()
    arquivo = serie.caminho_episodio(ref)
    episodio = ler_episodio(arquivo.read_text(encoding="utf-8"), serie)
    for quem in {f["quem"] for c in episodio["cenas"] for f in c["falas"]}:
        vozes.validar(_voz_de(serie, quem)["voz"])  # falha antes de gastar a placa

    pasta = serie.pasta / "episodios" / arquivo.stem
    pedidos: list[dict] = []
    for i, cena in enumerate(episodio["cenas"], 1):
        for j, fala in enumerate(cena["falas"], 1):
            voz = _voz_de(serie, fala["quem"])
            pedidos.append({
                "texto": fala["texto"], "destino": pasta / "falas" / f"c{i:02d}_f{j:02d}.wav",
                "voz": voz["voz"], "tom": voz.get("tom", 0.0), "ritmo": voz.get("ritmo", 1.0),
            })
    livre = shutil.disk_usage(serie.pasta).free / 1e9
    if livre < ESPACO_MINIMO_GB:
        raise SerieError(
            f"Só há {livre:.1f} GB livres no disco da série. Libere ao menos "
            f"{ESPACO_MINIMO_GB} GB antes de produzir."
        )
    comfy.conferir_cancelamento()
    avisar(f"vozes: {len(pedidos)} fala(s)")
    prontas_todas = iter(vozes.sintetizar_lote(pedidos, avisar, reaproveitar=True))
    falas_prontas = [[next(prontas_todas) for _ in c["falas"]] for c in episodio["cenas"]]
    cenas = marcar_tempos(episodio, [[f["duracao"] for f in p] for p in falas_prontas])
    natural = cenas[-1]["inicio"] + cenas[-1]["duracao"]
    if episodio["duracao"] and natural < episodio["duracao"] * 0.8:
        avisar(
            f"o roteiro tem fala para {natural:.0f}s, menos que os {episodio['duracao']}s "
            "pedidos: escreva mais falas para chegar lá"
        )

    elenco = [_elenco_da_cena(serie, c) for c in episodio["cenas"]]
    personagens = list(dict.fromkeys(i for nomes in elenco for i in nomes))
    lugares = list(dict.fromkeys(c["cenario"] for c in episodio["cenas"] if c["cenario"]))
    objetos = list(dict.fromkeys(o for c in episodio["cenas"] for o in c.get("objetos") or []))
    serie.desenhar(personagens, lugares, avisar, objetos)

    formato = serie.dados.get("formato", "vertical")
    entrega = ENTREGA[formato]
    roteiro = {
        "titulo": episodio["titulo"],
        "formato": formato,
        "estilo": serie.dados["estilo"],
        "personagens": [
            {"nome": i, "descricao": serie.dados["personagens"][i]["descricao"],
             "imagem": serie.ficha(i)}
            for i in personagens
        ],
        "cenarios": [
            {"nome": i, "descricao": serie.dados["cenarios"][i]["descricao"],
             "imagem": serie.imagem_cenario(i),
             "ambiente": serie.dados["cenarios"][i].get("ambiente", ""),
             "radio": serie.dados["cenarios"][i].get("radio", "")}
            for i in lugares
        ],
        "objetos": [
            {"nome": i, "descricao": serie.dados["objetos"][i]["descricao"],
             "imagem": serie.referencia("objeto", i)}
            for i in objetos
        ],
        "cenas": [
            {
                "narracao": " ".join(f["texto"] for f in cena["falas"]),
                "visual": cena["visual"],
                "movimento": cena["movimento"],
                "acao": cena.get("acao") or "",
                "som": cena.get("som") or "",
                "ambiente": cena.get("ambiente") or "",
                "radio": cena.get("radio") or "",
                "poses": dict(cena.get("poses") or {}),
                "parado": chave(cena["movimento"]) == "parado",
                "cenario": cena["cenario"],
                "objetos": list(cena.get("objetos") or []),
                "personagens": nomes,
                "trechos": tempos["trechos"],
                "textos": tempos["textos"],
                # o áudio de cada fala, no tempo da cena: é o que sincroniza a boca
                "falas": [
                    {"inicio": round(marca["inicio"] - tempos["inicio"], 3),
                     "duracao": marca["duracao"], "audio": pronta["path"]}
                    for marca, pronta in zip(tempos["falas"], prontas)
                ],
            }
            for cena, nomes, tempos, prontas in zip(
                episodio["cenas"], elenco, cenas, falas_prontas
            )
        ],
    }
    comfy.subir(avisar)
    _em_ingles(serie, roteiro, avisar)
    planos = video_ia.planejar(roteiro, [c["duracao"] for c in cenas])
    avisar(f"{len(planos)} planos de vídeo para gerar na placa")
    clipes = video_ia.gerar_filme(
        roteiro, [c["duracao"] for c in cenas], pasta / "cenas",
        semente(serie.dados["id"], arquivo.stem), avisar, pasta_cache(),
    )
    _sonorizar(
        serie, roteiro, cenas, clipes, pasta,
        semente(serie.dados["id"], arquivo.stem, "som"), avisar,
    )

    loja = store or ProjectStore()
    largura, altura = video_ia.medidas(formato)["saida"]
    projeto = loja.create(
        f"{serie.dados['nome']} - {episodio['titulo']}"[:80], largura, altura, FPS
    )
    pid = projeto["id"]
    legendas = loja.project_dir(pid) / "midia"
    legendas.mkdir(parents=True, exist_ok=True)
    with loja.edit(pid, f"série: {arquivo.stem}") as vivo:
        for i, (tempos, prontas, clipe) in enumerate(zip(cenas, falas_prontas, clipes), 1):
            ep.add_clip(
                vivo, track_id="v1", source=str(Path(clipe).resolve()),
                start=tempos["inicio"], in_point=0.0, out_point=tempos["duracao"],
            )
            for j, (marca, fala) in enumerate(zip(tempos["falas"], prontas), 1):
                ep.add_clip(
                    vivo, track_id="a1", source=str(Path(fala["path"]).resolve()),
                    start=marca["inicio"],
                )
                cues = pl.agrupar_legendas(fala["palavras"])
                for cue in cues:  # o piso de 0,45 s não pode invadir a fala seguinte
                    cue["fim"] = min(cue["fim"], fala["duracao"])
                srt = pl.escrever_srt(cues, legendas / f"c{i:02d}_f{j:02d}.srt")
                ep.add_subtitle_clip(
                    vivo, track_id="s1", subtitle_path=str(srt), start=marca["inicio"],
                    font_size=entrega["fonte"], color=_voz_de(serie, marca["quem"])["cor"],
                    position=pl.LEGENDA_POSICAO, margin_v=entrega["margem"],
                )
        x, y, fonte = entrega["titulo"]
        titulo = ep.add_text_clip(
            vivo, track_id="t1", text=pl._card_queimado(episodio["titulo"], 1), start=0.0,
            duration=min(SEGUNDOS_TITULO, ep.project_duration(vivo)), font_size=fonte,
            color="white", position="personalizado", background=True,
        )
        titulo["text"]["x"], titulo["text"]["y"] = x, y
        total = ep.project_duration(vivo)

    project_json = loja.project_dir(pid) / "project.json"
    saida = None
    if render:
        comfy.conferir_cancelamento()
        avisar("montando o vídeo no Remotion")
        saida = pl.renderizar(
            project_json, formato=entrega["preset"],
            saida=RAIZ / "output" / f"{serie.dados['id']}_{arquivo.stem}.mp4",
        )
    if saida:
        tirar_capa(Path(saida), pasta / "capa.jpg")
    resumo = {
        "serie": serie.dados["id"], "episodio": arquivo.stem, "projeto_id": pid,
        "project_json": str(project_json), "duracao": total, "cenas": len(cenas),
        "planos": len(planos), "saida": str(saida) if saida else None,
        "minutos_de_producao": round((time.monotonic() - comeco) / 60, 1),
        "a_conferir": planos_a_conferir(pasta, avisar),
    }
    (pasta / "resultado.json").write_text(
        json.dumps(resumo, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    if saida:
        try:
            avisar("montando a capa para postar")
            capa_do_episodio(serie, arquivo.stem)
        except (capa.CapaError, OSError) as e:
            avisar(f"sem capa: {e}")
    return resumo


def _sonorizar(
    serie: Serie, roteiro: dict, tempos: list[dict], clipes: list[Path], pasta: Path,
    semente_base: int, avisar: Callable[[str], None],
) -> None:
    """
    Põe ambiente, rádio e sons das ações no áudio de cada clipe de cena.

    O vídeo já custou horas de placa: se o som falhar, ele sai sem, com o aviso.
    """
    if not som.disponivel():
        avisar("modelo de som ausente: o vídeo sai sem ambiente, rádio nem efeitos")
        return
    def de_fundo(texto: str) -> str:
        sem = not texto or chave(texto) in SEM_SOM
        return "" if sem else f"{texto}, very soft, no voices, no music"

    def no_radio(texto: str) -> str:
        sem = not texto or chave(texto) in SEM_SOM
        return "" if sem else f"{texto}, instrumental, no vocals"

    lugares = [
        {
            "nome": lugar["nome"],
            "ambiente": de_fundo(lugar["ambiente"] or (
                f"quiet room tone inside {lugar['descricao'].rstrip('. ')}, light everyday noise"
            )),
            "radio": no_radio(lugar["radio"]),
        }
        for lugar in roteiro["cenarios"]
    ]
    fontes: list[dict] = []  # de onde cada cena tira o ambiente e o rádio
    for n, cena in enumerate(roteiro["cenas"], 1):
        daqui = {"ambiente": cena["cenario"], "radio": cena["cenario"]}
        proprio = {"nome": f"cena{n}_{cena['cenario']}".rstrip("_")}
        for tipo, pedido in (("ambiente", de_fundo), ("radio", no_radio)):
            if cena.get(tipo):  # a cena manda: outro som, ou nenhum
                proprio[tipo] = pedido(cena[tipo])
                daqui[tipo] = proprio["nome"]
        if len(proprio) > 1:
            lugares.append(proprio)
        fontes.append(daqui)
    efeitos = [
        (f"{c['som']}, clear foley sound effect, no voices, no music" if c["som"] else "",
         t["duracao"])
        for c, t in zip(roteiro["cenas"], tempos)
    ]
    try:
        prontos, das_cenas = som.preparar(
            lugares, efeitos, serie.pasta / "som", pasta / "efeitos", semente_base,
            pasta_cache(), avisar,
        )
        for cena, fonte, marca, clipe, efeito in zip(
            roteiro["cenas"], fontes, tempos, clipes, das_cenas
        ):
            clipe = Path(clipe)
            temporario = clipe.with_name(f"{clipe.stem}_som{clipe.suffix}")
            feito = som.misturar(
                clipe, temporario, inicio=marca["inicio"], duracao=marca["duracao"],
                ambiente=(prontos.get(fonte["ambiente"]) or {}).get("ambiente"),
                radio=(prontos.get(fonte["radio"]) or {}).get("radio"), efeito=efeito,
                falas=cena["falas"],
            )
            if feito != clipe:
                os.replace(feito, clipe)
    except comfy.Cancelado:
        raise
    except (comfy.ComfyError, som.SomError, OSError, subprocess.SubprocessError) as e:
        avisar(f"não consegui sonorizar ({e}); o vídeo segue sem o som do lugar")
    finally:
        comfy.liberar()


def planos_a_conferir(pasta: Path, avisar: Callable[[str], None] = lambda _t: None) -> list[dict]:
    """
    Passa as réguas de `engine.qualidade_visual` em cada plano cru da GPU.

    Sem teto de movimento: ele foi calibrado em outra animação, e um plano bom do Wan
    mediu 35,5 contra os 40 do teto. O que se aponta é plano parado e cor que foge.
    """
    try:
        planos = json.loads((pasta / "cenas" / "planos.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        planos = []
    # só os planos deste corte: a pasta guarda sobras de versões mais longas
    nomes = [p["clipe"] for p in planos if p.get("clipe")]
    clipes = [pasta / "cenas" / n for n in nomes if (pasta / "cenas" / n).is_file()]
    clipes = clipes or sorted((pasta / "cenas").glob("bruto_*.mp4"))  # corte sem mapa
    if not clipes:
        return []
    try:
        medidas = qv.medir(clipes, teto=None)["cenas"]
    except (OSError, RuntimeError, ValueError) as e:
        avisar(f"não consegui medir os planos: {e}")
        return []
    de_proposito = {p.get("clipe") for p in planos if p.get("parado")}  # a sala vazia
    ruins = []
    for numero, (clipe, medida) in enumerate(zip(clipes, medidas), 1):
        motivos = []
        if medida["movimento"] < qv.MOVIMENTO_PISO and clipe.name not in de_proposito:
            motivos.append("quase não se mexe")
        if medida["deriva"] > qv.DERIVA_MAXIMA:
            motivos.append("as cores mudam no meio")
        if motivos:
            ruins.append({"plano": numero, "motivo": " e ".join(motivos)})
    avisar(f"controle dos planos: {len(medidas)} medidos, {len(ruins)} para conferir")
    return ruins


# ---------------------------------------------------------------------- CLI

def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m engine.serie",
        description="Séries com personagens, cenários e vozes fixos; vídeo gerado por IA.",
    )
    sub = p.add_subparsers(dest="comando", required=True)
    c = sub.add_parser("criar", help="cria uma série")
    c.add_argument("nome")
    c.add_argument("--premissa", default="", help="do que a série trata, em uma ou duas frases")
    c.add_argument(
        "--estilo", default="", help=f"{', '.join(ESTILOS)} ou seu texto em inglês"
    )
    c.add_argument("--narrador", default="", help="voz do narrador (ver `vozes`)")
    c.add_argument("--formato", choices=list(ENTREGA), default="vertical")

    sub.add_parser("listar", help="lista as séries")
    m = sub.add_parser("mostrar", help="mostra personagens, cenários e episódios")
    m.add_argument("serie")

    c = sub.add_parser("personagem", help="cria ou altera um personagem e desenha a ficha")
    c.add_argument("serie")
    c.add_argument("id")
    c.add_argument("--descricao", default="", help="aparência, em inglês")
    c.add_argument("--arte", default="", help="sua imagem PNG/JPG/WEBP deste personagem")
    c.add_argument("--nome", default="")
    c.add_argument("--papel", default=None, help="personalidade e jeito de falar")
    c.add_argument("--genero", choices=["m", "f"], default="")
    c.add_argument("--voz", default="")
    c.add_argument("--tom", type=float, default=None, help="semitons, de -8 a 8")
    c.add_argument("--ritmo", type=float, default=None, help="velocidade da fala, 0.7 a 1.4")
    c.add_argument("--cor", default="", help="cor da legenda, #RRGGBB")
    c.add_argument("--refazer", action="store_true", help="redesenha a ficha com outra semente")
    c.add_argument("--padronizar", action="store_true", help="redesenha a sua arte como ficha")
    c.add_argument("--sem-ficha", action="store_true", help="não desenha agora")

    c = sub.add_parser("capa", help="monta a capa de um episódio já desenhado")
    c.add_argument("serie")
    c.add_argument("episodio")
    c.add_argument("--proxima", action="store_true", help="troca o quadro da capa")

    c = sub.add_parser("objeto", help="cria um objeto da série e desenha a imagem")
    c.add_argument("serie")
    c.add_argument("nome")
    c.add_argument("descricao", nargs="?", default="")
    c.add_argument("--arte", default="", help="imagem sua no lugar da desenhada")

    c = sub.add_parser("cenario", help="cria um cenário fixo e desenha a imagem")
    c.add_argument("serie")
    c.add_argument("id")
    c.add_argument("--descricao", default="", help="o lugar, em inglês")
    c.add_argument("--ambiente", help="como o lugar soa; 'nenhum' deixa sem som de fundo")
    c.add_argument("--radio", help="a música que toca num rádio em cena; vazio tira o rádio")
    c.add_argument("--arte", default="", help="sua imagem deste lugar")
    c.add_argument("--refazer", action="store_true")
    c.add_argument("--sem-imagem", action="store_true")

    c = sub.add_parser("vozes", help="lista as vozes instaladas")
    c.add_argument("--amostras", default="", help="pasta onde salvar um WAV de cada voz")

    c = sub.add_parser("roteiro", help="escreve o próximo episódio (OpenCode grátis) e o melhora")
    c.add_argument("serie")
    c.add_argument("ideia", nargs="?", default="")
    c.add_argument("--segundos", type=float, default=45.0)
    c.add_argument("--modelo", default="")

    c = sub.add_parser("ideia", help="guarda uma ideia para um próximo episódio")
    c.add_argument("serie")
    c.add_argument("texto")

    c = sub.add_parser("historia", help="rumo, linha do tempo, fios soltos e ideias da série")
    c.add_argument("serie")
    c.add_argument("--arco", default=None, help="para onde a história vai")

    c = sub.add_parser("novo", help="cria o esqueleto do próximo episódio para escrever à mão")
    c.add_argument("serie")
    c.add_argument("--titulo", default="")

    c = sub.add_parser("validar", help="confere o formato de um episódio")
    c.add_argument("serie")
    c.add_argument("episodio")

    c = sub.add_parser("produzir", help="gera o vídeo do episódio")
    c.add_argument("serie")
    c.add_argument("episodio")
    c.add_argument("--sem-render", action="store_true")

    c = sub.add_parser("alongar", help="escreve mais falas até o episódio ter o tempo pedido")
    c.add_argument("serie")
    c.add_argument("episodio")
    c.add_argument("--duracao", required=True, help="tempo do vídeo: 1:00, 90 s, 2 min")
    c.add_argument("--modelo", default="")

    c = sub.add_parser("melhorar", help="deixa um episódio já escrito mais envolvente")
    c.add_argument("serie")
    c.add_argument("episodio")
    c.add_argument("--modelo", default="")
    return p


def _rodar(args: argparse.Namespace) -> None:
    if args.comando == "criar":
        serie = Serie.criar(
            args.nome, args.premissa, args.estilo, args.narrador, args.formato
        )
        print(f"série criada em {serie.pasta}")
    elif args.comando == "listar":
        print("\n".join(listar()) or "nenhuma série ainda")
    elif args.comando == "mostrar":
        serie = Serie.abrir(args.serie)
        print(json.dumps(serie.dados, ensure_ascii=False, indent=2))
        print("episódios:", ", ".join(p.stem for p in serie.episodios()) or "nenhum")
    elif args.comando == "personagem":
        serie = Serie.abrir(args.serie)
        pessoa = serie.adicionar_personagem(
            args.id, args.descricao, nome=args.nome, papel=args.papel, genero=args.genero,
            voz=args.voz, tom=args.tom, ritmo=args.ritmo, cor=args.cor,
        )
        ident = chave(args.id)
        print(f"{pessoa['nome']}: voz {pessoa['voz']} tom {pessoa['tom']:+.1f}, cor {pessoa['cor']}")
        if args.arte:
            serie.importar_arte("personagem", ident, Path(args.arte).read_bytes())
        if args.padronizar:
            serie.gerar_arte("personagem", ident, "padronizar", print)
        elif args.refazer:
            serie.gerar_arte("personagem", ident, "novo", print)
        elif not args.sem_ficha:
            serie.desenhar([ident], [], print)
        if serie.ficha(ident).is_file():
            print(f"ficha: {serie.ficha(ident)}")
    elif args.comando == "capa":
        print(f"capa: {capa_do_episodio(Serie.abrir(args.serie), args.episodio, args.proxima)}")
    elif args.comando == "objeto":
        serie = Serie.abrir(args.serie)
        serie.adicionar_objeto(args.nome, args.descricao, nome=args.nome)
        ident = chave(args.nome)
        if args.arte:
            serie.importar_arte("objeto", ident, Path(args.arte).read_bytes())
        else:
            serie.gerar_arte("objeto", ident, "novo", print)
        print(f"imagem: {serie.referencia('objeto', ident)}")
    elif args.comando == "cenario":
        serie = Serie.abrir(args.serie)
        serie.adicionar_cenario(
            args.id, args.descricao, ambiente=args.ambiente, radio=args.radio,
        )
        ident = chave(args.id)
        if args.arte:
            serie.importar_arte("cenario", ident, Path(args.arte).read_bytes())
        if args.refazer:
            serie.gerar_arte("cenario", ident, "novo", print)
        elif not args.sem_imagem:
            serie.desenhar([], [ident], print)
        if serie.imagem_cenario(ident).is_file():
            print(f"imagem: {serie.imagem_cenario(ident)}")
    elif args.comando == "vozes":
        for voz in vozes.catalogo():
            print(f"{voz['id']}  ({voz['genero']})")
            if args.amostras:
                nome = voz["id"].replace(":", "_")
                vozes.sintetizar(
                    "Oi! Essa é a minha voz. Vamos contar uma história?",
                    Path(args.amostras) / f"{nome}.wav", voz=voz["id"],
                )
    elif args.comando == "roteiro":
        serie = Serie.abrir(args.serie)
        destino = escrever_com_llm(serie, args.ideia, args.segundos, args.modelo, avisar=print)
        print(f"roteiro salvo em {destino}\nrevise e depois: produzir {serie.dados['id']} "
              f"{destino.stem}")
    elif args.comando == "ideia":
        print(f"guardada: {Serie.abrir(args.serie).adicionar_ideia(args.texto)['texto']}")
    elif args.comando == "historia":
        serie = Serie.abrir(args.serie)
        if args.arco is not None:
            serie.ajustar(arco=args.arco)
        print(_biblia(serie))
        for item in serie.historia["ideias"]:
            print(f"ideia ({item['usada_em'] or 'na caixa'}): {item['texto']}")
    elif args.comando == "novo":
        serie = Serie.abrir(args.serie)
        destino = serie.proximo_episodio()
        destino.write_text(modelo_de_episodio(serie, args.titulo), encoding="utf-8")
        print(f"esqueleto em {destino}")
    elif args.comando == "validar":
        serie = Serie.abrir(args.serie)
        arquivo = serie.caminho_episodio(args.episodio)
        episodio = ler_episodio(arquivo.read_text(encoding="utf-8"), serie)
        print(f"ok: {len(episodio['cenas'])} cenas, ~{episodio['estimado']:.0f}s de fala")
    elif args.comando == "alongar":
        serie = Serie.abrir(args.serie)
        definir_duracao(serie, args.episodio, args.duracao)
        destino = alongar_com_llm(serie, args.episodio, modelo=args.modelo, avisar=print)
        print(f"mais falas em {destino} (antes: {destino.stem}.bak)")
    elif args.comando == "melhorar":
        destino = melhorar_com_llm(
            Serie.abrir(args.serie), args.episodio, args.modelo, avisar=print,
        )
        print(f"roteiro melhorado em {destino} (antes: {destino.stem}.bak)")
    else:
        serie = Serie.abrir(args.serie)
        resumo = produzir(serie, args.episodio, render=not args.sem_render)
        print(json.dumps(resumo, ensure_ascii=False, indent=2))


def main(argv: Optional[list[str]] = None) -> int:
    pl._console_utf8()
    args = _parser().parse_args(argv)
    try:
        _rodar(args)
    except (
        SerieError, vozes.VozError, comfy.ComfyError, pl.PipelineError, ProjectError,
        llm.LlError, ai_provedores.ProvedorError,
    ) as e:
        print(f"[serie] ERRO: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
