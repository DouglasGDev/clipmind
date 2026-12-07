import {AbsoluteFill, useCurrentFrame, useVideoConfig} from 'remotion';
import {gradientesDoFundo, paletaDe} from '../templates/background';

/**
 * Camada visual sob as faixas.
 *
 * Um Short criado do zero (narração + títulos + legenda) não tem clipe de vídeo:
 * sem fundo, o resultado é texto sobre preto. A deriva é lenta de propósito — o
 * olho tem que ler a frase, não perseguir a mancha.
 */

interface Props {
  template: string | null | undefined;
}

export const BackgroundLayer = ({template}: Props) => {
  const paleta = paletaDe(template);
  const {fps} = useVideoConfig();
  const frame = useCurrentFrame();
  if (!paleta) {
    return null;
  }
  return (
    <AbsoluteFill
      style={{
        backgroundImage: gradientesDoFundo(paleta, frame / fps).join(', '),
      }}
    />
  );
};
