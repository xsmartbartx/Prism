/** Chart images: the server-rendered SVG drawn onto a canvas as a PNG, to save or to paste. */
import { safeSvg } from "./components/ui";

/** Twice the on-screen size: sharp on high-density screens and when scaled up in slides. */
const SCALE = 2;

/** Opacity of marks a click selection leaves out (as `.picking .pick:not(.picked)` on screen). */
const DIMMED = "0.28";

/**
 * The chart as a PNG at twice its own (SVG) size, whatever size it is shown at. With `selected`,
 * the marks of other values are dimmed, as on the dashboard after a click.
 */
export async function svgToPng(markup: string, opts: { selected?: string[]; scale?: number } = {}): Promise<Blob> {
  const scale = opts.scale ?? SCALE;
  const node = safeSvg(markup);
  if (!node) throw new Error("This chart has no image yet");
  if (opts.selected?.length) {
    for (const mark of Array.from(node.querySelectorAll<SVGElement>(".pick"))) {
      if (!opts.selected.includes(mark.getAttribute("data-pick") ?? "")) mark.setAttribute("opacity", DIMMED);
    }
  }
  const view = node.viewBox?.baseVal;
  const w = Number.parseFloat(node.getAttribute("width") ?? "") || view?.width || 800;
  const h = Number.parseFloat(node.getAttribute("height") ?? "") || view?.height || 400;
  // Drawn as an image on its own, the SVG needs its namespace and an explicit size.
  node.setAttribute("xmlns", "http://www.w3.org/2000/svg");
  node.setAttribute("width", String(w));
  node.setAttribute("height", String(h));
  const url = URL.createObjectURL(new Blob([new XMLSerializer().serializeToString(node)], { type: "image/svg+xml;charset=utf-8" }));
  try {
    const img = new Image();
    await new Promise<void>((resolve, reject) => {
      img.onload = () => resolve();
      img.onerror = () => reject(new Error("Could not draw the chart"));
      img.src = url;
    });
    const canvas = document.createElement("canvas");
    canvas.width = Math.round(w * scale);
    canvas.height = Math.round(h * scale);
    const ctx = canvas.getContext("2d");
    if (!ctx) throw new Error("This browser cannot make images");
    ctx.scale(scale, scale);
    ctx.drawImage(img, 0, 0, w, h);
    return await new Promise<Blob>((resolve, reject) =>
      canvas.toBlob((b) => (b ? resolve(b) : reject(new Error("Could not make the image"))), "image/png"),
    );
  } finally {
    URL.revokeObjectURL(url);
  }
}

/** A file name from a chart's name: no path or reserved characters. */
export function imageName(title: string): string {
  // eslint-disable-next-line no-control-regex
  const base = title.trim().replace(/[\\/:*?"<>|\u0000-\u001f]+/g, "_").slice(0, 120);
  return `${base || "chart"}.png`;
}

export function saveBlob(blob: Blob, name: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}

/**
 * Put a chart image on the clipboard. The image is handed over as a promise, so the clipboard
 * write starts within the click itself, as Safari requires; it then resolves when drawn.
 */
export async function copyImage(png: Promise<Blob>): Promise<void> {
  if (!navigator.clipboard?.write || typeof ClipboardItem === "undefined") {
    throw new Error("This browser cannot copy images; download the PNG instead");
  }
  try {
    await navigator.clipboard.write([new ClipboardItem({ "image/png": png })]);
  } catch (e) {
    // The browser refuses when the page is not focused or clipboard access is denied.
    if (e instanceof DOMException && (e.name === "NotAllowedError" || e.name === "SecurityError")) {
      throw new Error("The browser did not allow copying; click the page and try again, or download the PNG");
    }
    throw e;
  }
}
