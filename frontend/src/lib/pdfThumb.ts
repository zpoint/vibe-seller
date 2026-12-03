/**
 * Draw a PDF's first page onto a canvas with pdf.js.
 *
 * Loaded only through a dynamic ``import()`` (TurnFilePreviews): pdf.js
 * and its worker are fetched the first time a PDF card shows, never with
 * the page. The PDF is parsed from bytes in pdf.js, not opened in the
 * browser's own viewer: a card is a thumbnail, and pdf.js runs none of
 * the document's scripts or forms (no XFA) — see the PR note on why
 * this is not an iframe of the file route.
 */
import { GlobalWorkerOptions, getDocument } from 'pdfjs-dist'
import workerUrl from 'pdfjs-dist/build/pdf.worker.min.mjs?url'

GlobalWorkerOptions.workerSrc = workerUrl

/** Render page 1 at *width* CSS px; resolves to the page count. */
export async function renderFirstPage(
  data: ArrayBuffer,
  canvas: HTMLCanvasElement,
  width: number,
): Promise<number> {
  const task = getDocument({ data: new Uint8Array(data), enableXfa: false })
  const doc = await task.promise
  try {
    const page = await doc.getPage(1)
    const base = page.getViewport({ scale: 1 })
    const ratio = window.devicePixelRatio || 1
    const viewport = page.getViewport({ scale: (width / base.width) * ratio })
    canvas.width = Math.floor(viewport.width)
    canvas.height = Math.floor(viewport.height)
    canvas.style.width = `${width}px`
    canvas.style.height = `${Math.floor(viewport.height / ratio)}px`
    await page.render({ canvas, viewport }).promise
    return doc.numPages
  } finally {
    void task.destroy()
  }
}
