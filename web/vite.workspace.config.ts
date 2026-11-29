import { fileURLToPath } from "node:url";
import { defineConfig } from "vite";

export default defineConfig({
  root: fileURLToPath(new URL("./workspace/", import.meta.url)),
  base: "/workspace/",
  publicDir: false,
  build: {
    outDir: fileURLToPath(new URL("./dist-workspace/", import.meta.url)),
    emptyOutDir: true,
  },
});
