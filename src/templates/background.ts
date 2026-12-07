/**
 * Templates de fundo do núcleo Remotion.
 *
 * As paletas vivem em `backgrounds.json` porque o motor Python precisa dos
 * mesmos nomes para validar o `project.json`: um arquivo só impede que as duas
 * pontas discorde. A geometria é função pura do tempo para dar para testar sem
 * abrir o navegador.
 */
import PALETAS_JSON from './backgrounds.json';

export type Mancha = {
  cor: string;
  opacidade: number;
  /** Centro inicial em % do quadro. */
  x: number;
  y: number;
  /** Raio em % da menor dimensão do quadro. */
  raio: number;
  /** Amplitude da deriva, em % do quadro. */
  orbita: number;
  /** Segundos para a mancha percorrer a órbita. */
  periodo: number;
  /** Deslocamento inicial em radianos. */
  fase: number;
};

export type Paleta = {
  label: string;
  /** Duas cores do gradiente base; o JSON é checado no teste. */
  base: string[];
  angulo: number;
  manchas: Mancha[];
  scrim: number;
  vinheta: number;
};

export const PALETAS = PALETAS_JSON as Record<string, Paleta>;

export type NomeFundo = keyof typeof PALETAS_JSON;

export const NOMES_DE_FUNDO = Object.keys(PALETAS_JSON) as NomeFundo[];

export const paletaDe = (nome: string | null | undefined): Paleta | null => {
  if (!nome) {
    return null;
  }
  return Object.prototype.hasOwnProperty.call(PALETAS, nome) ? PALETAS[nome] : null;
};

export const hexParaRgba = (hex: string, alpha: number): string => {
  const corpo = /^#?([\da-f]{3}|[\da-f]{6})$/i.exec(hex.trim())?.[1];
  if (!corpo) {
    throw new Error(`Cor inválida no template de fundo: ${JSON.stringify(hex)}`);
  }
  const cheio = corpo.length === 3 ? corpo.split('').map((c) => c + c).join('') : corpo;
  const inteiro = Number.parseInt(cheio, 16);
  const a = Math.max(0, Math.min(1, alpha));
  return `rgba(${(inteiro >> 16) & 255}, ${(inteiro >> 8) & 255}, ${inteiro & 255}, ${a})`;
};

/**
 * Deriva lenta: cada mancha descreve sua própria curva em torno do centro.
 *
 * O eixo Y dá duas voltas enquanto o X dá uma — um múltiplo inteiro é o que
 * faz a curva fechar em `periodo` segundos, como o campo promete. Com fator
 * fracionário a mancha nunca repete e o `fase` deixaria de ser o ângulo inicial.
 */
export const centroDaMancha = (mancha: Mancha, segundos: number): {x: number; y: number} => {
  const angulo = (segundos / mancha.periodo) * Math.PI * 2 + mancha.fase;
  return {
    x: mancha.x + Math.cos(angulo) * mancha.orbita,
    y: mancha.y + Math.sin(angulo * 2) * mancha.orbita * 0.7,
  };
};

/**
 * Camadas CSS de trás para frente, já com o gradiente de leitura por cima:
 * sem ele, uma mancha clara atrás de uma legenda branca some no celular.
 */
export const gradientesDoFundo = (paleta: Paleta, segundos: number): string[] => {
  const preto = (alpha: number) => hexParaRgba('#000000', alpha);
  const manchas = paleta.manchas.map((mancha) => {
    const {x, y} = centroDaMancha(mancha, segundos);
    return `radial-gradient(${mancha.raio}% ${mancha.raio}% at ${x.toFixed(3)}% ${y.toFixed(3)}%, ${hexParaRgba(mancha.cor, mancha.opacidade)} 0%, ${hexParaRgba(mancha.cor, 0)} 62%)`;
  });
  const scrim = `linear-gradient(180deg, ${preto(paleta.scrim)} 0%, ${preto(0)} 34%, ${preto(0)} 60%, ${preto(paleta.scrim)} 100%)`;
  const vinheta = `radial-gradient(125% 95% at 50% 50%, ${preto(0)} 42%, ${preto(paleta.vinheta)} 100%)`;
  const base = `linear-gradient(${paleta.angulo}deg, ${paleta.base[0]} 0%, ${paleta.base[1]} 100%)`;
  return [scrim, vinheta, ...manchas, base];
};
