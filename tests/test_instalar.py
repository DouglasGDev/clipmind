"""Instalador: perfil pela máquina, manifesto de modelos e download que retoma."""
from __future__ import annotations

import hashlib
import io

import pytest

from engine import instalar


@pytest.mark.parametrize("vram,ram,perfil", [
    (16, 32, "completo"), (24, 64, "completo"), (16, 16, "leve"), (12, 32, "leve"),
    (8, 16, "leve"), (6, 16, "parado"), (4, 16, "editor"), (0, 8, "editor"),
])
def test_perfil_sai_da_placa_e_da_memoria(vram, ram, perfil):
    assert instalar.escolher_perfil(vram, ram).nome == perfil


def test_manifesto_tem_tamanho_e_assinatura_de_cada_peso():
    completo = instalar.arquivos(instalar.PERFIS[0])
    assert {a["grupo"] for a in completo} == set(instalar.PERFIS[0].grupos)
    for perfil in instalar.PERFIS:
        for a in instalar.arquivos(perfil):
            assert a["bytes"] > 0 and a["repo"].count("/") == 1
            # só os .json de configuração das vozes não têm assinatura publicada
            assert len(a["sha256"]) == 64 or a["caminho"].endswith(".json"), a["caminho"]


def test_placa_da_amd_recebe_o_torch_da_familia_dela():
    assert instalar.extra_amd("AMD Radeon RX 9060 XT") == "device-gfx1200"
    assert instalar.extra_amd("AMD Radeon RX 9070") == "device-gfx1201"
    assert instalar.extra_amd("AMD Radeon RX 6600") == "device-all"


class _Resposta(io.BytesIO):
    def __init__(self, dados: bytes, status: int):
        super().__init__(dados)
        self.status = status


def test_download_continua_de_onde_parou_e_confere(tmp_path):
    conteudo = bytes(range(256)) * 40
    arquivo = {"repo": "a/b", "caminho": "x.bin", "bytes": len(conteudo),
               "sha256": hashlib.sha256(conteudo).hexdigest()}
    pedidos = []

    def abrir(pedido, timeout):
        intervalo = pedido.get_header("Range")
        pedidos.append(intervalo)
        if intervalo is None:
            return _Resposta(conteudo[:3000], 200)  # a conexão cai antes do fim
        inicio = int(intervalo.split("=")[1].rstrip("-"))
        return _Resposta(conteudo[inicio:], 206)

    destino = tmp_path / "x.bin"
    instalar.baixar(arquivo, destino, abrir=abrir, espera=0)

    assert destino.read_bytes() == conteudo
    assert pedidos == [None, "bytes=3000-"]
    assert not list(tmp_path.glob("*.parcial"))


def test_arquivo_corrompido_e_apagado(tmp_path):
    arquivo = {"repo": "a/b", "caminho": "x.bin", "bytes": 4, "sha256": "0" * 64}

    with pytest.raises(SystemExit, match="corrompido"):
        instalar.baixar(arquivo, tmp_path / "x.bin", abrir=lambda *a, **k: _Resposta(b"abcd", 200))

    assert not list(tmp_path.iterdir())


def test_modelo_ja_instalado_em_outra_pasta_do_comfyui_nao_baixa_de_novo(tmp_path):
    comfy, outra = tmp_path / "ComfyUI", tmp_path / "pesos"
    (outra / "vae").mkdir(parents=True)
    (outra / "vae" / "v.safetensors").write_bytes(b"1234")
    comfy.mkdir()
    (comfy / "extra_model_paths.yaml").write_text(f"a:\n    base_path: {outra.as_posix()}/\n", "utf-8")
    arquivo = {"pasta": "vae", "caminho": "v.safetensors", "bytes": 4}

    pastas = instalar.pastas_de_modelos(comfy, comfy / "models")

    assert instalar.presente(arquivo, *pastas)
    assert not instalar.presente({**arquivo, "bytes": 9}, *pastas)
