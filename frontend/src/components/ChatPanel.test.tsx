// @vitest-environment happy-dom
import { fireEvent, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, test, vi } from "vitest";
import type { ChatLogLine, ChatState, PendingApproval } from "../api/types";
import { fakeApi, HttpError, type Routes } from "../test/fakeApi";
import { baseRoutes } from "../test/fixtures";
import { renderAt } from "../test/render";
import { ChatPanel } from "./ChatPanel";

const chat = (over: Partial<ChatState> = {}): ChatState => ({
  id: "c1",
  title: "",
  status: "idle",
  waiting: false,
  log: [],
  pending: null,
  ...over,
});

const bash = (over: Partial<PendingApproval> = {}): PendingApproval => ({
  tool_use_id: "tu1",
  tool_name: "Bash",
  input: {
    command:
      "submit --sweep a \\\n  --long-argument-that-must-show-in-full",
    description: "Submit the sweep",
  },
  asked_at: 1,
  like: true,
  like_label:
    "submit of sweep a with exactly these options; only --run-name and --args may differ",
  ...over,
});

function show(state: ChatState, routes: Routes = {}, url = "/") {
  const { id, title, status, waiting } = state;
  const api = fakeApi({
    ...baseRoutes(),
    "/chat": () => ({ chats: [{ id, title, status, waiting }] }),
    [`/chat/${id}`]: () => state,
    "POST /chat/c1/message": () => state,
    "POST /chat/c1/approval": () => state,
    "POST /chat/c1/stop": () => state,
    "POST /chat": () => chat({ id: "c2" }),
    "DELETE /chat/c1": () => ({ chats: [] }),
    ...routes,
  });
  renderAt(url, { "*": <ChatPanel onClose={() => {}} /> });
  return api;
}

const line = (
  kind: ChatLogLine["kind"],
  text: string,
  context = "",
): ChatLogLine => ({ kind, text, context });
const sent = (api: ReturnType<typeof show>, path: string) =>
  api.requests.filter((r) => r.path === path && r.method !== "GET");

