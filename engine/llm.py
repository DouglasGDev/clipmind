"""
Cliente LLM que fala com o provedor escolhido em `engine/ai_provedores.py`.

Usado pelo pipeline de criação para gerar roteiro estruturado. Cada provedor
`openai` expõe `/v1/chat/completions`; LM Studio e Ollama falam o mesmo dialecto
mas divergem no `response_format` aceito — `chat_json` sonda e memoriza o que o
servidor pega. Um provedor `cli` (ex.: `opencode run`) é chamado como processo e
só devolve texto.

Qual servidor e qual modelo estão ativos é decidido por
`python -m engine.ai_provedores` (arquivo `state/ai.json`, sem segredos) e pelas
variáveis de ambiente documentadas lá; nada deste módulo lê ambiente no import.

O SDK oficial do LM Studio não cobre a autenticação por token e trava no parser
de URL IPv6 do httpx nesta máquina, por isso o caminho HTTP fala com a stdlib.
"""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Iterator, Optional

from engine import ai_provedores
from engine.ai_provedores import Provedor

logger = logging.getLogger("clipmind.llm")

# O roster é um pedido pequeno: não deve esperar o timeout de geração (27B na
# VRAM leva minutos), senão `--usar` e a UI travam numa lista de modelos.
PRAZO_LOCAL = 2700.0
_TIMEOUT_ROSTER = float(os.getenv("CLIPMIND_LLM_LIST_TIMEOUT", "15"))


class LlError(RuntimeError):
    """
    Falha de comunicação com o servidor LLM, com mensagem acionável.

    `codigo` guarda o HTTP status quando a falha veio do servidor; o chamador
    precisa distinguir um 400 de sintaxe do resto para negociar variantes.
    """

    def __init__(self, mensagem: str, codigo: int = 0):
        super().__init__(mensagem)
        self.codigo = codigo


def provedor(p: Optional[Provedor] = None) -> Provedor:
    """
    O provedor em uso quando a chamada não nomeou um.

    Trocar aqui (não dentro de `_requisicao`) dá um ponto único para os testes
    apontarem para um servidor de laço local sem reimplementar a resolução.
    """
    return p if p is not None else ai_provedores.ativo()


def onde(p: Provedor) -> str:
    """Como dizer ao usuário onde o pedido foi feito: endereço ou comando."""
    return p.base_url or " ".join(p.comando) or "(sem endereço)"


def _url(caminho: str, p: Optional[Provedor] = None) -> str:
    prov = provedor(p)
    if not prov.base_url:
        raise LlError(
            f"O provedor {prov.id!r} é um CLI e não tem URL. Registre um servidor "
            "OpenAI-compatível com `python -m engine.ai_provedores --novo <id> "
            "--base-url http://...` e aponte-o com --usar."
        )
    return f"{prov.url_base}{caminho}"


def _foi_prazo(e: BaseException) -> bool:
    """
    Diz se a falha é prazo estourado e não servidor fora do ar.

    `socket.timeout` é subclasse de OSError desde o Python 3.10 e o urllib às vezes o
    embrulha em `URLError(reason=...)`; sem distinguir, um 27B carregando na VRAM
    seria reportado como "LM Studio inacessível" — a mensagem errada para esperar.
    """
    if isinstance(e, TimeoutError):
        return True
    motivo = getattr(e, "reason", None)
    return isinstance(motivo, TimeoutError)


def _requisicao(
    caminho: str,
    payload: Optional[dict] = None,
    metodo: str = "GET",
    p: Optional[Provedor] = None,
    timeout: Optional[float] = None,
) -> dict:
    prov = provedor(p)
    limite = timeout if timeout is not None else prov.timeout
    corpo = json.dumps(payload).encode("utf-8") if payload is not None else None
    cabecalhos = {"Accept": "application/json"}
    if corpo is not None:
        cabecalhos["Content-Type"] = "application/json"
    if prov.api_key:
        cabecalhos["Authorization"] = f"Bearer {prov.api_key}"

    req = urllib.request.Request(_url(caminho, prov), data=corpo, headers=cabecalhos, method=metodo)
    try:
        with urllib.request.urlopen(req, timeout=limite) as resp:
            dados = resp.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        detalhe = ""
        try:
            detalhe = e.read().decode("utf-8", errors="replace")[:400]
        except OSError:
            pass
        if e.code == 401:
            raise LlError(
                f"O servidor em {onde(prov)} exigiu autenticação e o token não foi "
                f"aceito. Defina {prov.api_key_env or 'a variável do provedor'} com o "
                "token mostrado na UI (LM Studio: aba Developer -> API token) ou "
                "desative a exigência de token em Developer -> Server Settings."
            ) from None
        raise LlError(
            f"HTTP {e.code} do servidor LLM: {detalhe or e.reason}", codigo=e.code
        ) from None
    except (urllib.error.URLError, ConnectionError, OSError) as e:
        if _foi_prazo(e):
            raise LlError(
                f"O servidor LLM não respondeu em {limite:g}s em {onde(prov)}. "
                "Modelo grande carregando na VRAM? Aumente o prazo do provedor com "
                f"`python -m engine.ai_provedores --usar {prov.id} --timeout 1800`, "
                "ou defina CLIPMIND_LLM_TIMEOUT no ambiente."
            ) from None
        raise LlError(
            f"Servidor LLM inacessível em {onde(prov)}. Abra o LM Studio e inicie "
            f"o servidor (`lms server start`), ou o Ollama (`ollama serve`). "
            f"Detalhe: {e}"
        ) from None

    try:
        return json.loads(dados)
    except json.JSONDecodeError as e:
        raise LlError(f"Resposta do servidor LLM não é JSON: {dados[:200]!r}") from e


