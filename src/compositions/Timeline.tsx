import {AbsoluteFill, Sequence} from 'remotion';
import type {CalculateMetadataFunction} from 'remotion';
import type {ClipMindProject} from '../schema/project';
import {projectDuration} from '../schema/project';
import {buildPlan} from '../timeline/plan';
import {SHORTS} from '../formats/youtube';
import {ClipLayer} from '../components/ClipLayer';
import {BackgroundLayer} from '../components/BackgroundLayer';
import {AudioLayer} from '../components/AudioLayer';
import {TitleLayer} from '../components/TitleLayer';
import {CaptionLayer} from '../components/CaptionLayer';
import {SafeZoneGuide} from '../components/SafeZoneGuide';

/**
 * Composição central: o project.json do motor ClipMind renderizado em React.
 *
 * As dimensões e a duração vêm do documento (calculateMetadata), não de um
 * valor fixo no Root — é isso que permite ao Studio e ao script abrir
 * qualquer projeto sem editar código.
 */

export type TimelineProps = {
  project: ClipMindProject;
  /** Origem HTTP que entrega os arquivos de mídia com suporte a Range. */
  mediaBaseUrl: string;
  /** Guia visual das zonas seguras; falso no render final. */
  showSafeZones?: boolean;
  /** Recorta a prévia (segundos) sem alterar o projeto. */
  previewSeconds?: number | null;
};

const VAZIO: ClipMindProject = {
  schema: 1,
  id: 'p_vazio',
  name: 'Sem projeto',
  created_at: '',
  updated_at: '',
  settings: {width: SHORTS.width, height: SHORTS.height, fps: SHORTS.defaultFps, audio_rate: 48000},
  media: {},
  tracks: [],
  markers: [],
  regions: [],
};

export const TimelineComposition = ({
  project,
  mediaBaseUrl,
  showSafeZones = false,
  previewSeconds = null,
}: TimelineProps) => {
  const plano = buildPlan({
    project: project ?? VAZIO,
    mediaBaseUrl,
    maxDurationSeconds: previewSeconds ?? undefined,
  });

  return (
    <AbsoluteFill style={{backgroundColor: '#000'}}>
      <BackgroundLayer template={project?.settings?.background?.template} />
      {plano.items.map((item) => {
        if (item.from >= plano.durationInFrames) {
          return null;
        }
        const duracao = Math.min(item.durationInFrames, plano.durationInFrames - item.from);
        if (duracao <= 0) {
          return null;
        }
        return (
          <Sequence
            key={item.clipId}
            from={item.from}
            durationInFrames={duracao}
            layout="none"
            name={`${item.kind} ${item.clipId}`}
          >
            {item.kind === 'video' ? <ClipLayer item={item} /> : null}
            {item.kind === 'audio' ? <AudioLayer item={item} /> : null}
            {item.kind === 'text' ? <TitleLayer item={item} /> : null}
            {item.kind === 'captions' ? <CaptionLayer item={item} /> : null}
          </Sequence>
        );
      })}
      {showSafeZones ? <SafeZoneGuide zone={SHORTS.safeZone} /> : null}
      {!project || project.tracks.length === 0 ? (
        <AbsoluteFill
          style={{
            justifyContent: 'center',
            alignItems: 'center',
            color: '#5b6472',
            fontFamily: 'Inter, sans-serif',
            fontSize: 42,
            fontWeight: 600,
          }}
        >
          Nenhum projeto carregado
        </AbsoluteFill>
      ) : null}
    </AbsoluteFill>
  );
};

export const calculateTimelineMetadata: CalculateMetadataFunction<TimelineProps> = ({props}) => {
  const projeto = props.project ?? VAZIO;
  const fps = projeto.settings.fps || SHORTS.defaultFps;
  const segundos = props.previewSeconds
    ? Math.min(props.previewSeconds, projectDuration(projeto))
    : projectDuration(projeto);
  return {
    width: projeto.settings.width || SHORTS.width,
    height: projeto.settings.height || SHORTS.height,
    fps,
    durationInFrames: Math.max(1, Math.ceil(segundos * fps)),
    props: {...props, project: projeto},
  };
};
