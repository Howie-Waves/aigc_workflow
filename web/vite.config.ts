import react from "@vitejs/plugin-react";
import { defineConfig, loadEnv } from "vite";

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, ".", "");
  // 网页只认 /api。它在哪台机器上，只在这里和 .env 里写
  const proxy = { "/api": env.API_TARGET || "http://127.0.0.1:8000" };
  return { plugins: [react()], server: { host: "127.0.0.1", port: 5173, proxy }, preview: { host: "127.0.0.1", port: 5173, proxy } };
});
