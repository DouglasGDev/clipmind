"""
Testes do agente de timeline (timeline_agent) com um servidor LLM local.

Nada aqui fala com a GPU: o que se prova é o contrato entre a IA e o motor, que
é justamente a parte que não pode falhar quando o modelo decide chamar uma
ferramenta. O servidor é um OpenAI-compatível real na loopback (`conftest.
ServidorLLM`), então o wire format exercitado é o mesmo do LM Studio, do Ollama
ou de um endpoint próprio.

Coberto:
- a superfície de ferramentas é fechada e nenhuma aceita comando de shell;
- toda ferramenta devolve JSON com "ok" e valida antes de tocar na timeline;
- operação rejeitada não move nada, não apaga nada e não gasta undo;
- exclusão exige aval explícito do usuário;
- cada edição aprovada é exatamente um passo de undo;
- o resumo enviado ao modelo tem teto, para não estourar a janela de contexto;
- o turno reporta servidor fora do ar, 401, servidor lento, roster vazio e
  modelo apontado fora da lista em linguagem acionável.
"""

import asyncio
import inspect
import json
import shutil
from types import SimpleNamespace

import pytest

from conftest import (
    MEDIA,
    ServidorLLM,
    apontar_provedor,
    chamada_de,
    porta_livre,
    requires_media,
    resposta_de,
)
from engine import ai_ferramentas
from engine import editor_render
from engine import editor_project as ep
from engine import timeline_agent
from engine.editor_project import ProjectStore, get_clip


# --------------------------------------------------------------------- infra


def _resposta(texto: str) -> dict:
    """Toda ferramenta devolve uma string JSON; jamais um rastreio."""
    assert isinstance(texto, str), "ferramenta precisa devolver texto"
    dados = json.loads(texto)
    assert isinstance(dados, dict)
    assert "ok" in dados
    return dados


def _projeto(nova: ProjectStore, nome: str = "Projeto IA") -> str:
    projeto = nova.create(nome, 1280, 720, 30)
    nova.set_active(projeto["id"])
    return projeto["id"]


def _por_nome(nome: str):
    for ferramenta in timeline_agent.TOOLS:
        if ferramenta.__name__ == nome:
            return ferramenta
    raise AssertionError(f"ferramenta {nome} não está registrada")


def _roda(coro):
    """Cada teste abre o próprio event loop; não dependemos de plugin asyncio."""
    return asyncio.run(coro)


async def _sem_eventos(evento: dict) -> None:
    return None


ID_AUSENTE = "p_0000000000"

# Algumas ferramentas validam os próprios argumentos antes de abrir o projeto;
# um argumento real é o que faz o caminho chegar até a loja e devolver 404.
_ARGUMENTOS_MINIMOS = {
    "configure_edit_project": {"width": 1920},
    "set_timeline_clip": {"clip_id": "c_qualquer", "volume": 0.5},
}


# ------------------------------------------------------------------ registro

NOMES_ESPERADOS = {
    "create_edit_project",
    "inspect_edit_project",
    "configure_edit_project",
    "add_timeline_clip",
    "add_timeline_text",
    "add_timeline_subtitles",
    "move_timeline_clip",
    "trim_timeline_clip",
    "split_timeline_clip",
    "delete_timeline_clip",
    "duplicate_timeline_clip",
    "fine_timeline_edit",
    "set_timeline_clip",
    "add_timeline_marker",
    "analyze_timeline_clip",
    "clear_timeline_annotations",
    "validate_timeline",
    "render_timeline",
    "check_render_job",
    "list_editor_skills",
    "load_editor_skill",
}


def test_conjunto_de_ferramentas_e_fechado_e_sem_duplicata():
    """
    A lista é o que o modelo pode tocar. Mudá-la passa por aqui, o que força a
    decisão de segurança de cada ferramenta nova.
    """
    nomes = {f.__name__ for f in timeline_agent.TOOLS}
    assert nomes == NOMES_ESPERADOS
    assert len(timeline_agent.TOOLS) == len(nomes)


