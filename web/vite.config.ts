import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// Built into src/eaedit/ui/static (see the build script); relative asset URLs
// keep the bundle independent of where FastAPI mounts it.
export default defineConfig({
  base: "./",
  plugins: [react()],
  server: {
    proxy: { "/api": "http://127.0.0.1:8765" },
  },
  build: { emptyOutDir: false },
});
