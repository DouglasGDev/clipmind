import {useEffect, useMemo, useState} from 'react';
import {continueRender, delayRender, useCurrentFrame, useVideoConfig} from 'remotion';
import {createTikTokStyleCaptions, parseSrt, parseVtt, type Caption, type TikTokPage} from '@remotion/captions';
import type {CaptionItem} from '../timeline/plan';
import {easeOut, fadeGain} from '../lib/time';
import {CAPTION_FAMILY, useFontsLoaded} from '../lib/fonts';

/**
 * Legenda queimada a partir do arquivo do projeto (.srt/.vtt), no lugar do
 * filtro `subtitles=` do motor legado.
 *
 * Com SRT de frase, cada página tem um token e a legenda entra com um pop. Com
 * transcrição por palavra — a saída do ASR no pipeline do Short — o mesmo
 * código acende palavra por palavra, porque a granularidade vem dos timestamps
 * do arquivo, não de uma animação inventada.
 */

const cache = new Map<string, Caption[]>();

/**
 * Uma página por frase quando o arquivo é de frase (SRT escrito à mão) e
 * páginas de várias palavras quando o arquivo tem granularidade de palavra
 * (ASR). A biblioteca assume palavra-a-palavra e junta frases sem lacuna
 * explícita, então a detecção é nossa: o que decide é a densidade de cues,
 * não um limite arbitrário de caracteres.
 */
const paginar = (captions: Caption[]): TikTokPage[] => {
  const ultimo = captions[captions.length - 1];
  if (!ultimo) {
    return [];
  }
  const segundos = Math.max(1, ultimo.endMs / 1000);
  const porSegundo = captions.length / segundos;
  if (porSegundo > 2.5) {
    return createTikTokStyleCaptions({
      captions,
      combineTokensWithinMilliseconds: 420,
      breakOnSilenceAfterMilliseconds: 700,
    }).pages;
  }
  return captions.map((cue) => ({
    text: cue.text,
    startMs: cue.startMs,
    durationMs: Math.max(1, cue.endMs - cue.startMs),
    tokens: [{text: cue.text, fromMs: cue.startMs, toMs: cue.endMs}],
  }));
};

const carregarLegendas = async (src: string): Promise<Caption[]> => {
  const resposta = await fetch(src);
  if (!resposta.ok) {
    throw new Error(`Legenda não carregou (${resposta.status}): ${src}`);
  }
  const texto = await resposta.text();
  const extensao = src.split('?')[0].toLowerCase();
  const {captions} = extensao.endsWith('.vtt')
    ? parseVtt({input: texto})
    : parseSrt({input: texto, strict: false});
  return captions;
};

const useLegendas = (src: string): Caption[] | null => {
  const [captions, setCaptions] = useState<Caption[] | null>(() => cache.get(src) ?? null);
  const handle = useMemo(() => delayRender(`clipmind:legenda:${src}`), [src]);

  useEffect(() => {
    const pronto = cache.get(src);
    if (pronto) {
      setCaptions(pronto);
      continueRender(handle);
      return undefined;
    }
    let vivo = true;
    carregarLegendas(src).then(
      (c) => {
        cache.set(src, c);
        if (vivo) {
          setCaptions(c);
        }
        continueRender(handle);
      },
      () => {
        if (vivo) {
          setCaptions([]);
        }
        continueRender(handle);
      },
    );
    return () => {
      vivo = false;
    };
  }, [src, handle]);

  return captions;
};

interface Props {
  item: CaptionItem;
}

export const CaptionLayer = ({item}: Props) => {
  const frame = useCurrentFrame();
  const {fps} = useVideoConfig();
  useFontsLoaded();
  const captions = useLegendas(item.src);

  const paginas = useMemo(() => paginar(captions ?? []), [captions]);

  if (!captions || captions.length === 0 || paginas.length === 0) {
    return null;
  }

  // frame é local ao <Sequence> do clipe, e o relógio do arquivo de legenda é
  // relativo ao início do próprio clipe.
  const agora = (frame / fps) * 1000;
  const pagina = paginas.find((p) => agora >= p.startMs && agora < p.startMs + p.durationMs);
  if (!pagina) {
    return null;
  }

  const estilo = item.style;
  const fonte = Math.max(10, Math.round(estilo.font_size));
  const margem = Math.max(0, Math.round(estilo.margin_v));
  const contorno = Math.max(1, Math.round(fonte * 0.08));
  const alfa = fadeGain(frame, item.durationInFrames, item.fadeInFrames, item.fadeOutFrames);
  const posicao =
    estilo.position === 'topo'
      ? {top: margem}
      : estilo.position === 'centro'
        ? {top: '50%', transform: 'translateY(-50%)'}
        : {bottom: margem};

  return (
    <div
      style={{
        position: 'absolute',
        left: '5%',
        right: '5%',
        zIndex: item.z,
        display: 'flex',
        justifyContent: 'center',
        opacity: alfa,
        ...posicao,
      }}
    >
      <div
        style={{
          fontFamily: CAPTION_FAMILY,
          fontSize: fonte,
          lineHeight: 1.08,
          textAlign: 'center',
          textTransform: 'uppercase',
          display: 'flex',
          flexWrap: 'wrap',
          justifyContent: 'center',
          alignContent: 'center',
          gap: `${Math.round(fonte * 0.1)}px ${Math.round(fonte * 0.24)}px`,
          maxWidth: '100%',
        }}
      >
        {pagina.tokens.map((token, indice) => {
          const ativo = agora >= token.fromMs && agora < token.toMs;
          const nascimento = (token.fromMs - pagina.startMs) / 1000;
          const entrada = easeOut((agora / 1000 - nascimento) / 0.16);
          return (
            <span
              key={`${indice}-${token.text}`}
              style={{
                // Destaque branco só faz sentido com várias palavras; numa frase inteira
                // vale a cor do projeto (nas séries, a cor de quem fala).
                color: ativo && pagina.tokens.length > 1 ? '#FFFFFF' : estilo.color,
                opacity: ativo ? 1 : 0.72 * entrada,
                transform: `scale(${(0.94 + 0.06 * entrada).toFixed(3)})`,
                textShadow: `0 ${contorno}px 0 rgba(0,0,0,0.9), ${contorno}px 0 0 rgba(0,0,0,0.9), -${contorno}px 0 0 rgba(0,0,0,0.9), 0 -${contorno}px 0 rgba(0,0,0,0.9), 0 0 ${Math.round(fonte * 0.4)}px rgba(0,0,0,0.65)`,
                whiteSpace: 'pre',
              }}
            >
              {token.text}
            </span>
          );
        })}
      </div>
    </div>
  );
};
