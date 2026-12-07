/**
 * Servidor de mídia local com suporte a Range.
 *
 * O Chrome headless do Remotion carrega o bundle por http://127.0.0.1, e uma
 * página http não pode ler file:// — então a única forma de usar um vídeo de
 * vários gigabytes sem copiá-lo para public/ é servir os bytes por HTTP.
 * Range é obrigatório: sem ele o <video> não consegue seek, e o render de um
 * clipe com trim errado sai com o frame errado (ou trava).
 *
 * Segurança: só entrega arquivos dentro das raízes permitidas e só com
 * extensão de mídia. Caminho absoluto fora delas = 404, sem vazar existência.
 */

import {createReadStream, existsSync, statSync} from 'node:fs';
import {createServer, type IncomingMessage, type ServerResponse} from 'node:http';
import {isAbsolute, relative, resolve, sep} from 'node:path';
import type {AddressInfo} from 'node:net';

const TIPOS: Record<string, string> = {
  '.mp4': 'video/mp4',
  '.m4v': 'video/mp4',
  '.mov': 'video/quicktime',
  '.mkv': 'video/x-matroska',
  '.webm': 'video/webm',
  '.mp3': 'audio/mpeg',
  '.m4a': 'audio/mp4',
  '.aac': 'audio/aac',
  '.wav': 'audio/wav',
  '.ogg': 'audio/ogg',
  '.opus': 'audio/ogg',
  '.flac': 'audio/flac',
  '.srt': 'text/plain; charset=utf-8',
  '.vtt': 'text/vtt; charset=utf-8',
  '.ass': 'text/plain; charset=utf-8',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.webp': 'image/webp',
  '.gif': 'image/gif',
};

const dentroDe = (alvo: string, raiz: string): boolean => {
  const rel = relative(raiz, alvo);
  return rel === '' || (!rel.startsWith('..') && !isAbsolute(rel));
};

export interface MediaServerOptions {
  /** Raízes de onde o servidor pode ler arquivos. */
  roots: string[];
  port?: number;
  host?: string;
}

export interface MediaServer {
  url: string;
  port: number;
  close: () => Promise<void>;
}

export const mediaTypeOf = (caminho: string): string | null => {
  const ponto = caminho.lastIndexOf('.');
  if (ponto < 0) {
    return null;
  }
  return TIPOS[caminho.slice(ponto).toLowerCase()] ?? null;
};

const responder = (
  req: IncomingMessage,
  res: ServerResponse,
  raizes: string[],
): void => {
  const url = new URL(req.url ?? '/', 'http://127.0.0.1');
  const pedido = url.searchParams.get('path');
  if (!pedido) {
    res.writeHead(400, {'content-type': 'text/plain; charset=utf-8'});
    res.end('Falta o parâmetro path');
    return;
  }

  const tipo = mediaTypeOf(pedido);
  const candidatas = raizes
    .map((raiz) => (isAbsolute(pedido) ? resolve(pedido) : resolve(raiz, pedido)))
    .filter((candidata) => raizes.some((raiz) => dentroDe(candidata, raiz)));

  const arquivo = candidatas.find((candidata) => existsSync(candidata) && statSync(candidata).isFile());
  if (!tipo || !arquivo) {
    res.writeHead(404, {'content-type': 'text/plain; charset=utf-8'});
    res.end('Mídia não permitida');
    return;
  }

  const {size} = statSync(arquivo);
  const intervalo = req.headers.range;
  const cabecalhosBase = {
    'accept-ranges': 'bytes',
    'content-type': tipo,
    'cache-control': 'no-store',
    'access-control-allow-origin': '*',
  } as Record<string, string>;

  if (req.method === 'HEAD') {
    res.writeHead(200, {...cabecalhosBase, 'content-length': String(size)});
    res.end();
    return;
  }

  if (!intervalo) {
    res.writeHead(200, {...cabecalhosBase, 'content-length': String(size)});
    createReadStream(arquivo).pipe(res);
    return;
  }

  const bate = /^bytes=(\d*)-(\d*)$/.exec(intervalo.trim());
  if (!bate) {
    res.writeHead(416, {...cabecalhosBase, 'content-range': `bytes */${size}`});
    res.end();
    return;
  }
  const inicio = bate[1] ? Number.parseInt(bate[1], 10) : 0;
  let fim = bate[2] ? Number.parseInt(bate[2], 10) : size - 1;
  if (Number.isNaN(inicio) || inicio >= size) {
    res.writeHead(416, {...cabecalhosBase, 'content-range': `bytes */${size}`});
    res.end();
    return;
  }
  fim = Math.min(fim, size - 1);

  res.writeHead(206, {
    ...cabecalhosBase,
    'content-length': String(fim - inicio + 1),
    'content-range': `bytes ${inicio}-${fim}/${size}`,
  });
  createReadStream(arquivo, {start: inicio, end: fim}).pipe(res);
};

export const startMediaServer = async ({
  roots,
  port = 0,
  host = '127.0.0.1',
}: MediaServerOptions): Promise<MediaServer> => {
  const raizes = roots.map((r) => resolve(r));
  const servidor = createServer((req, res) => {
    try {
      responder(req, res, raizes);
    } catch {
      res.writeHead(500, {'content-type': 'text/plain; charset=utf-8'});
      res.end('Erro ao ler a mídia');
    }
  });

  await new Promise<void>((aceita) => servidor.listen(port, host, aceita));
  const endereco = servidor.address() as AddressInfo;

  return {
    port: endereco.port,
    url: `http://${host}:${endereco.port}/media`,
    close: () =>
      new Promise<void>((aceita, rejeita) =>
        servidor.close((erro) => (erro ? rejeita(erro) : aceita())),
      ),
  };
};

/** Usado como processo próprio por `npm run media`. */
if (process.argv[1] && resolve(process.argv[1]).endsWith(sep + 'media-server.ts')) {
  const raiz = process.argv[2] ?? resolve('.');
  const porta = Number.parseInt(process.env.CLIPMIND_MEDIA_PORT ?? '8017', 10);
  const extra = (process.env.CLIPMIND_MEDIA_ROOTS ?? '')
    .split(';')
    .map((p) => p.trim())
    .filter(Boolean);
  const servidor = await startMediaServer({roots: [raiz, ...extra], port: porta});
  console.log(`Mídia: ${servidor.url}?path=<caminho>  (raiz ${raiz}${sep}...)`);
}
