/**
 * Esquema do projeto ClipMind (schema 1) — espelho tipado do que
 * engine/project.py grava em projects/<id>/project.json.
 *
 * O documento continua sendo escrito pelo motor Python; o Remotion apenas o
 * projeta em React. Nada aqui reescreve o arquivo.
 */

import type {NomeFundo} from '../templates/background';

export type TrackType = 'video' | 'audio' | 'text' | 'subtitle';

export type TitlePosition =
  | 'topo'
  | 'centro'
  | 'inferior'
  | 'inferior-esquerda'
  | 'inferior-direita'
  | 'personalizado';

export type SubtitlePosition = 'inferior' | 'topo' | 'centro';

export interface MediaInfo {
  path: string;
  name: string;
  size: number;
  duration: number;
  has_video: boolean;
  has_audio: boolean;
  width: number | null;
  height: number | null;
  fps: number | null;
  video_codec: string | null;
  audio_codec: string | null;
}

export interface TextPayload {
  content: string;
  font_size: number;
  color: string;
  position: TitlePosition;
  background: boolean;
  x: number | null;
  y: number | null;
}

export interface SubtitlePayload {
  font_size: number;
  color: string;
  margin_v: number;
  position: SubtitlePosition;
}

export interface Clip {
  id: string;
  type: TrackType;
  source: string | null;
  name: string;
  /** Início na timeline, em segundos. */
  start: number;
  /** Entrada no arquivo de origem, em segundos. */
  in: number;
  /** Saída no arquivo de origem, em segundos (em títulos, é a duração). */
  out: number;
  speed: number;
  /** 0 a 4 — ganho linear, não dB. */
  volume: number;
  fade_in: number;
  fade_out: number;
  transform: {
    x: number;
    y: number;
    scale: number;
    rotation: number;
    opacity: number;
  };
  color: {
    brightness: number;
    contrast: number;
    saturation: number;
    gamma: number;
  };
  transition: {type: 'none' | 'fade'; duration: number};
  text: TextPayload | null;
  subtitle: SubtitlePayload | null;
}

export interface Track {
  id: string;
  type: TrackType;
  name: string;
  clips: Clip[];
  muted: boolean;
  hidden: boolean;
  locked: boolean;
}

export interface Marker {
  id: string;
  time: number;
  label: string;
  color: string;
  group?: string;
}

export interface Region {
  id: string;
  start: number;
  end: number;
  label: string;
  color: string;
  group?: string;
}

export interface ProjectSettings {
  width: number;
  height: number;
  fps: number;
  audio_rate: number;
  /**
   * Camada visual sob as faixas (src/templates/backgrounds.json). Ausente é o
   * preto de sempre — projetos antigos e montagens com vídeo não mudam.
   */
  background?: {template: NomeFundo};
}

export interface ClipMindProject {
  schema: number;
  id: string;
  name: string;
  created_at: string;
  updated_at: string;
  settings: ProjectSettings;
  media: Record<string, MediaInfo>;
  tracks: Track[];
  markers: Marker[];
  regions: Region[];
  recent_operations?: unknown[];
}

/** Duração de um clipe na timeline, respeitando a velocidade. */
export const clipDuration = (clip: Clip): number => {
  const speed = clip.speed > 0 ? clip.speed : 1;
  return Math.max(0, (clip.out - clip.in) / speed);
};

export const clipEnd = (clip: Clip): number => clip.start + clipDuration(clip);

/**
 * Duração total do projeto — o mesmo cálculo de engine/project.py:
 * fim do último clipe de qualquer faixa.
 */
export const projectDuration = (project: ClipMindProject): number => {
  let fim = 0;
  for (const track of project.tracks) {
    if (track.muted && track.type === 'audio') {
      continue;
    }
    for (const clip of track.clips) {
      fim = Math.max(fim, clipEnd(clip));
    }
  }
  return fim;
};
