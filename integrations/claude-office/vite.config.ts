import {defineConfig} from 'vite';
import react from '@vitejs/plugin-react';
export default defineConfig({plugins:[react()],base:'/office/',build:{outDir:'../../corridor_lifeline/dashboard_assets/office',emptyOutDir:true,sourcemap:false}});
