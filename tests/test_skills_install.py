"""
Testes do instalador de skills (`engine/skills_install.py`).

O instalador é a única coisa que liga o catálogo versionado (`./skills`) às
pastas que OpenCode, Codex, Cursor e Claude Code realmente leem
(`.claude/skills`, `.agents/skills`). Todo caso roda em árvore sintética
(`tmp_path`): nada aqui escreve dentro do repositório.
"""

import json

import pytest

from engine import skills_install
from engine.skills_install import InstalacaoError

TEXTOS = {
    "alpha": "---\nname: alpha\ndescription: Skill de teste alfa.\n---\n\n## 1. Objetivo\nalfa\n",
    "beta": "---\nname: beta\ndescription: Skill de teste beta.\n---\n\n## 1. Objetivo\nbeta\n",
}


@pytest.fixture
def arvore(tmp_path):
    """Raiz com ./skills preenchido e nenhuma cópia instalada."""
    for nome, texto in TEXTOS.items():
        pasta = tmp_path / "skills" / nome
        pasta.mkdir(parents=True)
        (pasta / "SKILL.md").write_text(texto, encoding="utf-8")
    return tmp_path


def _copia(raiz, alvo, nome, arquivo="SKILL.md"):
    return raiz / alvo / nome / arquivo


def test_instalar_escreve_a_copia_em_cada_pasta_de_descoberta(arvore):
    resultado = skills_install.instalar(arvore)
    assert resultado["ok"] is True
    assert resultado["copiados"] == 4
    assert resultado["removidos"] == 0
    for alvo in skills_install.ALVOS:
        for nome, texto in TEXTOS.items():
            assert _copia(arvore, alvo, nome).read_text(encoding="utf-8") == texto


def test_check_aponta_as_pendencias_sem_escrever_nada(arvore):
    resultado = skills_install.verificar(arvore)
    assert resultado["ok"] is False
    assert sorted(resultado["pendentes"]) == sorted(
        f"{alvo}/{nome}" for alvo in skills_install.ALVOS for nome in TEXTOS
    )
    assert {item["estado"] for item in resultado["itens"]} == {"ausente"}
    for alvo in skills_install.ALVOS:
        assert not (arvore / alvo).exists()


def test_instalar_duas_vezes_nao_reescreve_nada(arvore):
    skills_install.instalar(arvore)
    segundo = skills_install.instalar(arvore)
    assert segundo["copiados"] == 0
    assert segundo["ok"] is True


def test_edicao_na_fonte_aparece_como_divergencia_e_a_instalacao_corrige(arvore):
    skills_install.instalar(arvore)
    fonte = arvore / "skills" / "alpha" / "SKILL.md"
    fonte.write_text(fonte.read_text(encoding="utf-8") + "\n## 9. Limitações\nnada\n", encoding="utf-8")

    antes = skills_install.verificar(arvore)
    assert antes["ok"] is False
    assert [i["estado"] for i in antes["itens"] if i["skill"] == "alpha"] == [
        "divergente", "divergente",
    ]

    depois = skills_install.instalar(arvore)
    assert depois["ok"] is True
    assert _copia(arvore, ".agents/skills", "alpha").read_bytes() == fonte.read_bytes()


def test_arquivo_apagado_da_fonte_sai_da_copia(arvore):
    skills_install.instalar(arvore)
    sobra = _copia(arvore, ".claude/skills", "beta", "guia.md")
    sobra.write_text("página que a skill não tem mais\n", encoding="utf-8")

    antes = skills_install.verificar(arvore)
    assert [i["estado"] for i in antes["itens"] if i["skill"] == "beta" and i["alvo"] == ".claude/skills"] == ["extra"]

    depois = skills_install.instalar(arvore)
    assert depois["removidos"] == 1
    assert depois["ok"] is True
    assert not sobra.exists()


def test_skill_oficial_do_remotion_fica_fora_do_alcance(arvore):
    oficial = arvore / ".claude" / "skills" / "remotion-render"
    oficial.mkdir(parents=True)
    corpo = "---\nname: remotion-render\ndescription: Skill oficial.\n---\n\nRender.\n"
    (oficial / "SKILL.md").write_text(corpo, encoding="utf-8")
    (oficial / "REFERENCE.md").write_text("anexo oficial\n", encoding="utf-8")

    resultado = skills_install.instalar(arvore)

    assert (oficial / "SKILL.md").read_text(encoding="utf-8") == corpo
    assert (oficial / "REFERENCE.md").read_text(encoding="utf-8") == "anexo oficial\n"
    assert resultado["estranhas"][".claude/skills"] == ["remotion-render"]
    assert resultado["estranhas"][".agents/skills"] == []


def test_pasta_de_skill_sem_skill_md_nao_vira_copia(arvore):
    inteira = arvore / "skills" / "so-assets"
    (inteira / "assets").mkdir(parents=True)
    (inteira / "assets" / "icon.svg").write_text("<svg/>\n", encoding="utf-8")

    assert skills_install.nomes_locais(arvore) == ["alpha", "beta"]
    skills_install.instalar(arvore)
    assert not (arvore / ".agents" / "skills" / "so-assets").exists()


def test_skill_com_anexo_replica_o_anexo(arvore):
    (arvore / "skills" / "alpha" / "extras").mkdir()
    (arvore / "skills" / "alpha" / "extras" / "receita.md").write_text("receita\n", encoding="utf-8")

    resultado = skills_install.instalar(arvore)

    assert resultado["copiados"] == 6
    assert _copia(arvore, ".agents/skills", "alpha", "extras/receita.md").read_text(encoding="utf-8") == "receita\n"


def test_raiz_sem_a_pasta_skills_falha_dizendo_o_caminho(tmp_path):
    ausente = tmp_path / "clone-sem-skills"
    ausente.mkdir()
    with pytest.raises(InstalacaoError, match=r"fonte de skills ausente"):
        skills_install.nomes_locais(ausente)


# ------------------------------------------------------------------ linha de comando


def test_main_do_check_saida_1_enquanto_ha_pendencia(arvore, capsys):
    assert skills_install.main(["--check", "--raiz", str(arvore)]) == 1
    saida = capsys.readouterr().out
    assert "pendente: .agents/skills/alpha" in saida
    assert "pendente: .claude/skills/beta" in saida
    assert not (arvore / ".agents").exists()
    assert not (arvore / ".claude").exists()


def test_main_da_instalacao_saida_0_e_reporta_em_json(arvore, capsys):
    codigo = skills_install.main(["--json", "--raiz", str(arvore)])
    saida = capsys.readouterr().out
    assert codigo == 0
    relatorio = json.loads(saida)
    assert relatorio["ok"] is True
    assert relatorio["skills"] == 2
    assert relatorio["copiados"] == 4


def test_main_de_fonte_ausente_saida_2_sem_traceback(tmp_path, capsys):
    ausente = tmp_path / "vazio"
    ausente.mkdir()
    assert skills_install.main(["--raiz", str(ausente)]) == 2
    assert "fonte de skills ausente" in capsys.readouterr().err