def _executar(argv: list[str], limite: float, ambiente: Optional[dict] = None) -> str:
    """
    Roda um CLI de IA e devolve o stdout; falha do processo vira LlError.

    O argv[0] passa por `shutil.which` antes de abrir o processo: no Windows o
    CreateProcess só acrescenta `.exe`, e as CLIs de npm (o `opencode.cmd`) vivem do
    PATHEXT — passar o nome cru dá FileNotFoundError e a mensagem diria "não está
    no PATH" de uma CLI que está lá, funcionando.
    """
    comando = list(argv)
    resolvido = shutil.which(comando[0]) if comando else None
    if resolvido is None:
        raise LlError(
            f"O comando {comando[0]!r} não está no PATH. Instale a CLI ou aponte "
            "outro provedor com `python -m engine.ai_provedores --usar <id>`."
        )
    comando[0] = resolvido
    try:
        processo = subprocess.Popen(
            comando,
            stdin=subprocess.DEVNULL,  # uma CLI que pergunta algo falha, não trava
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env={**os.environ, **ambiente} if ambiente else None,
        )
        try:
            saida, erros = processo.communicate(timeout=limite)
        except BaseException:
            _encerrar(processo)
            raise
    except FileNotFoundError as e:
        if getattr(e, "winerror", None) == 206:
            raise LlError(
                f"O pedido ficou grande demais para a linha de comando do Windows ({argv[0]}). "
                "Peça um texto menor ou use um provedor por HTTP "
                "(`python -m engine.ai_provedores --usar lmstudio`)."
            ) from None
        raise LlError(
            f"O comando {resolvido!r} sumiu do disco. Reinstale a CLI ou aponte "
            "outro provedor com `python -m engine.ai_provedores --usar <id>`."
        ) from None
    except subprocess.TimeoutExpired:
        raise LlError(f"{argv[0]} não respondeu em {limite:g}s.") from None
    if processo.returncode != 0:
        detalhe = _ANCSI.sub("", erros or saida or "").strip()[:400]
        raise LlError(f"{argv[0]} saiu com código {processo.returncode}: {detalhe or 'sem saída'}")
    return saida or ""


def _encerrar(processo: subprocess.Popen) -> None:
    """
    Mata a CLI e os filhos dela.

    No Windows o `opencode.cmd` só abre o `opencode.exe`: matar o primeiro deixava o segundo
    rodando e segurando a saída, e o prazo de 5 min virava 8 (medido em 2026-12-28).
    """
    if os.name == "nt":
        with contextlib.suppress(OSError, subprocess.TimeoutExpired):
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(processo.pid)], capture_output=True, timeout=30,
            )
    processo.kill()
    with contextlib.suppress(subprocess.TimeoutExpired):
        processo.communicate(timeout=10)


def _roster_do_cli(p: Provedor) -> list[str]:
    """
    Modelos que uma CLI anuncia no stdout do seu comando de listagem.

    Sem `modelos_cmd` não há como perguntar — e rodar o comando de geração
    ("opencode run") vazio seria pior que resposta nenhuma. O chamador então usa o
    modelo salvo. As linhas de cabeçalho/glifo de tabela ficam de fora: um id de
    modelo sempre tem `fornecedor/`, e o id é a primeira coluna — o `lms ls` escreve
    `(1 variant)` e o tamanho na mesma linha, o `opencode models` escreve só o id.
    """
    if not p.modelos_cmd:
        return []
    saida = _executar(list(p.modelos_cmd), _TIMEOUT_ROSTER)
    # o `lms ls` colore a saída; sem tirar as cores, o id vai para o `lms chat` com um
    # código grudado e ele fica parado perguntando qual modelo (medido em 2026-12-24)
    return [
        linha.split()[0]
        for linha in _ANCSI.sub("", saida).splitlines()
        if "/" in linha and not linha.strip().startswith((">", "│", "|"))
    ]