def test_nenhuma_ferramenta_aceita_comando_de_shell():
    """Só o motor chega ao FFmpeg; a IA nunca recebe linha de comando nem caminho raiz."""
    proibidos = {"command", "cmd", "args", "argv", "shell", "script", "ffmpeg", "path"}
    for ferramenta in timeline_agent.TOOLS:
        argumentos = set(inspect.signature(ferramenta).parameters)
        assert not (argumentos & proibidos), f"{ferramenta.__name__} expõe {argumentos & proibidos}"
    fontes = open(timeline_agent.__file__, encoding="utf-8").read()
    for marca in ("subprocess", "os.system", "Popen", "eval(", "exec("):
        assert marca not in fontes, f"timeline_agent importa {marca}"


def test_toda_ferramenta_tem_docstring_que_o_modelo_le():
    for ferramenta in timeline_agent.TOOLS:
        doc = (ferramenta.__doc__ or "").strip()
        assert len(doc) > 40, f"{ferramenta.__name__} está sem docstring útil"


def test_prompt_de_sistema_declara_os_limites_do_motor():
    prompt = timeline_agent._system_prompt()
    assert "confirm=true" in prompt
    assert "Nunca invente" in prompt
    assert "check_render_job" in prompt
    for assunto in ("keyframe", "rastreamento", "transcri"):
        assert assunto in prompt, f"{assunto} não aparece na lista do que não prometer"


@pytest.mark.parametrize(
    "nome",
    sorted(
        f.__name__
        for f in timeline_agent.TOOLS
        if "project_id" in inspect.signature(f).parameters
    ),
)
def test_toda_ferramenta_de_projeto_traduz_id_desconhecido_em_json(nome, loja):
    """Nenhuma ferramenta deixa o erro virar exceção: o modelo precisa ler a resposta."""
    params = inspect.signature(_por_nome(nome)).parameters
    argumentos = dict(_ARGUMENTOS_MINIMOS.get(nome, {}))
    argumentos["project_id"] = ID_AUSENTE
    if "confirm" in params:
        argumentos["confirm"] = True
    resposta = _resposta(_por_nome(nome)(**argumentos))
    assert resposta["ok"] is False
    assert "não encontrado" in resposta["erro"]


# ------------------------------------------------------------------- projetos


def test_create_edit_project_deixa_o_novo_como_ativo(loja):
    resposta = _resposta(timeline_agent.create_edit_project("Aula", width=1080, height=1920))
    assert resposta["ok"] is True
    pid = resposta["project_id"]
    projeto = loja.get(pid)
    assert projeto["name"] == "Aula"
    assert (projeto["settings"]["width"], projeto["settings"]["height"]) == (1080, 1920)
    assert loja.get_active() == pid


def test_create_edit_project_recusa_nome_vazio_e_largura_impar(loja):
    assert _resposta(timeline_agent.create_edit_project(" "))["ok"] is False
    assert _resposta(timeline_agent.create_edit_project("Ímpar", width=1281))["ok"] is False
    assert loja.list_projects() == []


def test_configure_edit_project_exige_pelo_menos_um_campo(loja):
    pid = _projeto(loja)
    resposta = _resposta(timeline_agent.configure_edit_project(pid))
    assert resposta["ok"] is False
    assert "ao menos um campo" in resposta["erro"]
    assert loja.history(pid)["undo"] == []


def test_configure_edit_project_muda_resolucao_com_um_undo(loja):
    pid = _projeto(loja)
    assert _resposta(timeline_agent.configure_edit_project(pid, width=1920, height=1080))["ok"] is True
    assert loja.get(pid)["settings"]["width"] == 1920
    assert loja.history(pid)["undo"] == ["Alterar configurações"]


def test_inspect_sem_projeto_ativo_diz_o_que_fazer(loja):
    resposta = _resposta(timeline_agent.inspect_edit_project())
    assert resposta["ok"] is False
    assert "Nenhum projeto ativo" in resposta["erro"]


@requires_media
def test_inspect_devolve_tempos_e_ids_que_as_ferramentas_aceitam(loja):
    pid = _projeto(loja)
    with loja.edit(pid, "adicionar") as vivo:
        clipe = ep.add_clip(vivo, track_id="v1", source=str(MEDIA / "clipe_a.mp4"))
    resposta = json.loads(timeline_agent.inspect_edit_project(pid))
    assert resposta["ok"] is True
    assert resposta["project_id"] == pid
    assert resposta["duracao"] == "00:00:04"
    assert clipe["id"] in resposta["resumo"]
    assert resposta["erros"] == []


