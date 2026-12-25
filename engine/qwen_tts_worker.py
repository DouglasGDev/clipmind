"""
Executor das vozes Qwen3-TTS. Roda no Python do ambiente de voz, não no do ClipMind.

Uso: `python qwen_tts_worker.py pedido.json`, com
`{"tarefa": "desenhar" | "falar", "modelo": "<pasta>", "itens": [...]}`.

- desenhar: `{texto, descricao, saida, semente}` — cria uma voz a partir da descrição.
- falar: `{texto, referencia, texto_da_referencia, saida, semente}` — repete a voz criada.

Cada arquivo pronto vira uma linha `feito <índice>` no stdout.
"""
import importlib.machinery
import importlib.util
import json
import sys
import types
from pathlib import Path

IDIOMA = "Portuguese"
LOTE = 4


def _dispensar_torchaudio() -> None:
    """
    O `qwen_tts` importa o tokenizador de 25 Hz, que pede `torchaudio.compliance.kaldi`.
    Os modelos usados aqui são os de 12 Hz e não passam por ele; sem o pacote (o PyPI não
    tem versão para este torch de AMD), um módulo vazio deixa a importação seguir.
    """
    if importlib.util.find_spec("torchaudio") is not None:
        return
    nomes = ("torchaudio", "torchaudio.compliance", "torchaudio.compliance.kaldi")
    for nome in nomes:
        modulo = types.ModuleType(nome)
        modulo.__spec__ = importlib.machinery.ModuleSpec(nome, None, is_package=True)
        modulo.__path__ = []
        modulo.__version__ = "0.0.0"
        sys.modules[nome] = modulo
    sys.modules["torchaudio"].compliance = sys.modules["torchaudio.compliance"]
    sys.modules["torchaudio.compliance"].kaldi = sys.modules["torchaudio.compliance.kaldi"]


def main(caminho: str) -> None:
    pedido = json.loads(Path(caminho).read_text(encoding="utf-8"))

    _dispensar_torchaudio()
    import soundfile as sf
    import torch
    from qwen_tts import Qwen3TTSModel

    placa = torch.cuda.is_available()
    modelo = Qwen3TTSModel.from_pretrained(
        pedido["modelo"], device_map="cuda:0" if placa else "cpu",
        dtype=torch.bfloat16 if placa else torch.float32, attn_implementation="sdpa",
    )
    itens = pedido["itens"]

    def salvar(indice: int, onda, taxa: int) -> None:
        sf.write(itens[indice]["saida"], onda, taxa, subtype="PCM_16")
        print(f"feito {indice}", flush=True)

    if pedido["tarefa"] == "desenhar":
        for i, item in enumerate(itens):
            torch.manual_seed(int(item.get("semente", 0)))
            ondas, taxa = modelo.generate_voice_design(
                text=item["texto"], language=IDIOMA, instruct=item["descricao"]
            )
            salvar(i, ondas[0], taxa)
        return

    por_voz: dict[str, list[int]] = {}
    for i, item in enumerate(itens):
        por_voz.setdefault(item["referencia"], []).append(i)
    for referencia, indices in por_voz.items():
        voz = modelo.create_voice_clone_prompt(
            ref_audio=referencia, ref_text=itens[indices[0]]["texto_da_referencia"]
        )
        for inicio in range(0, len(indices), LOTE):
            parte = indices[inicio:inicio + LOTE]
            torch.manual_seed(int(itens[parte[0]].get("semente", 0)))
            ondas, taxa = modelo.generate_voice_clone(
                text=[itens[i]["texto"] for i in parte], language=[IDIOMA] * len(parte),
                voice_clone_prompt=voz,
            )
            for i, onda in zip(parte, ondas):
                salvar(i, onda, taxa)


if __name__ == "__main__":
    main(sys.argv[1])