def list_models(p: Optional[Provedor] = None) -> list[str]:
    """Ids dos modelos que o provedor oferece no momento."""
    prov = provedor(p)
    if prov.tipo == "cli":
        return _roster_do_cli(prov)
    dados = _requisicao(
        "/models", p=prov, timeout=min(_TIMEOUT_ROSTER, prov.timeout)
    )
    modelos = [str(m.get("id", "")) for m in dados.get("data", [])]
    return [m for m in modelos if m]


def escolher_modelo(modelo: str = "", p: Optional[Provedor] = None) -> str:
    """
    Resolve qual modelo usar.

    Ordem: argumento explícito → modelo salvo no provedor → matches parciais do
    catálogo → primeiro modelo. A comparação ignora maiúsculas, sufixo de
    arquivo (.gguf) e os separadores que mudam entre LM Studio e Ollama.

    Uma CLI sem comando de roster não tem o que confrontar: o modelo que quem
    configurou escreveu é aceito como está, e a própria CLI reclama se estiver
    errado — melhor que o ClipMind recusar um id que ela conhece.
    """
    prov = provedor(p)
    alvo = (modelo or prov.modelo).strip()
    if prov.id == "opencode" and e_gratis(alvo):
        return alvo  # a lista do OpenCode leva segundos e às vezes estoura o prazo dela
    disponiveis = list_models(prov)
    if not disponiveis:
        if alvo and prov.tipo == "cli":
            return alvo
        raise LlError(
            f"Nenhum modelo disponível em {onde(prov)}. Baixe um LLM no LM Studio "
            "(aba Discover) ou no Ollama (`ollama pull`), e para uma CLI registre o "
            f"modelo com `python -m engine.ai_provedores --usar {prov.id} --modelo <id>`."
        )
    if not alvo:
        return disponiveis[0]

    def norma(s: str) -> str:
        """
        Chave de comparação: minúsculas, sem sufixo de arquivo e sem os
        separadores que variam entre a UI do LM Studio, o Ollama e o que o
        usuário digita ("Qwen3.5-27B" == "qwen-3.5-27b-q4_k_m.gguf").
        A barra do caminho de modelo é preservada.
        """
        sem_arquivo = re.sub(r"\.(gguf|safetensors)$", "", s.lower())
        return re.sub(r"[-_. ]+", "", sem_arquivo.replace(":", "/"))

    chave = norma(alvo)
    exatos = [m for m in disponiveis if norma(m) == chave or norma(m).endswith("/" + chave)]
    if exatos:
        return exatos[0]
    if prov.id == "lmstudio-cli" and alvo in _baixados_no_lms():
        return alvo  # nome sem `/`: a tabela do `lms ls` não o entrega
    parciais = [m for m in disponiveis if chave in norma(m) or norma(m) in chave]
    if parciais:
        return parciais[0]
    amostra = ", ".join(disponiveis[:8])
    raise LlError(
        f"Modelo {alvo!r} não está no servidor. Disponíveis: {amostra}. "
        "Carregue-o no LM Studio ou passe outro --modelo."
    )


# Modelos de raciocínio no LM Studio despejam o pensamento interno dentro do
# próprio `content`, separado da resposta por este marcador injetado pelo template.
_RACIOCINIO = "__LM_STUDIO_INTERNAL_LSEP_SYNTHETIC_REASONING_END_"


def _sem_raciocinio(texto: str) -> str:
    """O que vem depois do marcador de raciocínio; vazio quando não havia resposta."""
    inicio = texto.find(_RACIOCINIO)
    if inicio == -1:
        return texto.strip()
    fim = texto.find("__", inicio + len(_RACIOCINIO))
    return texto[fim + 2:].strip() if fim != -1 else ""


def _extrair_conteudo(dados: dict) -> str:
    try:
        escolha = dados["choices"][0]
    except (KeyError, IndexError, TypeError) as e:
        raise LlError(f"Resposta sem choices: {json.dumps(dados)[:300]}") from e
    msg = escolha.get("message") or {}
    conteudo = msg.get("content")
    if isinstance(conteudo, str):
        limpo = _sem_raciocinio(conteudo)
        if limpo:
            return limpo
    # Modelos de raciocínio podem devolver tudo em reasoning_content quando o
    # servidor não separa o texto final — nesse caso o reasoning É a resposta.
    rac = msg.get("reasoning_content")
    if isinstance(rac, str) and rac.strip():
        return _sem_raciocinio(rac)
    raise LlError(f"Resposta do modelo veio vazia: {json.dumps(dados)[:300]}")


_CERCA = re.compile(r"^```(?:json)?\s*|\s*```$", re.MULTILINE)


