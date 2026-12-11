import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
const backend = process.env.MCPRED_API_ORIGIN || 'http://127.0.0.1:8000';
const proxy = {'/api': {target:backend, changeOrigin:false, rewrite: path => path.replace(/^\/api(?=\/|$)/,'')}};
export default defineConfig({plugins:[react()],define:{__API_DOCS__:JSON.stringify(new URL('/docs',backend).href)},server:{host:'127.0.0.1',port:5174,strictPort:true,proxy},preview:{host:'127.0.0.1',port:4174,strictPort:true,proxy}});
