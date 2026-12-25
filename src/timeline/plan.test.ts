import {describe, expect, it} from 'vitest';

import {clipFrames} from './plan';

describe('clipFrames', () => {
  it('não deixa frame vazio entre clipes encostados', () => {
    // Durações reais de um episódio em que os frames 242 e 464 saíram pretos.
    const duracoes = [5.769, 4.337, 5.033, 4.216, 4.299, 2.826];
    let inicio = 0;
    let fim = 0;
    for (const duracao of duracoes) {
      const {from, durationInFrames} = clipFrames(inicio, duracao, 24);
      expect(from).toBe(fim);
      fim = from + durationInFrames;
      inicio = Number((inicio + duracao).toFixed(3));
    }
    expect(fim).toBe(Math.round(inicio * 24));
  });
});