describe("ChatPanel", () => {
  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
  });

  test("renders the log kinds", async () => {
    show(
      chat({
        log: [
          line("prompt", "hello there", "Page: runs table"),
          line("text", "an **answer**"),
          line("tool", "ran tracker runs"),
          line("approval", "approved Bash"),
          line("error", "it broke"),
        ],
      }),
    );
    expect(await screen.findByText("hello there")).toBeTruthy();
    expect(screen.getByText("Page: runs table")).toBeTruthy();
    expect((await screen.findByText("answer")).tagName).toBe("STRONG");
    expect(screen.getByText("ran tracker runs")).toBeTruthy();
    expect(screen.getByText("approved Bash")).toBeTruthy();
    expect(screen.getByText("it broke").className).toContain(
      "chat-line--error",
    );
  });

  test("Enter sends the text with the context; Shift+Enter does not", async () => {
    const api = show(chat(), {}, "/run?id=grid/exp/run-1");
    const box = (await screen.findByRole("textbox")) as HTMLTextAreaElement;
    await waitFor(() => expect(box.disabled).toBe(false)); // until the chat is loaded
    await userEvent.type(box, "hi{Shift>}{Enter}{/Shift}there");
    expect(sent(api, "/chat/c1/message")).toHaveLength(0);
    await userEvent.type(box, "{Enter}");
    await waitFor(() => expect(sent(api, "/chat/c1/message")).toHaveLength(1));
    expect(sent(api, "/chat/c1/message")[0]?.body).toEqual({
      text: "hi\nthere",
      context: "Page: run\nOpen run: grid/exp/run-1",
    });
  });

  test("a sent message clears the box", async () => {
    show(chat());
    const box = (await screen.findByRole("textbox")) as HTMLTextAreaElement;
    await waitFor(() => expect(box.disabled).toBe(false));
    await userEvent.type(box, "hello{Enter}");
    await waitFor(() => expect(box.value).toBe(""));
  });

  test("a refused message shows the error and keeps the text", async () => {
    // Busy right after Stop: the server still finishes the stopped request.
    show(chat(), {
      "POST /chat/c1/message": () => {
        throw new HttpError(409, "Claude is still working on the last message");
      },
    });
    const box = (await screen.findByRole("textbox")) as HTMLTextAreaElement;
    await waitFor(() => expect(box.disabled).toBe(false));
    await userEvent.type(box, "hello{Enter}");
    expect((await screen.findByRole("alert")).textContent).toContain(
      "Claude is still working on the last message",
    );
    expect(box.value).toBe("hello");
    await userEvent.click(screen.getByRole("button", { name: "Dismiss" }));
    expect(screen.queryByRole("alert")).toBeNull();
    expect(box.value).toBe("hello");
  });

  test("failed stop, new chat and close show their errors", async () => {
    show(chat({ status: "running" }), {
      "POST /chat/c1/stop": () => {
        throw new HttpError(500, "could not stop");
      },
      "POST /chat": () => {
        throw new HttpError(500, "could not create");
      },
      "DELETE /chat/c1": () => {
        throw new HttpError(404, "no such chat");
      },
    });
    await userEvent.click(await screen.findByRole("button", { name: "Stop" }));
    expect((await screen.findByRole("alert")).textContent).toContain(
      "could not stop",
    );
    await userEvent.click(screen.getByRole("button", { name: "Dismiss" }));
    await userEvent.click(screen.getByRole("button", { name: "New chat" }));
    expect((await screen.findByRole("alert")).textContent).toContain(
      "could not create",
    );
    await userEvent.click(screen.getByRole("button", { name: "Dismiss" }));
    await userEvent.click(screen.getByRole("button", { name: "Close chat" }));
    expect((await screen.findByRole("alert")).textContent).toContain(
      "no such chat",
    );
  });

  test("shows the page being looked at", async () => {
    show(chat(), {}, "/run?id=grid/exp/run-1");
    expect(
      await screen.findByText("Looking at: run grid/exp/run-1"),
    ).toBeTruthy();
  });

  test("disables the input and shows Stop while running", async () => {
    const api = show(chat({ status: "running" }));
    const stop = await screen.findByRole("button", { name: "Stop" });
    expect((screen.getByRole("textbox") as HTMLTextAreaElement).disabled).toBe(
      true,
    );
    await userEvent.click(stop);
    await waitFor(() => expect(sent(api, "/chat/c1/stop")).toHaveLength(1));
  });

  test("the approval card shows the whole command; Approve answers", async () => {
    const api = show(
      chat({ status: "running", waiting: true, pending: bash() }),
    );
    expect(await screen.findByText("Approve?")).toBeTruthy();
    const pre = screen.getByText(/--long-argument-that-must-show-in-full/);
    expect(pre.tagName).toBe("PRE");
    expect(pre.textContent).toBe(
      "submit --sweep a \\\n  --long-argument-that-must-show-in-full",
    );
    expect(screen.getByText("Submit the sweep")).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Approve" }));
    await waitFor(() => expect(sent(api, "/chat/c1/approval")).toHaveLength(1));
    expect(sent(api, "/chat/c1/approval")[0]?.body).toEqual({
      tool_use_id: "tu1",
      decision: "approve",
      reason: "",
    });
  });

  test("the answer buttons are disabled while it is in flight", async () => {
    let release = () => {};
    const gate = new Promise<void>((r) => (release = r));
    const api = show(
      chat({ status: "running", waiting: true, pending: bash() }),
      {
        "POST /chat/c1/approval": async () => {
          await gate;
          return chat();
        },
      },
    );
    await userEvent.click(
      await screen.findByRole("button", { name: "Approve" }),
    );
    await waitFor(() =>
      expect(
        (screen.getByRole("button", { name: "Approve" }) as HTMLButtonElement)
          .disabled,
      ).toBe(true),
    );
    for (const name of ["Approve all like this", "Deny"]) {
      expect(
        (screen.getByRole("button", { name }) as HTMLButtonElement).disabled,
      ).toBe(true);
    }
    await userEvent.click(screen.getByRole("button", { name: "Approve" }));
    expect(sent(api, "/chat/c1/approval")).toHaveLength(1);
    release();
    await waitFor(() =>
      expect(
        (screen.getByRole("button", { name: "Approve" }) as HTMLButtonElement)
          .disabled,
      ).toBe(false),
    );
  });

  test("a failed answer shows the server's message and re-enables the buttons", async () => {
    show(chat({ status: "running", waiting: true, pending: bash() }), {
      "POST /chat/c1/approval": () => {
        throw new HttpError(409, "no tool call is pending");
      },
    });
    await userEvent.click(
      await screen.findByRole("button", { name: "Approve" }),
    );
    expect((await screen.findByRole("alert")).textContent).toContain(
      "no tool call is pending",
    );
    expect(
      (screen.getByRole("button", { name: "Approve" }) as HTMLButtonElement)
        .disabled,
    ).toBe(false);
    expect(
      (screen.getByRole("button", { name: "Deny" }) as HTMLButtonElement)
        .disabled,
    ).toBe(false);
  });

  test("Approve all like this only when the server offers it", async () => {
    const api = show(
      chat({ status: "running", waiting: true, pending: bash() }),
    );
    await userEvent.click(
      await screen.findByRole("button", { name: "Approve all like this" }),
    );
    await waitFor(() =>
      expect(sent(api, "/chat/c1/approval")[0]?.body).toMatchObject({
        decision: "approve_all",
      }),
    );
  });

  test("the card says what Approve all like this covers", async () => {
    show(chat({ status: "running", waiting: true, pending: bash() }));
    await screen.findByRole("button", { name: "Approve all like this" });
    expect(
      screen.getByText(
        "Covers: submit of sweep a with exactly these options; only --run-name and --args may differ",
      ),
    ).toBeTruthy();
  });

  test("no Approve all like this when like is false", async () => {
    show(
      chat({
        status: "running",
        waiting: true,
        pending: bash({ like: false, like_label: "" }),
      }),
    );
    await screen.findByRole("button", { name: "Approve" });
    expect(
      screen.queryByRole("button", { name: "Approve all like this" }),
    ).toBeNull();
    expect(screen.queryByText(/^Covers:/)).toBeNull();
  });

  test("Deny asks for a reason", async () => {
    const api = show(
      chat({ status: "running", waiting: true, pending: bash() }),
    );
    await userEvent.click(await screen.findByRole("button", { name: "Deny" }));
    await userEvent.type(
      screen.getByRole("textbox", { name: "Reason" }),
      "too many",
    );
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(sent(api, "/chat/c1/approval")).toHaveLength(1));
    expect(sent(api, "/chat/c1/approval")[0]?.body).toEqual({
      tool_use_id: "tu1",
      decision: "deny",
      reason: "too many",
    });
  });

  test("Edit and Write and other tools show what they do", async () => {
    show(
      chat({
        status: "running",
        waiting: true,
        pending: bash({
          tool_name: "Edit",
          input: {
            file_path: "/a/b.py",
            old_string: "x = 1",
            new_string: "x = 2",
          },
        }),
      }),
    );
    expect(await screen.findByText("/a/b.py")).toBeTruthy();
    expect(screen.getByText("x = 1").tagName).toBe("PRE");
    expect(screen.getByText("x = 2").tagName).toBe("PRE");
  });

  test("an Edit of every occurrence says so", async () => {
    show(
      chat({
        status: "running",
        waiting: true,
        pending: bash({
          tool_name: "Edit",
          input: {
            file_path: "/a/b.py",
            old_string: "x = 1",
            new_string: "x = 2",
            replace_all: true,
          },
        }),
      }),
    );
    expect(await screen.findByText("Replaces every occurrence")).toBeTruthy();
  });

  test("an Edit of one occurrence does not say every", async () => {
    show(
      chat({
        status: "running",
        waiting: true,
        pending: bash({
          tool_name: "Edit",
          input: { file_path: "/a/b.py", old_string: "a", new_string: "b" },
        }),
      }),
    );
    await screen.findByText("/a/b.py");
    expect(screen.queryByText(/every occurrence/i)).toBeNull();
  });

  test("Write can show all its lines", async () => {
    const content = Array.from({ length: 30 }, (_, i) => `row${i}`).join("\n");
    show(
      chat({
        status: "running",
        waiting: true,
        pending: bash({
          tool_name: "Write",
          input: { file_path: "/a/c.txt", content },
        }),
      }),
    );
    const pre = await screen.findByText(/row0/);
    expect(pre.textContent).not.toContain("row20");
    await userEvent.click(
      screen.getByRole("button", { name: "Show all 30 lines" }),
    );
    expect(screen.getByText(/row0/).textContent).toBe(content);
    await userEvent.click(
      screen.getByRole("button", { name: "Show the first 20 lines" }),
    );
    expect(screen.getByText(/row0/).textContent).not.toContain("row20");
  });

  test("a short Write has no toggle", async () => {
    show(
      chat({
        status: "running",
        waiting: true,
        pending: bash({
          tool_name: "Write",
          input: { file_path: "/a/c.txt", content: "one\ntwo" },
        }),
      }),
    );
    await screen.findByText(/one/);
    expect(screen.queryByRole("button", { name: /Show all/ })).toBeNull();
  });

  test("Write shows the first 20 lines", async () => {
    const content = Array.from({ length: 30 }, (_, i) => `row${i}`).join("\n");
    show(
      chat({
        status: "running",
        waiting: true,
        pending: bash({
          tool_name: "Write",
          input: { file_path: "/a/c.txt", content },
        }),
      }),
    );
    const pre = await screen.findByText(/row0/);
    expect(pre.textContent).toContain("row19");
    expect(pre.textContent).not.toContain("row20");
  });

  test("another tool shows its name and input as JSON", async () => {
    show(
      chat({
        status: "running",
        waiting: true,
        pending: bash({ tool_name: "Foo", input: { a: 1 } }),
      }),
    );
    expect(await screen.findByText("Foo")).toBeTruthy();
    expect(
      screen.getByText(
        (_, el) =>
          el?.tagName === "PRE" &&
          el.textContent === JSON.stringify({ a: 1 }, null, 2),
      ),
    ).toBeTruthy();
  });

  test("an internal link navigates; an external one opens elsewhere", async () => {
    show(
      chat({
        log: [
          line("text", "[run](/run?id=x) and [site](https://example.com/)"),
        ],
      }),
    );
    const external = await screen.findByRole("link", { name: "site" });
    expect(external.getAttribute("target")).toBe("_blank");
    expect(external.getAttribute("rel")).toBe("noreferrer");
    await userEvent.click(screen.getByRole("link", { name: "run" }));
    expect(screen.getByTestId("location").textContent).toBe("/run?id=x");
  });

  test("+ creates a chat and × closes one", async () => {
    const api = show(chat({ title: "Sweeps" }));
    await screen.findByRole("tab", { name: /Sweeps/ });
    await userEvent.click(screen.getByRole("button", { name: "New chat" }));
    await waitFor(() => expect(sent(api, "/chat")).toHaveLength(1));
    await userEvent.click(screen.getByRole("button", { name: "Close chat" }));
    await waitFor(() => expect(sent(api, "/chat/c1")).toHaveLength(1));
  });

  test("a stored tab that no longer exists falls back to the first chat", async () => {
    sessionStorage.setItem("tracker.chatTab", "gone");
    show(chat({ title: "Mine" }));
    const tab = await screen.findByRole("tab", { name: /Mine/ });
    expect(tab.getAttribute("aria-selected")).toBe("true");
  });

  test("the drag edge sets the width and keeps it", async () => {
    vi.stubGlobal("innerWidth", 1600);
    show(chat());
    await screen.findByRole("tab");
    const edge = screen.getByRole("separator");
    edge.setPointerCapture = () => {};
    const panel = edge.parentElement as HTMLElement;
    expect(panel.style.width).toBe("420px");
    fireEvent.pointerDown(edge, { clientX: 1000, pointerId: 1 });
    fireEvent.pointerMove(edge, { clientX: 900, pointerId: 1 });
    fireEvent.pointerUp(edge, { clientX: 900, pointerId: 1 });
    expect(panel.style.width).toBe("520px");
    expect(localStorage.getItem("tracker.chatWidth")).toBe("520");
  });
});
