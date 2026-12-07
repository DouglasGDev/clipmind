/** Conversões tempo<->frame e envelopes usados por todas as camadas. */

export const msToFrames = (ms: number, fps: number): number => Math.round(ms / 1000) * fps;

export const framesToMs = (frame: number, fps: number): number => (frame / fps) * 1000;

/**
 * Envelope de fade em ganho linear (0..1) sobre a duração do clipe.
 *
 * O motor legado tratava fade_in/fade_out em segundos; aqui isso vira rampa
 * linear nos frames do clipe, que é o que o FFmpeg fazia com afade.
 */
export const fadeGain = (
  frame: number,
  durationInFrames: number,
  fadeInFrames: number,
  fadeOutFrames: number,
): number => {
  let ganho = 1;
  if (fadeInFrames > 0 && frame < fadeInFrames) {
    ganho = Math.max(0, frame / fadeInFrames);
  }
  if (fadeOutFrames > 0 && frame > durationInFrames - fadeOutFrames) {
    const restante = durationInFrames - frame;
    ganho = Math.min(ganho, Math.max(0, restante / fadeOutFrames));
  }
  return ganho;
};

/** Opacidade do fade de vídeo (mesma rampa, lida como alfa e não como ganho). */
export const fadeAlpha = fadeGain;

export const clamp = (valor: number, min: number, max: number): number =>
  Math.min(max, Math.max(min, valor));

/** Easing suave para entradas de legenda/título — cubic ease-out. */
export const easeOut = (t: number): number => 1 - Math.pow(1 - clamp(t, 0, 1), 3);

export const easeInOut = (t: number): number => {
  const x = clamp(t, 0, 1);
  return x < 0.5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2;
};
