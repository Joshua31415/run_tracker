/** A note rendered from Markdown, with math. Its own module, loaded on the first preview (see
 * `NoteEditor`): with KaTeX it is a large part of the app's code. */

import "katex/dist/katex.min.css";
import type { ComponentProps } from "react";
import Markdown from "react-markdown";
import { Link } from "react-router-dom";
import rehypeKatex from "rehype-katex";
import remarkMath from "remark-math";

/** A link in a rendered note: one into the app (`/run?id=…`) opens in place, others in a new tab. */
function NoteLink({ href, children }: ComponentProps<"a">) {
  if (href?.startsWith("/") && !href.startsWith("//")) return <Link to={href}>{children}</Link>;
  return (
    <a href={href} target="_blank" rel="noreferrer">
      {children}
    </a>
  );
}

const COMPONENTS = { a: NoteLink };
const REMARK_PLUGINS = [remarkMath];
// A formula KaTeX cannot parse shows in red with the error as its tooltip; the rest still renders.
const REHYPE_PLUGINS: ComponentProps<typeof Markdown>["rehypePlugins"] = [
  [rehypeKatex, { throwOnError: false, strict: "ignore" }],
];

/** `$…$` is inline math, `$$…$$` (on lines of their own, or inline) block math; `\$` is a dollar sign. */
export default function NoteMarkdown({ text }: { text: string }) {
  return (
    <Markdown components={COMPONENTS} remarkPlugins={REMARK_PLUGINS} rehypePlugins={REHYPE_PLUGINS}>
      {text}
    </Markdown>
  );
}