def _so_json(texto: str) -> str:
    """Remove cercas de código e isola o objeto JSON de uma resposta tagarela."""
    limpo = _CERCA.sub("", texto).strip()
    if limpo.startswith("{") or limpo.startswith("["):
        return limpo
    inicio = min((i for i in (limpo.find("{"), limpo.find("[")) if i >= 0), default=-1)
    fim = max(limpo.rfind("}"), limpo.rfind("]"))
    if inicio >= 0 and fim > inicio:
        return limpo[inicio:fim + 1]
    return limpo


# response_format que cada servidor já aceitou, para não repetir a sonda.
_rf_ok: dict[str, dict] = {}


def _candidatos_rf(schema: Optional[dict], nome: str) -> list[dict]:
    """
    Variantes de `response_format`, da mais estrita à mais tolerada.

    Os servidores locais não concordam neste campo: o LM Studio desta máquina
    respondeu 400 para `json_object` exigindo `json_schema` ou `text`. A escada
    existe para o caso inverso também (um servidor que só conhece `json_object`
    ou só `text`), que é o motivo de o pipeline falar OpenAI-compatível e não
    com um SDK de um fornecedor só. Um candidato recusado custa um 400 imediato,
    sem token gerado, e o resultado fica memorizado em `_rf_ok`.
    """
    if schema is None:
        return [{"type": "json_object"}, {"type": "text"}]
    return [
        {
            "type": "json_schema",
            "json_schema": {"name": nome, "strict": True, "schema": schema},
        },
        {"type": "json_object"},
        {"type": "text"},
    ]


def _recusa_o_formato(e: LlError) -> bool:
    return e.codigo == 400 and "response_format" in str(e)


def _chave_do_provedor(p: Provedor) -> str:
    """Chave de memória do `response_format`: endereço, ou o id quando é CLI."""
    return p.url_base or f"cli:{p.id}"


_RUIDO_DE_TERMINAL = (">", "│", "|", "⚙", "●")
_ANCSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
# `lms chat` com o modelo descarregado imprime a carga no stdout: "Loading x 12% ⠋"
_CARGA = re.compile(r"^\s*Loading\b.*\d{1,3}%")


def _prompt_unico(mensagens: list[dict]) -> str:
    """
    Achata a conversa num texto só.

    Uma CLI local recebe um argumento, não um histórico com papéis; o round de
    conserto precisa continuar visível no prompt, daí rotular cada turno. Um
    pedido solto de usuário vai cru — "Usuário: ..." seria letra paga à toa.
    """
    papeis = {"system": "Instruções", "user": "Usuário", "assistant": "Assistente"}
    turnos: list[tuple[str, str]] = []
    for m in mensagens:
        conteudo = str(m.get("content") or "").strip()
        if conteudo:
            turnos.append((str(m.get("role") or ""), conteudo))
    if len(turnos) == 1 and turnos[0][0] == "user":
        return turnos[0][1]
    return "\n\n".join(f"{papeis.get(papel, papel)}: {texto}" for papel, texto in turnos)


def _argv_do_cli(p: Provedor, prompt: str, modelo: str) -> list[str]:
    """
    Monta o argv de uma CLI de IA.

    Um comando com `{modelo}`/`{prompt}` manda cada valor para o lugar que a CLI
    espera — o `lms chat` quer o modelo antes e o texto depois de `-p`, e não há
    como expressar isso num argv fixo. Sem os tokens vale a forma antiga: a
    bandeira `-m` e o prompt no fim, que é o shape do `opencode run`. Um token de
    modelo que resolve para vazio some do argv junto com a bandeira dele, senão a
    CLI recebe uma opção sem valor; sem `{prompt}` no comando, o prompt vai no fim.
    """
    comando = list(p.comando)
    if not any("{modelo}" in c or "{prompt}" in c for c in comando):
        return [*comando, *(["-m", modelo] if modelo else []), prompt]
    argv: list[str] = []
    viu_prompt = False
    for parte in comando:
        valor = parte.replace("{modelo}", modelo)
        viu_prompt = viu_prompt or "{prompt}" in valor
        argv.append(valor.replace("{prompt}", prompt))
    argv = [a for a in argv if a.strip()]
    if not viu_prompt:
        argv.append(prompt)
    return argv


def na_maquina(p: Optional[Provedor] = None) -> bool:
    """O modelo roda neste PC (e disputa a placa com o vídeo) ou na nuvem?"""
    prov = provedor(p)
    return prov.id.startswith("lmstudio") or prov.id == "ollama"


# grátis no OpenCode, na ordem em que se tenta. Medido em 2026-12-28 com um episódio de 28 falas:
# 78, 167, 212 e 218 s, todos sem defeito em `envolvimento.conferir`
GRATIS = (
    "opencode/muse-ember-1.1-free", "opencode/hy4-flash-free", "opencode/big-pickle",
    "opencode/iceman-free",
)
PRAZO_GRATIS = 300.0  # um roteiro sai em 1 a 4 min; passou disso, o próximo da fila tenta
DESCANSO = 900.0  # segundos sem insistir num modelo que falhou (limite de uso, fora do ar)
_descansando: dict[str, float] = {}


