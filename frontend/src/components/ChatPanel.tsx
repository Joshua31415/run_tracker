import { useState, type KeyboardEvent, type PointerEvent } from "react";
import { useLocation } from "react-router-dom";
import {
  useAnswerApproval,
  useChat,
  useChats,
  useCloseChat,
  useCreateChat,
  useGroups,
  useSendChatMessage,
  useStopChat,
} from "../api/hooks";
import { errorText } from "../api/client";
import type { ApprovalDecision } from "../api/types";
import {
  chatContext,
  lookingAt,
  useCheckedRuns,
  type ContextInput,
} from "../lib/chatContext";
import {
  clampChatWidth,
  storedChatTab,
  storedChatWidth,
} from "../lib/chatPanelState";
import { ChatApproval } from "./ChatApproval";
import { ChatLog } from "./ChatLog";
import { ErrorLine } from "./ErrorLine";
import "./ChatPanel.css";

/** The side panel to talk to Claude: a tab per chat, the log, and the box for the next message.
 * A tool call outside the allow list stops with a card that the user answers. */
export function ChatPanel({ onClose }: { onClose: () => void }) {
  const chats = useChats(true).data?.chats ?? [];
  const [selected, setSelectedState] = useState(storedChatTab.get);
  // A stored id that is gone (closed in another tab) falls back to the first chat.
  const current = chats.find((c) => c.id === selected) ?? chats[0];
  const chat = useChat(current?.id ?? null).data;
  const create = useCreateChat();
  const close = useCloseChat();
  const send = useSendChatMessage();
  const stop = useStopChat();
  const answer = useAnswerApproval();
  const [width, setWidthState] = useState(storedChatWidth.get);
  const [draft, setDraft] = useState("");

  const location = useLocation();
  const checkedRunIds = useCheckedRuns();
  const groups = useGroups().data;
  const context: ContextInput = {
    pathname: location.pathname,
    search: location.search,
    checkedRunIds,
    groupNames: new Map((groups ?? []).map((g) => [g.id, g.name])),
  };
  const looking = lookingAt(context);

  const select = (id: string) => {
    storedChatTab.set(id);
    setSelectedState(id);
  };
  const closeChat = (id: string) => {
    // Show another chat first, so that the closed one is not fetched again (it would answer 404).
    if (id === current?.id) {
      const other = chats.find((c) => c.id !== id);
      if (other) select(other.id);
    }
    close.mutate(id);
  };
  const newChat = () =>
    create.mutate(undefined, { onSuccess: (c) => select(c.id) });

  const running = current?.status === "running";
  // The text stays in the box until the server took it (a refused message can be sent again).
  const submit = () => {
    const text = draft.trim();
    if (!current || running || send.isPending || text === "") return;
    send.mutate(
      { id: current.id, text, context: chatContext(context) },
      { onSuccess: () => setDraft("") },
    );
  };
  // The last failed send, stop, new chat or close.
  const failed = send.error ?? stop.error ?? create.error ?? close.error;
  const dismissFailed = () => {
    for (const m of [send, stop, create, close]) m.reset();
  };
  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      submit();
    }
  };
  const decide = (
    toolUseId: string,
    decision: ApprovalDecision,
    reason?: string,
  ) => {
    if (current) answer.mutate({ id: current.id, toolUseId, decision, reason });
  };

  // The drag edge on the left: the panel grows as the pointer moves left.
  const [drag, setDrag] = useState<{ x: number; width: number } | null>(null);
  const onDragMove = (e: PointerEvent) => {
    if (drag) setWidthState(clampChatWidth(drag.width + drag.x - e.clientX));
  };
  const onDragEnd = () => {
    if (drag) storedChatWidth.set(width);
    setDrag(null);
  };

  return (
    <aside className="chat-panel" style={{ width }} aria-label="Claude chat">
      <div
        className="chat-edge"
        role="separator"
        aria-orientation="vertical"
        onPointerDown={(e) => {
          e.currentTarget.setPointerCapture?.(e.pointerId);
          setDrag({ x: e.clientX, width });
        }}
        onPointerMove={onDragMove}
        onPointerUp={onDragEnd}
        onPointerCancel={onDragEnd}
      />
      <div className="chat-tabs" role="tablist">
        {chats.map((c) => (
          <div
            key={c.id}
            className={`chat-tab${c.id === current?.id ? " chat-tab--selected" : ""}`}
          >
            <button
              type="button"
              role="tab"
              aria-selected={c.id === current?.id}
              className="chat-tab-name"
              onClick={() => select(c.id)}
            >
              {c.title || `Chat ${c.id}`}
              {c.waiting ? (
                <span className="chat-tab-mark chat-tab-mark--waiting"> !</span>
              ) : (
                c.status === "running" && (
                  <span className="chat-dot" title="Working" />
                )
              )}
            </button>
            <button
              type="button"
              className="remove-button"
              aria-label="Close chat"
              title="Close chat"
              onClick={() => closeChat(c.id)}
            >
              ×
            </button>
          </div>
        ))}
        <button
          type="button"
          className="remove-button"
          aria-label="New chat"
          title="New chat"
          onClick={newChat}
        >
          +
        </button>
        <span className="spacer" />
        <button
          type="button"
          className="remove-button"
          aria-label="Hide chat"
          title="Hide chat"
          onClick={onClose}
        >
          ⨯
        </button>
      </div>
      {current === undefined ? (
        <p className="message">No chat yet. Press + to start one.</p>
      ) : (
        <ChatLog log={chat?.log ?? []}>
          {chat?.pending && (
            <ChatApproval
              key={chat.pending.tool_use_id}
              pending={chat.pending}
              answering={answer.isPending}
              error={answer.error ? errorText(answer.error) : null}
              onDismissError={() => answer.reset()}
              onAnswer={(decision, reason) =>
                decide(chat.pending?.tool_use_id ?? "", decision, reason)
              }
            />
          )}
        </ChatLog>
      )}
      <div className="chat-input">
        {looking !== "" && (
          <div className="chat-looking muted">Looking at: {looking}</div>
        )}
        <div className="chat-input-row">
          <textarea
            className="text-input chat-textarea"
            aria-label="Message"
            rows={2}
            value={draft}
            disabled={current === undefined || running || send.isPending}
            placeholder="Ask Claude…"
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={onKeyDown}
          />
          {running && current ? (
            <button
              type="button"
              className="button danger"
              onClick={() => stop.mutate(current.id)}
            >
              Stop
            </button>
          ) : (
            <button
              type="button"
              className="button primary"
              disabled={
                current === undefined || send.isPending || draft.trim() === ""
              }
              onClick={submit}
            >
              Send
            </button>
          )}
        </div>
        <ErrorLine
          error={failed ? errorText(failed) : null}
          onDismiss={dismissFailed}
        />
      </div>
    </aside>
  );
}
