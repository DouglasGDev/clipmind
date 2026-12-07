import {describe, expect, it} from 'vitest';
import CATALOGO from './backgrounds.json';
import {
  NOMES_DE_FUNDO,
  PALETAS,
  centroDaMancha,
  gradientesDoFundo,
  hexParaRgba,
  paletaDe,
} from './background.ts';

// O catálogo é a única fonte dos nomes: o motor Python lê o mesmo JSON para
// validar settings.background. Se as duas pontas discordarem, o projeto renderiza
// preto onde o agente prometeu uma paleta.
describe('catálogo de fundos', () => {
  it('os nomes que o núcleo expõe são exatamente as chaves do JSON', () => {
    expect(NOMES_DE_FUNDO).toEqual(Object.keys(CATALOGO));
    expect(NOMES_DE_FUNDO.length).toBeGreaterThan(0);
  });

  for (const nome of NOMES_DE_FUNDO) {
    it(`${nome} traz paletas que o renderizador consegue pintar`, () => {
      const paleta = paletaDe(nome);
      expect(paleta).not.toBeNull();
      expect(paleta?.label.length).toBeGreaterThan(0);
      expect(paleta?.base).toHaveLength(2);
      for (const cor of [...(paleta?.base ?? []), ...(paleta?.manchas ?? []).map((m) => m.cor)]) {
        expect(hexParaRgba(cor, 1)).toMatch(/^rgba\(\d+, \d+, \d+, 1\)$/);
      }
      expect(paleta?.manchas.length).toBeGreaterThan(0);
      for (const mancha of paleta?.manchas ?? []) {
        expect(mancha.x).toBeGreaterThanOrEqual(0);
        expect(mancha.x).toBeLessThanOrEqual(100);
        expect(mancha.y).toBeGreaterThanOrEqual(0);
        expect(mancha.y).toBeLessThanOrEqual(100);
        expect(mancha.raio).toBeGreaterThan(0);
        expect(mancha.periodo).toBeGreaterThan(0);
        expect(mancha.opacidade).toBeGreaterThan(0);
        expect(mancha.opacidade).toBeLessThanOrEqual(1);
      }
      expect(paleta?.scrim).toBeGreaterThanOrEqual(0);
      expect(paleta?.scrim).toBeLessThan(1);
      expect(paleta?.vinheta).toBeGreaterThanOrEqual(0);
      expect(paleta?.vinheta).toBeLessThan(1);
    });
  }
});

/** Luminância relativa WCAG de um sRGB 0..255. */
const luminancia = (r: number, g: number, b: number): number => {
  const canal = (v: number) => {
    const s = v / 255;
    return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
  };
  return 0.2126 * canal(r) + 0.7152 * canal(g) + 0.0722 * canal(b);
};

const rgb = (hex: string): [number, number, number] => {
  const corpo = hex.replace('#', '');
  const inteiro = Number.parseInt(corpo, 16);
  return [(inteiro >> 16) & 255, (inteiro >> 8) & 255, inteiro & 255];
};

/** Mancha por cima da base, no pior caso (centro da mancha, alfa pleno). */
const composto = (cima: string, alpha: number, baixo: string): [number, number, number] => {
  const a = rgb(cima);
  const b = rgb(baixo);
  return a.map((v, i) => Math.round(v * alpha + b[i] * (1 - alpha))) as [number, number, number];
};

const contrasteComBranco = (cor: [number, number, number]): number => {
  const l = luminancia(...cor);
  return 1.05 / (l + 0.05);
};

describe('legibilidade sobre o fundo', () => {
  // No meio do quadro a vinheta não escurece nada, então é ali que a legenda
  // branca de 60 px briga com a mancha mais clara. 4.5:1 é o piso de contraste
  // WCAG; o frame medido do aurora dá ~12:1 (p99 = 50/255 na faixa da legenda).
  for (const nome of NOMES_DE_FUNDO) {
    it(`${nome} mantém a legenda branca acima de 4.5:1 de contraste`, () => {
      const paleta = paletaDe(nome)!;
      const piores = paleta.manchas.map((mancha) => {
        const base = paleta.base
          .map((cor) => ({cor, l: luminancia(...rgb(cor))}))
          .sort((a, b) => b.l - a.l)[0];
        return contrasteComBranco(composto(mancha.cor, mancha.opacidade, base.cor));
      });
      expect(Math.min(...piores)).toBeGreaterThanOrEqual(4.5);
    });
  }
});

