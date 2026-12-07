// Patches `StyleModule.mount` to mount CodeMirror styles into a constructible
// `CSSStyleSheet` via `adoptedStyleSheets` instead of inline `<style>` tags,
// which the gateway's `default-src 'self'` CSP blocks. Adopted sheets come
// after page stylesheets in the cascade, so editor styling uses `EditorView.theme`.

import { StyleModule } from "style-mod";

let installed = false;

export function installStyleSheetMount(): void {
  if (installed) return;
  installed = true;
  if (
    typeof Document === "undefined" ||
    !("adoptedStyleSheets" in Document.prototype) ||
    typeof CSSStyleSheet === "undefined" ||
    !("replaceSync" in CSSStyleSheet.prototype)
  ) {
    return; // Fall back to style-mod's default <style> element.
  }
  const original = StyleModule.mount.bind(StyleModule);
  const sets = new WeakMap<Document, { sheet: CSSStyleSheet; modules: StyleModule[] }>();

  StyleModule.mount = (root, mounted, options) => {
    if (!(root instanceof Document)) {
      original(root, mounted, options);
      return;
    }
    let set = sets.get(root);
    if (!set) {
      set = { sheet: new CSSStyleSheet(), modules: [] };
      sets.set(root, set);
    }
    const { modules } = set;
    let changed = false;
    let j = 0; // Match style-mod's StyleSet.mount ordering: keep order unless moved later.
    for (const mod of Array.isArray(mounted) ? mounted : [mounted]) {
      let index = modules.indexOf(mod);
      if (index > -1 && index < j) {
        modules.splice(index, 1);
        changed = true;
        j--;
        index = -1;
      }
      if (index === -1) {
        modules.splice(j++, 0, mod);
        changed = true;
      } else {
        j = index + 1;
      }
    }
    if (changed) set.sheet.replaceSync(modules.map((mod) => mod.getRules()).join("\n"));
    if (!root.adoptedStyleSheets.includes(set.sheet)) {
      root.adoptedStyleSheets = [set.sheet, ...root.adoptedStyleSheets];
    }
  };
}