def e_gratis(modelo: str) -> bool:
    return modelo in GRATIS or (modelo.startswith("opencode/") and modelo.endswith("-free"))


def _sem_conta() -> dict:
    """
    O OpenCode com uma pasta de dados só do ClipMind, onde ninguém fez login.

    Os modelos grátis respondem sem conta, e assim uma chave vencida não derruba o redator e
    nenhum modelo pago fica ao alcance. O login do criador não é lido nem mexido.
    """
    pasta = ai_provedores.arquivo_estado().parent / "opencode-gratis"
    pasta.mkdir(parents=True, exist_ok=True)
    return {"XDG_DATA_HOME": str(pasta)}


def redatores(modelo: str = "") -> list[Provedor]:
    """
    Quem escreve os roteiros das séries, na ordem em que se tenta.

    Com o OpenCode instalado são os modelos grátis dele, mesmo que o provedor ativo seja local:
    escrever não ocupa a placa. Um serviço de nuvem escolhido pelo criador é respeitado, e sem
    o OpenCode vale o provedor ativo.
    """
    atual = provedor()
    if atual.id != "opencode" and not na_maquina(atual):
        return [atual]
    if not shutil.which("opencode"):
        return [com_formato_garantido(atual)]
    base = ai_provedores.listar()["opencode"]
    if modelo:
        return [dataclasses.replace(base, modelo=modelo)]
    base = dataclasses.replace(base, timeout=min(base.timeout, PRAZO_GRATIS))
    outros: list[str] = []
    with contextlib.suppress(LlError):
        outros = [m for m in list_models(base) if e_gratis(m)]
    # modelo pago só entra se o criador o escolheu; entre os grátis vale a ordem medida
    escolhido = [base.modelo] if base.modelo and not e_gratis(base.modelo) else []
    fila = dict.fromkeys([*escolhido, *GRATIS, *outros])
    agora = time.monotonic()
    prontos = [m for m in fila if _descansando.get(m, 0.0) <= agora]
    return [dataclasses.replace(base, modelo=m) for m in prontos or fila][:5]


def descansar(p: Optional[Provedor]) -> None:
    """Este modelo falhou agora: fica fora da fila por um tempo."""
    if p is not None and p.modelo:
        _descansando[p.modelo] = time.monotonic() + DESCANSO


def descansando(p: Provedor) -> bool:
    return _descansando.get(p.modelo, 0.0) > time.monotonic()


def reserva_local() -> Optional[Provedor]:
    """O modelo deste PC que assume quando o uso grátis acaba, ou None se não há nenhum."""
    todos = ai_provedores.listar()
    baixados = _baixados_no_lms()
    if baixados:
        prov = todos["lmstudio-cli"]
        nome = prov.modelo if prov.modelo in baixados else baixados[0]
        return com_formato_garantido(dataclasses.replace(prov, modelo=nome))
    for pid in ("lmstudio", "ollama"):
        prov = todos[pid]
        try:
            nome = prov.modelo or next(m for m in list_models(prov) if "embed" not in m.lower())
            return dataclasses.replace(prov, modelo=escolher_modelo(nome, prov))
        except (LlError, StopIteration):
            continue
    return None


def _baixados_no_lms() -> list[str]:
    """
    Os modelos de texto do LM Studio, do menor ao maior.

    Pelo JSON: a tabela do `lms ls` mostra nomes sem `/`, que a leitura do roster descarta.
    """
    lms = shutil.which("lms")
    if not lms:
        return []
    with contextlib.suppress(OSError, subprocess.TimeoutExpired, ValueError, TypeError):
        saida = subprocess.run(
            [lms, "ls", "--llm", "--json"], capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=60,
        ).stdout
        modelos = [m for m in json.loads(saida) if m.get("modelKey")]
        return [m["modelKey"] for m in sorted(modelos, key=lambda m: m.get("sizeBytes") or 0)]
    return []


def _pelo_opencode(p: Provedor, prompt: str, modelo: str, prazo: float) -> str:
    """
    O OpenCode recebe o pedido como anexo: pela linha de comando ele estouraria o limite do
    `opencode.cmd` no Windows. Roda numa pasta vazia e no modo de planejamento, para um
    pedido de texto nunca editar arquivo deste projeto.
    """
    with tempfile.TemporaryDirectory(prefix="clipmind-ia-") as pasta:
        pedido = Path(pasta) / "pedido.md"
        pedido.write_text(prompt, encoding="utf-8")
        argv = [
            *p.comando,
            "Siga as instruções do arquivo anexado. Responda só com o que ele pede, sem usar ferramentas.",
            "--pure", "--agent", "plan", "--dir", pasta, *(["-m", modelo] if modelo else []),
            "-f", str(pedido),
        ]
        if e_gratis(modelo):
            return _executar(argv, prazo, _sem_conta())
        return _executar(argv, prazo)


