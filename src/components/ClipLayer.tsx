import {OffthreadVideo, useCurrentFrame} from 'remotion';
import type {VideoItem} from '../timeline/plan';
import {fadeAlpha, fadeGain} from '../lib/time';

/**
 * Clipe de vídeo sobre o quadro. Deve ser montado dentro de um <Sequence> com
 * from/durationInFrames do plano: useCurrentFrame() devolve o frame local.
 *
 * O enquadramento reproduz o motor legado (`scale=force_original_aspect_ratio=
 * decrease` + `pad`), que equivale a `object-fit: contain` sobre fundo preto.
 * Dos quatro campos de cor do `eq` do FFmpeg, três têm equivalente direto em
 * CSS; `gamma` não tem, e continua sendo aplicado apenas quando a entrega passa
 * pelo motor.
 */

interface Props {
  item: VideoItem;
}

const colorFilter = (color: VideoItem['color']): string => {
  const partes: string[] = [];
  if (color.brightness) {
    partes.push(`brightness(${(1 + color.brightness).toFixed(3)})`);
  }
  if (color.contrast && color.contrast !== 1) {
    partes.push(`contrast(${color.contrast.toFixed(3)})`);
  }
  if (color.saturation && color.saturation !== 1) {
    partes.push(`saturate(${color.saturation.toFixed(3)})`);
  }
  return partes.length > 0 ? partes.join(' ') : 'none';
};

export const ClipLayer = ({item}: Props) => {
  const frame = useCurrentFrame();
  const alfa = fadeAlpha(frame, item.durationInFrames, item.fadeInFrames, item.fadeOutFrames);
  const ganhoAudio = fadeGain(frame, item.durationInFrames, item.fadeInFrames, item.fadeOutFrames);
  const t = item.transform;

  return (
    <div
      style={{
        position: 'absolute',
        inset: 0,
        backgroundColor: '#000',
        opacity: Math.min(1, Math.max(0, alfa * t.opacity)),
        zIndex: item.z,
      }}
    >
      <div
        style={{
          position: 'absolute',
          inset: 0,
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          transform: `translate(${t.x}px, ${t.y}px) scale(${t.scale}) rotate(${t.rotation}deg)`,
          filter: colorFilter(item.color),
        }}
      >
        <OffthreadVideo
          src={item.src}
          muted={item.muted}
          playbackRate={item.playbackRate}
          trimBefore={item.trimBefore}
          durationInFrames={item.durationInFrames}
          volume={item.muted ? 0 : () => item.volume * ganhoAudio}
          style={{width: '100%', height: '100%', objectFit: 'contain'}}
        />
      </div>
    </div>
  );
};
