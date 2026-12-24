import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import path from 'path';

// Free-RPA Next（Tauri 版）工作台的独立前端构建：输出到 dist-tauri，由 src-tauri 嵌入 WebView2。
export default defineConfig({
  root: path.resolve(__dirname, 'src-tauri-ui'),
  base: './',
  plugins: [react()],
  resolve: {
    alias: { '@': path.resolve(__dirname, 'src') },
  },
  server: {
    port: 5180,
    strictPort: true,
    fs: { allow: [path.resolve(__dirname)] },
  },
  build: {
    outDir: path.resolve(__dirname, 'dist-tauri'),
    emptyOutDir: true,
    target: 'es2020',
  },
});
