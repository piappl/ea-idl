/** The notation cheat sheet under the plan panel: what each form of text means in the model. */
export const CHEAT_TITLE = "Notation – pydantic-style, but the names are the model's";

export const CHEAT_ROWS: [text: string, meaning: string][] = [
  ["class X(Struct):", "kind = Struct · Union · Enum · Map (omit when inherited from the base)"],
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

export const CHEAT_FOOTER = "Classes missing from the text are left alone.";
