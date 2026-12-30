"""Freio por temperatura que roda dentro do ComfyUI."""

import importlib.util

import pytest

from engine import comfy


@pytest.fixture()
def no():
    arquivo = comfy.NOS_DO_COMFY.parent / "nos" / "clipmind_freio.py"
    spec = importlib.util.spec_from_file_location("clipmind_freio", arquivo)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def _freio(no, temperaturas):
    agora, dormidas = [0.0], []
    leituras = iter(temperaturas)

    def dormir(segundos):
        dormidas.append(segundos)
        agora[0] += segundos

    freio = no.Freio(lambda: next(leituras), lambda: None, 90.0, dormir, lambda: agora[0])
    agora[0] = 1.0  # um segundo de trabalho
    return freio, dormidas


def test_placa_fria_nao_perde_tempo(no):
    freio, dormidas = _freio(no, [80])
    freio()
    assert dormidas == []


def test_pausa_cresce_com_a_temperatura(no):
    pausas = [no.calcular_pausa(1.0, t, 90.0) for t in (80, 85, 90, 95)]
    assert pausas == [0.0, 1.0, 2.0, 3.0]
    assert no.calcular_pausa(10.0, 100, 90.0) == no.PAUSA_MAXIMA


def test_acima_do_alvo_espera_esfriar(no):
    freio, dormidas = _freio(no, [98, 92, 85, 79])
    freio()
    assert dormidas == [pytest.approx(3.6), 0.5, 0.5]


def test_o_comfyui_recebe_o_freio_e_a_folga_do_pico(monkeypatch, tmp_path):
    assert comfy.NOS_DO_COMFY.is_file()
    monkeypatch.setattr(comfy, "pasta", lambda: tmp_path)
    assert comfy.folga_no_pico([]) == []  # ComfyUI antigo não conhece a opção e não subiria
    (tmp_path / "comfy").mkdir()
    (tmp_path / "comfy" / "cli_args.py").write_text('"--vram-headroom"', encoding="utf-8")
    assert comfy.folga_no_pico([]) == ["--vram-headroom", "1.0"]
    assert comfy.folga_no_pico(["--vram-headroom", "2"]) == []
