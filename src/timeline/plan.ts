import type {Clip, ClipMindProject, MediaInfo, Track} from '../schema/project';
import {clipDuration, projectDuration} from '../schema/project';

/**
 * Projeção do documento ClipMind (segundos) para o plano do Remotion (frames).
 *
 * É a única tradução entre os dois mundos: o motor Python continua dono do
 * project.json e aqui só se decide o que vai para a tela, em que faixa de
 * frames e com que URL de mídia.
 */

export interface VideoItem {
  kind: 'video';
  clipId: string;
  trackId: string;
  src: string;
  from: number;
  durationInFrames: number;
  trimBefore: number;
  playbackRate: number;
  volume: number;
  /** Faixa mutada: o vídeo continua em quadro, o áudio embutido não. */
  muted: boolean;
  fadeInFrames: number;
  fadeOutFrames: number;
  transform: Clip['transform'];
  color: Clip['color'];
  z: number;
}

export interface AudioItem {
  kind: 'audio';
  clipId: string;
  trackId: string;
  src: string;
  from: number;
  durationInFrames: number;
  trimBefore: number;
  playbackRate: number;
  volume: number;
  fadeInFrames: number;
  fadeOutFrames: number;
}

export interface TextItem {
  kind: 'text';
  clipId: string;
  trackId: string;
  from: number;
  durationInFrames: number;
  text: NonNullable<Clip['text']>;
  fadeInFrames: number;
  fadeOutFrames: number;
  z: number;
}

export interface CaptionItem {
  kind: 'captions';
  clipId: string;
  trackId: string;
  from: number;
  durationInFrames: number;
  src: string;
  style: NonNullable<Clip['subtitle']>;
  fadeInFrames: number;
  fadeOutFrames: number;
  z: number;
}

export type PlanItem = VideoItem | AudioItem | TextItem | CaptionItem;

export interface TimelinePlan {
  projectId: string;
  projectName: string;
  width: number;
  height: number;
  fps: number;
  audioRate: number;
  durationInFrames: number;
  items: PlanItem[];
  /** Avisos de consistência que o agente precisa ver antes de exportar. */
  warnings: string[];
}

const sec = (seconds: number, fps: number): number => Math.round(seconds * fps);

/**
 * Onde o clipe começa e quantos frames ocupa. A duração sai das duas BORDAS:
 * arredondar início e duração em separado deixava um frame preto entre clipes
 * encostados (5,769 s + 4,337 s a 24 fps acabava no frame 242 e o próximo
 * começava no 243).
 */
export const clipFrames = (start: number, duration: number, fps: number) => {
  const from = sec(start, fps);
  return {from, durationInFrames: sec(start + duration, fps) - from};
};

/**
 * Endereço HTTP do arquivo, entregue pelo motor com suporte a Range.
 *
 * O navegador headless não lê `file://` a partir de um `serveUrl` http, então a
 * única forma de exibir mídia grande sem copiá-la para public/ é o servidor do
 * engine. `CLIPMIND_MEDIA_URL` define a origem.
 */
export const mediaUrl = (path: string, mediaBaseUrl: string): string => {
  const base = mediaBaseUrl.replace(/\/+$/, '');
  if (path.startsWith('http://') || path.startsWith('https://')) {
    return path;
  }
  return `${base}?path=${encodeURIComponent(path)}`;
};

const mediaOf = (project: ClipMindProject, path: string | null): MediaInfo | null => {
  if (!path) {
    return null;
  }
  const direto = project.media[path];
  if (direto) {
    return direto;
  }
  const normal = path.replace(/\\/g, '/').toLowerCase();
  for (const [chave, info] of Object.entries(project.media)) {
    if (chave.replace(/\\/g, '/').toLowerCase() === normal) {
      return info;
    }
  }
  return null;
};

const fadesOf = (clip: Clip, fps: number, durationInFrames: number) => {
  const transicao = clip.transition?.type === 'fade';
  const entrada = sec(clip.fade_in + (transicao ? clip.transition.duration / 2 : 0), fps);
  const saida = sec(clip.fade_out + (transicao ? clip.transition.duration / 2 : 0), fps);
  return {
    fadeInFrames: Math.max(0, Math.min(durationInFrames, entrada)),
    fadeOutFrames: Math.max(0, Math.min(durationInFrames, saida)),
  };
};