def _texto_do_cli(p: Provedor, prompt: str, modelo: str) -> str:
    """Pede texto a uma CLI de IA e descarta a decoração de terminal da saída."""
    # um modelo local grande escreve devagar: um episódio inteiro passa de 15 minutos
    prazo = max(p.timeout, PRAZO_LOCAL) if p.id.startswith("lmstudio") else p.timeout
    saida = (_pelo_opencode(p, prompt, modelo, prazo) if p.id == "opencode"
             else _executar(_argv_do_cli(p, prompt, modelo), prazo))
    # O `lms chat` cola `\x1b[K\x1b[?25h` na frente da resposta, na MESMA linha: o
    # filtro de linha de baixo não alcança, e o parse de JSON morre no char 1.
    saida = _ANCSI.sub("", saida)
    linhas = [
        linha for linha in saida.splitlines()
        if linha.strip() and not linha.strip().startswith(_RUIDO_DE_TERMINAL)
        and not _CARGA.match(linha)
    ]
    texto = "\n".join(linhas).strip()
    if texto.startswith("Error:"):  # o OpenCode sai com sucesso mesmo quando a IA recusa
        raise LlError(f"{p.comando[0]}: {texto[6:].strip()[:300]}")
    if not texto:
        raise LlError(f"{p.comando[0]} respondeu vazio.")
    return texto


def _resposta_texto(
    formato: dict, modelo: str, conversa: list[dict], temperatura: float, p: Provedor
) -> str:
    """Uma ida ao modelo devolvendo texto puro, por HTTP ou por processo."""
    if p.tipo == "cli":
        return _texto_do_cli(p, _prompt_unico(conversa), modelo)
    payload = {
        "model": modelo,
        "messages": conversa,
        "temperature": temperatura,
        "stream": False,
        "response_format": formato,
    }
    return _extrair_conteudo(_requisicao("/chat/completions", payload, metodo="POST", p=p))


CONSERTO_MAX = 8000  # caracteres de uma resposta quebrada que vale a pena pedir para consertar


def _pedir_json(
    formato: dict,
    modelo: str,
    mensagens: list[dict],
    temperatura: float,
    tentativas: int,
    p: Provedor,
) -> Any:
    """Uma conversa com o modelo até sair JSON parseável (round de conserto incluso)."""
    conversa = list(mensagens)
    ultimo_erro = ""
    for _ in range(tentativas):
        texto = _resposta_texto(formato, modelo, conversa, temperatura, p)
        try:
            return json.loads(_so_json(texto))
        except json.JSONDecodeError as e:
            ultimo_erro = f"{e}: {texto[:200]!r}"
            if len(texto) > CONSERTO_MAX:
                # resposta desandada: reenviá-la estoura a linha de comando e o contexto
                conversa = list(mensagens)
                continue
            conversa.append({"role": "assistant", "content": texto})
            conversa.append({
                "role": "user",
                "content": (
                    "Isso não é JSON válido. Responda APENAS com o objeto JSON "
                    f"consertado, sem explicações. Erro: {e}"
                ),
            })
    raise LlError(f"O modelo não devolveu JSON válido após {tentativas} tentativas. Último: {ultimo_erro}")


def com_formato_garantido(p: Optional[Provedor] = None) -> Provedor:
    """
    O mesmo LM Studio por HTTP, quando o ativo é o CLI dele e o servidor responde.

    Só por HTTP o `response_format` vale: a estrutura sai certa e o pedido não estoura o
    limite da linha de comando do Windows. Nada é gravado na configuração.
    """
    prov = provedor(p)
    if prov.id != "lmstudio-cli":
        return prov
    irmao = ai_provedores.listar().get("lmstudio")
    if irmao is None:
        return prov
    try:
        list_models(irmao)
    except LlError:
        return prov
    return dataclasses.replace(irmao, modelo=prov.modelo)


def _carregar_na_medida(lms: str, modelo: str) -> None:
    """
    Carrega com contexto que comporta a memória da série (o padrão do LM Studio corta) e,
    se o modelo for maior que a placa, divide com o processador: transbordando para a RAM
    compartilhada, um 27B numa placa de 16 GB escrevia a 0,5 token/s; dividido, a 4,4.
    """
    from engine import instalar

    placa = instalar.melhor_placa()
    if not placa or not modelo:
        return
    try:
        listados = json.loads(subprocess.run(
            [lms, "ls", "--json"], capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=60,
        ).stdout)
        tamanho = next(m["sizeBytes"] for m in listados if m.get("modelKey") == modelo) / 2**30
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError, StopIteration):
        return
    cabe = tamanho * 1.35 <= placa.vram  # o contexto também mora na placa
    fatia = "max" if cabe else f"{placa.vram * 0.6 / tamanho:.2f}"
    with contextlib.suppress(OSError, subprocess.TimeoutExpired):
        subprocess.run(
            [lms, "load", modelo, "--gpu", fatia, "--context-length", "16384" if cabe else "12288",
             "--parallel", "1", "--ttl", "900", "-y"],
            capture_output=True, timeout=600,
        )