def test_brief_tem_teto_de_contexto(loja):
    """
    O resumo entra no prompt. Sem teto, um projeto grande empurra as instruções
    e os primeiros resultados para fora da janela e o modelo passa a inventar.
    """
    pid = _projeto(loja)
    with loja.edit(pid, "muitos titulos") as vivo:
        for i in range(120):
            ep.add_text_clip(vivo, "t1", text=f"titulo {i}", start=i * 10, duration=5)
    assert len(ep.project_summary(loja.get(pid))) > 5000
    resumo = json.loads(timeline_agent.inspect_edit_project(pid))["resumo"]
    assert len(resumo) <= 5000 + len("\n[resumo truncado]")
    assert resumo.endswith("[resumo truncado]")


# ------------------------------------------------------------------- edições


@requires_media
def test_add_clip_rejeita_arquivo_inexistente_sem_tocar_na_timeline(loja):
    pid = _projeto(loja)
    resposta = _resposta(timeline_agent.add_timeline_clip(pid, source="C:/nada/aqui.mp4"))
    assert resposta["ok"] is False
    assert "não encontrado" in resposta["erro"]
    assert loja.history(pid)["undo"] == []
    assert _faixa(loja.get(pid), "v1")["clips"] == []


@requires_media
def test_add_clip_recusa_colisao_na_mesma_faixa(loja):
    pid = _projeto(loja)
    primeiro = _resposta(timeline_agent.add_timeline_clip(
        pid, source=str(MEDIA / "clipe_a.mp4"), track="v1"))
    assert primeiro["ok"] is True
    conflito = _resposta(timeline_agent.add_timeline_clip(
        pid, source=str(MEDIA / "clipe_b.mp4"), track="v1", start=1))
    assert conflito["ok"] is False
    assert "colidir" in conflito["erro"]
    assert loja.history(pid)["undo"] == ["Adicionar clipe"]
    assert len(_faixa(loja.get(pid), "v1")["clips"]) == 1


@requires_media
def test_add_clip_recusa_velocidade_e_volume_fora_da_faixa(loja):
    pid = _projeto(loja)
    assert _resposta(timeline_agent.add_timeline_clip(
        pid, source=str(MEDIA / "clipe_a.mp4"), speed=99))["ok"] is False
    assert _resposta(timeline_agent.add_timeline_clip(
        pid, source=str(MEDIA / "clipe_a.mp4"), volume=9))["ok"] is False
    assert loja.history(pid)["undo"] == []


def test_cor_de_titulo_e_canonicizada_ou_recusada_antes_do_render(loja):
    pid = _projeto(loja)
    inventada = _resposta(timeline_agent.add_timeline_text(pid, text="Oi", color="cor-de-urubu"))
    assert inventada["ok"] is False
    assert "inválida" in inventada["erro"]
    assert _resposta(timeline_agent.add_timeline_text(pid, text="Oi", color="amarelo"))["ok"] is True
    cores = [c["text"]["color"] for c in _faixa(loja.get(pid), "t1")["clips"]]
    assert cores == ["#FFFF00"], "o motor guarda a forma hex que os dois filtros entendem"


def test_valor_fora_da_faixa_e_recusado_e_nao_gasta_undo(loja):
    pid = _projeto(loja)
    titulo = _resposta(timeline_agent.add_timeline_text(pid, text="Créditos", duration=2))
    resposta = _resposta(timeline_agent.set_timeline_clip(pid, clip_id=titulo["clip_id"], volume=99))
    assert resposta["ok"] is False
    assert loja.history(pid)["undo"] == ["Adicionar título"]


def test_set_sem_propriedade_alguma_e_recusado(loja):
    pid = _projeto(loja)
    titulo = _resposta(timeline_agent.add_timeline_text(pid, text="Créditos", duration=2))
    resposta = _resposta(timeline_agent.set_timeline_clip(pid, clip_id=titulo["clip_id"]))
    assert resposta["ok"] is False
    assert "Nenhuma propriedade" in resposta["erro"]
    assert loja.history(pid)["undo"] == ["Adicionar título"]


def test_propriedade_valida_altera_o_clipe_e_faz_um_undo(loja):
    pid = _projeto(loja)
    titulo = _resposta(timeline_agent.add_timeline_text(pid, text="Abertura", duration=2))
    resposta = _resposta(timeline_agent.set_timeline_clip(
        pid, clip_id=titulo["clip_id"], font_size=72, position="topo"))
    assert resposta["ok"] is True
    assert loja.history(pid)["undo"] == ["Alterar propriedades do clipe", "Adicionar título"]
    clipe = get_clip(loja.get(pid), titulo["clip_id"])[1]
    assert clipe["text"]["font_size"] == 72
    assert clipe["text"]["position"] == "topo"


