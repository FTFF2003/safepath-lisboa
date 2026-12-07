import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// The dev server proxies /api to the backend, so the backend can stay on 127.0.0.1
// even when a phone on the same network opens the app (npm run dev -- --host).
export default defineConfig({
  plugins: [react()],
  // maplibre-gl 6 loads its worker relative to its own module; pre-bundling moves the module
  // into .vite/deps and breaks that path ("Worker failed to load"), so keep it out of the optimizer.
  optimizeDeps: { exclude: ["maplibre-gl"] },
  server: {
    port: 5173,
    strictPort: true,
    proxy: {
      "/api": { target: "http://127.0.0.1:8000", changeOrigin: false },
    },
  },
});
