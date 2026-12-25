// @ts-check
import { fileURLToPath } from 'node:url';
import { defineConfig } from 'astro/config';
import vue from '@astrojs/vue';
import tailwindcss from '@tailwindcss/vite';

const API_TARGET = process.env.LUNA_API_URL ?? 'http://127.0.0.1:8000';

export default defineConfig({
  compressHTML: true,
  integrations: [vue()],
  vite: {
    plugins: [tailwindcss()],
    resolve: {
      alias: {
        '@': fileURLToPath(new URL('./src', import.meta.url)),
      },
    },
    server: {
      proxy: {
        '/api': {
          target: API_TARGET,
          changeOrigin: false,
        },
      },
    },
  },
});
