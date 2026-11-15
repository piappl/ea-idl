export type Link = "linked" | "unlinked" | "primitive" | "unknown" | null | undefined;

/** ● linked, ○ unlinked, blank for primitive or no link (enum literal). */
export function LinkMarker({ link }: { link: Link }) {
  if (link === "linked")
    return (
      <span className="marker linked" title="linked">
        ●
      </span>
    );
  if (link === "unlinked")
    return (
      <span className="marker unlinked" title="unlinked">
        ○
      </span>
    );
  return <span className="marker" />;
}
