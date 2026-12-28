"""
Executor das vozes Chatterbox pt-BR. Roda no Python do ambiente de voz, não no do ClipMind.

Uso: `python chatterbox_worker.py pedido.json`, com
`{"modelo": "<pasta>", "itens": [{texto, referencia, saida, semente}]}`.

Cada arquivo pronto vira uma linha `feito <índice>` no stdout.
"""
import json
import sys
from pathlib import Path


def aceitar_fala_curta() -> None:
    """
    O vigia de alinhamento do pacote olha `A[:, :-5]` e estoura em texto de até cinco
    letras ("Um."). Nesses fica só a trava de som repetido.
    """
    import torch
    from chatterbox.models.t3.inference.alignment_stream_analyzer import AlignmentStreamAnalyzer

    passo = AlignmentStreamAnalyzer.step

    def step(self, logits, next_token=None):
        inicio, fim = self.text_tokens_slice
        if fim - inicio > 5:
            return passo(self, logits, next_token=next_token)
        if next_token is not None:
            self.generated_tokens.append(int(torch.as_tensor(next_token).view(-1)[0]))
        if len(self.generated_tokens) >= 3 and len(set(self.generated_tokens[-2:])) == 1:
            logits = -(2**15) * torch.ones_like(logits)
            logits[..., self.eos_idx] = 2**15
        return logits

    AlignmentStreamAnalyzer.step = step


def main(caminho: str) -> None:
    pedido = json.loads(Path(caminho).read_text(encoding="utf-8"))

    import soundfile as sf
    import torch
    from chatterbox.models.s3gen import S3Gen
    from chatterbox.models.t3 import T3
    from chatterbox.models.t3.modules.t3_config import T3Config
    from chatterbox.models.tokenizers import MTLTokenizer
    from chatterbox.models.voice_encoder import VoiceEncoder
    from chatterbox.mtl_tts import ChatterboxMultilingualTTS
    from safetensors.torch import load_file

    aceitar_fala_curta()
    pasta = Path(pedido["modelo"])
    placa = "cuda" if torch.cuda.is_available() else "cpu"

    # O pacote só carrega o modelo de 23 línguas; o do Brasil é montado peça por peça.
    ve = VoiceEncoder()
    ve.load_state_dict(load_file(pasta / "ve.safetensors"))
    t3 = T3(T3Config.multilingual())
    estado = load_file(pasta / "t3_pt_br.safetensors")
    t3.load_state_dict(estado["model"][0] if "model" in estado else estado)
    s3 = S3Gen()
    # ficam de fora só os filtros do tokenizador, que o próprio S3Gen calcula
    s3.load_state_dict(load_file(pasta / "s3gen_v3.safetensors"), strict=False)
    for peca in (ve, t3, s3):
        peca.to(placa).eval()
    tokens = MTLTokenizer(str(pasta / "grapheme_mtl_merged_expanded_v1.json"))
    modelo = ChatterboxMultilingualTTS(t3, s3, ve, tokens, placa)

    por_voz: dict[str, list[int]] = {}
    for i, item in enumerate(pedido["itens"]):
        por_voz.setdefault(item["referencia"], []).append(i)
    for referencia, indices in por_voz.items():
        modelo.prepare_conditionals(referencia)
        for i in indices:
            item = pedido["itens"][i]
            torch.manual_seed(int(item.get("semente", 0)))
            onda = modelo.generate(item["texto"], language_id="pt")
            sf.write(item["saida"], onda.squeeze(0).numpy(), modelo.sr, subtype="PCM_16")
            print(f"feito {i}", flush=True)


if __name__ == "__main__":
    main(sys.argv[1])
