"""
Registro de provedores de IA do ClipMind.

"Qual modelo edita meu vídeo?" é decisão do operador, não do código. Aqui vivem
as definições de provedor — LM Studio local, Ollama, qualquer endpoint
OpenAI-compatível e o CLI do OpenCode — e a escolha ativa, gravada em
`state/ai.json`. O `engine.llm` executa o que este módulo descreve; a interface
web mostra e aplica a seleção.

O segredo nunca passa por este arquivo. Cada provedor nomeia a variável de
ambiente onde o token mora (`api_key_env`) e o estado em disco guarda apenas
provedor, base URL e modelo. O valor do token é lido do ambiente no momento do
uso e nunca é escrito em arquivo, log, teste ou doc.

Precedência (do mais forte para o mais fraco):

    CLIPMIND_AI_PROVIDER   escolhe qual provedor está ativo neste processo
    CLIPMIND_LLM_BASE_URL  sobrescreve o base URL do provedor ativo
    CLIPMIND_LLM_MODEL     sobrescreve o modelo do provedor ativo
    CLIPMIND_MODEL         idem, nome histórico do agente de timeline
    CLIPMIND_LLM_TIMEOUT   sobrescreve os segundos por requisição
    state/ai.json          o que foi escolhido na interface ou no CLI
    presets                os padrões deste módulo

    python -m engine.ai_provedores                      # o que existe e o que está ativo
    python -m engine.ai_provedores --usar ollama        # aponta para outro servidor
    python -m engine.ai_provedores --usar lmstudio --modelo qwen/qwen3.8-27b
    python -m engine.ai_provedores --novo sala --nome "LM Studio da LAN" \\
        --base-url http://192.168.0.20:1234/v1
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Optional

RAIZ = Path(__file__).resolve().parents[1]

logger = logging.getLogger("clipmind.ai_provedores")

# Nome da variável onde o token do LM Studio vive. O nome é público; o valor, não.
TOKEN_LLM = "CLIPMIND_LLM_API_KEY"
TIMEOUT_PADRAO = 900.0
ID_PADRAO = "lmstudio"

_ID_VALIDO = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,39}$")


class ProvedorError(RuntimeError):
    """Configuração de provedor impossível de usar, com mensagem acionável."""


@dataclass(frozen=True)
class Provedor:
    """
    Um servidor de IA apontável.

    `tipo` decide o transporte: ``"openai"`` fala ``/chat/completions`` com a
    base URL; ``"cli"`` executa um comando local (o OpenCode) e não tem base URL
    nem token próprios — quem autentica é o CLI. `comando` é o argv de geração e
    `modelos_cmd`, o de listagem do roster; sem este, a lista vem do HTTP. No
    `comando`, os tokens `{modelo}` e `{prompt}` marcam onde cada valor entra —
    necessário quando a CLI não usa `-m` (o `lms chat` quer o modelo antes do
    texto e o texto depois de `-p`).
    """

    id: str
    nome: str
    tipo: str = "openai"
    base_url: str = ""
    modelo: str = ""
    api_key_env: str = ""
    comando: tuple[str, ...] = ()
    modelos_cmd: tuple[str, ...] = ()
    timeout: float = TIMEOUT_PADRAO
    local: bool = False

    @property
    def api_key(self) -> str:
        """O token lido do ambiente agora; vazio quando o servidor não exige."""
        return os.getenv(self.api_key_env, "") if self.api_key_env else ""

    @property
    def exige_token(self) -> bool:
        return bool(self.api_key_env)

    @property
    def url_base(self) -> str:
        """Base sem a barra final, pronta para receber ``/models`` ou ``/chat/completions``."""
        return self.base_url.rstrip("/")


PRESETS: tuple[Provedor, ...] = (
    Provedor(
        id="lmstudio",
        nome="LM Studio local",
        base_url="http://127.0.0.1:1234/v1",
        api_key_env=TOKEN_LLM,
        local=True,
    ),
    Provedor(
        id="lmstudio-cli",
        nome="LM Studio (CLI)",
        tipo="cli",
        comando=("lms", "chat", "{modelo}", "--reasoning", "off", "-p", "{prompt}"),
        modelos_cmd=("lms", "ls"),
        local=True,
    ),
    Provedor(
        id="ollama",
        nome="Ollama local",
        base_url="http://127.0.0.1:11434/v1",
        local=True,
    ),
    Provedor(
        id="openrouter",
        nome="OpenRouter",
        base_url="https://openrouter.ai/api/v1",
        api_key_env="OPENROUTER_API_KEY",
    ),
    Provedor(
        id="opencode",
        nome="OpenCode (CLI)",
        tipo="cli",
        comando=("opencode", "run"),
        modelos_cmd=("opencode", "models"),
        # sem modelo o OpenCode usa o padrão da conta, que pode cobrar
        modelo="opencode/deepseek-v4.1-flash-free",
    ),
)


def arquivo_estado() -> Path:
    """Onde a escolha vive. Fora do git: é preferência desta máquina."""
    return Path(os.getenv("CLIPMIND_AI_STATE", str(RAIZ / "state" / "ai.json")))


def _estado() -> dict:
    caminho = arquivo_estado()
    if not caminho.is_file():
        return {}
    try:
        dados = json.loads(caminho.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        logger.warning("estado de IA ilegível em %s (%s); usando os padrões", caminho, e)
        return {}
    return dados if isinstance(dados, dict) else {}


def _gravar_estado(dados: dict) -> None:
    caminho = arquivo_estado()
    caminho.parent.mkdir(parents=True, exist_ok=True)
    temporario = caminho.with_name(caminho.name + ".tmp")
    temporario.write_text(
        json.dumps(dados, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    os.replace(temporario, caminho)


def _de_dict(pid: str, campos: dict) -> Provedor:
    comando = campos.get("comando") or ()
    return Provedor(
        id=pid,
        nome=str(campos.get("nome") or pid),
        tipo=str(campos.get("tipo") or "openai"),
        base_url=str(campos.get("base_url") or ""),
        modelo=str(campos.get("modelo") or ""),
        api_key_env=str(campos.get("api_key_env") or ""),
        comando=tuple(str(c) for c in comando),
        modelos_cmd=tuple(str(c) for c in (campos.get("modelos_cmd") or ())),
        timeout=_float(campos.get("timeout"), TIMEOUT_PADRAO),
        local=bool(campos.get("local")),
    )


def _float(valor: object, padrao: float) -> float:
    if valor in (None, ""):
        return padrao
    try:
        return float(str(valor))
    except ValueError:
        logger.warning("timeout de IA %r não é número; usando %s", valor, padrao)
        return padrao


def _personais(dados: dict) -> dict[str, Provedor]:
    sair = {}
    for pid, campos in (dados.get("personalizados") or {}).items():
        if isinstance(campos, dict):
            sair[str(pid)] = _de_dict(str(pid), campos)
    return sair


def listar() -> dict[str, Provedor]:
    """Todos os provedores disponíveis, com o que a interface salvou por cima."""
    dados = _estado()
    base = {p.id: p for p in PRESETS}
    base.update(_personais(dados))
    ajustes = dados.get("ajustes") or {}
    saida = {}
    for pid, prov in base.items():
        cam = ajustes.get(pid)
        if isinstance(cam, dict):
            novo = {
                k: str(v)
                for k, v in cam.items()
                if k in ("nome", "base_url", "modelo", "api_key_env") and str(v or "")
            }
            if "timeout" in cam:
                novo["timeout"] = _float(cam.get("timeout"), prov.timeout)
            prov = replace(prov, **novo)
        saida[pid] = prov
    return saida


def ids_possiveis() -> list[str]:
    return sorted(listar())


def id_ativo() -> str:
    return os.getenv("CLIPMIND_AI_PROVIDER", "").strip() or str(
        _estado().get("ativo") or ID_PADRAO
    )


def ativo() -> Provedor:
    """O provedor que o processo deve usar agora, com as variáveis de ambiente aplicadas."""
    todos = listar()
    pid = id_ativo()
    if pid not in todos:
        de_env = os.getenv("CLIPMIND_AI_PROVIDER", "").strip()
        saida = f"Provedor {pid!r} não existe. Disponíveis: {', '.join(sorted(todos))}. "
        saida += (
            "Corrija ou remova CLIPMIND_AI_PROVIDER."
            if de_env
            else "Escolha com `python -m engine.ai_provedores --usar <id>`."
        )
        raise ProvedorError(saida)
    prov = todos[pid]
    mudanca: dict[str, object] = {}
    base_url = os.getenv("CLIPMIND_LLM_BASE_URL", "").strip()
    if base_url:
        mudanca["base_url"] = base_url
    modelo = os.getenv("CLIPMIND_LLM_MODEL", "").strip() or os.getenv("CLIPMIND_MODEL", "").strip()
    if modelo:
        mudanca["modelo"] = modelo
    if os.getenv("CLIPMIND_LLM_TIMEOUT", "").strip():
        mudanca["timeout"] = _float(
            os.getenv("CLIPMIND_LLM_TIMEOUT"), prov.timeout
        )
    return replace(prov, **mudanca) if mudanca else prov


def _guardar_ajuste(dados: dict, pid: str, **campos) -> None:
    """Mexe num provedor pronto sem apagar o que já estava ajustado."""
    brutos = dados.get("ajustes")
    ajustes = dict(brutos) if isinstance(brutos, dict) else {}
    um = ajustes.get(pid)
    um = dict(um) if isinstance(um, dict) else {}
    um.update({k: v for k, v in campos.items() if v not in (None, "")})
    ajustes[pid] = um
    dados["ajustes"] = ajustes


def definir_ativo(pid: str, modelo: str = "", timeout: object = "") -> Provedor:
    """
    Marca o provedor (e opcionalmente o modelo e o prazo dele) como escolha desta máquina.

    Quem guarda conversa em andamento (o agente de timeline) deve descartar o
    histórico: a resposta anterior veio de outro modelo.
    """
    todos = listar()
    if pid not in todos:
        raise ProvedorError(
            f"Provedor {pid!r} não existe. Disponíveis: {', '.join(sorted(todos))}."
        )
    dados = _estado()
    dados["ativo"] = pid
    campos: dict[str, object] = {"modelo": modelo}
    if timeout not in (None, ""):
        campos["timeout"] = _segundos(timeout)
    _guardar_ajuste(dados, pid, **campos)
    _gravar_estado(dados)
    return listar()[pid]


def _segundos(valor: object) -> float:
    """
    Valida o prazo digitado na CLI.

    Um "10min" virar o padrão em silêncio faria o usuário acreditar que ajustou.
    """
    try:
        n = float(str(valor).strip())
    except (TypeError, ValueError):
        raise ProvedorError(
            f"Timeout {valor!r} não é número de segundos (ex.: 900)."
        ) from None
    if n <= 0:
        raise ProvedorError(f"Timeout de {n:g}s não serve: precisa ser positivo.")
    return n


def definir_personalizado(
    pid: str,
    nome: str = "",
    base_url: str = "",
    modelo: str = "",
    api_key_env: str = "",
    comando: tuple[str, ...] = (),
    timeout: object = "",
) -> Provedor:
    """Cadastra um servidor próprio: um LM Studio em outra máquina, um endpoint interno."""
    if not _ID_VALIDO.match(pid):
        raise ProvedorError(
            f"Id {pid!r} inválido: use letras minúsculas, números, '.', '_' ou '-' "
            "(exemplo: `sala`)."
        )
    if pid in {p.id for p in PRESETS}:
        raise ProvedorError(
            f"{pid!r} já é um provedor pronto. Ajuste-o com --usar {pid} --modelo ... "
            "ou aponte CLIPMIND_LLM_BASE_URL para trocar o endereço."
        )
    dados = _estado()
    pessoais = _personais(dados)
    anterior = pessoais.get(pid)
    novo_base = base_url or (anterior.base_url if anterior else "")
    novo_comando = tuple(comando) or (anterior.comando if anterior else ())
    if not novo_base and not novo_comando:
        raise ProvedorError(
            f"Provedor {pid!r} precisa de --base-url (http://... ou https://...) ou "
            "de um comando."
        )
    if novo_base and not re.match(r"^https?://", novo_base):
        raise ProvedorError(
            f"Base URL {novo_base!r} sem http:// ou https:// — não vou adivinhar o esquema."
        )
    pessoais[pid] = Provedor(
        id=pid,
        nome=nome or (anterior.nome if anterior else pid),
        # Um provedor definido por comando é uma CLI; por endereço é HTTP. Quem já
        # existia mantém o tipo, trocar a natureza do provedor é re-registrá-lo.
        tipo=(anterior.tipo if anterior else ("cli" if novo_comando and not novo_base else "openai")),
        base_url=novo_base,
        modelo=modelo or (anterior.modelo if anterior else ""),
        api_key_env=api_key_env or (anterior.api_key_env if anterior else ""),
        comando=novo_comando,
        modelos_cmd=anterior.modelos_cmd if anterior else (),
        timeout=_segundos(timeout) if timeout not in (None, "") else (
            anterior.timeout if anterior else TIMEOUT_PADRAO
        ),
        local=bool(anterior.local) if anterior else False,
    )
    dados["personalizados"] = {k: _para_dict(v) for k, v in pessoais.items()}
    _gravar_estado(dados)
    return listar()[pid]


def _para_dict(p: Provedor) -> dict:
    return {
        "nome": p.nome,
        "tipo": p.tipo,
        "base_url": p.base_url,
        "modelo": p.modelo,
        "api_key_env": p.api_key_env,
        "comando": list(p.comando),
        "modelos_cmd": list(p.modelos_cmd),
        "timeout": p.timeout,
        "local": p.local,
    }


def resumo() -> list[dict]:
    """Uma linha por provedor, pronta para a interface. O token nunca aparece."""
    ativo_id = id_ativo()
    linhas = []
    for pid, p in sorted(listar().items()):
        linhas.append(
            {
                "id": pid,
                "nome": p.nome,
                "tipo": p.tipo,
                "base_url": p.base_url,
                "modelo": p.modelo,
                "local": p.local,
                "ativo": pid == ativo_id,
                "api_key_env": p.api_key_env,
                "token_definido": bool(p.api_key),
                "comando": list(p.comando),
                "timeout": p.timeout,
            }
        )
    return linhas


def _parser(argv: Optional[list[str]] = None) -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m engine.ai_provedores",
        description="Aponta o ClipMind para o modelo de IA que você quiser.",
    )
    p.add_argument("--usar", metavar="ID", help="define o provedor ativo")
    p.add_argument("--modelo", metavar="ID", help="modelo a usar no provedor escolhido")
    p.add_argument("--novo", metavar="ID", help="cadastra um provedor próprio")
    p.add_argument("--nome", default="", help="nome de exibição do provedor próprio")
    p.add_argument("--base-url", default="", help="http://host:porta/v1 do servidor")
    p.add_argument(
        "--token-env",
        default="",
        help="NOME da variável de ambiente com o token (o valor não vai para arquivo)",
    )
    p.add_argument(
        "--comando",
        nargs="+",
        default=None,
        metavar="ARGO",
        help="comando de um provedor CLI (ex.: --comando opencode run)",
    )
    p.add_argument(
        "--timeout",
        default="",
        metavar="SEGUNDOS",
        help="prazo de cada requisição (um 27B carrega em minutos; ex.: 1800)",
    )
    p.add_argument("--json", action="store_true", help="saída para máquina ler")
    return p


def console_utf8() -> None:
    """
    Troca o codepage dos streams para UTF-8.

    O CMD/PowerShell desta máquina abre em cp1252 e as mensagens daqui têm travessão
    e acentos: sem isso o `print` final de um trabalho que já deu certo é o que quebra.
    """
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")


def main(argv: Optional[list[str]] = None) -> int:
    console_utf8()
    args = _parser(argv).parse_args(argv)
    try:
        if args.novo:
            definir_personalizado(
                args.novo,
                nome=args.nome,
                base_url=args.base_url,
                modelo=args.modelo,
                api_key_env=args.token_env,
                comando=tuple(args.comando or ()),
                timeout=args.timeout,
            )
        if args.usar:
            provedor = definir_ativo(args.usar, args.modelo, args.timeout)
            print(f"[ia] ativo: {provedor.id} — {provedor.nome} ({provedor.base_url or ' '.join(provedor.comando)})")
            print(f"[ia] modelo: {provedor.modelo or '(primeiro do servidor)'}")
            print(f"[ia] prazo por requisição: {provedor.timeout:g}s")
            return 0
    except ProvedorError as e:
        print(f"[ia] ERRO: {e}", file=sys.stderr)
        return 2
    except OSError as e:
        print(f"[ia] ERRO: não consegui gravar a escolha: {e}", file=sys.stderr)
        return 2

    linhas = resumo()
    if args.json:
        print(json.dumps({"ativo": id_ativo(), "provedores": linhas}, ensure_ascii=False))
        return 0
    atual = id_ativo()
    print(f"[ia] provedor ativo: {atual}")
    for l in linhas:
        alvo = l["base_url"] or " ".join(l["comando"]) or "(sem endereço)"
        marca = "*" if l["id"] == atual else " "
        token = ""
        if l["api_key_env"]:
            token = f" token={'sim' if l['token_definido'] else 'ausente'}"
        print(
            f" {marca} {l['id']:<12} {l['nome']:<22} {alvo:<40} "
            f"modelo={l['modelo'] or '(auto)'}{token}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
