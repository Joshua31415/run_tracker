/** The tag input's Enter: which name is submitted. */

/** The highlighted suggestion if there is one; else the typed name, trimmed, in the spelling of
 * an existing tag that matches it ignoring case (so "promising" does not create a second tag
 * next to "Promising"); null for empty text. */
export function tagToSubmit(text: string, existing: string[], highlighted?: string): string | null {
  if (highlighted !== undefined) return highlighted;
  const name = text.trim();
  if (name === "") return null;
  return existing.find((t) => t.toLowerCase() === name.toLowerCase()) ?? name;
}