def test_clipe_inexistente_e_reportado_com_o_id_que_o_modelo_usou(loja):
    pid = _projeto(loja)
    resposta = _resposta(timeline_agent.move_timeline_clip(pid, clip_id="c_fantasma", start=3))
    assert resposta["ok"] is False
    assert "c_fantasma" in resposta["erro"]
    assert loja.history(pid)["undo"] == []


def test_operacao_fina_so_aceita_slip_slide_roll(loja):
    pid = _projeto(loja)
    resposta = _resposta(timeline_agent.fine_timeline_edit(pid, clip_id="x", operation="warp"))
    assert resposta["ok"] is False
    assert "slip, slide ou roll" in resposta["erro"]
    assert loja.history(pid)["undo"] == []


def test_delete_sem_aval_do_usuario_nao_executa(loja):
    pid = _projeto(loja)
    titulo = _resposta(timeline_agent.add_timeline_text(pid, text="Para remover", duration=2))
    resposta = _resposta(timeline_agent.delete_timeline_clip(pid, clip_id=titulo["clip_id"]))
    assert resposta["ok"] is False
    assert resposta["requires_confirmation"] is True
    assert "confirm=true" in resposta["mensagem"]
    assert len(_faixa(loja.get(pid), "t1")["clips"]) == 1
    assert loja.history(pid)["undo"] == ["Adicionar título"]


def test_delete_com_aval_remove_e_continua_desfazivel(loja):
    pid = _projeto(loja)
    titulo = _resposta(timeline_agent.add_timeline_text(pid, text="Para remover", duration=2))
    removido = _resposta(timeline_agent.delete_timeline_clip(
        pid, clip_id=titulo["clip_id"], confirm=True))
    assert removido["ok"] is True
    assert _faixa(loja.get(pid), "t1")["clips"] == []
    assert loja.history(pid)["undo"] == ["Remover clipe", "Adicionar título"]
    loja.undo(pid)
    assert [c["id"] for c in _faixa(loja.get(pid), "t1")["clips"]] == [titulo["clip_id"]]


@requires_media
def test_split_e_duplicate_devolvem_os_novos_ids(loja):
    pid = _projeto(loja)
    clipe = _resposta(timeline_agent.add_timeline_clip(
        pid, source=str(MEDIA / "clipe_a.mp4"), track="v1"))
    dividido = _resposta(timeline_agent.split_timeline_clip(pid, clip_id=clipe["clip_id"], at=2))
    assert dividido["ok"] is True
    assert len(dividido["clip_ids"]) == 2
    duplicado = _resposta(timeline_agent.duplicate_timeline_clip(
        pid, clip_id=dividido["clip_ids"][0]))
    assert duplicado["ok"] is True
    assert duplicado["clip_id"] not in dividido["clip_ids"]
    assert len(_faixa(loja.get(pid), "v1")["clips"]) == 3
    assert loja.history(pid)["undo"] == ["Duplicar clipe", "Dividir clipe", "Adicionar clipe"]


def test_marcador_devolve_id_e_fica_na_timeline(loja):
    pid = _projeto(loja)
    resposta = _resposta(timeline_agent.add_timeline_marker(pid, time=12.5, label="pausa"))
    assert resposta["ok"] is True
    assert resposta["marker_id"].startswith("m")
    assert loja.get(pid)["markers"][0]["label"] == "pausa"


@requires_media
def test_validate_aponta_o_arquivo_que_sumiu_do_disco(loja, tmp_path):
    origem = tmp_path / "depois-sumiu.mp4"
    shutil.copyfile(MEDIA / "clipe_a.mp4", origem)
    pid = _projeto(loja)
    assert _resposta(timeline_agent.add_timeline_clip(
        pid, source=str(origem), track="v1"))["ok"] is True
    origem.unlink()
    resposta = _resposta(timeline_agent.validate_timeline(pid))
    assert resposta["ok"] is False
    assert [i for i in resposta["issues"] if i["severity"] == "error"]


