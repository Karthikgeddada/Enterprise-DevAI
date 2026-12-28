import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// The built bundle lands in frontend/dist and is served two ways:
// - Vercel builds this project itself (framework: vite).
// - The committed dist/ is what Render + Docker serve same-origin at "/"
//   (the FastAPI app mounts frontend/dist), so a backend-only deploy needs
//   no node toolchain. CI verifies dist is fresh (npm run build && git diff).
export default defineConfig({
  plugins: [react()],
  build: { outDir: "dist", sourcemap: false },
  server: {
    port: 5173,
    // Local dev convenience: proxy API calls to the FastAPI backend.
    proxy: {
      "/runs": "http://localhost:8000",
      "/runss": "http://localhost:8000",
      "/models": "http://localhost:8000",
      "/stats": "http://localhost:8000",
      "/quota": "http://localhost:8000",
      "/generate": "http://localhost:8000",
      "/status": "http://localhost:8000",
      "/stream": "http://localhost:8000",
      "/files": "http://localhost:8000",
      "/download": "http://localhost:8000",
      "/preview": "http://localhost:8000",
      "/scorecard": "http://localhost:8000",
      "/export": "http://localhost:8000",
      "/api": "http://localhost:8000"
    }
  }
});
