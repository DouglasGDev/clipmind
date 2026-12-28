"""
Fixtures compartilhadas dos testes do ClipMind.

Isola o diretório de projetos antes de qualquer import do motor: PROJECTS_DIR é
lido no import de editor_project, então a variável de ambiente precisa ser
definida aqui, no primeiro módulo carregado pelo pytest.
"""

import json
import os
import socket
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional

_TMP_ROOT = Path(tempfile.mkdtemp(prefix="clipmind-tests-"))
os.environ["CLIPMIND_PROJECTS"] = str(_TMP_ROOT / "projects")
# O estado de IA (provedor/modelo ativos) é por máquina: os testes nunca podem ler
# nem escrever o state/ai.json de quem desenvolve.
os.environ["CLIPMIND_AI_STATE"] = str(_TMP_ROOT / "ai.json")
# a voz natural instalada na máquina não pode mudar o catálogo dos testes
os.environ["CLIPMIND_CHATTERBOX_MODELOS"] = str(_TMP_ROOT / "sem-chatterbox")

import pytest  # noqa: E402

RAIZ = Path(__file__).resolve().parents[1]
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

from engine import editor_render  # noqa: E402
from engine import llm  # noqa: E402
from engine import timeline_agent  # noqa: E402
from engine.ai_provedores import Provedor  # noqa: E402
from engine.editor_project import ProjectStore  # noqa: E402

MEDIA = RAIZ / "test_videos"


def _tem_media() -> bool:
    return all((MEDIA / nome).is_file() for nome in ("timeline_teste.mp4", "clipe_a.mp4", "legenda.srt"))


requires_media = pytest.mark.skipif(not _tem_media(), reason="mídia de teste ausente em ./test_videos")


@pytest.fixture
def store(tmp_path) -> ProjectStore:
    return ProjectStore(root=tmp_path / "projects")


@pytest.fixture
def loja(tmp_path, monkeypatch) -> ProjectStore:
    """
    Loja isolada para as ferramentas do agente.

    Troca o STORE singleton do módulo e derruba a conversa entre testes: o que o
    modelo combinou num teste não pode aparecer no outro. Fica aqui porque o
    contrato das ferramentas é exercitado em mais de um arquivo de teste.
    """
    nova = ProjectStore(root=tmp_path / "projetos")
    monkeypatch.setattr(timeline_agent, "STORE", nova)
    timeline_agent.reset_chat()
    yield nova
    timeline_agent.reset_chat()


@pytest.fixture
def render_dir(tmp_path, monkeypatch) -> Path:
    destino = tmp_path / "output"
    destino.mkdir()
    monkeypatch.setattr(editor_render, "OUTPUT_DIR", destino)
    return destino


@pytest.fixture
def projeto_media(store):
    """Projeto com um clipe de 6 s de timeline_teste.mp4 na faixa v1."""
    projeto = store.create("Teste Render", 1920, 1080, 30)
    with store.edit(projeto["id"], "adicionar clipe") as vivo:
        from engine.editor_project import add_clip
        add_clip(vivo, track_id="v1", source=str(MEDIA / "timeline_teste.mp4"))
    return store.get(projeto["id"])


# ------------------------------------------------------- servidor LLM falso


