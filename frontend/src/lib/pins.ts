/** Pinned curves and pinned config keys: a list in the settings that controls add to or remove
 * from. */

import { useMemo } from "react";
import type { SettingUpdate } from "../api/hooks";
import { setIncluded } from "./selection";
import { withFeedback, type ActionFeedback } from "./feedback";

export interface Pins {
  loaded: boolean; // false while the settings load or when they failed to
  failed: boolean; // the settings could not be loaded
  saving: boolean; // a change is being saved; the pin buttons wait for it
  items: string[];
  toggle: (item: string) => void;
}

interface SaveList {
  mutateAsync: (update: SettingUpdate) => Promise<unknown>;
  isPending: boolean;
}

/** The pins of one settings list. `toggle` pins an item shown unpinned, or unpins one shown pinned,
 * in the server's current list (see `useSetSetting`); it does nothing while a change is saved. A
 * failed change goes to `feedback`. */
export function usePins(items: string[] | undefined, failed: boolean, save: SaveList, feedback: ActionFeedback): Pins {
  const { mutateAsync, isPending: saving } = save;
  const { report, clear } = feedback; // stable, unlike the object around them
  return useMemo<Pins>(
    () => ({
      loaded: items !== undefined,
      failed,
      saving,
      items: items ?? [],
      toggle: (item) => {
        if (items === undefined || saving) return;
        const pin = !items.includes(item);
        withFeedback(mutateAsync((current) => setIncluded(current, item, pin)), { report, clear });
      },
    }),
    [items, failed, saving, mutateAsync, report, clear],
  );
}