const planClip = (
  track: Track,
  clip: Clip,
  fps: number,
  mediaBaseUrl: string,
  z: number,
): PlanItem | null => {
  const {from, durationInFrames} = clipFrames(clip.start, clipDuration(clip), fps);
  if (durationInFrames <= 0) {
    return null;
  }
  const fades = fadesOf(clip, fps, durationInFrames);
  const base = {
    clipId: clip.id,
    trackId: track.id,
    from,
    durationInFrames,
    fadeInFrames: fades.fadeInFrames,
    fadeOutFrames: fades.fadeOutFrames,
  };

  if (clip.type === 'text') {
    if (!clip.text) {
      return null;
    }
    return {...base, kind: 'text' as const, text: clip.text, z};
  }

  if (!clip.source) {
    return null;
  }
  const src = mediaUrl(clip.source, mediaBaseUrl);

  if (clip.type === 'subtitle') {
    return {...base, kind: 'captions' as const, src, style: clip.subtitle!, z};
  }

  const trimBefore = sec(clip.in, fps);
  if (clip.type === 'audio') {
    return {
      ...base,
      kind: 'audio' as const,
      src,
      trimBefore,
      playbackRate: clip.speed || 1,
      volume: clip.volume,
    };
  }

  return {
    ...base,
    kind: 'video' as const,
    src,
    trimBefore,
    playbackRate: clip.speed || 1,
    volume: clip.volume,
    muted: track.muted,
    transform: clip.transform,
    color: clip.color,
    z,
  };
};

const avisos = (project: ClipMindProject, fps: number): string[] => {
  const lista: string[] = [];
  const dur = projectDuration(project);
  if (dur === 0) {
    lista.push('A timeline está vazia: nenhum clipe em nenhuma faixa.');
  }
  for (const track of project.tracks) {
    if (track.locked) {
      lista.push(`Faixa "${track.name}" está travada e ficou de fora do render.`);
    }
    for (const clip of track.clips) {
      if (clip.type !== 'text' && !mediaOf(project, clip.source)) {
        lista.push(
          `Mídia ausente do inventário do projeto: ${clip.source ?? '(sem origem)'} (clipe ${clip.id}).`,
        );
      }
      if (clip.volume > 2) {
        lista.push(
          `Clipe ${clip.id} está com volume ${clip.volume}: acima de 1 o limiter do motor não existe mais aqui, confira clipping.`,
        );
      }
    }
  }
  if (Math.abs(fps - Math.round(fps)) > 0.001) {
    lista.push(`FPS fracionário ${fps}: o Remotion arredonda a duração total em frames.`);
  }
  return lista;
};

export interface BuildPlanOptions {
  project: ClipMindProject;
  mediaBaseUrl: string;
  /** Limita a duração exportada (segundos) — usado pelas prévias rápidas. */
  maxDurationSeconds?: number;
}

export const buildPlan = ({
  project,
  mediaBaseUrl,
  maxDurationSeconds,
}: BuildPlanOptions): TimelinePlan => {
  const fps = project.settings.fps;
  const total = maxDurationSeconds ?? projectDuration(project);
  const durationInFrames = Math.max(1, Math.ceil(total * fps));

  const items: PlanItem[] = [];
  // Faixas de vídeo de baixo para cima: v1 é o fundo, as seguintes sobrepõem.
  project.tracks.forEach((track, index) => {
    if (track.locked) {
      return;
    }
    const z = index;
    for (const clip of track.clips) {
      if (track.hidden && clip.type !== 'audio') {
        continue;
      }
      if (track.muted && clip.type === 'audio') {
        continue;
      }
      const item = planClip(track, clip, fps, mediaBaseUrl, z);
      if (item) {
        items.push(item);
      }
    }
  });

  return {
    projectId: project.id,
    projectName: project.name,
    width: project.settings.width,
    height: project.settings.height,
    fps,
    audioRate: project.settings.audio_rate,
    durationInFrames,
    items,
    warnings: avisos(project, fps),
  };
};
