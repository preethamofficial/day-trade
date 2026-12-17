import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi, beforeEach } from "vitest";
import { AuthPage } from "../pages/AuthPage";

describe("AuthPage", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("submits login and calls onAuthed", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ user: { id: 1, email: "a@b.com", name: "Asha", created_at: "2026-01-01T00:00:00Z" }, csrf_token: "csrf-1" }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const onAuthed = vi.fn();
    render(<AuthPage onAuthed={onAuthed} theme="dark" onToggleTheme={() => {}} />);
    await userEvent.type(screen.getByPlaceholderText("you@example.com"), "a@b.com");
    await userEvent.type(screen.getByLabelText("Password"), "password1234");
    await userEvent.click(screen.getByRole("button", { name: /sign in/i }));
    await waitFor(() => expect(onAuthed).toHaveBeenCalled());
    expect(fetchMock).toHaveBeenCalled();
  });
});