"""
API HTTP da área "Séries": personagens, cenários, vozes, roteiros e produção.

Tudo que ocupa a placa (arte, roteiro por um LLM local, vídeo) entra numa fila de um
trabalho por vez — dois modelos grandes juntos não cabem em 16 GB. O andamento é o que o
próprio motor imprime; nada é estimado.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.templating import Jinja2Templates

from engine import ai_provedores
from engine import comfy
from engine import llm
from engine import pipeline as pl
from engine import serie as sr
from engine import vozes
from engine.editor_project import STORE, ProjectError
from engine.editor_render import RenderError
from engine.youtube_editor_tools import OUTPUT_DIR

router = APIRouter()
templates = Jinja2Templates(directory="templates")

_ERROS = (
    sr.SerieError, vozes.VozError, comfy.ComfyError, pl.PipelineError, ProjectError,
    RenderError, llm.LlError, ai_provedores.ProvedorError,
)
_SERVIVEIS = {".png": "image/png", ".jpg": "image/jpeg", ".wav": "audio/wav", ".mp4": "video/mp4"}
_EPISODIO = re.compile(r"ep\d{3,}")

# ------------------------------------------------------------------- a fila

_FILA = ThreadPoolExecutor(max_workers=1, thread_name_prefix="serie")
# roteiro escrito na nuvem não usa a placa: não precisa esperar horas de vídeo
_FILA_TEXTO = ThreadPoolExecutor(max_workers=1, thread_name_prefix="texto")
_TRABALHOS: dict[str, dict] = {}
_TRAVA = threading.Lock()
_TRAVA_VOZ = threading.Lock()
_GUARDADOS = 40


def _pendentes() -> list[dict]:
    return [j for j in _TRABALHOS.values() if j["status"] in ("na fila", "rodando")]


def _placa_ocupada() -> bool:
    """Há trabalho de placa rodando ou na fila? Roteiro na nuvem não conta."""
    return any(not j.get("na_nuvem") for j in _pendentes())


sr.placa_ocupada = _placa_ocupada


def _enfileirar(tipo: str, serie: str, alvo: str, fazer: Callable[[Callable], Any]) -> dict:
    with _TRAVA:
        for j in _pendentes():
            if (j["tipo"], j["serie"], j["alvo"]) == (tipo, serie, alvo):
                return j  # o mesmo pedido já está na fila: não duplica
        trabalho = {
            "id": f"s_{uuid.uuid4().hex[:10]}", "tipo": tipo, "serie": serie, "alvo": alvo,
            "status": "na fila", "progresso": [], "erro": "", "resultado": None,
            "criado_em": time.time(), "iniciado_em": None, "terminado_em": None,
        }
        _TRABALHOS[trabalho["id"]] = trabalho
        for antigo in [i for i, j in _TRABALHOS.items() if j["status"] not in ("na fila", "rodando")]:
            if len(_TRABALHOS) <= _GUARDADOS:
                break
            _TRABALHOS.pop(antigo)
    if tipo == "roteiro" and not llm.na_maquina(llm.redatores()[0]):
        trabalho["na_nuvem"] = True
        _FILA_TEXTO.submit(_executar_na_nuvem, trabalho, fazer)
    else:
        _FILA.submit(_executar, trabalho, fazer)
    return trabalho


def _executar_na_nuvem(trabalho: dict, fazer: Callable[[Callable], Any]) -> None:
    """Sem os controles da placa: eles são globais e mexeriam no vídeo que está animando."""
    if trabalho["status"] == "cancelado":
        return
    trabalho.update(status="rodando", iniciado_em=time.time())
    try:
        resultado = fazer(trabalho["progresso"].append)
    except Exception as e:  # a fila não pode morrer
        trabalho.update(status="erro", erro=str(e) if isinstance(e, _ERROS) else f"{type(e).__name__}: {e}")
    else:
        if trabalho["status"] != "cancelado":
            trabalho.update(status="pronto", resultado=resultado)
    finally:
        trabalho["terminado_em"] = time.time()


def _manter_acordado(sim: bool) -> None:
    """No Windows, segura a suspensão enquanto este trabalho roda."""
    if os.name == "nt":
        import ctypes

        continuo, sistema = 0x80000000, 0x00000001
        ctypes.windll.kernel32.SetThreadExecutionState(continuo | (sistema if sim else 0))


def _executar(trabalho: dict, fazer: Callable[[Callable], Any]) -> None:
    if trabalho["status"] == "cancelado":
        return

    def avisar(texto: str) -> None:
        trabalho["progresso"].append(texto)

    comfy.rearmar()
    trabalho.update(status="rodando", iniciado_em=time.time())
    pl.definir_ouvinte(avisar)  # as linhas do render entram no mesmo andamento
    _manter_acordado(True)  # um episódio leva horas: o computador não pode dormir no meio
    try:
        resultado = fazer(avisar)
    except comfy.Cancelado:
        trabalho.update(status="cancelado")
    except _ERROS as e:
        trabalho.update(status="erro", erro=str(e))
    except Exception as e:  # a fila não pode morrer por um erro que ninguém previu
        trabalho.update(status="erro", erro=f"{type(e).__name__}: {e}")
    else:
        trabalho.update(status="pronto", resultado=resultado)
    finally:
        _manter_acordado(False)
        pl.definir_ouvinte(None)
        trabalho["terminado_em"] = time.time()
        if not _pendentes() and comfy.no_ar():
            comfy.liberar()  # devolve a memória da placa quando a fila esvazia


# ------------------------------------------------------------------ pedidos

async def _corpo(request: Request) -> dict:
    try:
        dados = json.loads((await request.body()).decode("utf-8") or "{}")
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise HTTPException(status_code=400, detail="O corpo precisa ser JSON válido") from None
    if not isinstance(dados, dict):
        raise HTTPException(status_code=400, detail="O corpo precisa ser um objeto JSON")
    return dados


def _numero(corpo: dict, campo: str) -> float | None:
    valor = corpo.get(campo)
    if valor in (None, ""):
        return None
    try:
        return float(valor)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail=f"`{campo}` precisa ser um número") from None


def _texto(corpo: dict, campo: str) -> str:
    return str(corpo.get(campo) or "").strip()


def _ou_400(fn: Callable[[], Any]) -> Any:
    try:
        return fn()
    except _ERROS as e:
        codigo = 404 if "Não achei" in str(e) or "Não existe" in str(e) else 400
        raise HTTPException(status_code=codigo, detail=str(e)) from None


def _abrir(sid: str) -> sr.Serie:
    if sr.chave(sid) != sid or not sid:
        raise HTTPException(status_code=404, detail="Série não encontrada")
    return _ou_400(lambda: sr.Serie.abrir(sid))


def _ident(valor: str) -> str:
    if sr.chave(valor) != valor or not valor:
        raise HTTPException(status_code=404, detail="Item não encontrado")
    return valor


def _tipo(colecao: str) -> str:
    return {"personagens": "personagem", "cenarios": "cenario", "objetos": "objeto"}[colecao]


def _url(serie: sr.Serie, arquivo: Path) -> str | None:
    """URL do arquivo com a data de modificação, para o navegador não mostrar o antigo."""
    if not arquivo.is_file():
        return None
    relativo = arquivo.relative_to(serie.pasta).as_posix()
    return f"/api/series/{serie.dados['id']}/arquivo?p={relativo}&v={arquivo.stat().st_mtime_ns}"


def _itens(serie: sr.Serie, tipo: str) -> list[dict]:
    colecao = serie.dados[sr.PASTAS[tipo]]
    saida = []
    for ident, dados in colecao.items():
        item = {
            "id": ident, **dados,
            "imagem": _url(serie, serie.referencia(tipo, ident)),
            "original": _url(serie, serie.original(tipo, ident)),
        }
        if tipo == "personagem":
            item["amostra"] = _url(serie, serie.pasta_de(tipo, ident) / "voz.wav")
        saida.append(item)
    return saida


def _arquivo_do_episodio(serie: sr.Serie, ep_id: str) -> Path:
    arquivo = serie.pasta / "episodios" / f"{ep_id}.md"
    if not _EPISODIO.fullmatch(ep_id) or not arquivo.is_file():
        raise HTTPException(status_code=404, detail="Episódio não encontrado")
    return arquivo


def _resultado(serie: sr.Serie, ep_id: str) -> dict | None:
    registro = serie.pasta / "episodios" / ep_id / "resultado.json"
    try:
        resultado = json.loads(registro.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    saida = Path(resultado.get("saida") or "")
    resultado["video"] = (
        f"/api/series/{serie.dados['id']}/episodios/{ep_id}/video?v={saida.stat().st_mtime_ns}"
        if resultado.get("saida") and saida.is_file() else None
    )
    return resultado


def _planos(serie: sr.Serie, ep_id: str) -> list[dict]:
    try:
        caminho = serie.pasta / "episodios" / ep_id / "cenas" / "planos.json"
        return json.loads(caminho.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []


def _capa(serie: sr.Serie, ep_id: str) -> str | None:
    """A capa para postar; sem ela, o pôster do vídeo ou o primeiro quadro desenhado."""
    pasta = serie.pasta / "episodios" / ep_id
    capa = _url(serie, pasta / "capa_social.jpg") or _url(serie, pasta / "capa.jpg")
    for plano in _planos(serie, ep_id):
        if capa:
            break
        capa = _url(serie, pasta / "cenas" / plano["quadro"])
    return capa


def _resumo_do_episodio(serie: sr.Serie, ep_id: str) -> dict:
    texto = _arquivo_do_episodio(serie, ep_id).read_text(encoding="utf-8")
    topo = sr.ler_cabecalho(texto, serie)
    try:
        lido = sr.ler_episodio(texto, serie)
        validacao = {"ok": True, "cenas": len(lido["cenas"]), "segundos": lido["estimado"],
                     "video": lido["estimado_video"]}
    except sr.SerieError as e:
        lido, validacao = None, {"ok": False, "erro": str(e)}
    elenco = []
    for cena in (lido or {}).get("cenas", []):
        elenco += [f["quem"] for f in cena["falas"] if f["quem"] != sr.NARRADOR] + cena["em_cena"]
    return {
        "id": ep_id, "numero": int(ep_id[2:]), "titulo": topo["titulo"] or ep_id,
        "resumo": topo["resumo"], "gancho": " ".join(topo["ganchos"]), "ideias": topo["ideias"],
        "evolucao": topo["evolucao"], "elenco": list(dict.fromkeys(elenco)),
        "validacao": validacao, "capa": _capa(serie, ep_id), "resultado": _resultado(serie, ep_id),
        "capa_social": _url(serie, serie.pasta / "episodios" / ep_id / "capa_social.jpg"),
        "duracao": topo["duracao"],
    }


def _storyboard(serie: sr.Serie, ep_id: str, texto: str) -> list[dict]:
    """Cena a cena: quem fala o quê e o que a placa já desenhou."""
    try:
        lido = sr.ler_episodio(texto, serie)
    except sr.SerieError:
        return []
    pasta = serie.pasta / "episodios" / ep_id / "cenas"
    planos, cenas = _planos(serie, ep_id), []
    for numero, cena in enumerate(lido["cenas"], 1):
        falas = []
        for fala in cena["falas"]:
            if fala["quem"] == sr.NARRADOR:
                falas.append({"nome": "Narrador", "cor": serie.dados["narrador"]["cor"],
                              "avatar": None, "texto": fala["texto"]})
                continue
            pessoa = serie.dados["personagens"][fala["quem"]]
            falas.append({"nome": pessoa["nome"], "cor": pessoa["cor"], "texto": fala["texto"],
                          "avatar": _url(serie, serie.ficha(fala["quem"]))})
        prontos = [(_url(serie, pasta / p["quadro"]), p.get("plano", ""))
                   for p in planos if p["cena"] == numero]
        quadros = [url for url, _plano in prontos if url]
        cenas.append({
            "numero": numero, "cenario": cena["cenario"], "visual": cena["visual"],
            "acao": cena.get("acao") or "", "som": cena.get("som") or "",
            "fundo": _url(serie, serie.imagem_cenario(cena["cenario"])) if cena["cenario"] else None,
            "quadros": quadros,
            "planos": [plano for url, plano in prontos if url],  # na ordem dos quadros
            "video": _url(serie, pasta / f"visual_{numero:02d}.mp4"), "falas": falas,
        })
    return cenas


def _episodio(serie: sr.Serie, ep_id: str) -> dict:
    """Tudo de um episódio: resumo, roteiro e storyboard."""
    texto = _arquivo_do_episodio(serie, ep_id).read_text(encoding="utf-8")
    return {
        **_resumo_do_episodio(serie, ep_id), "texto": texto,
        "cenas": _storyboard(serie, ep_id, texto),
    }


def _episodios(serie: sr.Serie) -> list[dict]:
    return [
        _resumo_do_episodio(serie, p.stem)
        for p in serie.episodios() if _EPISODIO.fullmatch(p.stem)
    ]


def _serie_completa(serie: sr.Serie) -> dict:
    lembrancas = sr.memoria(serie)
    return {
        "serie": {
            **serie.dados,
            "historia": serie.historia,
            "personagens": [
                {**p, "evolucao": lembrancas["personagens"].get(p["id"], [])}
                for p in _itens(serie, "personagem")
            ],
            "cenarios": _itens(serie, "cenario"),
            "objetos": _itens(serie, "objeto"),
            "pasta": str(serie.pasta),
        },
        "episodios": _episodios(serie),
        "ganchos_abertos": lembrancas["ganchos_abertos"],
    }


def _catalogo() -> dict:
    return {
        "vozes": vozes.catalogo(),
        "estilos": [{"id": i, "nome": n, "texto": t} for i, (n, t) in sr.ESTILOS.items()],
        "formatos": list(sr.ENTREGA),
        "sotaques": [{"id": i, "nome": s[0]} for i, s in vozes.SOTAQUES.items()],
    }


# ------------------------------------------------------------------- página

@router.get("/series", response_class=HTMLResponse)
async def pagina(request: Request):
    return templates.TemplateResponse(request, "series.html")


def _cartao_de_serie(serie: sr.Serie) -> dict:
    fichas = [_url(serie, serie.ficha(i)) for i in serie.dados["personagens"]]
    elenco = [
        {"nome": p["nome"], "cor": p["cor"], "imagem": f}
        for p, f in zip(serie.dados["personagens"].values(), fichas)
    ]
    episodios = serie.episodios()
    cenarios = [_url(serie, serie.imagem_cenario(i)) for i in serie.dados["cenarios"]]
    return {
        "id": serie.dados["id"], "nome": serie.dados["nome"],
        "premissa": serie.dados.get("premissa", ""), "formato": serie.dados.get("formato"),
        "personagens": len(serie.dados["personagens"]), "episodios": len(episodios),
        "elenco": elenco, "capa": next((c for c in fichas if c), None),
        "fundo": next((c for c in cenarios if c), None),
        "ideias_pendentes": sum(1 for i in serie.historia["ideias"] if not i["usada_em"]),
        "atualizada": max([p.stat().st_mtime for p in [serie.pasta / "serie.json", *episodios]]),
    }


def _todas() -> list[sr.Serie]:
    series = []
    for sid in sr.listar():
        try:
            series.append(sr.Serie.abrir(sid))
        except sr.SerieError:
            continue
    return series


@router.get("/api/inicio")
async def inicio():
    """A tela inicial: séries (a mais recente primeiro) e os últimos vídeos prontos."""
    series, videos = [], []
    for serie in _todas():
        series.append(_cartao_de_serie(serie))
        for ep_ in _episodios(serie):
            if ep_["resultado"] and ep_["resultado"].get("video"):
                saida = Path(ep_["resultado"]["saida"])
                videos.append({
                    **ep_, "serie": serie.dados["id"], "serie_nome": serie.dados["nome"],
                    "formato": serie.dados.get("formato"), "quando": saida.stat().st_mtime,
                })
    series.sort(key=lambda s: s["atualizada"], reverse=True)
    videos.sort(key=lambda v: v["quando"], reverse=True)
    pendentes = _pendentes()
    return {
        "series": series, "videos": videos[:12],
        "gerador": (comfy.pasta() / "main.py").is_file(), "vozes": len(vozes.catalogo()),
        "trabalho": next((j for j in pendentes if j["status"] == "rodando"), None),
    }


@router.get("/api/series")
async def listar():
    gerador = {"instalado": (comfy.pasta() / "main.py").is_file(), "pasta": str(comfy.pasta())}
    return {
        "series": [_cartao_de_serie(s) for s in _todas()], "gerador": gerador,
        "criar_voz": vozes.qwen_instalado(),
        "copiar_voz": vozes.qwen_instalado() or vozes.chatterbox_instalado(), **_catalogo(),
    }


@router.post("/api/series")
async def criar(request: Request):
    corpo = await _corpo(request)
    serie = _ou_400(lambda: sr.Serie.criar(
        _texto(corpo, "nome"), _texto(corpo, "premissa"), _texto(corpo, "estilo"),
        _texto(corpo, "narrador"), _texto(corpo, "formato") or "vertical",
    ))
    return _serie_completa(serie)


# ---------------------------------------------------------------- trabalhos

@router.get("/api/series/trabalhos")
async def trabalhos():
    return {"trabalhos": list(reversed(list(_TRABALHOS.values())))}


@router.delete("/api/series/trabalhos/{ident}")
async def cancelar(ident: str):
    trabalho = _TRABALHOS.get(ident)
    if trabalho is None:
        raise HTTPException(status_code=404, detail="Trabalho não encontrado")
    if trabalho["status"] == "na fila":
        trabalho.update(status="cancelado", terminado_em=time.time())
    elif trabalho["status"] == "rodando" and trabalho.get("na_nuvem"):
        trabalho.update(status="cancelado", terminado_em=time.time())
    elif trabalho["status"] == "rodando":
        trabalho["progresso"].append("cancelando…")
        await asyncio.to_thread(comfy.cancelar)
    return {"trabalho": trabalho}


# -------------------------------------------------------------------- série

@router.get("/api/series/{sid}")
async def detalhe(sid: str):
    return _serie_completa(_abrir(sid))


@router.patch("/api/series/{sid}")
async def ajustar(sid: str, request: Request):
    serie, corpo = _abrir(sid), await _corpo(request)
    estrutura = corpo.get("estrutura")
    if estrutura is not None and not isinstance(estrutura, list):
        raise HTTPException(status_code=400, detail="`estrutura` precisa ser uma lista")
    narrador = corpo.get("narrador")
    if narrador is not None and not isinstance(narrador, dict):
        raise HTTPException(status_code=400, detail="`narrador` precisa ser um objeto")
    _ou_400(lambda: serie.ajustar(
        nome=_texto(corpo, "nome"),
        premissa=str(corpo["premissa"]) if "premissa" in corpo else None,
        estilo=_texto(corpo, "estilo"), formato=_texto(corpo, "formato"),
        estrutura=estrutura, narrador=narrador,
        arco=str(corpo["arco"]) if "arco" in corpo else None,
        sotaque=str(corpo["sotaque"]) if "sotaque" in corpo else None,
    ))
    return _serie_completa(serie)


@router.delete("/api/series/{sid}")
async def remover_serie(sid: str):
    serie = _abrir(sid)
    if any(j["serie"] == sid for j in _pendentes()):
        raise HTTPException(status_code=409, detail="Há um trabalho desta série na fila")
    lixeira = sr.raiz_series() / ".lixeira"
    lixeira.mkdir(parents=True, exist_ok=True)
    destino = lixeira / f"{time.strftime('%Y%m%d-%H%M%S')}-{sid}"
    shutil.move(str(serie.pasta), str(destino))
    return {"movida_para": str(destino)}


@router.get("/api/series/{sid}/arquivo")
async def arquivo(sid: str, p: str):
    serie = _abrir(sid)
    raiz = serie.pasta.resolve()
    alvo = (raiz / p).resolve()
    tipo = _SERVIVEIS.get(alvo.suffix.lower())
    if raiz not in alvo.parents or tipo is None or not alvo.is_file():
        raise HTTPException(status_code=404, detail="Arquivo não encontrado")
    return FileResponse(alvo, media_type=tipo)


# ------------------------------------------------------------------ história

@router.post("/api/series/{sid}/ideias")
async def nova_ideia(sid: str, request: Request):
    serie, corpo = _abrir(sid), await _corpo(request)
    _ou_400(lambda: serie.adicionar_ideia(_texto(corpo, "texto")))
    return _serie_completa(serie)


@router.delete("/api/series/{sid}/ideias/{ident}")
async def apagar_ideia(sid: str, ident: str):
    serie = _abrir(sid)
    _ou_400(lambda: serie.remover_ideia(ident))
    return _serie_completa(serie)


# ------------------------------------------------- personagens e cenários

def _salvar_item(serie: sr.Serie, tipo: str, ident: str, corpo: dict) -> None:
    if tipo == "objeto":
        serie.adicionar_objeto(ident, _texto(corpo, "descricao"), nome=_texto(corpo, "nome"))
        return
    if tipo == "cenario":
        serie.adicionar_cenario(
            ident, _texto(corpo, "descricao"),
            **{c: _texto(corpo, c) for c in ("ambiente", "radio") if c in corpo},
        )
        return
    serie.adicionar_personagem(
        ident, _texto(corpo, "descricao"), nome=_texto(corpo, "nome"),
        papel=str(corpo["papel"]) if "papel" in corpo else None,
        genero=_texto(corpo, "genero"), voz=_texto(corpo, "voz"), tom=_numero(corpo, "tom"),
        ritmo=_numero(corpo, "ritmo"), cor=_texto(corpo, "cor"),
        sotaque=str(corpo["sotaque"]) if "sotaque" in corpo else None,
    )


def _colecao(serie: sr.Serie, colecao: str) -> str:
    if colecao not in ("personagens", "cenarios", "objetos"):
        raise HTTPException(status_code=404, detail="Coleção não encontrada")
    return _tipo(colecao)


@router.post("/api/series/{sid}/episodios/{ep_id}/capa")
async def montar_capa(sid: str, ep_id: str, request: Request):
    serie = _abrir(sid)
    _arquivo_do_episodio(serie, ep_id)
    proxima = bool((await _corpo(request)).get("proxima"))
    try:
        caminho = await asyncio.to_thread(sr.capa_do_episodio, serie, ep_id, proxima)
    except (sr.capa.CapaError, sr.SerieError) as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    return {"capa_social": _url(serie, caminho)}


@router.post("/api/series/{sid}/{colecao}")
async def criar_item(sid: str, colecao: str, request: Request):
    serie = _abrir(sid)
    if colecao == "episodios":
        return await _novo_episodio(serie, await _corpo(request))
    tipo, corpo = _colecao(serie, colecao), await _corpo(request)
    ident = sr.chave(_texto(corpo, "nome"))
    if not ident:
        raise HTTPException(status_code=400, detail="Dê um nome com letras ou números")
    if ident in serie.dados[colecao]:
        raise HTTPException(status_code=409, detail=f"Já existe {tipo} com o nome {ident!r}")
    _ou_400(lambda: _salvar_item(serie, tipo, ident, corpo))
    return {"id": ident, **_serie_completa(serie)}


@router.put("/api/series/{sid}/{colecao}/{ident}")
async def alterar_item(sid: str, colecao: str, ident: str, request: Request):
    serie = _abrir(sid)
    if colecao == "episodios":
        return await _gravar_episodio(serie, ident, await _corpo(request))
    tipo, corpo = _colecao(serie, colecao), await _corpo(request)
    _ou_400(lambda: serie.item(tipo, _ident(ident)))
    _ou_400(lambda: _salvar_item(serie, tipo, ident, corpo))
    return _serie_completa(serie)


@router.delete("/api/series/{sid}/{colecao}/{ident}")
async def remover_item(sid: str, colecao: str, ident: str):
    serie = _abrir(sid)
    if any(j["serie"] == sid for j in _pendentes()):
        raise HTTPException(status_code=409, detail="Há um trabalho desta série na fila")
    if colecao == "episodios":
        origem = _arquivo_do_episodio(serie, ident)
        destino = serie.pasta / "lixeira" / f"{time.strftime('%Y%m%d-%H%M%S')}-{ident}.md"
        destino.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(origem), str(destino))
        serie.liberar_ideias(ident)
        return _serie_completa(serie)
    tipo = _colecao(serie, colecao)
    _ou_400(lambda: serie.remover(tipo, _ident(ident)))
    return _serie_completa(serie)


@router.post("/api/series/{sid}/{colecao}/{ident}/arte")
async def enviar_arte(sid: str, colecao: str, ident: str, arquivo: UploadFile = File(...)):
    serie = _abrir(sid)
    tipo = _colecao(serie, colecao)
    conteudo = await arquivo.read(sr.ARTE_MAX_BYTES + 1)
    await asyncio.to_thread(_ou_400, lambda: serie.importar_arte(tipo, _ident(ident), conteudo))
    return _serie_completa(serie)


@router.post("/api/series/{sid}/{colecao}/{ident}/original")
async def voltar_original(sid: str, colecao: str, ident: str):
    serie = _abrir(sid)
    tipo = _colecao(serie, colecao)
    _ou_400(lambda: serie.usar_original(tipo, _ident(ident)))
    return _serie_completa(serie)


@router.post("/api/series/{sid}/{colecao}/{ident}/gerar")
async def gerar_arte(sid: str, colecao: str, ident: str, request: Request):
    serie = _abrir(sid)
    tipo = _colecao(serie, colecao)
    modo = _texto(await _corpo(request), "modo") or "novo"
    _ou_400(lambda: serie.item(tipo, _ident(ident)))

    def fazer(avisar: Callable) -> dict:
        sr.Serie.abrir(sid).gerar_arte(tipo, ident, modo, avisar)
        return {"tipo": tipo, "id": ident}

    return {"trabalho": _enfileirar("arte", sid, f"{tipo}:{ident}", fazer)}


@router.post("/api/series/{sid}/voz/{ident}")
async def ouvir_voz(sid: str, ident: str, request: Request):
    serie = _abrir(sid)
    texto = _texto(await _corpo(request), "texto")

    def sintetizar() -> Path:
        with _TRAVA_VOZ:
            return _ou_400(lambda: serie.amostra_de_voz(_ident(ident), texto))

    destino = await asyncio.to_thread(sintetizar)
    return {"url": _url(serie, destino)}


@router.post("/api/series/{sid}/voz/{ident}/criar")
async def criar_voz(sid: str, ident: str, request: Request):
    serie, corpo = _abrir(sid), await _corpo(request)
    quem = sr.NARRADOR if ident == sr.NARRADOR else _ident(ident)
    if quem != sr.NARRADOR and quem not in serie.dados["personagens"]:
        raise HTTPException(status_code=404, detail="Personagem não encontrado")
    descricao, genero = _texto(corpo, "descricao"), _texto(corpo, "genero")
    if not descricao:
        raise HTTPException(status_code=400, detail="Descreva como é a voz")
    if not vozes.qwen_instalado():
        raise HTTPException(status_code=400, detail="O Qwen3-TTS não está instalado neste PC")

    def fazer(avisar):
        return {"voz": sr.Serie.abrir(sid).criar_voz(quem, descricao, genero, avisar)}

    return {"trabalho": _enfileirar("voz", sid, quem, fazer)}


@router.post("/api/series/{sid}/voz/{ident}/gravacao")
async def gravar_voz(
    sid: str, ident: str, arquivo: UploadFile = File(...), autorizo: str = Form(""),
    genero: str = Form(""),
):
    serie = _abrir(sid)
    quem = sr.NARRADOR if ident == sr.NARRADOR else _ident(ident)
    if quem != sr.NARRADOR and quem not in serie.dados["personagens"]:
        raise HTTPException(status_code=404, detail="Personagem não encontrado")
    if autorizo != "sim":
        raise HTTPException(
            status_code=400, detail="Confirme que você tem autorização de quem gravou a voz"
        )
    conteudo = await arquivo.read(vozes.GRAVACAO_MAX_BYTES + 1)
    async with _TRAVA_VOZ:
        await asyncio.to_thread(_ou_400, lambda: serie.gravar_voz(quem, conteudo, genero))
    return _serie_completa(serie)


# ---------------------------------------------------------------- episódios

async def _novo_episodio(serie: sr.Serie, corpo: dict) -> dict:
    sid = serie.dados["id"]
    if _texto(corpo, "modo") != "ia":
        destino = serie.proximo_episodio()
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_text(
            sr.modelo_de_episodio(serie, _texto(corpo, "titulo")), encoding="utf-8"
        )
        return {"id": destino.stem, **_serie_completa(serie)}
    ideia = _texto(corpo, "ideia")
    escolhidas = corpo.get("ideias")
    if escolhidas is not None and not isinstance(escolhidas, list):
        raise HTTPException(status_code=400, detail="`ideias` precisa ser uma lista de ids")
    segundos = _numero(corpo, "segundos") or 45.0
    if not 5 <= segundos <= 600:
        raise HTTPException(status_code=400, detail="`segundos` precisa estar entre 5 e 600")

    def fazer(avisar: Callable) -> dict:
        destino = sr.escrever_com_llm(
            sr.Serie.abrir(sid), ideia, segundos,
            ideias=None if escolhidas is None else [str(i) for i in escolhidas], avisar=avisar,
        )
        return {"episodio": destino.stem}

    return {"trabalho": _enfileirar("roteiro", sid, f"novo:{ideia[:60]}", fazer)}


async def _gravar_episodio(serie: sr.Serie, ep_id: str, corpo: dict) -> dict:
    """Salva mesmo com erro de formato: rascunho não se perde; a tela mostra o que falta."""
    arquivo = _arquivo_do_episodio(serie, ep_id)
    texto = str(corpo.get("texto") or "")
    if len(texto) > 60_000:
        raise HTTPException(status_code=400, detail="Roteiro grande demais")
    arquivo.write_text(texto.replace("\r\n", "\n"), encoding="utf-8")
    return _episodio(serie, ep_id)


@router.get("/api/series/{sid}/episodios/{ep_id}")
async def ler(sid: str, ep_id: str):
    return _episodio(_abrir(sid), ep_id)


@router.put("/api/series/{sid}/episodios/{ep_id}/duracao")
async def duracao(sid: str, ep_id: str, corpo: dict):
    """O tempo que o vídeo deve ter; vazio volta a ser o tempo das falas."""
    serie = _abrir(sid)
    _arquivo_do_episodio(serie, ep_id)
    _ou_400(lambda: sr.definir_duracao(serie, ep_id, corpo.get("duracao")))
    return _episodio(serie, ep_id)


@router.post("/api/series/{sid}/episodios/{ep_id}/alongar")
async def alongar(sid: str, ep_id: str):
    """O redator escreve mais falas até o tempo escolhido; o que se vê não muda."""
    serie = _abrir(sid)
    episodio = _episodio(serie, ep_id)
    if not episodio["validacao"]["ok"]:
        raise HTTPException(status_code=400, detail=episodio["validacao"]["erro"])
    if not episodio["duracao"]:
        raise HTTPException(status_code=400, detail="Escolha o tempo do vídeo primeiro")

    def fazer(avisar: Callable) -> dict:
        avisar("o redator está escrevendo mais falas")
        sr.alongar_com_llm(sr.Serie.abrir(sid), ep_id, avisar=avisar)
        return {"episodio": ep_id}

    return {"trabalho": _enfileirar("roteiro", sid, ep_id, fazer)}


@router.post("/api/series/{sid}/episodios/{ep_id}/melhorar")
async def melhorar(sid: str, ep_id: str):
    """O editor relê o roteiro e o deixa mais envolvente; a versão anterior fica em `.bak`."""
    episodio = _episodio(_abrir(sid), ep_id)
    if not episodio["validacao"]["ok"]:
        raise HTTPException(status_code=400, detail=episodio["validacao"]["erro"])
    if (episodio["resultado"] or {}).get("video"):
        raise HTTPException(
            status_code=400, detail="Este episódio já tem vídeo pronto; o roteiro dele não muda."
        )

    def fazer(avisar: Callable) -> dict:
        sr.melhorar_com_llm(sr.Serie.abrir(sid), ep_id, avisar=avisar)
        return {"episodio": ep_id}

    return {"trabalho": _enfileirar("roteiro", sid, ep_id, fazer)}


@router.post("/api/series/{sid}/episodios/{ep_id}/produzir")
async def produzir(sid: str, ep_id: str):
    serie = _abrir(sid)
    episodio = _episodio(serie, ep_id)
    if not episodio["validacao"]["ok"]:
        raise HTTPException(status_code=400, detail=episodio["validacao"]["erro"])

    return {"trabalho": _enfileirar("video", sid, ep_id, _producao(sid, ep_id))}


def _producao(sid: str, ep_id: str) -> Callable:
    def fazer(avisar: Callable) -> dict:
        return sr.produzir(sr.Serie.abrir(sid), ep_id, store=STORE, avisar=avisar)

    return fazer


@router.post("/api/series/{sid}/produzir-todos")
async def produzir_todos(sid: str):
    """Põe na fila, em ordem, cada episódio válido que ainda não tem vídeo."""
    faltam = sorted(
        e["id"] for e in _episodios(_abrir(sid))
        if e["validacao"]["ok"] and not (e["resultado"] or {}).get("video")
    )
    if not faltam:
        raise HTTPException(status_code=400, detail="Todos os episódios prontos já têm vídeo")
    return {"trabalhos": [_enfileirar("video", sid, ep, _producao(sid, ep)) for ep in faltam]}


@router.get("/api/series/{sid}/episodios/{ep_id}/video")
async def video(sid: str, ep_id: str):
    episodio = _episodio(_abrir(sid), ep_id)
    saida = Path((episodio["resultado"] or {}).get("saida") or "")
    if not saida.is_file() or OUTPUT_DIR.resolve() not in saida.resolve().parents:
        raise HTTPException(status_code=404, detail="Este episódio ainda não tem vídeo")
    return FileResponse(saida, media_type="video/mp4", filename=saida.name,
                        content_disposition_type="inline")
