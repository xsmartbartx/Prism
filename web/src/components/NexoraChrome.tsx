import type { HTMLAttributes } from "react";

/*
 * The NEXORA top bar and footer, shared with onenexora.com. index.html loads public/nexora-chrome/,
 * a copy of the vendored chrome that the NEXORA repository builds (npm run vendor -w @nexora/chrome;
 * see its README). Do not edit those files; copy a new build over them.
 *
 * Its theme script, and the switch in the bar, set data-nx-theme on <html> from the shared nx-theme
 * cookie, else the device. Prism has no theme setting of its own: styles.css and useApp().theme
 * follow that attribute.
 */

type ChromeElementProps = HTMLAttributes<HTMLElement> &
  Record<`${string}-${string}` | "product" | "sections", string | undefined>;

declare module "react" {
  // eslint-disable-next-line @typescript-eslint/no-namespace
  namespace JSX {
    interface IntrinsicElements {
      "nexora-bar": Partial<ChromeElementProps>;
      "nexora-footer": Partial<ChromeElementProps>;
    }
  }
}

/** The NEXORA bar with Prism's own nav under it: the pages before sign-in. */
export function ProductBar() {
  return <nexora-bar product="Prism" product-href="/" sections="[]" theme-fallback="system" />;
}

/** The NEXORA bar alone, above the signed-in pages, which have their own nav. */
export function GlobalBar() {
  return <nexora-bar theme-fallback="system" />;
}

export function NexoraFooter() {
  return <nexora-footer theme-fallback="system" />;
}