def test_validate_de_projeto_vazio_nao_e_aprovado(loja):
    assert _resposta(timeline_agent.validate_timeline(_projeto(loja)))["ok"] is False


# ------------------------------------------------------------------- render


def test_render_devolve_o_job_sem_esperar_o_ffmpeg(loja, monkeypatch):
    chamadas: list[tuple[str, dict]] = []

    class _Fila:
        def submit(self, project_id, options):
            chamadas.append((project_id, options))
            return {"id": "job_abc", "status": "queued", "output_name": "Projeto-IA_preview.mp4"}

    monkeypatch.setattr(timeline_agent, "MANAGER", _Fila())
    pid = _projeto(loja)
    resposta = _resposta(timeline_agent.render_timeline(pid))
    assert resposta["ok"] is True
    assert resposta["job_id"] == "job_abc"
    assert resposta["output_name"] == "Projeto-IA_preview.mp4"
    assert "check_render_job" in resposta["mensagem"]
    assert chamadas == [(pid, {"preview": True, "format": "mp4"})]


def test_render_repassa_as_escolhas_de_exportacao(loja, monkeypatch):
    chamadas: list[dict] = []

    class _Fila:
        def submit(self, project_id, options):
            chamadas.append(options)
            return {"id": "job_x", "status": "queued", "output_name": "final.mkv"}

    monkeypatch.setattr(timeline_agent, "MANAGER", _Fila())
    pid = _projeto(loja)
    _resposta(timeline_agent.render_timeline(
        pid, preview=False, filename="Final", crf=18, format="mkv"))
    assert chamadas == [{"preview": False, "format": "mkv", "filename": "Final", "crf": 18}]


def test_render_de_projeto_sem_ipes_e_recusado_antes_de_abrir_thread(loja, monkeypatch, render_dir):
    fila = editor_render.RenderManager(store=loja)
    monkeypatch.setattr(timeline_agent, "MANAGER", fila)
    pid = _projeto(loja)
    resposta = _resposta(timeline_agent.render_timeline(pid, preview=True))
    assert resposta["ok"] is False
    assert resposta["erro"]
    assert fila.list(pid) == []


def test_check_render_job_mostra_status_progresso_e_qc(loja, monkeypatch):
    job = {
        "id": "job_1", "status": "done", "progress": 100, "message": "Concluído",
        "output_name": "P_preview.mp4", "error": None,
        "qc": {"ok": True, "issues": [{"code": "aviso"}] * 20,
               "measurements": {"duration": 4.0}},
    }
    monkeypatch.setattr(timeline_agent, "MANAGER", SimpleNamespace(get=lambda job_id: job))
    resposta = _resposta(timeline_agent.check_render_job("job_1"))
    assert resposta["ok"] is True
    assert resposta["arquivo"] == "P_preview.mp4"
    assert resposta["qc"]["measurements"]["duration"] == 4.0
    assert len(resposta["qc"]["issues"]) == 12, "a lista vem limitada para caber no contexto"


def test_check_render_job_em_andamento_nao_diz_que_acabou(loja, monkeypatch):
    job = {"id": "job_2", "status": "running", "progress": 40, "message": "Codificando",
           "output_name": None, "error": None, "qc": None}
    monkeypatch.setattr(timeline_agent, "MANAGER", SimpleNamespace(get=lambda job_id: job))
    resposta = _resposta(timeline_agent.check_render_job("job_2"))
    assert resposta["ok"] is False
    assert resposta["qc"] is None
    assert resposta["progress"] == 40


def test_check_render_job_de_id_inexistente_devolve_erro_legivel(loja):
    resposta = _resposta(timeline_agent.check_render_job("job_que_nao_existe"))
    assert resposta["ok"] is False
    assert "não encontrada" in resposta["erro"]


# ------------------------------------------------------------------- skills


def test_list_editor_skills_so_anuncia_skill_completa(loja):
    resposta = json.loads(timeline_agent.list_editor_skills())
    assert resposta["skills"]
    assert all(item["complete"] for item in resposta["skills"])
    assert all(item["name"] and item["description"] for item in resposta["skills"])


def test_load_editor_skill_devolve_o_procedimento(loja):
    resposta = json.loads(timeline_agent.load_editor_skill("video-editor-core"))
    assert resposta["name"] == "video-editor-core"
    assert "## 10." in resposta["content"]


