import {describe, expect, it} from 'vitest';
import {FORMATS, SHORTS, captionBaselinePx, fitsFormat, safeRect} from './youtube.ts';

// O contrato que o render e o pipeline de criação assumem: se um preset mudar
// aqui, o MP4 publicado deixa de bater com o que o YouTube espera em 2026.
describe('presets de entrega', () => {
  for (const [id, format] of Object.entries(FORMATS)) {
    it(`${id} entrega H.264/BT.709 em faixa limitada`, () => {
      expect(format.video.codec).toBe('h264');
      expect(format.video.pixelFormat).toBe('yuv420p');
      // Sem colorSpace, o Remotion marca o master como full-range (yuvj420p) e
      // o transcode da plataforma estoura pretos e brancos.
      expect(format.video.colorSpace).toBe('bt709');
      expect(format.audio.codec).toBe('aac');
      expect(format.audio.sampleRate).toBe(48000);
      expect(format.audio.integratedLufs).toBe(-14);
      expect(format.audio.truePeakDbtp).toBe(-1);
    });
  }

  it('Shorts tem o quadro vertical e a zona segura da interface do app', () => {
    expect([SHORTS.width, SHORTS.height, SHORTS.fpsOptions, SHORTS.defaultFps]).toEqual([
      1080, 1920, [30, 60], 30,
    ]);
    expect(SHORTS.maxDurationSeconds).toBe(180);
    expect(SHORTS.safeZone).toEqual({top: 288, bottom: 672, left: 48, right: 192});
  });

  it('a área útil cabe dentro do quadro', () => {
    const rect = safeRect(SHORTS);
    expect(rect.x).toBe(48);
    expect(rect.y).toBe(288);
    expect(rect.width).toBe(1080 - 48 - 192);
    expect(rect.height).toBe(1920 - 288 - 672);
    expect(rect.x + rect.width).toBeLessThanOrEqual(SHORTS.width);
    expect(rect.y + rect.height).toBeLessThanOrEqual(SHORTS.height);
  });

  it('a linha-base da legenda fica acima da faixa de controles do Shorts', () => {
    expect(captionBaselinePx(SHORTS)).toBeLessThanOrEqual(SHORTS.height - SHORTS.safeZone.bottom);
    expect(captionBaselinePx(FORMATS['youtube-1080'])).toBeGreaterThan(0);
  });

  it('1440p e 4k herdam o preset 1080 e só mudam quadro e bitrate', () => {
    expect(FORMATS['youtube-1440'].video).toEqual(FORMATS['youtube-1080'].video);
    expect(FORMATS['youtube-4k'].video).toEqual(FORMATS['youtube-1080'].video);
    expect(FORMATS['youtube-4k'].bitrateMbps.target).toBeGreaterThan(FORMATS['youtube-1440'].bitrateMbps.target);
  });
});

describe('fitsFormat', () => {
  it('recusa o quadro errado antes de gastar o render', () => {
    const erros = fitsFormat(SHORTS, 1920, 1080, 30);
    expect(erros.join(' ')).toContain('1080x1920');
  });

  it('recusa um Short mais longo que o limite da plataforma', () => {
    expect(fitsFormat(SHORTS, 1080, 1920, 181).join(' ')).toContain('180');
    expect(fitsFormat(SHORTS, 1080, 1920, 180)).toEqual([]);
  });

  it('o formato longo não tem limite de duração', () => {
    expect(fitsFormat(FORMATS['youtube-1080'], 1920, 1080, 3600)).toEqual([]);
  });
});
