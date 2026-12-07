/**
 * Render programático — o caminho que o agente e o servidor usam.
 *
 *   node scripts/render.ts <project.json> [saida.mp4] [opções]
 *
 * Sobe o servidor de mídia em porta efêmera, empacota o Remotion, lê as
 * dimensões do próprio project.json (calculateMetadata) e exporta com os
 * ajustes do formato YouTube escolhido. Nada aqui depende do Studio aberto.
 */

import {bundle} from '@remotion/bundler';
import {renderMedia, renderStill, selectComposition} from '@remotion/renderer';
import {existsSync, readFileSync, mkdirSync} from 'node:fs';
import {isAbsolute, resolve, dirname} from 'node:path';
import process from 'node:process';
import type {ClipMindProject} from '../src/schema/project.ts';
import {projectDuration} from '../src/schema/project.ts';
import {FORMATS, fitsFormat} from '../src/formats/youtube.ts';
import {startMediaServer} from '../src/server/media-server.ts';

const RAIZ = resolve(import.meta.dirname, '..');

function usage(): never {
  console.log(`Uso: node scripts/render.ts <project.json> [saida.mp4] [opções]

Opções:
  --format <id>        shorts | youtube-1080 | youtube-1440 | youtube-4k (valida antes de gastar render)
  --preview <seg>      exporta só os primeiros N segundos
  --safe-zones         desenha o guia de zonas seguras
  --scale <n>          reescala o render (0.5 = metade)
  --frame <n>          exporta um frame único como PNG
  --crf <n>            sobrepõe o CRF do formato
  --force              renderiza mesmo com o formato fora do preset`);
  process.exit(2);
}

const valor = (nome: string): string | undefined => opcoes.get(nome);
const tem = (nome: string): boolean => opcoes.has(nome);

/** Opções que consomem o argumento seguinte — o resto é flag. */
const OPCOES_COM_VALOR = new Set(['format', 'preview', 'scale', 'frame', 'crf']);

const argv = process.argv.slice(2);
const posicionais: string[] = [];
const opcoes = new Map<string, string>();
for (let i = 0; i < argv.length; i++) {
  const parte = argv[i];
  if (parte.startsWith('--')) {
    const nome = parte.slice(2);
    if (OPCOES_COM_VALOR.has(nome)) {
      opcoes.set(nome, argv[i + 1] ?? '');
      i++;
    } else {
      opcoes.set(nome, 'true');
    }
  } else {
    posicionais.push(parte);
  }
}
const entrada = posicionais[0];
const saidaArg = posicionais[1];
if (!entrada || opcoes.has('help')) {
  usage();
}

const arquivoProjeto = isAbsolute(entrada) ? entrada : resolve(RAIZ, entrada);
if (!existsSync(arquivoProjeto)) {
  console.error(`Projeto não encontrado: ${arquivoProjeto}`);
  usage();
}

const projetoBruto = JSON.parse(readFileSync(arquivoProjeto, 'utf8')) as ClipMindProject;
const mediaBaseUrl = process.env.CLIPMIND_MEDIA_URL;

const servidor = mediaBaseUrl
  ? null
  : await startMediaServer({
      roots: [
        RAIZ,
        dirname(arquivoProjeto),
        ...(process.env.CLIPMIND_MEDIA_ROOTS ?? '')
          .split(';')
          .map((r) => r.trim())
          .filter(Boolean),
      ],
    });
const base = mediaBaseUrl ?? servidor!.url;

const preview = valor('preview');
const segundosPreview = preview ? Number.parseFloat(preview) : null;

const formatoId = valor('format') ?? 'shorts';
const formato = FORMATS[formatoId];
if (!formato) {
  console.error(`Formato desconhecido: ${formatoId}. Use: ${Object.keys(FORMATS).join(', ')}`);
  process.exit(2);
}

const duracao = projectDuration(projetoBruto);
const errosFormato = fitsFormat(
  formato,
  projetoBruto.settings.width,
  projetoBruto.settings.height,
  segundosPreview ?? duracao,
);
for (const erro of errosFormato) {
  console.error(`[formato ${formato.id}] ${erro}`);
}
if (errosFormato.length > 0 && !tem('force')) {
  process.exit(1);
}

const inputProps = {
  project: projetoBruto,
  mediaBaseUrl: base,
  showSafeZones: tem('safe-zones'),
  previewSeconds: segundosPreview,
};

console.log(
  `Projeto "${projetoBruto.name}" — ${projetoBruto.settings.width}x${projetoBruto.settings.height} @ ${projetoBruto.settings.fps}fps — ${duracao.toFixed(2)}s — formato ${formato.id}`,
);
console.log(`Mídia: ${base}`);

const serveUrl = await bundle({entryPoint: resolve(RAIZ, 'src/index.ts')});

const composicao = await selectComposition({
  serveUrl,
  id: 'Timeline',
  inputProps,
});

const crfArg = valor('crf');
const crf = crfArg ? Number.parseInt(crfArg, 10) : formato.video.crf;
const saida = resolve(
  RAIZ,
  saidaArg ??
    `output/${projetoBruto.name.replace(/[^\w\-]+/g, '-')}_${formato.id}${
      tem('frame') ? `_${valor('frame')}` : ''
    }.${tem('frame') ? 'png' : 'mp4'}`,
);
dirname(saida) && mkdirSync(dirname(saida), {recursive: true});
console.log(`Saída: ${saida} (extensão ${saida.split('.').pop()})`);

const inicio = Date.now();
const escala = Number.parseFloat(valor('scale') ?? '1');
const frameUnico = valor('frame');

if (frameUnico !== undefined) {
  // renderMedia recusa um .png com codec de vídeo+áudio; o still é a API certa
  // para um quadro só — ele não tem trilha de áudio para validar.
  const n = Number.parseInt(frameUnico, 10);
  if (!Number.isFinite(n) || n < 0 || n >= composicao.durationInFrames) {
    console.error(
      `Frame ${frameUnico} fora da composição (0..${composicao.durationInFrames - 1}).`,
    );
    process.exit(2);
  }
  await renderStill({
    composition: composicao,
    serveUrl,
    output: saida,
    inputProps,
    frame: n,
    imageFormat: 'png',
    scale: escala,
    overwrite: true,
  });
} else {
  await renderMedia({
    composition: composicao,
    serveUrl,
    codec: formato.video.codec,
    outputLocation: saida,
    inputProps,
    crf,
    x264Preset: formato.video.preset,
    pixelFormat: formato.video.pixelFormat,
    colorSpace: formato.video.colorSpace,
    imageFormat: 'jpeg',
    audioCodec: 'aac',
    audioBitrate: `${formato.audio.bitrateKbps}k`,
    sampleRate: formato.audio.sampleRate,
    encodingMaxRate: `${Math.round(formato.bitrateMbps.max * 1000)}k`,
    encodingBufferSize: `${Math.round(formato.bitrateMbps.max * 2000)}k`,
    scale: escala,
    overwrite: true,
    onProgress: ({progress}) => {
      const pct = Math.round(progress * 100);
      process.stdout.write(`\rRender: ${pct}%   `);
    },
  });
}
process.stdout.write('\n');
console.log(`OK em ${((Date.now() - inicio) / 1000).toFixed(1)}s → ${saida}`);
await servidor?.close();
process.exit(0);
