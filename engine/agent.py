"""
Agente de edição de arquivos do ClipMind (FFmpeg).

Camada única de IA compartilhada pela interface web (server.py) e pelo CLI
(editor_agent.py). O laço de tool calling mora em `engine.ai_ferramentas` e fala
o HTTP OpenAI-compatível de `engine.llm`, então o mesmo turno roda contra LM
Studio, Ollama ou um endpoint próprio — quem decide é o registro de provedores.

Configuração por variáveis de ambiente (todas lidas no uso, não no import):
    CLIPMIND_AI_PROVIDER  id do provedor ativo no registro
    CLIPMIND_LLM_MODEL    modelo dentro daquele provedor
    CLIPMIND_TURN_TIMEOUT prazo de um turno inteiro, em segundos
"""

import asyncio
import os
from typing import Awaitable, Callable, Optional

from engine import ai_ferramentas, llm
from engine.ai_provedores import ProvedorError
from engine.youtube_editor_tools import (
    add_music,
    add_text,
    burn_subtitles,
    change_speed,
    compress_video,
    convert_video,
    create_contact_sheet,
    create_gif,
    create_thumbnail,
    crop_video,
    cut_multiple_segments,
    cut_video,
    detect_scenes,
    extract_audio,
    fade_video,
    inspect_video,
    join_videos,
    loop_video,
    normalize_audio,
    optimize_for_youtube,
    remove_silence,
    resize_for_shorts,
    rotate_video,
)

TOOLS = [
    inspect_video,
    detect_scenes,
    cut_video,
    cut_multiple_segments,
    remove_silence,
    join_videos,
    optimize_for_youtube,
    resize_for_shorts,
    compress_video,
    convert_video,
    create_thumbnail,
    create_contact_sheet,
    create_gif,
    extract_audio,
    normalize_audio,
    add_music,
    change_speed,
    fade_video,
    rotate_video,
    crop_video,
    loop_video,
    add_text,
    burn_subtitles,
]

SYSTEM_PROMPT = """Você é o editor de vídeo do ClipMind. Você tem ferramentas reais que executam FFmpeg de verdade e geram arquivos em ./output.

Regras:
- Quando o usuário pedir uma edição, CHAME a ferramenta apropriada. Não descreva comandos, execute.
- Use o caminho de arquivo exatamente como o usuário informou.
- Se faltar um dado obrigatório (por exemplo o caminho do vídeo), pergunte antes de executar.
- Você pode encadear ferramentas: use a saída de uma como entrada da próxima (o resultado informa o caminho salvo).
- Antes de recortar ou aplicar efeitos, se não souber a duração/resolução, use inspect_video primeiro.
- Depois de executar, diga em uma frase o que foi feito e onde o arquivo foi salvo.
- Responda sempre em português brasileiro, de forma curta.

Ferramentas disponíveis:
- inspect_video: metadados do vídeo (duração, resolução, codecs, fps).
- detect_scenes: lista os cortes de cena com tempo e intensidade.
- cut_video: extrai um trecho (start + end ou duration).
- cut_multiple_segments: extrai vários trechos e junta em um só (formato "inicio-fim, inicio-fim").
- remove_silence: remove pausas/silêncios, mantendo áudio e vídeo sincronizados.
- join_videos: junta vários vídeos em sequência.
- optimize_for_youtube: H.264/AAC com faststart, escalando sem distorcer.
- resize_for_shorts: vertical 1080x1920, com fundo desfocado (blur) ou corte (crop).
- compress_video: reduz para um tamanho alvo em MB (2 passadas).
- convert_video: converte para mp4/mkv/webm/mov.
- create_thumbnail: extrai um frame como capa JPG.
- create_contact_sheet: grade de frames para pré-visualizar o vídeo.
- create_gif: GIF animado de um trecho.
- extract_audio: extrai o áudio em mp3/wav/m4a.
- normalize_audio: normaliza o volume para loudness de YouTube (-14 LUFS por padrão).
- add_music: adiciona música de fundo, podendo manter ou substituir o áudio original.
- change_speed: acelera ou desacelera (0.25x a 4x) com áudio sincronizado.
- fade_video: fade de entrada e/ou saída.
- rotate_video: gira 90/180/270 graus.
- crop_video: recorta uma área (largura, altura, x, y).
- loop_video: repete o vídeo N vezes.
- add_text: escreve um texto sobre o vídeo (posição, tamanho, cor, tempo).
- burn_subtitles: grava legendas .srt/.ass/.vtt dentro do vídeo.
"""


class AgentError(RuntimeError):
    """Falha de comunicação com o provedor de IA, com mensagem acionável."""


# Um turno completo são várias rodadas de LLM em GPU local; o padrão é generoso.
TURN_TIMEOUT = float(os.getenv("CLIPMIND_TURN_TIMEOUT", "900"))

# Uma conversa só, criada no primeiro turno e reaproveitada depois dele.
_historico: Optional[list[dict]] = None


def reset_chat() -> None:
    """Descarta o histórico para o próximo turno começar do zero."""
    global _historico
    _historico = None


async def run_agent_turn(
    user_text: str,
    on_event: Callable[[dict], Awaitable[None]],
) -> str:
    """
    Executa um turno: o modelo pede ferramentas, elas rodam, o resultado volta e
    o ciclo segue até sair resposta em texto. Cada evento vai para `on_event`.
    """
    global _historico
    if _historico is None:
        _historico = [{"role": "system", "content": SYSTEM_PROMPT}]

    ultimo_texto = ""

    async def capturar(event: dict) -> None:
        nonlocal ultimo_texto
        if event.get("kind") == "text":
            ultimo_texto = event["text"]
        await on_event(event)

    try:
        resposta = await ai_ferramentas.rodar_turno(
            historico=_historico,
            fns=TOOLS,
            on_event=capturar,
            texto=user_text,
            prazo=TURN_TIMEOUT,
        )
    except ai_ferramentas.PrazoEsgotado as e:
        raise AgentError(str(e)) from None
    except (llm.LlError, ProvedorError) as e:
        raise AgentError(str(e)) from None

    final = resposta or ultimo_texto or "A IA terminou sem texto de resposta."
    await on_event({"kind": "answer", "text": final})
    return final


async def agent_status() -> dict:
    """
    O provedor escolhido, se responde e quantos modelos ele mostra.

    A porta 41343 do SDK não aparece aqui: o diagnóstico é feito contra o endereço
    do provedor ativo, que pode ser 1234, 11434 ou um servidor próprio.
    """
    return await asyncio.to_thread(llm.status)
