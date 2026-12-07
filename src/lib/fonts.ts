import {useEffect, useMemo} from 'react';
import {continueRender, delayRender, staticFile} from 'remotion';

/**
 * Tipografia local, embutida no projeto.
 *
 * Os woff2 estão em public/fonts (subsets latin + latin-ext do Google Fonts,
 * licença OFL) em vez de apontar para o CDN: o render roda sem rede e dá o
 * mesmo quadro aqui ou no CI. É o oposto de depender de fonte do sistema, que
 * muda o resultado conforme a máquina.
 */

type Face = {
  family: string;
  weight: string;
  style: 'normal' | 'italic';
  files: string[];
};

const FACES: Face[] = [
  {family: 'Anton', weight: '400', style: 'normal', files: ['Anton-latin.woff2', 'Anton-latin-ext.woff2']},
  {
    family: 'Archivo Black',
    weight: '400',
    style: 'normal',
    files: ['ArchivoBlack-latin.woff2', 'ArchivoBlack-latin-ext.woff2'],
  },
  // Inter v20 é variável: um arquivo cobre 100 a 900.
  {family: 'Inter', weight: '100 900', style: 'normal', files: ['Inter-latin.woff2', 'Inter-latin-ext.woff2']},
];

let carga: Promise<void> | null = null;

const carregar = (): Promise<void> => {
  if (carga) {
    return carga;
  }
  carga = (async () => {
    if (typeof document === 'undefined') {
      return;
    }
    await Promise.all(
      FACES.flatMap((face) =>
        face.files.map(async (arquivo) => {
          const face2 = new FontFace(face.family, `url(${staticFile(`fonts/${arquivo}`)})`, {
            weight: face.weight,
            style: face.style,
          });
          await face2.load();
          document.fonts.add(face2);
        }),
      ),
    );
  })();
  return carga;
};

/** Trava o render até as faces estarem prontas — sem isso o primeiro frame sai errado. */
export const useFontsLoaded = (): void => {
  const handle = useMemo(() => delayRender('clipmind:fontes'), []);
  useEffect(() => {
    let vivo = true;
    carregar().then(
      () => vivo && continueRender(handle),
      () => vivo && continueRender(handle),
    );
    return () => {
      vivo = false;
    };
  }, [handle]);
};

/** Fonte de legenda/título queimado: pesada, sem serifa, legível em celular. */
export const CAPTION_FAMILY = "'Anton', 'Archivo Black', 'Arial Black', sans-serif";
export const DISPLAY_FAMILY = "'Archivo Black', 'Arial Black', sans-serif";
/** Fonte de UI e de texto corrido. */
export const TEXT_FAMILY = "'Inter', 'Segoe UI', system-ui, sans-serif";
