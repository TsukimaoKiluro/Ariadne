import { defineConfig } from "vite";
import { existsSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

// 数据端真实端口从 .port.json 读（它是启动时写下的），不写死
function yushangApiTarget() {
  const here = dirname(fileURLToPath(import.meta.url));
  const portFile = join(here, ".port.json");
  try {
    if (existsSync(portFile)) {
      const saved = JSON.parse(readFileSync(portFile, "utf8"));
      if (saved && saved.port) return `http://127.0.0.1:${saved.port}`;
    }
  } catch (err) { /* 读不到就用下面的兜底 */ }
  return process.env.ARI_API || "http://127.0.0.1:8792";
}

// 面板数据来自本地 Node 服务（server/index.mjs，默认 8792），dev 期间用代理绕开跨域。
export default defineConfig({
  server: {
    host: "127.0.0.1",
    port: 5173,
    strictPort: true,
    proxy: {
      "/api": yushangApiTarget(),
      "/health": yushangApiTarget(),
    },
  },
  build: { outDir: "dist", emptyOutDir: true },
});
