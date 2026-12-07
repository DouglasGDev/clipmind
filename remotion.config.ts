import {Config} from '@remotion/cli/config';

Config.setVideoImageFormat('jpeg');
Config.setOverwriteOutput(true);
Config.setPublicDir('public');
Config.setEntryPoint('src/index.ts');

// O motor de mídia (engine/) entrega os arquivos por HTTP com suporte a Range;
// nada de vídeo é copiado para public/.
Config.setChromiumOpenGlRenderer('angle');
