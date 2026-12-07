---
name: youtube-delivery
title: Entrega YouTube 2026
description: 'QC e entrega de MP4 no padrão YouTube: codecs, bitrate, zonas seguras, loudness −14 LUFS e true peak −1 dBTP medidos no arquivo final.'
triggers: entrega, youtube, loudness, lufs, bitrate, normalizar, publicaçao, publicar, upload, h264, aac, dbs, volume
tools: inspect_edit_project, validate_timeline, render_timeline, check_render_job, analyze_timeline_clip, load_editor_skill
---

## 1. Objetivo
Entregar um MP4 que o YouTube aceita sem reprocessar: codecs certos, bitrate dentro da recomendação, loudness no alvo e zonas seguras respeitadas. Todo número de QC vem de medição no arquivo final, nunca de estimativa ou do log do render.

## 2. Quando usar
Antes de declarar qualquer vídeo pronto para publicar; quando o QC acusar loudness fora do alvo; ao escolher entre presets de formato; quando o cliente/pedido citar YouTube, Shorts, LUFS ou bitrate.

## 3. Diagnóstico antes de editar
- Confirme o destino: Shorts (9:16) ou vídeo longo (16:9) — os presets e os limites mudam.
- `inspect_edit_project` para resolução, fps e duração reais da timeline.
- Meça o loudness da fonte quando o áudio for herdado: `analyze_timeline_clip` com kind="loudness".
- Se a entrega for pelo núcleo Remotion, rode a medição do arquivo gerado (seção 8). O `check_render_job` com QC embutido vale para o render legado.

## 4. Procedimento
1. Escolha o preset de formato: `shorts`, `youtube-1080`, `youtube-1440` ou `youtube-4k` (flag `--format` do render; no legado, `render_timeline`).
2. Renderize e aguarde `status: done` no legado (`check_render_job`) ou o fim do processo no núcleo Remotion.
3. Meça o arquivo final com ffprobe (codecs, resolução, fps) e ebur128 (loudness, true peak). Sempre.
4. Se o loudness integrado ficar fora de −14 ±1 LUFS ou o true peak passar de −1 dBTP, normalize com a ferramenta de entrega, que faz as duas passadas do `loudnorm` e remede:
   `python -m engine.delivery entrada.mp4 --saida saida.mp4`
   Ela re-codifica só o áudio (`-c:v copy`) e imprime o antes/depois em JSON. Na mão, uma passada única serve quando o material é pouco dinâmico:
   `ffmpeg -i entrada.mp4 -af "loudnorm=I=-14:TP=-1.5:LRA=11" -c:v copy -c:a aac -b:a 192k -ar 48000 saida.mp4`
   Em qualquer dos casos, re-medir a saída depois.
5. Confira as etiquetas do contêiner (`python -m engine.delivery --medir` faz isso junto): H.264 `yuv420p`, faixa limitada (`tv`) e matriz `bt709`. Um master `yuvj420p`/`pc` faz o transcode da plataforma estourar pretos e brancos.
6. Só entregue com todas as medições dentro da tabela da seção 5 e o arquivo reproduzido do início ao fim.

## 5. Critérios e parâmetros
- Todos os formatos: H.264 High yuv420p em faixa limitada com matriz BT.709, AAC 192 kbit/s 48 kHz estéreo, alvo de loudness −14 LUFS integrado, true peak ≤ −1 dBTP.
- Shorts: 1080×1920, fps 30/60, ≤ 180 s, GOP 1 s, bitrate de vídeo alvo 8 / máximo 12 Mbps. Zonas seguras em pixels: topo 288, base 672, esquerda 48, direita 192.
- 16:9 1080p: bitrate alvo 8 / máximo 12 Mbps, GOP 2 s. 1440p: 16/24 Mbps. 4K: 45/68 Mbps.
- Loudness: −14 ±1 LUFS integrado; true peak com folga — normalize para TP −1,5 e confira que não subiu de −1.
- CRF 18 preset slow é o padrão do núcleo Remotion; só troque com justificativa (o CRF domina sobre o bitrate-alvo).

## 6. Erros comuns
- Declarar loudness sem medir: `npm run render:project` não normaliza — o valor sai como a fonte foi gravada. Quem normaliza é `engine.delivery`, chamado pelo `engine.pipeline` ou à mão.
- Confiar no `profile` como prova de qualidade: quem escolhe o profile é o x264 a partir do preset (`slow` → High). O gate de entrega é codec + `yuv420p` + faixa limitada + BT.709.
- Normalizar reencodando o vídeo: use `-c:v copy`, senão perde qualidade e tempo à toa.
- Confiar no log do render como QC: o QC embutido é do render legado; o render Remotion exige medição própria.
- Colocar texto/legenda na base do Shorts (a faixa de 672 px cobre título, canal e CTA da interface).
- Entregar 24 fps ou resolução errada para o preset escolhido.
- Medir a prévia 360p do legado como se fosse a entrega.

## 7. Checklist de qualidade
- [ ] ffprobe: h264 High, yuv420p, resolução e fps do preset.
- [ ] ffprobe: aac 192 kbit/s 48 kHz estéreo.
- [ ] ebur128: integrated −14 ±1 LUFS; true peak ≤ −1 dBTP.
- [ ] Duração dentro do limite (Shorts ≤ 180 s) e coerente com a timeline.
- [ ] Zonas seguras conferidas no quadro (título, legendas, elementos gráficos).
- [ ] Arquivo reproduzido do início ao fim sem falha de áudio/vídeo.

## 8. Validação objetiva
Meça o arquivo final. `python -m engine.delivery --medir <arquivo>` faz tudo isto e devolve JSON com código de saída 0/1:
- Codecs e etiquetas: `ffprobe -v error -show_entries stream=codec_name,profile,width,height,r_frame_rate,pix_fmt,color_range,color_space,sample_rate,channels -of default=nw=1 <arquivo>` → h264, yuv420p, `tv`, `bt709`; aac, 48000, 2.
- Loudness: `ffmpeg -i <arquivo> -vn -af ebur128=peak=true -f null -` → leia `I:` (integrado) e `Peak:` (true peak) do sumário final.
- Bitrate: `ffprobe -v error -select_streams v:0 -show_entries format=bit_rate -of default=nw=1 <arquivo>` e compare com o alvo do preset (o CRF pode ficar abaixo do alvo — aceitável quando a qualidade visual está aprovada).
- Loudness fora do alvo = reprovado até rodar a normalização de duas passadas e re-medir.

## 9. Limitações atuais do ClipMind
A normalização está automatizada no `engine.delivery` (duas passadas, `linear=true`, vídeo copiado) e o `engine.pipeline` a chama no fim do render do zero; rodar `npm run render:project` sozinho continua sem tocar no áudio. Não há upload, metadados, thumbnail, agendamento ou verificação de política do YouTube. O QC embutido (`check_render_job`) só cobre o render legado. Áudio extremamente dinâmico pode não segurar o LRA mesmo com as duas passadas — re-medir e, se precisar, ajustar a mixagem na fonte.

## 10. Ferramentas e skills relacionadas
Ferramentas: `inspect_edit_project`, `validate_timeline`, `render_timeline`, `check_render_job`, `analyze_timeline_clip`. Skills: `shorts-pipeline` para o fluxo do núcleo Remotion, `export-and-delivery` para o fluxo legado, `audio-post-production` para mixagem e ducking, `accessibility-and-quality-control` para legendas e QC.