class ServidorLLM:
    """
    Servidor OpenAI-compatível na loopback.

    É código de teste, não dublê do produto: o `engine.llm` faz um request HTTP
    real, e aqui conferem-se caminho, header de autenticação e corpo JSON. As
    respostas podem ser uma lista consumida em ordem, para exercitar a rodada de
    conserto de JSON e as várias rodadas do laço de ferramentas.

    `rf_aceito` restringe os `response_format.type` que o servidor pega — foi
    exatamente o 400 do LM Studio que quebrou o pipeline na vida real.
    `modelos` é o roster do GET /models; vazio é o servidor sem nada baixado.
    `demora` e `erro` reproduzem os dois modos de falha que o usuário vê: o
    modelo que não responde a tempo e o que responde errado.
    """

    def __init__(
        self,
        respostas,
        token: str = "",
        rf_aceito: tuple[str, ...] = (),
        modelos: tuple[str, ...] = ("qwen-3.5-27b",),
        demora: float = 0.0,
        erro: Optional[tuple[int, dict]] = None,
    ):
        self.respostas = respostas if isinstance(respostas, list) else [respostas]
        self.token = token
        self.rf_aceito = rf_aceito
        self.modelos = list(modelos)
        self.demora = demora
        self.erro = erro
        self.pedidos: list[dict] = []
        self.consultas: list[str] = []
        self._aceitos = 0
        externo = self

        class Tratador(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                bruto = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                payload = json.loads(bruto.decode("utf-8"))
                externo.pedidos.append(
                    {
                        "path": self.path,
                        "auth": self.headers.get("Authorization"),
                        "json": payload,
                    }
                )
                if externo.demora:
                    time.sleep(externo.demora)
                if externo.erro:
                    externo._responder(self, externo.erro[0], externo.erro[1])
                    return
                if externo.token and self.headers.get("Authorization") != f"Bearer {externo.token}":
                    externo._responder(self, 401, {"error": "invalid token"})
                    return
                if externo.rf_aceito:
                    tipo = (payload.get("response_format") or {}).get("type")
                    if tipo not in externo.rf_aceito:
                        nomes = " or ".join(f"'{t}'" for t in externo.rf_aceito)
                        externo._responder(
                            self, 400, {"error": f"'response_format.type' must be {nomes}"}
                        )
                        return
                indice = min(externo._aceitos, len(externo.respostas) - 1)
                externo._aceitos += 1
                externo._responder(self, 200, externo.respostas[indice])

            def do_GET(self):  # noqa: N802
                externo.consultas.append(self.path)
                externo._responder(
                    self, 200, {"data": [{"id": m} for m in externo.modelos]}
                )

            def log_message(self, *args):
                pass

        class _Servidor(ThreadingHTTPServer):
            """
            Silencia o traceback de um cliente que desistiu no prazo.

            Com `demora` alta, o handler ainda escreve a resposta depois que o
            urllib já fechou a conexão; isso é esperado no teste e não é um bug.
            """

            daemon_threads = True

            def handle_error(self, request, client_address):
                return None

        self._server = _Servidor(("127.0.0.1", 0), Tratador)
        self.base_url = f"http://127.0.0.1:{self._server.server_address[1]}/v1"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @staticmethod
    def _responder(handler, codigo: int, dados: dict) -> None:
        corpo = json.dumps(dados, ensure_ascii=False).encode("utf-8")
        handler.send_response(codigo)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", str(len(corpo)))
        handler.end_headers()
        handler.wfile.write(corpo)

    def __enter__(self) -> "ServidorLLM":
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._server.shutdown()
        self._server.server_close()
        return False


def resposta_de(texto: str = "", chamadas: tuple[dict, ...] = ()) -> dict:
    """Um `choices[0].message` no wire format OpenAI — texto, tool_calls, ou os dois."""
    mensagem: dict = {"role": "assistant", "content": texto}
    if chamadas:
        mensagem["tool_calls"] = list(chamadas)
    return {"choices": [{"message": mensagem, "finish_reason": "tool_calls" if chamadas else "stop"}]}


def chamada_de(nome: str, argumentos: dict, id_: str = "call_1") -> dict:
    """O `tool_calls[]` que o modelo escreve, com os argumentos como string JSON."""
    return {
        "id": id_,
        "type": "function",
        "function": {"name": nome, "arguments": json.dumps(argumentos, ensure_ascii=False)},
    }


# ------------------------------------------------- pontaria de provedor falsa


def porta_livre() -> int:
    """Um número de porta que ninguém está escutando — o servidor fora do ar."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def apontar_provedor(monkeypatch, base_url: str, **extra) -> Provedor:
    """
    Faz todo pedido de IA do teste cair neste endereço.

    Derruba `CLIPMIND_LLM_API_KEY` do ambiente: os testes precisam do estado
    "sem token" para exercitar o 401, e nunca podem depender da chave real de
    quem desenvolve — que não é segredo de teste e vazaria nos pedidos.
    """
    prov = Provedor(
        id="laço",
        nome="Servidor de teste",
        base_url=base_url,
        api_key_env="CLIPMIND_LLM_API_KEY",
        **extra,
    )
    monkeypatch.setattr(llm.ai_provedores, "ativo", lambda: prov)
    monkeypatch.delenv("CLIPMIND_LLM_API_KEY", raising=False)
    return prov