def test_load_editor_skill_inexistente_devolve_erro(loja):
    assert _resposta(timeline_agent.load_editor_skill("faz-cafe"))["ok"] is False


# -------------------------------------------------------- turno com LM Studio


# --------------------------------------------------------------------- turno
#
# O turno roda contra um servidor OpenAI-compatível de verdade na loopback: o
# wire format — `tools`, `tool_calls`, `arguments` em string JSON, o resultado
# voltando como `role="tool"` — é justamente o que muda de um provedor para o
# outro, e é ele que não pode quebrar quando o modelo decide editar a timeline.


def _recolher() -> tuple[list[dict], object]:
    eventos: list[dict] = []

    async def on_event(evento: dict) -> None:
        eventos.append(evento)

    return eventos, on_event


def test_turno_chama_a_ferramenta_e_reporta_cada_evento_na_ordem(loja, monkeypatch):
    pid = _projeto(loja)
    final = "Abertura colocada na timeline."
    argumentos = {"project_id": pid, "text": "Abertura"}
    rodadas = [
        resposta_de(chamadas=(chamada_de("add_timeline_text", argumentos),)),
        resposta_de(final),
    ]
    with ServidorLLM(rodadas) as srv:
        apontar_provedor(monkeypatch, srv.base_url)
        eventos, on_event = _recolher()
        resposta = _roda(timeline_agent.run_timeline_turn(
            pid, "põe um título de abertura", on_event))

    assert resposta == final
    assert [e["kind"] for e in eventos] == ["tool_call", "tool_result", "text", "answer"]
    assert eventos[0]["args"] == argumentos
    assert eventos[1]["name"] == "add_timeline_text", "o resultado é entregue com o nome da chamada"
    assert json.loads(eventos[1]["result"])["ok"] is True
    assert eventos[3]["duration"] >= 0
    assert len(_faixa(loja.get(pid), "t1")["clips"]) == 1


def test_a_ferramenta_volta_para_o_modelo_no_papel_tool(loja, monkeypatch):
    """O contrato do wire: id da chamada, papel tool e as definições no pedido."""
    pid = _projeto(loja)
    rodadas = [
        resposta_de(chamadas=(chamada_de("add_timeline_marker", {"project_id": pid, "time": 2.5}),)),
        resposta_de("Marcador em 00:00:02.5."),
    ]
    with ServidorLLM(rodadas) as srv:
        apontar_provedor(monkeypatch, srv.base_url)
        _roda(timeline_agent.run_timeline_turn(pid, "marca aos 2,5s", _sem_eventos))

    primeiro, segundo = srv.pedidos[0]["json"], srv.pedidos[1]["json"]
    nomes = {d["function"]["name"] for d in primeiro["tools"]}
    assert {"inspect_edit_project", "add_timeline_marker", "render_timeline"} <= nomes
    assert primeiro["tool_choice"] == "auto"
    assert primeiro["model"] == "qwen-3.5-27b"
    mensagens = segundo["messages"]
    assert [m["role"] for m in mensagens] == ["system", "user", "assistant", "tool"]
    assert mensagens[2]["tool_calls"][0]["id"] == "call_1"
    assert mensagens[3]["tool_call_id"] == "call_1"
    assert json.loads(mensagens[3]["content"])["ok"] is True


def test_o_roster_de_modelos_e_um_pedido_por_turno_nao_por_rodada(loja, monkeypatch):
    """Um 27B na VRAM: cada GET /models é grátis, mas o turno tem 12 rodadas."""
    pid = _projeto(loja)
    mesma = resposta_de(chamadas=(chamada_de("add_timeline_marker", {"project_id": pid, "time": 1}),))
    with ServidorLLM(mesma) as srv:
        apontar_provedor(monkeypatch, srv.base_url)
        _roda(timeline_agent.run_timeline_turn(pid, "marca tudo", _sem_eventos))

    posts = [p for p in srv.pedidos if p["path"].endswith("/chat/completions")]
    assert len(posts) == ai_ferramentas.TETO_RODADAS, "uma rodada por resposta do modelo"
    assert srv.consultas.count("/v1/models") == 1, "o roster é resolvido uma vez, não a cada rodada"


