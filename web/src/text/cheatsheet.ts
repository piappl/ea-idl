/** The notation cheat sheet under the plan panel: what each form of text means in the model. */
export const CHEAT_TITLE = "Notation – pydantic-style, but the names are the model's";

/** The rows for a model whose text profile has `kindWords` (`TextView.kind_words`); a model without them has no
 * kind row, since a class header there names bases only. */
export function cheatRows(kindWords: string[]): [text: string, meaning: string][] {
  const kind: [string, string][] =
    kindWords.length > 0
      ? [
          [
            `class X(${kindWords[0]}):`,
            `kind = ${kindWords.join(" · ")} (omit when inherited from the base)`,
          ],
        ]
      : [];
  return [
    ...kind,
    ["class X(Base):", "extends Base"],
    ["X = string", "typedef"],
    ["X = Annotated[string, Field(min_items=3)]", "typedef with tagged values"],
    ['"""…"""', "notes – of the package (top), class (after header) or attribute (line after it)"],
    ["a: T", "1"],
    ["a: T | None", "0..1"],
    ["a: list[T]", "0..*"],
    ["a: conlist(T, min_items=1, max_items=5)", "1..5"],
    ["a: T = 5", "initial value"],
    ["a: T = Field(k=v)", "tagged values on an attribute"],
    ['@stereotype("collapse")', "extra stereotypes"],
    ["@tags(k=v)", "tagged values on a class"],
    ["del X", "delete X from the model"],
  ];
}

export const CHEAT_FOOTER = "Classes missing from the text are left alone.";
