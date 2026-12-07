/**
 * Formatos do YouTube em 2026 — constantes usadas pelo Studio, pelo render
 * programático e pela entrega do motor.
 *
 * Zonas seguras: os valores em pixels são o diagrama de ajuda do Google Ads
 * para vídeo vertical aplicado sobre 1080x1920 (topo 288, base 672, direita
 * 192, esquerda 48). O YouTube não publica uma zona separada para Shorts
 * orgânicos; a cifra de anúncio é a mais conservadora das duas, então é o
 * padrão daqui.
 */

export interface SafeZone {
  top: number;
  bottom: number;
  left: number;
  right: number;
}

export type Ratio = '9:16' | '16:9' | '1:1' | '4:5';

export type X264Preset =
  | 'placebo'
  | 'veryslow'
  | 'slower'
  | 'slow'
  | 'medium'
  | 'fast'
  | 'faster'
  | 'veryfast'
  | 'superfast'
  | 'ultrafast';

export interface VideoFormat {
  id: string;
  label: string;
  width: number;
  height: number;
  ratio: Ratio;
  fpsOptions: number[];
  defaultFps: number;
  /** Limite de duração imposto pela plataforma, em segundos. */
  maxDurationSeconds: number | null;
  safeZone: SafeZone;
  /** Faixa de bitrate de vídeo recomendada pelo YouTube para upload (Mbps). */
  bitrateMbps: {target: number; max: number};
  audio: {
    sampleRate: number;
    channels: 2 | 5.1;
    /** Alvo de normalização do YouTube. */
    integratedLufs: number;
    truePeakDbtp: number;
    codec: 'aac';
    bitrateKbps: number;
  };
  video: {
    codec: 'h264';
    profile: 'High';
    pixelFormat: 'yuv420p';
    /**
     * Matriz, primárias e transferência gravadas no stream + faixa limitada.
     * O YouTube pede BT.709 para SDR; sem isso o master sai full-range
     * (`yuvj420p`) e o transcode da plataforma estoura preto e branco.
     */
    colorSpace: 'bt709';
    /** CRF usado quando não há alvo de tamanho (render do Remotion). */
    crf: number;
    preset: X264Preset;
    gopSeconds: number;
  };
}

const AUDIO = {
  sampleRate: 48000,
  channels: 2,
  integratedLufs: -14,
  truePeakDbtp: -1,
  codec: 'aac',
} as const;

export const SHORTS: VideoFormat = {
  id: 'shorts',
  label: 'Shorts 9:16',
  width: 1080,
  height: 1920,
  ratio: '9:16',
  fpsOptions: [30, 60],
  defaultFps: 30,
  maxDurationSeconds: 180,
  safeZone: {top: 288, bottom: 672, left: 48, right: 192},
  bitrateMbps: {target: 8, max: 12},
  audio: {...AUDIO, bitrateKbps: 192},
  video: {
    codec: 'h264',
    profile: 'High',
    pixelFormat: 'yuv420p',
    colorSpace: 'bt709',
    crf: 18,
    preset: 'slow',
    gopSeconds: 1,
  },
};

export const LONG_FORM_1080: VideoFormat = {
  id: 'youtube-1080',
  label: 'YouTube 16:9 1080p',
  width: 1920,
  height: 1080,
  ratio: '16:9',
  fpsOptions: [24, 30, 60],
  defaultFps: 30,
  maxDurationSeconds: null,
  // Em 16:9 não há sobreposição de interface sobre o quadro inteiro; as margens
  // abaixo protegem controles que aparecem em hover e a barra de progresso.
  safeZone: {top: 64, bottom: 120, left: 64, right: 64},
  bitrateMbps: {target: 8, max: 12},
  audio: {...AUDIO, bitrateKbps: 192},
  video: {
    codec: 'h264',
    profile: 'High',
    pixelFormat: 'yuv420p',
    colorSpace: 'bt709',
    crf: 18,
    preset: 'slow',
    gopSeconds: 2,
  },
};

export const LONG_FORM_1440: VideoFormat = {
  ...LONG_FORM_1080,
  id: 'youtube-1440',
  label: 'YouTube 16:9 1440p',
  width: 2560,
  height: 1440,
  bitrateMbps: {target: 16, max: 24},
};

export const LONG_FORM_4K: VideoFormat = {
  ...LONG_FORM_1080,
  id: 'youtube-4k',
  label: 'YouTube 16:9 2160p',
  width: 3840,
  height: 2160,
  bitrateMbps: {target: 45, max: 68},
};

export const FORMATS: Record<string, VideoFormat> = {
  [SHORTS.id]: SHORTS,
  [LONG_FORM_1080.id]: LONG_FORM_1080,
  [LONG_FORM_1440.id]: LONG_FORM_1440,
  [LONG_FORM_4K.id]: LONG_FORM_4K,
};

/** Área útil dentro das zonas seguras, em pixels do formato. */
export const safeRect = (format: VideoFormat) => {
  const {width, height, safeZone} = format;
  return {
    x: safeZone.left,
    y: safeZone.top,
    width: width - safeZone.left - safeZone.right,
    height: height - safeZone.top - safeZone.bottom,
  };
};

/**
 * Linha-base recomendada para legenda queimada: acima da faixa onde o Shorts
 * empilha título, canal e CTA. Fica dentro do quadro mesmo no formato 16:9.
 */
export const captionBaselinePx = (format: VideoFormat): number => {
  const alvo = format.ratio === '9:16' ? SHORTS.safeZone.bottom : format.safeZone.bottom;
  return Math.round(alvo * 0.62);
};

/** O projeto cabe no formato? Usado na validação antes de gastar um render. */
export const fitsFormat = (
  format: VideoFormat,
  width: number,
  height: number,
  durationSeconds: number,
): string[] => {
  const erros: string[] = [];
  if (format.width !== width || format.height !== height) {
    erros.push(
      `O projeto é ${width}x${height} e o formato ${format.id} exige ${format.width}x${format.height}.`,
    );
  }
  if (format.maxDurationSeconds !== null && durationSeconds > format.maxDurationSeconds + 0.5) {
    erros.push(
      `${durationSeconds.toFixed(1)} s excede o limite de ${format.maxDurationSeconds} s de ${format.label}.`,
    );
  }
  if (!format.fpsOptions.includes(format.defaultFps)) {
    erros.push('Configuração interna do formato está inconsistente.');
  }
  return erros;
};
