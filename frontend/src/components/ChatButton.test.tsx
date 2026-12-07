// @vitest-environment happy-dom
import { screen, waitFor } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import type { ChatSummary } from "../api/types";
import { fakeApi } from "../test/fakeApi";
import { baseRoutes } from "../test/fixtures";
import { renderAt } from "../test/render";
import { ChatButton } from "./ChatButton";

const chat = (over: Partial<ChatSummary> = {}): ChatSummary => ({
  id: "c1",
  title: "",
  status: "idle",
  waiting: false,
  ...over,
});

function show(chatOn: boolean, chats: ChatSummary[]) {
  const base = baseRoutes();
  fakeApi({
    ...base,
    "/server/info": () => {
      const info = base["/server/info"]?.({} as never) as { features?: object };
      return { ...info, features: { ...info.features, chat: chatOn } };
    },
    "/chat": () => ({ chats }),
  });
  renderAt("/", { "/": <ChatButton open={false} onToggle={() => {}} /> });
}

describe("ChatButton", () => {
  test("is hidden when the chat is off", async () => {
    show(false, []);
    await new Promise((r) => setTimeout(r, 30));
    expect(screen.queryByRole("button")).toBeNull();
  });

  test("says Claude when idle", async () => {
    show(true, [chat()]);
    const button = await screen.findByRole("button", { name: "Claude" });
    expect(button.className).not.toContain("chat-button--");
  });

  test("shows a dot while a chat runs", async () => {
    show(true, [chat({ status: "running" })]);
    const button = await screen.findByRole("button", { name: "Claude" });
    await waitFor(() =>
      expect(button.className).toContain("chat-button--working"),
    );
  });

  test("asks for approval when a chat waits", async () => {
    show(true, [chat({ status: "running", waiting: true })]);
    const button = await screen.findByRole("button", {
      name: "Claude · approve?",
    });
    expect(button.className).toContain("chat-button--waiting");
  });
});
