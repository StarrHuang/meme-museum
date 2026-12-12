import { defineConfig } from 'vite';
import { resolve } from 'node:path';

export default defineConfig({
  build: {
    lib: { entry: resolve(import.meta.dirname, 'src/main.js'), name: 'MuseumDimension', formats: ['iife'], fileName: () => 'dimension-viewer.js' },
    outDir: resolve(import.meta.dirname, '../museum/static'),
    emptyOutDir: false,
    copyPublicDir: false,
    minify: 'oxc'
  }
});
