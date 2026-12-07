/** The browser tab's title: the page's own part, then the app's name. */

import { useEffect } from "react";

const APP_NAME = "Experiments";

/** `title · Experiments`; the runs table (`title` empty) is `Experiments`. */
export function pageTitle(title: string): string {
  return title === "" ? APP_NAME : `${title} · ${APP_NAME}`;
}

/** Sets the tab's title to `pageTitle(title)` while the calling page is shown; back to the app's
 * name when it leaves. */
export function usePageTitle(title: string) {
  useEffect(() => {
    document.title = pageTitle(title);
  }, [title]);
  useEffect(
    () => () => {
      document.title = APP_NAME;
    },
    [],
  );
}
