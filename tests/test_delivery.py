"""
Testes da entrega de loudness.

A medição sai do FFmpeg real do projeto: geramos um MP4 de áudio baixo e
conferimos os números que ele devolve. Não existe dublê de medidor — sem FFmpeg
no PATH o teste é pulado com o motivo, nunca aprovado em falso.
"""

import io
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from engine import delivery as dv

FFMPEG = shutil.which("ffmpeg")
requires_ffmpeg = pytest.mark.skipif(FFMPEG is None, reason="ffmpeg ausente no PATH")


def _ffprobe(arquivo) -> dict:
    saida = subprocess.run(
        ["ffprobe", "-v", "quiet", "-print_format", "json", "-show_streams", str(arquivo)],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(saida.stdout)


@pytest.fixture
def mp4_baixo(tmp_path):
    """
    MP4 real de 2 s com um tom a 5 % do volume: chega baixo, como narração sem ganho.

    As etiquetas BT.709 em faixa limitada são as que `scripts/render.ts` grava no
    master — sem elas o `conferir_video` recusaria o arquivo por um motivo que não
    é o loudness que este fixture existe para exercitar.
    """
    destino = tmp_path / "entrada.mp4"
    subprocess.run(
        [
            FFMPEG, "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "color=c=black:s=320x240:r=30:d=2",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2",
            "-af", "volume=0.05,aformat=sample_rates=48000:channel_layouts=stereo",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "slow",
            "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
            "-color_range", "tv",
            "-c:a", "aac", "-b:a", "128k",
            "-shortest",
            str(destino),
        ],
        check=True,
    )
    return destino


@pytest.fixture
def mp4_full_range(tmp_path):
    """Master com a faixa errada (yuvj420p/pc): o defeito que o render tinha antes do colorSpace."""
    destino = tmp_path / "full-range.mp4"
    subprocess.run(
        [
            FFMPEG, "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "color=c=black:s=320x240:r=30:d=2",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2",
            "-af", "volume=0.05,aformat=sample_rates=48000:channel_layouts=stereo",
            "-c:v", "libx264", "-pix_fmt", "yuvj420p", "-preset", "ultrafast",
            "-colorspace", "bt470bg", "-color_range", "pc",
            "-c:a", "aac", "-b:a", "128k",
            "-shortest",
            str(destino),
        ],
        check=True,
    )
    return destino


def _medicao(bloco: dict):
    """Medição de teste com a forma do loudnorm: só o número muda, o caminho roda igual."""
    base = {
        "arquivo": "x",
        "lufs": -14.0,
        "true_peak_dbtp": -1.4,
        "lra": 4.0,
        "threshold": -24.0,
        "output_lufs": -14.05,
    }
    dados = {**base, **bloco}
    return lambda arquivo, **kwargs: dados


def _medicoes(*blocos: dict):
    """Sequência de medições: a primeira é a do arquivo cru, a última a do entregue."""
    fila = [_medicao(b)("x") for b in blocos]

    def medir(arquivo, **kwargs):
        return fila.pop(0) if len(fila) > 1 else fila[0]

    return medir


# ------------------------------------------------------------------ medição


@requires_ffmpeg
def test_medir_devolve_os_numeros_do_arquivo(mp4_baixo):
    medida = dv.medir(mp4_baixo)

    assert medida["arquivo"] == str(mp4_baixo.resolve())
    assert medida["lufs"] < -20  # o tom a 5 % chega baixo de propósito
    assert medida["true_peak_dbtp"] < -20
    assert -2 <= medida["lra"] <= 12
    assert medida["threshold"] < medida["lufs"]


def test_medir_exige_o_arquivo(tmp_path):
    with pytest.raises(dv.EntregaError) as erro:
        dv.medir(tmp_path / "nao-existe.mp4")
    assert "não encontrado" in str(erro.value)


def test_ultimo_json_pega_o_bloco_do_loudnorm_no_meio_do_log():
    log = (
        "Stream #0:0 -> ...\n"
        '{\n\t"input_i" : "-21.66",\n\t"input_tp" : "-18.03",\n'
        '\t"input_lra" : "5.10",\n\t"input_thresh" : "-32.00",\n'
        '\t"output_i" : "-14.05",\n\t"output_tp" : "-9.44",\n'
        '\t"normalization_type" : "linear",\n\t"target_offset" : "0.05"\n}\n'
        "size=N/A time=00:00:04.00\n"
    )
    dados = dv._ultimo_json(log)
    assert dados["input_i"] == "-21.66"
    assert dv._numero(dados, "input_tp") == -18.03
    assert dv._numero(dados, "output_i") == -14.05


def test_ultimo_json_recusa_log_sem_medicao():
    with pytest.raises(dv.EntregaError) as erro:
        dv._ultimo_json("frame=  120 fps=300 q=28 size=N/A")
    assert "loudnorm" in str(erro.value)


def test_numero_denuncia_valor_ausente_ou_sujo():
    with pytest.raises(dv.EntregaError) as erro:
        dv._numero({"input_i": "abc"}, "input_i")
    assert "input_i" in str(erro.value)
    with pytest.raises(dv.EntregaError):
        dv._numero({}, "input_lra")


def test_ffmpeg_ausente_vira_mensagem_de_instalar(monkeypatch):
    def ausente(args, **kwargs):
        raise FileNotFoundError("ffmpeg")

    monkeypatch.setattr(dv.subprocess, "run", ausente)
    with pytest.raises(dv.EntregaError) as erro:
        dv._ffmpeg(["-version"], timeout=5)
    assert "PATH" in str(erro.value)


def test_timeout_do_ffmpeg_e_reportado(monkeypatch):
    def demorar(args, **kwargs):
        raise subprocess.TimeoutExpired(cmd="ffmpeg", timeout=5)

    monkeypatch.setattr(dv.subprocess, "run", demorar)
    with pytest.raises(dv.EntregaError) as erro:
        dv._ffmpeg(["-i", "x"], timeout=5)
    assert "5s" in str(erro.value)


def test_codigo_de_saida_nao_zero_e_reportado_com_o_fim_do_log(monkeypatch):
    class Resulto:
        returncode = 3
        stderr = "lala\nline2\nInvalid data found when processing input"
        stdout = ""

    monkeypatch.setattr(dv.subprocess, "run", lambda args, **k: Resulto())
    with pytest.raises(dv.EntregaError) as erro:
        dv._ffmpeg(["-i", "x"], timeout=5)
    assert "código 3" in str(erro.value)
    assert "Invalid data" in str(erro.value)


# -------------------------------------------------------------- normalização


@requires_ffmpeg
def test_normalizar_traz_o_audio_para_quatorze_lufs(mp4_baixo, tmp_path):
    destino = tmp_path / "entrega.mp4"
    resultado = dv.normalizar(mp4_baixo, saida=destino)

    assert destino.is_file()
    assert abs(resultado["depois"]["lufs"] + 14.0) <= 0.9
    assert resultado["depois"]["true_peak_dbtp"] <= -1.0
    assert resultado["depois"]["lufs"] > resultado["antes"]["lufs"]
    assert resultado["offset"] == pytest.approx(0.0, abs=0.5)

    # Vídeo copiado, áudio no padrão do upload: H.264 + AAC 48 kHz estéreo.
    streams = {s["codec_type"]: s for s in _ffprobe(destino)["streams"]}
    assert streams["video"]["codec_name"] == "h264"
    assert (streams["video"]["width"], streams["video"]["height"]) == (320, 240)
    assert streams["audio"]["codec_name"] == "aac"
    assert int(streams["audio"]["sample_rate"]) == 48000
    assert streams["audio"]["channels"] == 2


@requires_ffmpeg
def test_normalizar_sem_saida_reescreve_o_proprio_arquivo(mp4_baixo):
    antes = dv.medir(mp4_baixo)
    resultado = dv.normalizar(mp4_baixo)

    assert resultado["saida"] == str(mp4_baixo.resolve())
    depois = dv.medir(mp4_baixo)
    assert abs(depois["lufs"] + 14.0) <= 0.9
    assert depois["lufs"] > antes["lufs"]
    assert not list(mp4_baixo.parent.glob("*.eq.mp4"))  # sem rastro temporário


def test_normalizar_reimpoe_a_medida_na_segunda_passada(mp4_baixo, tmp_path, monkeypatch):
    """Sem os measured_* o filtro improvisa o gate em tempo real; a curva tem vir da 1ª passada."""
    chamadas: list[list[str]] = []

    def rodar(args, timeout):
        chamadas.append(list(args))
        Path(args[-1]).write_bytes(b"mp4")
        return ""

    monkeypatch.setattr(
        dv,
        "medir",
        _medicoes(
            {"lufs": -21.0, "true_peak_dbtp": -18.0, "threshold": -31.0, "output_lufs": -14.05},
            {"lufs": -14.0, "true_peak_dbtp": -1.4},
        ),
    )
    monkeypatch.setattr(dv, "_ffmpeg", rodar)
    destino = tmp_path / "s.mp4"
    resultado = dv.normalizar(mp4_baixo, saida=destino)

    cadeia = chamadas[0][chamadas[0].index("-af") + 1]
    assert "measured_I=-21.0" in cadeia
    assert "measured_TP=-18.0" in cadeia
    assert "measured_thresh=-31.0" in cadeia
    assert "linear=true" in cadeia
    assert "offset=0.05" in cadeia
    assert "I=-14" in cadeia
    assert chamadas[0][chamadas[0].index("-c:v") + 1] == "copy"
    assert chamadas[0][chamadas[0].index("-c:a") + 1] == "aac"
    assert "-y" in chamadas[0]
    assert resultado["offset"] == 0.05


def test_primeira_passada_med_contra_o_alvo_pedido(mp4_baixo, tmp_path, monkeypatch):
    """Sem I= na medição, o FFmpeg prevê o output contra −24 e o offset da 2ª passada sai errado."""
    json_cru = (
        '{"input_i":"-21.00","input_tp":"-18.00","input_lra":"5.00",'
        '"input_thresh":"-31.00","output_i":"-15.02","output_tp":"-9.40"}'
    )
    json_entregue = (
        '{"input_i":"-15.01","input_tp":"-1.42","input_lra":"5.00",'
        '"input_thresh":"-24.00","output_i":"-24.02","output_tp":"-11.40"}'
    )
    respostas = iter([json_cru, json_entregue])
    cadeias: list[str] = []

    def rodar(args, timeout):
        cadeia = args[args.index("-af") + 1]
        cadeias.append(cadeia)
        if "-c:v" in args:
            Path(args[-1]).write_bytes(b"mp4")
            return "summary"
        return next(respostas)

    monkeypatch.setattr(dv, "_ffmpeg", rodar)
    resultado = dv.normalizar(mp4_baixo, saida=tmp_path / "a.mp4", lufs=-15.0, pico=-2.0)

    assert len(cadeias) == 3
    assert "I=-15" in cadeias[0] and "TP=-2" in cadeias[0] and "print_format=json" in cadeias[0]
    assert "measured_I" not in cadeias[0]
    assert "measured_I=-21.0" in cadeias[1]
    assert "I=-15" in cadeias[1] and "linear=true" in cadeias[1]
    assert "measured_I" not in cadeias[2]
    assert resultado["offset"] == pytest.approx(0.02, abs=0.01)


def test_normalizar_recusa_resultado_fora_do_alvo(mp4_baixo, tmp_path, monkeypatch):
    """A 2ª passada pode não linearizar; isso não pode virar entrega silenciosa fora do padrão."""
    monkeypatch.setattr(dv, "medir", _medicoes({"lufs": -21.0}, {"lufs": -17.5}))
    monkeypatch.setattr(dv, "_ffmpeg", lambda args, timeout: Path(args[-1]).write_bytes(b"mp4") or "")
    destino = tmp_path / "ruim.mp4"

    with pytest.raises(dv.EntregaError) as erro:
        dv.normalizar(mp4_baixo, saida=destino)
    assert "-17.5 LUFS" in str(erro.value)
    assert not destino.exists()
    assert not list(tmp_path.glob("*.eq.mp4"))


def test_normalizar_recusa_pico_acima_de_um_dbtp(mp4_baixo, tmp_path, monkeypatch):
    monkeypatch.setattr(dv, "medir", _medicoes({"lufs": -21.0}, {"lufs": -14.0, "true_peak_dbtp": -0.3}))
    monkeypatch.setattr(dv, "_ffmpeg", lambda args, timeout: Path(args[-1]).write_bytes(b"mp4") or "")
    destino = tmp_path / "pico.mp4"

    with pytest.raises(dv.EntregaError) as erro:
        dv.normalizar(mp4_baixo, saida=destino)
    assert "True peak" in str(erro.value)
    assert not destino.exists()


def test_normalizar_baixa_o_alvo_quando_o_pico_passa_do_teto(mp4_baixo, tmp_path, monkeypatch):
    """Um episódio inteiro terminava em erro por 0,04 dB; a segunda tentativa pede um pico menor."""
    cadeias: list[str] = []

    def rodar(args, timeout):
        cadeias.append(args[args.index("-af") + 1])
        Path(args[-1]).write_bytes(b"mp4")
        return ""

    monkeypatch.setattr(dv, "medir", _medicoes(
        {"lufs": -16.3}, {"lufs": -14.0, "true_peak_dbtp": -0.96}, {"lufs": -14.1, "true_peak_dbtp": -1.7},
    ))
    monkeypatch.setattr(dv, "_ffmpeg", rodar)
    destino = tmp_path / "pico.mp4"
    resultado = dv.normalizar(mp4_baixo, saida=destino)

    assert [c.split("TP=")[1].split(":")[0] for c in cadeias] == ["-1.5", "-2.04"]
    assert resultado["depois"]["true_peak_dbtp"] == -1.7
    assert destino.exists()


def test_normalizar_exige_o_arquivo(tmp_path):
    with pytest.raises(dv.EntregaError):
        dv.normalizar(tmp_path / "ausente.mp4", saida=tmp_path / "s.mp4")


# ---------------------------------------------------------------- conferência


@requires_ffmpeg
def test_conferir_entrega_aponta_o_que_falta(mp4_baixo):
    bruto = dv.conferir_entrega(mp4_baixo)
    assert bruto["ok"] is False
    assert "Loudness integrado" in bruto["erros"][0]
    assert "LU de ganho" in bruto["erros"][0]

    destino = mp4_baixo.parent / "conferido.mp4"
    dv.normalizar(mp4_baixo, saida=destino)
    entregue = dv.conferir_entrega(destino)
    assert entregue["ok"] is True
    assert entregue["erros"] == []
    assert entregue["alvo"] == {"lufs": -14.0, "teto_dbtp": -1.0}


def test_conferir_aprova_o_arquivo_no_padrao(monkeypatch):
    monkeypatch.setattr(dv, "medir", _medicao({"lufs": -13.9, "true_peak_dbtp": -1.4}))
    laudo = dv.conferir_entrega("qualquer.mp4")
    assert laudo["ok"] is True
    assert laudo["erros"] == []


def test_conferir_recusa_pico_acima_de_um_dbtp(monkeypatch):
    monkeypatch.setattr(dv, "medir", _medicao({"lufs": -14.0, "true_peak_dbtp": -0.2}))
    laudo = dv.conferir_entrega("qualquer.mp4")
    assert laudo["ok"] is False
    assert "True peak" in laudo["erros"][0]


def test_a_mensagem_do_pico_cita_a_casa_decimal_do_teto(monkeypatch):
    """`-1.5` impresso como `-2` é outra sentença: o teto tem uma casa decimal."""
    monkeypatch.setattr(dv, "medir", _medicao({"lufs": -14.0, "true_peak_dbtp": -1.2}))
    laudo = dv.conferir_entrega("qualquer.mp4", teto=-1.5)
    assert laudo["ok"] is False
    assert "acima de -1.5 dBTP" in laudo["erros"][0]


def test_o_alvo_de_normalizacao_nao_e_o_teto_do_exame(tmp_path, monkeypatch, capsys):
    """
    Medido no run real de 2026-12-05: o pipeline normaliza em -1,5 dBTP e o MP4
    chegou a -1,48 — o `--medir` reprovava o arquivo que o próprio `--pico` fez,
    porque o alvo do loudnorm estava sendo usado como teto do exame.
    """
    arquivo = tmp_path / "short.mp4"
    arquivo.write_bytes(b"x")
    monkeypatch.setattr(dv, "medir", _medicao({"lufs": -14.12, "true_peak_dbtp": -1.48}))
    monkeypatch.setattr(
        dv,
        "_ffprobe",
        _streams(
            video={
                "codec_name": "h264",
                "profile": "High",
                "pix_fmt": "yuv420p",
                "color_range": "tv",
                "color_space": "bt709",
            },
            audio={"codec_name": "aac", "sample_rate": "48000", "channels": 2},
        ),
    )
    assert dv.main([str(arquivo), "--medir"]) == 0
    assert '"teto_dbtp": -1.0' in capsys.readouterr().out


# --------------------------------------------------- etiquetas do contêiner


@requires_ffmpeg
def test_conferir_video_aceita_o_master_no_padrao(mp4_baixo):
    laudo = dv.conferir_video(mp4_baixo)
    assert laudo["erros"] == []
    assert laudo["video"] == {
        "codec_name": "h264",
        "profile": "High",
        "pix_fmt": "yuv420p",
        "color_range": "tv",
        "color_space": "bt709",
    }
    assert laudo["audio"]["sample_rate"] == "48000"


@requires_ffmpeg
def test_conferir_video_denuncia_a_faixa_full_range(mp4_full_range):
    """O render sem `colorSpace` saía yuvj420p/pc; isso estoura preto e branco no transcode."""
    laudo = dv.conferir_video(mp4_full_range)
    texto = " ".join(laudo["erros"])
    assert "yuvj420p" in texto
    assert "faixa limitada" in texto
    assert "bt470bg" in texto


def _streams(**por_tipo):
    def fake(arquivo, timeout):
        return {k: dict(v) for k, v in por_tipo.items()}

    return fake


def test_conferir_video_exige_trilha_de_audio(monkeypatch):
    monkeypatch.setattr(
        dv,
        "_ffprobe",
        _streams(video={"codec_name": "h264", "profile": "High", "pix_fmt": "yuv420p", "color_range": "tv", "color_space": "bt709"}),
    )
    laudo = dv.conferir_video("mudo.mp4")
    assert any("mudo" in e for e in laudo["erros"])


def test_conferir_video_recusa_amostragem_fora_de_quarenta_e_oito(monkeypatch):
    monkeypatch.setattr(
        dv,
        "_ffprobe",
        _streams(
            video={
                "codec_name": "h264",
                "profile": "High",
                "pix_fmt": "yuv420p",
                "color_range": "tv",
                "color_space": "bt709",
            },
            audio={"codec_name": "aac", "sample_rate": "44100", "channels": 2},
        ),
    )
    laudo = dv.conferir_video("curto.mp4")
    assert any("48 kHz" in e for e in laudo["erros"])


def test_conferir_video_denuncia_arquivo_sem_trilha_de_video(monkeypatch):
    monkeypatch.setattr(dv, "_rodar", lambda binario, nome, args, timeout: type("P", (), {"returncode": 0, "stdout": '{"streams": []}'})())
    with pytest.raises(dv.EntregaError) as erro:
        dv.conferir_video("so-audio.mp4")
    assert "vídeo" in str(erro.value)


# --------------------------------------------------------------------- CLI


@requires_ffmpeg
def test_main_medir_nao_toca_no_arquivo(mp4_baixo):
    bytes_antes = mp4_baixo.read_bytes()
    assert dv.main([str(mp4_baixo), "--medir"]) == 1  # fora do padrão, mas medido
    assert mp4_baixo.read_bytes() == bytes_antes


@requires_ffmpeg
def test_main_normaliza_no_lugar_e_devolve_zero(mp4_baixo):
    assert dv.main([str(mp4_baixo)]) == 0
    assert dv.conferir_entrega(mp4_baixo)["ok"] is True


@requires_ffmpeg
def test_main_normaliza_para_a_saida_pedida(mp4_baixo, tmp_path):
    destino = tmp_path / "publicar.mp4"
    assert dv.main([str(mp4_baixo), "--saida", str(destino)]) == 0
    assert destino.is_file()
    assert dv.conferir_entrega(destino)["ok"] is True
    assert dv.conferir_entrega(mp4_baixo)["ok"] is False  # a origem ficou intocada


def test_main_devolve_1_e_explica_a_falta_do_ffmpeg(monkeypatch, capsys, tmp_path):
    arquivo = tmp_path / "x.mp4"
    arquivo.write_bytes(b"x")
    monkeypatch.setattr(
        dv, "medir", lambda *a, **k: (_ for _ in ()).throw(dv.EntregaError("FFmpeg não está no PATH"))
    )
    assert dv.main([str(arquivo), "--medir"]) == 1
    assert "FFmpeg" in capsys.readouterr().err


def test_main_imprime_o_caminho_mesmo_fora_do_codepage_do_console(tmp_path, monkeypatch):
    """
    O terminal do Windows abre em cp1252.

    Um caminho com "→" no nome já bastava para o `print` estourar depois de o
    FFmpeg terminar o trabalho — o operador perdia o diagnóstico inteiro.
    """
    arquivo = tmp_path / "Short de entrega \u2192 final.mp4"
    arquivo.write_bytes(b"x")
    monkeypatch.setattr(
        dv,
        "medir",
        lambda *a, **k: {
            "arquivo": str(arquivo),
            "lufs": -14.0,
            "true_peak_dbtp": -2.0,
            "lra": 3.0,
            "threshold": -24.0,
            "output_lufs": -23.4,
        },
    )
    monkeypatch.setattr(
        dv,
        "_ffprobe",
        _streams(
            video={
                "codec_name": "h264",
                "profile": "High",
                "pix_fmt": "yuv420p",
                "color_range": "tv",
                "color_space": "bt709",
            },
            audio={"codec_name": "aac", "sample_rate": "48000", "channels": 2},
        ),
    )
    bytes_ = io.BytesIO()
    console = io.TextIOWrapper(bytes_, encoding="cp1252")
    monkeypatch.setattr(sys, "stdout", console)
    monkeypatch.setattr(sys, "stderr", console)

    assert dv.main([str(arquivo), "--medir"]) == 0
    console.flush()
    assert "→" in bytes_.getvalue().decode("utf-8")
