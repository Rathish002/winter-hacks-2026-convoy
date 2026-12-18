import path from "node:path";
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: {
      "@contracts": path.resolve(__dirname, "../shared/contracts"),
    },
  },
  server: {
    fs: {
      allow: [".."],
    },
  },
});
