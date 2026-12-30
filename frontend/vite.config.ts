import { defineConfig } from "vite"
import react from "@vitejs/plugin-react"
import tailwindcss from "@tailwindcss/vite"
import path from "node:path"
import { readFileSync } from "node:fs"
import { resolvePublicRoute } from "./src/publicRoutes.ts"

export default defineConfig({
  base: "/static/",
  plugins: [
    react(),
    tailwindcss(),
    {
      name: "compact-admin-copy",
      apply: "build",
      enforce: "pre",
      load(id) {
        if (!id.endsWith("/src/admin/admin-copy.json?url&no-inline")) return
        const file = id.split("?")[0]
        this.addWatchFile(file)
        // Emit compact bytes before Vite hashes the separately fetched translation catalog.
        const ref = this.emitFile({
          type: "asset",
          name: path.basename(file),
          originalFileName: "src/admin/admin-copy.json",
          source: JSON.stringify(JSON.parse(readFileSync(file, "utf8"))),
        })
        return `export default import.meta.ROLLUP_FILE_URL_${ref}`
      },
    },
    {
      name: "public-content-dev",
      apply: "serve",
      transformIndexHtml(html, context) {
        const route = resolvePublicRoute(context.originalUrl?.split("?")[0] || context.path)
        if (!route) return html
        const pages = JSON.parse(
          readFileSync(path.resolve(import.meta.dirname, "../shared/public-pages.json"), "utf8"),
        )
        const payload = JSON.stringify({
          ...route,
          content: pages[route.page][route.language],
        }).replace(/</g, "\\u003c")
        return {
          html,
          tags: [
            {
              tag: "script",
              attrs: { id: "dc-public-page", type: "application/json" },
              children: payload,
              injectTo: "head",
            },
          ],
        }
      },
    },
  ],
  resolve: { alias: { "@": path.resolve(import.meta.dirname, "./src") } },
  build: {
    manifest: true,
    sourcemap: false,
    minify: true,
    // Reuse the same cached artwork across pages and dialogs instead of embedding copies in JS.
    assetsInlineLimit: 1024,
    assetsDir: "assets",
    emptyOutDir: true,
  },
})