def test_a_ultima_rodada_tira_as_ferramentas_e_exige_um_resumo(loja, monkeypatch):
    """Sem ferramentas o modelo não pode mexer de novo: ele tem que responder."""
    pid = _projeto(loja)
    mesma = resposta_de(chamadas=(chamada_de("add_timeline_marker", {"project_id": pid, "time": 1}),))
    with ServidorLLM(mesma) as srv:
        apontar_provedor(monkeypatch, srv.base_url)
        eventos, on_event = _recolher()
        resposta = _roda(timeline_agent.run_timeline_turn(pid, "marca tudo", on_event))

    ultimo = srv.pedidos[-1]["json"]
    assert "tools" not in ultimo
    assert resposta == "A IA terminou sem texto de resposta."
    assert eventos[-1]["kind"] == "answer"
    assert sum(1 for e in eventos if e["kind"] == "tool_result") == ai_ferramentas.TETO_RODADAS - 1


def test_turno_de_ferramenta_recusada_nao_edita_nem_esconde_o_motivo(loja, monkeypatch):
    pid = _projeto(loja)
    rodadas = [
        resposta_de(chamadas=(chamada_de(
            "delete_timeline_clip", {"project_id": pid, "clip_id": "c_qualquer"}),)),
        resposta_de("preciso de aval"),
    ]
    with ServidorLLM(rodadas) as srv:
        apontar_provedor(monkeypatch, srv.base_url)
        eventos, on_event = _recolher()
        _roda(timeline_agent.run_timeline_turn(pid, "apaga tudo", on_event))

    resultado = json.loads(eventos[1]["result"])
    assert resultado["requires_confirmation"] is True
    assert _faixa(loja.get(pid), "t1")["clips"] == []


def test_turno_guarda_a_conversa_por_projeto_e_o_reset_escolhe_o_escopo(loja, monkeypatch):
    um = _projeto(loja, "Um")
    dois = _projeto(loja, "Dois")
    with ServidorLLM(resposta_de("pronto")) as srv:
        apontar_provedor(monkeypatch, srv.base_url)
        _roda(timeline_agent.run_timeline_turn(um, "oi", _sem_eventos))
        assert set(timeline_agent._chats) == {um}
        _roda(timeline_agent.run_timeline_turn(dois, "oi", _sem_eventos))
        assert timeline_agent._chats[um] is not timeline_agent._chats[dois]

        antes = len(timeline_agent._chats[um])
        _roda(timeline_agent.run_timeline_turn(um, "de novo", _sem_eventos))
        assert len(timeline_agent._chats[um]) == antes + 2, "o turno novo junta ao histórico"

    timeline_agent.reset_chat(um)
    assert set(timeline_agent._chats) == {dois}
    timeline_agent.reset_chat()
    assert timeline_agent._chats == {}


def test_turno_cadastra_o_contexto_do_projeto_na_mensagem_do_usuario(loja, monkeypatch):
    pid = _projeto(loja, "Aula de física")
    with ServidorLLM(resposta_de("ok")) as srv:
        apontar_provedor(monkeypatch, srv.base_url)
        _roda(timeline_agent.run_timeline_turn(pid, "analisa", _sem_eventos))

    mensagens = srv.pedidos[0]["json"]["messages"]
    assert mensagens[0]["role"] == "system"
    assert "inspect_edit_project" in mensagens[0]["content"]
    usuario = mensagens[1]["content"]
    assert pid in usuario
    assert "Aula de física" in usuario
    assert "1280x720" in usuario
    assert "analisa" in usuario


def test_turno_sem_texto_do_modelo_devolve_aviso_em_lugar_de_resposta_vazia(loja, monkeypatch):
    pid = _projeto(loja)
    with ServidorLLM(resposta_de("")) as srv:
        apontar_provedor(monkeypatch, srv.base_url)
        eventos, on_event = _recolher()
        resposta = _roda(timeline_agent.run_timeline_turn(pid, "oi", on_event))

    assert resposta == "A IA terminou sem texto de resposta."
    assert eventos[-1]["kind"] == "answer"
    assert eventos[-1]["text"] == resposta


def test_turno_de_provedor_fora_do_ar_diz_qual_servidor_abrir(loja, monkeypatch):
    pid = _projeto(loja)
    apontar_provedor(monkeypatch, f"http://127.0.0.1:{porta_livre()}/v1")

    with pytest.raises(timeline_agent.TimelineAgentError) as info:
        _roda(timeline_agent.run_timeline_turn(pid, "corte o clipe", _sem_eventos))
    assert "inacessível" in str(info.value)
    assert "lms server start" in str(info.value)


