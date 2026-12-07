import type {CSSProperties} from 'react';
import {AbsoluteFill, useVideoConfig} from 'remotion';
import type {SafeZone} from '../formats/youtube';

/**
 * Guia visual das zonas seguras.
 *
 * Só serve para compor e conferir no Studio; o render final é chamado com
 * showSafeZones=false. As medidas vêm do formato (src/formats/youtube.ts).
 */

interface Props {
  zone: SafeZone;
}

const faixa = (estilo: CSSProperties): CSSProperties => ({
  position: 'absolute',
  background: 'rgba(255, 71, 87, 0.22)',
  outline: '2px dashed rgba(255, 71, 87, 0.85)',
  outlineOffset: -2,
  ...estilo,
});

export const SafeZoneGuide = ({zone}: Props) => {
  const {width, height} = useVideoConfig();
  const tamanhoLetra = Math.round(Math.min(width, height) * 0.022);
  const rotulo = (extra: CSSProperties): CSSProperties => ({
    position: 'absolute',
    color: '#FF4757',
    fontFamily: 'Inter, sans-serif',
    fontSize: tamanhoLetra,
    fontWeight: 700,
    letterSpacing: '0.08em',
    ...extra,
  });

  return (
    <AbsoluteFill style={{pointerEvents: 'none', zIndex: 9999}}>
      <div style={faixa({top: 0, left: 0, right: 0, height: zone.top})}>
        <div style={rotulo({top: 8, left: 12})}>TOPO {zone.top}px</div>
      </div>
      <div style={faixa({bottom: 0, left: 0, right: 0, height: zone.bottom})}>
        <div style={rotulo({bottom: 8, left: 12})}>BASE {zone.bottom}px</div>
      </div>
      <div style={faixa({top: zone.top, bottom: zone.bottom, left: 0, width: zone.left})}>
        <div style={rotulo({top: 12, left: 6})}>{zone.left}px</div>
      </div>
      <div style={faixa({top: zone.top, bottom: zone.bottom, right: 0, width: zone.right})}>
        <div style={rotulo({top: 12, right: 6})}>{zone.right}px</div>
      </div>
      <div
        style={{
          position: 'absolute',
          top: zone.top,
          bottom: zone.bottom,
          left: zone.left,
          right: zone.right,
          outline: '2px solid rgba(46, 213, 115, 0.9)',
        }}
      />
    </AbsoluteFill>
  );
};