@contextlib.contextmanager
def sem_ocupar_a_placa(p: Optional[Provedor] = None) -> Iterator[None]:
    """
    Descarrega no fim o modelo do LM Studio que este pedido carregou.

    Sem isso ele fica 60 min na placa (medido em 2026-12-24: 17,7 GB) e o gerador de vídeo
    não tem onde trabalhar. Um modelo que o criador já tinha carregado não é tocado.
    """
    lms = shutil.which("lms")
    nosso = False
    if lms and provedor(p).id.startswith("lmstudio"):
        with contextlib.suppress(OSError, subprocess.TimeoutExpired):
            estado = subprocess.run(
                [lms, "ps"], capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=60,
            )
            nosso = "No models are currently loaded" in estado.stdout + estado.stderr
        if nosso:
            _carregar_na_medida(lms, provedor(p).modelo)
    try:
        yield
    finally:
        if nosso:
            with contextlib.suppress(OSError, subprocess.TimeoutExpired):
                subprocess.run([lms, "unload", "--all"], capture_output=True, timeout=120)


def chat_json(
    system: str,
    user: str,
    modelo: str = "",
    temperatura: float = 0.6,
    tentativas: int = 2,
    schema: Optional[dict] = None,
    nome_schema: str = "resposta",
    p: Optional[Provedor] = None,
) -> Any:
    """
    Pede JSON ao modelo e devolve o objeto parseado.

    Com `schema` o servidor restringe a saída à estrutura; sem ele pede o objeto
    solto. Se a resposta vier quebrada, faz uma rodada de conserto citando o erro
    de parse — sem inventar dados quando o modelo insiste em errar.

    Um provedor `cli` não conhece `response_format`: vai direto de turno em texto
    e a estrutura fica por conta do prompt e do conserto.
    """
    prov = provedor(p)
    resolvido = escolher_modelo(modelo, prov)
    mensagens = [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]
    if prov.tipo == "cli":
        candidatos = [{"type": "text"}]
    else:
        candidatos = _candidatos_rf(schema, nome_schema)
    chave = _chave_do_provedor(prov)
    lembrado = _rf_ok.get(chave)
    if lembrado in candidatos:
        # já sabemos o que este servidor aceita: não desperdiça o 400 de sonda
        candidatos = [lembrado] + [c for c in candidatos if c != lembrado]

    recusas: list[str] = []
    for formato in candidatos:
        try:
            saida = _pedir_json(formato, resolvido, mensagens, temperatura, tentativas, prov)
        except LlError as e:
            if not _recusa_o_formato(e):
                raise
            recusas.append(f"{formato['type']}: {e}")
            continue
        _rf_ok[chave] = formato
        return saida
    raise LlError(
        "Nenhum response_format foi aceito pelo servidor. " + " | ".join(recusas)
    )


def gerar_texto(
    system: str,
    user: str,
    modelo: str = "",
    temperatura: float = 0.7,
    p: Optional[Provedor] = None,
) -> str:
    """
    Pede texto livre ao provedor ativo — pelos dois transportes.

    É o caminho do roteirista quando só a prosa importa: um servidor HTTP manda
    `messages`, uma CLI recebe o prompt como argumento.
    """
    prov = provedor(p)
    resolvido = escolher_modelo(modelo, prov)
    mensagens = ([{"role": "system", "content": system}] if system.strip() else []) + [
        {"role": "user", "content": user}
    ]
    if prov.tipo == "cli":
        return _texto_do_cli(prov, _prompt_unico(mensagens), resolvido)
    dados = _requisicao(
        "/chat/completions",
        {
            "model": resolvido,
            "messages": mensagens,
            "temperature": temperatura,
            "stream": False,
            "response_format": {"type": "text"},
        },
        metodo="POST",
        p=prov,
    )
    return _extrair_conteudo(dados)