def test_turno_de_servidor_que_exige_token_diz_a_variavel_faltando(loja, monkeypatch):
    """Um 401 tem que nomear a variável — nunca o valor do token."""
    pid = _projeto(loja)
    with ServidorLLM(resposta_de("oi"), token="sk-falso-marcador-de-teste") as srv:
        apontar_provedor(monkeypatch, srv.base_url)
        with pytest.raises(timeline_agent.TimelineAgentError) as info:
            _roda(timeline_agent.run_timeline_turn(pid, "corte", _sem_eventos))

    assert "exigiu autenticação" in str(info.value)
    assert "CLIPMIND_LLM_API_KEY" in str(info.value)
    assert "sk-falso" not in str(info.value)


def test_turno_de_servidor_sem_modelo_aponta_o_comando_de_escolha(loja, monkeypatch):
    pid = _projeto(loja)
    with ServidorLLM(resposta_de("oi"), modelos=()) as srv:
        apontar_provedor(monkeypatch, srv.base_url)
        with pytest.raises(timeline_agent.TimelineAgentError) as info:
            _roda(timeline_agent.run_timeline_turn(pid, "corte", _sem_eventos))

    assert "Nenhum modelo disponível" in str(info.value)
    assert "engine.ai_provedores --usar" in str(info.value)


def test_turno_de_modelo_inexistente_lista_o_que_o_servidor_tem(loja, monkeypatch):
    pid = _projeto(loja)
    roster = ("qwen/qwen3.8-27b", "llama/llama-4-scout")
    with ServidorLLM(resposta_de("oi"), modelos=roster) as srv:
        apontar_provedor(monkeypatch, srv.base_url, modelo="qwen/nao-baixado")
        with pytest.raises(timeline_agent.TimelineAgentError) as info:
            _roda(timeline_agent.run_timeline_turn(pid, "corte", _sem_eventos))

    assert "qwen/nao-baixado" in str(info.value)
    assert "não está no servidor" in str(info.value)
    assert all(available in str(info.value) for available in roster)


def test_o_modelo_salvo_no_provedor_e_o_que_vai_em_cada_rodada(loja, monkeypatch):
    pid = _projeto(loja)
    roster = ("qwen-3.5-27b", "qwen/qwen3.8-27b")
    rodadas = [
        resposta_de(chamadas=(chamada_de("add_timeline_marker", {"project_id": pid, "time": 1}),)),
        resposta_de("ok"),
    ]
    with ServidorLLM(rodadas, modelos=roster) as srv:
        apontar_provedor(monkeypatch, srv.base_url, modelo="qwen/qwen3.8-27b")
        _roda(timeline_agent.run_timeline_turn(pid, "marca", _sem_eventos))

    posts = [p["json"]["model"] for p in srv.pedidos if p["path"].endswith("/chat/completions")]
    assert posts == ["qwen/qwen3.8-27b", "qwen/qwen3.8-27b"]


def test_turno_de_servidor_lento_nao_trava_a_interface_e_diz_o_prazo(loja, monkeypatch):
    """Um 27B carregando é prazo estourado, não servidor fora do ar."""
    pid = _projeto(loja)
    with ServidorLLM(resposta_de("oi"), demora=1.0) as srv:
        apontar_provedor(monkeypatch, srv.base_url)
        monkeypatch.setattr(timeline_agent, "TURN_TIMEOUT", 0.2)
        with pytest.raises(timeline_agent.TimelineAgentError) as info:
            _roda(timeline_agent.run_timeline_turn(pid, "faz um resumo longo", _sem_eventos))

    assert "não respondeu em" in str(info.value)
    assert "inacessível" not in str(info.value)
    assert "--timeout" in str(info.value)


def test_turno_em_projeto_inexistente_nao_chega_a_falar_com_o_modelo(loja):
    with pytest.raises(ep.ProjectError):
        _roda(timeline_agent.run_timeline_turn(ID_AUSENTE, "oi", _sem_eventos))


# ------------------------------------------------------------------ faixas


def _faixa(projeto: dict, track_id: str) -> dict:
    for faixa in projeto["tracks"]:
        if faixa["id"] == track_id:
            return faixa
    raise AssertionError(f"faixa {track_id} ausente")
