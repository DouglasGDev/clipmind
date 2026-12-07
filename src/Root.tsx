import {Composition} from 'remotion';
import type {ClipMindProject} from './schema/project';
import {projectDuration} from './schema/project';
import {SHORTS} from './formats/youtube';
import {calculateTimelineMetadata, TimelineComposition} from './compositions/Timeline';
import demoShort from './fixtures/demoShort.json';

/**
 * Registro do Studio.
 *
 * `Timeline` é a composição genérica: qualquer project.json do motor vira
 * quadro sem tocar em código. `Short Demo` é a mesma composição com o fixture
 * real nos defaultProps, para abrir o Studio e ver algo de verdade.
 */

const fixture = demoShort as unknown as ClipMindProject;
const MEDIA = process.env.CLIPMIND_MEDIA_URL ?? 'http://127.0.0.1:8017/media';
const duracaoDemo = Math.max(1, Math.ceil(projectDuration(fixture) * SHORTS.defaultFps));

export const RemotionRoot: React.FC = () => {
  return (
    <>
      <Composition
        id="Timeline"
        component={TimelineComposition}
        width={SHORTS.width}
        height={SHORTS.height}
        fps={SHORTS.defaultFps}
        durationInFrames={duracaoDemo}
        defaultProps={{
          project: fixture,
          mediaBaseUrl: MEDIA,
          showSafeZones: false,
          previewSeconds: null,
        }}
        calculateMetadata={calculateTimelineMetadata}
      />
      <Composition
        id="Short-Demo"
        component={TimelineComposition}
        width={SHORTS.width}
        height={SHORTS.height}
        fps={SHORTS.defaultFps}
        durationInFrames={duracaoDemo}
        defaultProps={{
          project: fixture,
          mediaBaseUrl: MEDIA,
          showSafeZones: true,
          previewSeconds: null,
        }}
        calculateMetadata={calculateTimelineMetadata}
      />
    </>
  );
};
