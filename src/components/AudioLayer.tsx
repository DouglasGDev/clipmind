import {Audio, useCurrentFrame} from 'remotion';
import type {AudioItem} from '../timeline/plan';
import {fadeGain} from '../lib/time';

/** Faixa de áudio pura (música, narração, trilha do Short). */
interface Props {
  item: AudioItem;
}

export const AudioLayer = ({item}: Props) => {
  const frame = useCurrentFrame();
  const ganho = fadeGain(frame, item.durationInFrames, item.fadeInFrames, item.fadeOutFrames);
  return (
    <Audio
      src={item.src}
      trimBefore={item.trimBefore}
      playbackRate={item.playbackRate}
      durationInFrames={item.durationInFrames}
      volume={() => item.volume * ganho}
    />
  );
};
