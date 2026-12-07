import { useState } from "react";
import type { Point } from "./ContextMenu";
import "./ImageView.css";

interface Props {
  src: string;
  caption?: string; // shown below the image, e.g. the file name
  /** A right-click on the image, with the mouse position; without it the browser's own menu shows. */
  onContextMenu?: (at: Point) => void;
}

/** An image as wide as its box, in its own proportions, with its caption below it like a
 * `VideoPlayer`'s. A click opens it at full size in a new browser tab. A file the browser cannot
 * show says so below it. With `onContextMenu`, a right-click on it calls that instead of the
 * browser's menu. */
export function ImageView({ src, caption, onContextMenu }: Props) {
  const [failedSrc, setFailedSrc] = useState<string | null>(null);
  const failed = failedSrc === src; // another file chosen: tried afresh
  return (
    <figure
      className="image-view"
      onContextMenu={
        onContextMenu &&
        ((e) => {
          e.preventDefault();
          onContextMenu({ x: e.clientX, y: e.clientY });
        })
      }
    >
      <a href={src} target="_blank" rel="noreferrer" title="Open at full size in a new tab">
        <img src={src} alt={caption ?? "image"} loading="lazy" onError={() => setFailedSrc(src)} />
      </a>
      {(caption !== undefined || failed) && (
        <figcaption>
          {caption !== undefined && (
            <span className="image-view-name" title={caption}>
              {caption}
            </span>
          )}
          {failed && <span className="image-view-error">cannot show this file</span>}
        </figcaption>
      )}
    </figure>
  );
}
