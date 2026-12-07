/** What the chat panel keeps per browser: whether it is open and how wide (localStorage), and the
 * chat shown (sessionStorage, so another browser tab starts on its own). Storage can be missing or
 * blocked; then the values live for the page only. */

export const DEFAULT_CHAT_WIDTH = 420; // px
export const MIN_CHAT_WIDTH = 300; // px
const MAX_CHAT_SHARE = 0.6; // of the window

function read(storage: () => Storage, key: string): string | null {
  try {
    return storage().getItem(key);
  } catch {
    return null;
  }
}

function write(storage: () => Storage, key: string, value: string): void {
  try {
    storage().setItem(key, value);
  } catch {
    // blocked or full: not kept
  }
}

export const storedChatOpen = {
  get: () => read(() => localStorage, "tracker.chatOpen") === "1",
  set: (open: boolean) =>
    write(() => localStorage, "tracker.chatOpen", open ? "1" : "0"),
};

/** `width` from 300 px to 60 % of the window (300 px when the window is narrower than that). */
export function clampChatWidth(
  width: number,
  windowWidth = window.innerWidth,
): number {
  return Math.round(
    Math.max(MIN_CHAT_WIDTH, Math.min(windowWidth * MAX_CHAT_SHARE, width)),
  );
}

export const storedChatWidth = {
  get: (): number => {
    const stored = Number(read(() => localStorage, "tracker.chatWidth"));
    return Number.isFinite(stored) && stored > 0
      ? clampChatWidth(stored)
      : clampChatWidth(DEFAULT_CHAT_WIDTH);
  },
  set: (width: number) =>
    write(() => localStorage, "tracker.chatWidth", String(width)),
};

export const storedChatTab = {
  get: (): string | null => read(() => sessionStorage, "tracker.chatTab"),
  set: (id: string) => write(() => sessionStorage, "tracker.chatTab", id),
};