def completar(
    mensagens: list[dict],
    modelo: str = "",
    temperatura: float = 0.7,
    ferramentas: Optional[list[dict]] = None,
    p: Optional[Provedor] = None,
    timeout: Optional[float] = None,
) -> dict:
    """
    Uma ida ao `/chat/completions` devolvendo `choices[0]` cru.

    É o ponto de entrada do laço de ferramentas: o chamador inspeciona
    `message.tool_calls` e `finish_reason` para decidir se executa ou responde.
    Uma CLI não expõe tool_calls no stdout — o laço de edição precisa de um
    provedor `openai`, e é isso que o erro diz.

    `modelo` é o id de linha (o que vai no JSON): quem tem um nome aproximado
    resolve antes com `escolher_modelo`, e o laço resolve uma vez por turno, não
    a cada rodada. `timeout` é o prazo desta ida — o laço passa o resto do seu.
    """
    prov = provedor(p)
    if prov.tipo == "cli":
        raise LlError(
            f"O provedor {prov.id!r} é uma CLI e não devolve tool_calls. Aponte o "
            "agente da timeline para um servidor OpenAI-compatível com `python -m "
            "engine.ai_provedores --usar lmstudio` (ou `--novo <id> --base-url ...`)."
        )
    payload: dict = {
        "model": modelo or escolher_modelo("", prov),
        "messages": mensagens,
        "temperature": temperatura,
        "stream": False,
    }
    if ferramentas:
        payload["tools"] = ferramentas
        payload["tool_choice"] = "auto"
    dados = _requisicao("/chat/completions", payload, metodo="POST", p=prov, timeout=timeout)
    try:
        escolha = dados["choices"][0]
    except (KeyError, IndexError, TypeError) as e:
        raise LlError(f"Resposta sem choices: {json.dumps(dados)[:300]}") from e
    return escolha


def _texto_da_mensagem(mensagem: dict) -> str:
    """O texto de um turno do laço: `content`, ou o raciocínio quando só ele veio."""
    conteudo = mensagem.get("content")
    if isinstance(conteudo, str):
        limpo = _sem_raciocinio(conteudo)
        if limpo:
            return limpo
    rac = mensagem.get("reasoning_content")
    return _sem_raciocinio(rac) if isinstance(rac, str) else ""


def formato_em_uso(p: Optional[Provedor] = None) -> str:
    """
    O `response_format.type` que o servidor aceitou na última chamada.

    '' antes da primeira. Serve para o log do pipeline dizer se a estrutura foi
    imposta por gramática (`json_schema`) ou apenas pedida no prompt (`text`).
    """
    aceito = _rf_ok.get(_chave_do_provedor(provedor(p)))
    return aceito["type"] if aceito else ""


def status(p: Optional[Provedor] = None, limite_modelos: int = 10) -> dict:
    """
    Diagnóstico para CLI e UI: provedor ativo, transporte e modelos à vista.

    `limite_modelos` corta a lista para o badge; 0 devolve o roster inteiro, que é
    o que o seletor do editor precisa — um provedor de nuvem (o `opencode models`)
    anuncia centenas de modelos e oferecer dez não é escolher nada.
    """
    prov = provedor(p)
    base = {
        "provider": prov.id,
        "provider_nome": prov.nome,
        "tipo": prov.tipo,
        "base_url": prov.base_url,
        "comando": list(prov.comando),
        "auth_env": prov.api_key_env,
        "auth": bool(prov.api_key),
    }
    try:
        modelos = list_models(prov)
        alvo = escolher_modelo(p=prov) if modelos else ""
        return {
            **base,
            "connected": True,
            "model": alvo or "(nenhum)",
            "models": modelos[:limite_modelos] if limite_modelos > 0 else modelos,
            "models_total": len(modelos),
        }
    except LlError as e:
        return {**base, "connected": False, "error": str(e)}


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="python -m engine.llm",
        description="Mostra o provedor LLM ativo e o que ele responde; --texto faz um pedido.",
    )
    ap.add_argument("--json", action="store_true", help="imprime o status como JSON")
    ap.add_argument("--texto", metavar="PEDIDO", help="pede um texto ao modelo e imprime")
    ap.add_argument("--modelo", default="", help="força um modelo neste pedido")
    return ap


def main(argv: Optional[list[str]] = None) -> int:
    ai_provedores.console_utf8()
    args = _parser().parse_args(argv)
    try:
        prov = ai_provedores.ativo()
        if args.texto:
            print(gerar_texto(system="", user=args.texto, modelo=args.modelo, p=prov))
            return 0
        st = status(prov)
    except (LlError, ai_provedores.ProvedorError) as e:
        print(f"[llm] ERRO: {e}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(st, ensure_ascii=False, indent=2))
        return 0 if st["connected"] else 1
    alvo = onde(prov)
    if not st["connected"]:
        print(f"[llm] {prov.id} — {prov.nome} em {alvo}: desconectado")
        print(f"[llm] {st['error']}")
        return 1
    token = "token lido de " + st["auth_env"] if st["auth"] else "sem token"
    print(f"[llm] {prov.id} — {prov.nome} em {alvo} ({token})")
    print(f"[llm] modelo ativo: {st['model']} · {st['models_total']} disponíveis")
    for m in st["models"][:10]:
        print(f"[llm]   · {m}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
