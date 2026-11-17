/** The chip a session resumed from an older change file shows: which follow-on rules it does not run (the server
 * replays that file at the level it was recorded with). None at the current level. */
const CHIPS: Record<number, { text: string; title: string }> = {
  0: {
    text: "old change file: follow-ons off",
    title:
      "This session was resumed from a change file written before linked associations followed their attributes: renaming, retyping or deleting a linked attribute leaves its association as it is, and renaming a class leaves the type text of the attributes it types as it is.",
  },
  1: {
    text: "old change file: rename follow-on off",
    title:
      "This session was resumed from a change file written before a class rename followed into the type text of the attributes it types: renaming a class leaves their type text as it is.",
  },
  2: {
    text: "old change file: operation types don't follow",
    title:
      "This session was resumed from a change file written before a class rename followed into operation return and parameter types: renaming a class updates the attributes it types, but leaves the operations' type text as it is.",
  },
};

export function FollowOnChip({ level }: { level: number }) {
  const chip = CHIPS[level];
  if (!chip) return null;
  return (
    <span className="chip" title={chip.title}>
      {chip.text}
    </span>
  );
}
