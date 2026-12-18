import { globSync, readFileSync, writeFileSync } from "node:fs";

// Only the prerendered HTML varies at startup. Hashed client bundles stay immutable.
const endpoint = process.env.NEXT_PUBLIC_API_URL;
if (endpoint) {
  const url = new URL(endpoint);
  if (!["http:", "https:"].includes(url.protocol) || url.username || url.password || url.search || url.hash) {
    throw new Error("NEXT_PUBLIC_API_URL must be an HTTP(S) URL without credentials, query or fragment.");
  }
  const value = url.href.replace(/\/+$/, "").replaceAll("&", "&amp;").replaceAll('"', "&quot;");
  const tag = `<meta name="workspace-api" content="${value}">`;
  for (const path of globSync(".next/server/app/**/*.html")) {
    const html = readFileSync(path, "utf8").replace(/<meta name="workspace-api"[^>]*>/g, "");
    writeFileSync(path, html.replace("<head>", () => "<head>" + tag));
  }
}
