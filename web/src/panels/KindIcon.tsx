import type { CSSProperties } from "react";
import { type IconName, iconStyle } from "./icons";

/** The 16x16 kind badge of the tree, the properties header and the diagram list. */
export function KindIcon({ icon }: { icon: IconName }) {
  const s = iconStyle(icon);
  const vars = { "--ib": s.bg, "--if": s.fg, "--ibd": s.dbg, "--ifd": s.dfg } as CSSProperties;
  return (
    <span className={`ico ${icon}`} style={vars} title={s.label} role="img" aria-label={s.label}>
      {s.glyph}
    </span>
  );
}
