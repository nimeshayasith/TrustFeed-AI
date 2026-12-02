import { getDocument, GlobalWorkerOptions } from "./dist/pdfjs-6.5.438/pdf.min.mjs";

GlobalWorkerOptions.workerSrc = new URL("./dist/pdfjs-6.5.438/pdf.worker.min.mjs", import.meta.url).href;

export class ResumePdfError extends Error {}

export async function extractResumeText(file) {
  if (!/\.pdf$/i.test(file.name) || file.size === 0 || file.size > 5 * 1024 * 1024) {
    throw new ResumePdfError("Choose a PDF up to 5 MB.");
  }
  const data = new Uint8Array(await file.arrayBuffer());
  const task = getDocument({ data, enableXfa: false, useWasm: false, useSystemFonts: false });
  let timer;
  try {
    return await Promise.race([
      readPages(task.promise),
      new Promise((_, reject) => {
        timer = setTimeout(() => reject(new ResumePdfError("The PDF took too long to read. Try a smaller PDF.")), 15000);
      }),
    ]);
  } finally {
    clearTimeout(timer);
    await task.destroy();
  }
}

async function readPages(documentPromise) {
  const pdf = await documentPromise;
  if (pdf.numPages > 10) throw new ResumePdfError("Choose a PDF with at most 10 pages.");
  const pages = [];
  for (let pageNumber = 1; pageNumber <= pdf.numPages; pageNumber++) {
    const page = await pdf.getPage(pageNumber);
    const content = await page.getTextContent();
    let text = "";
    for (const item of content.items) {
      if (typeof item.str !== "string") continue;
      if (text && !text.endsWith("\n") && item.str) text += " ";
      text += item.str + (item.hasEOL ? "\n" : "");
      if (text.length > 30000) throw new ResumePdfError("This PDF contains too much text. Try a shorter resume.");
    }
    pages.push(text.trim());
  }
  const result = pages.filter(Boolean).join("\n\n");
  if (!result) throw new ResumePdfError("No selectable text was found. Paste text from an OCR copy instead.");
  if (result.length > 30000) throw new ResumePdfError("This PDF contains too much text. Try a shorter resume.");
  return result;
}
