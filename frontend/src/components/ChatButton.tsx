import { useChats } from "../api/hooks";
import { useCapabilities } from "../api/useCapabilities";

/** The header button that opens and closes the chat panel; it shows when a chat runs or waits for
 * the user's decision. Nothing when the chat is off. */
export function ChatButton({
  open,
  onToggle,
}: {
  open: boolean;
  onToggle: () => void;
}) {
  const on = useCapabilities().features.chat;
  const chats = useChats(on).data?.chats ?? [];
  if (!on) return null;
  const waiting = chats.some((c) => c.waiting);
  const working = chats.some((c) => c.status === "running");
  const classes = ["button", "chat-button"];
  if (open) classes.push("chat-button--open");
  if (waiting) classes.push("chat-button--waiting");
  else if (working) classes.push("chat-button--working");
  return (
    <button
      type="button"
      className={classes.join(" ")}
      aria-pressed={open}
      onClick={onToggle}
    >
      {waiting ? "Claude · approve?" : "Claude"}
    </button>
  );
}
