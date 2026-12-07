import {useCurrentFrame, useVideoConfig} from 'remotion';
import type {CSSProperties} from 'react';
import type {TextItem} from '../timeline/plan';
import type {TitlePosition} from '../schema/project';
import {easeOut} from '../lib/time';
import {TEXT_FAMILY, useFontsLoaded} from '../lib/fonts';

/**
 * Título da faixa de texto.
 *
 * As posições replicam as expressões de drawtext do motor legado
 * (POSITIONS em engine/project.py): topo a 8% da altura, inferior a 8% da
 * base, cantos a 5% da largura e 10% da base; "personalizado" usa x/y absolutos.
 */

interface Props {
  item: TextItem;
}

const estiloPosicao = (
  position: TitlePosition,
  x: number | null,
  y: number | null,
  width: number,
  height: number,
): CSSProperties => {
  const centro = {left: '50%', transform: 'translateX(-50%)'} as const;
  switch (position) {
    case 'topo':
      return {...centro, top: height * 0.08, textAlign: 'center'};
    case 'centro':
      return {left: '50%', top: '50%', transform: 'translate(-50%, -50%)', textAlign: 'center'};
    case 'inferior':
      return {...centro, bottom: height * 0.08, textAlign: 'center'};
    case 'inferior-esquerda':
      return {left: width * 0.05, bottom: height * 0.1, textAlign: 'left'};
    case 'inferior-direita':
      return {right: width * 0.05, bottom: height * 0.1, textAlign: 'right'};
    case 'personalizado':
      return {left: x ?? width * 0.05, top: y ?? height * 0.08, textAlign: 'left'};
    default:
      return {...centro, bottom: height * 0.08, textAlign: 'center'};
  }
};

export const TitleLayer = ({item}: Props) => {
  const frame = useCurrentFrame();
  const {width, height} = useVideoConfig();
  useFontsLoaded();
  const texto = item.text;
  const janela = Math.max(4, Math.min(14, item.fadeInFrames || 10));
  const entrada = easeOut(frame / janela);
  const posicao = estiloPosicao(texto.position, texto.x, texto.y, width, height);
  const fonte = Math.round(texto.font_size);

  return (
    <div
      style={{
        position: 'absolute',
        zIndex: item.z,
        maxWidth: `${Math.round(width * 0.9)}px`,
        ...posicao,
      }}
    >
      <div
        style={{
          fontFamily: TEXT_FAMILY,
          fontSize: fonte,
          fontWeight: 800,
          lineHeight: 1.15,
          letterSpacing: '-0.015em',
          color: texto.color,
          textAlign: 'inherit',
          padding: texto.background
            ? `${Math.round(fonte * 0.32)}px ${Math.round(fonte * 0.55)}px`
            : 0,
          borderRadius: Math.round(fonte * 0.26),
          backgroundColor: texto.background ? 'rgba(0,0,0,0.62)' : 'transparent',
          textShadow: texto.background
            ? 'none'
            : `0 ${Math.round(fonte * 0.05)}px 0 rgba(0,0,0,0.9), 0 0 ${Math.round(fonte * 0.5)}px rgba(0,0,0,0.6)`,
          opacity: entrada,
          transform: `translateY(${((1 - entrada) * fonte * 0.4).toFixed(2)}px)`,
          whiteSpace: 'pre-wrap',
        }}
      >
        {texto.content}
      </div>
    </div>
  );
};
