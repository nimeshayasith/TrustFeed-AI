import { copyFile, mkdir } from "node:fs/promises";

const source = new URL("./node_modules/pdfjs-dist/", import.meta.url);
const destination = new URL("./dist/pdfjs-6.5.438/", import.meta.url);
await mkdir(destination, { recursive: true });
for (const [path, name] of [
  ["build/pdf.min.mjs", "pdf.min.mjs"],
  ["build/pdf.worker.min.mjs", "pdf.worker.min.mjs"],
  ["LICENSE", "LICENSE"],
]) {
  await copyFile(new URL(path, source), new URL(name, destination));
}