describe('paletaDe', () => {
  it('devolve nulo sem nome ou fora do catálogo', () => {
    expect(paletaDe(null)).toBeNull();
    expect(paletaDe(undefined)).toBeNull();
    expect(paletaDe('')).toBeNull();
    expect(paletaDe('neon')).toBeNull();
  });

  it('devolve a paleta do catálogo pela mesma referência', () => {
    expect(paletaDe(NOMES_DE_FUNDO[0])).toBe(PALETAS[NOMES_DE_FUNDO[0]]);
  });
});

describe('hexParaRgba', () => {
  it('converte hex de 6 e de 3 dígitos, com ou sem cerquilha', () => {
    expect(hexParaRgba('#1b7f9e', 0.5)).toBe('rgba(27, 127, 158, 0.5)');
    expect(hexParaRgba('1B7F9E', 1)).toBe('rgba(27, 127, 158, 1)');
    expect(hexParaRgba('#fff', 0)).toBe('rgba(255, 255, 255, 0)');
    expect(hexParaRgba('  #000  ', 0.25)).toBe('rgba(0, 0, 0, 0.25)');
  });

  it('limita o alfa em vez de gerar um CSS impossível', () => {
    expect(hexParaRgba('#000000', 3)).toBe('rgba(0, 0, 0, 1)');
    expect(hexParaRgba('#000000', -2)).toBe('rgba(0, 0, 0, 0)');
  });

  it('denuncia a cor quebrada em vez de pintar transparente', () => {
    expect(() => hexParaRgba('azul', 1)).toThrow(/Cor inválida/);
    expect(() => hexParaRgba('#12345', 1)).toThrow(/Cor inválida/);
  });
});

const MANCHA = {
  cor: '#1b7f9e',
  opacidade: 0.5,
  x: 50,
  y: 40,
  raio: 60,
  orbita: 10,
  periodo: 12,
  fase: 0,
};

describe('centroDaMancha', () => {
  it('fecha a volta no fim do período', () => {
    expect(centroDaMancha(MANCHA, 0)).toEqual(centroDaMancha(MANCHA, MANCHA.periodo));
  });

  it('deriva: o centro muda com o tempo e fica onde deve quando a órbita é zero', () => {
    const inicio = centroDaMancha(MANCHA, 0);
    expect(centroDaMancha(MANCHA, 3)).not.toEqual(inicio);
    expect(centroDaMancha({...MANCHA, orbita: 0}, 7)).toEqual({x: MANCHA.x, y: MANCHA.y});
  });

  it('a fase desloca o ponto inicial', () => {
    expect(centroDaMancha(MANCHA, 0)).not.toEqual(centroDaMancha({...MANCHA, fase: 2.1}, 0));
  });
});

describe('gradientesDoFundo', () => {
  const paleta = paletaDe(NOMES_DE_FUNDO[0])!;

  it('empilha leitura, vinheta, manchas e por último o gradiente base', () => {
    const camadas = gradientesDoFundo(paleta, 0);
    expect(camadas).toHaveLength(3 + paleta.manchas.length);
    expect(camadas[0]).toContain('linear-gradient(180deg');
    expect(camadas[1]).toContain('radial-gradient(125% 95% at 50% 50%');
    expect(camadas.at(-1)).toBe(
      `linear-gradient(${paleta.angulo}deg, ${paleta.base[0]} 0%, ${paleta.base[1]} 100%)`,
    );
  });

  it('move as manchas com o tempo sem mexer nas camadas fixas', () => {
    const agora = gradientesDoFundo(paleta, 4);
    const depois = gradientesDoFundo(paleta, 19);
    expect(agora[0]).toBe(depois[0]);
    expect(agora[1]).toBe(depois[1]);
    expect(agora.slice(2, -1)).not.toEqual(depois.slice(2, -1));
  });

  it('usa o raio e o alfa da mancha, fechando a 62% para o gradiente ficar suave', () => {
    const camada = gradientesDoFundo(paleta, 0)[2];
    const mancha = paleta.manchas[0];
    expect(camada).toContain(`radial-gradient(${mancha.raio}% ${mancha.raio}% at`);
    expect(camada).toContain(hexParaRgba(mancha.cor, mancha.opacidade));
    expect(camada).toContain(`${hexParaRgba(mancha.cor, 0)} 62%`);
  });
});
