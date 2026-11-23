import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { getAccessCode, postDecision, setAccessCode, summonIncident } from "../api/client";
import { AccessCodeField } from "./AccessCodeField";

beforeEach(() => {
  window.sessionStorage.clear();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("AccessCodeField", () => {
  it("keeps the code for the session and never shows it", () => {
    render(<AccessCodeField />);

    fireEvent.change(screen.getByLabelText("Access code"), {
      target: { value: "  correct-horse-battery  " },
    });
    fireEvent.click(screen.getByRole("button", { name: "Use for this session" }));

    expect(getAccessCode()).toBe("correct-horse-battery");
    expect(screen.getByText("Access code set for this session.")).toBeVisible();
    expect(screen.queryByDisplayValue(/correct-horse/)).toBeNull();
  });

  it("can forget the code", () => {
    setAccessCode("correct-horse-battery");
    render(<AccessCodeField />);

    fireEvent.click(screen.getByRole("button", { name: "Forget it" }));

    expect(getAccessCode()).toBeNull();
    expect(screen.getByLabelText("Access code")).toBeVisible();
  });

  it("ignores an empty code", () => {
    render(<AccessCodeField />);
    fireEvent.click(screen.getByRole("button", { name: "Use for this session" }));
    expect(getAccessCode()).toBeNull();
  });
});

describe("the access code on requests", () => {
  function captureFetch(): RequestInit[] {
    const calls: RequestInit[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn((_url: string, init: RequestInit) => {
        calls.push(init);
        return Promise.resolve(new Response(JSON.stringify({}), { status: 200 }));
      }),
    );
    return calls;
  }

  it("is sent with a decision and a manual investigation", async () => {
    setAccessCode("correct-horse-battery");
    const calls = captureFetch();

    await postDecision("inc-1", true, "Ada", "ok");
    await summonIncident("oom");

    for (const init of calls) {
      expect((init.headers as Record<string, string>)["X-Access-Code"]).toBe(
        "correct-horse-battery",
      );
    }
  });

  it("is not sent when none was entered", async () => {
    const calls = captureFetch();
    await summonIncident("oom");
    expect(calls).toHaveLength(1);
    expect((calls[0]?.headers as Record<string, string>)["X-Access-Code"]).toBeUndefined();
  });
});
