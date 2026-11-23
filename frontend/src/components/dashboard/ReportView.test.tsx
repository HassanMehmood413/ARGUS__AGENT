import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ReportView } from "./ReportView";

const REPORT = [
  "# Incident Report",
  "",
  "**Incident ID:** inc-1  ",
  "**Target:** `memory-zombie` in `crypt`  ",
  "**Final status:** resolved  ",
  "",
  "## Root cause",
  "",
  "The container was killed for using more than its 64Mi limit.",
  "",
  "### Evidence",
  "",
  "- last termination reason: OOMKilled",
  "- 7 restarts",
  "",
  "## Decision",
  "",
  "Approved by Ada.",
].join("\n");

describe("the report", () => {
  it("is drawn as headings, paragraphs, lists, bold and code", () => {
    const { container } = render(<ReportView markdown={REPORT} />);

    // The first-level heading repeats the panel's title and is left out.
    expect(screen.queryByText("Incident Report")).toBeNull();
    expect(screen.getByRole("heading", { level: 3, name: "Root cause" })).toBeVisible();
    expect(screen.getByRole("heading", { level: 3, name: "Decision" })).toBeVisible();
    expect(screen.getByRole("heading", { level: 4, name: "Evidence" })).toBeVisible();
    expect(screen.getByText("Final status:").tagName).toBe("STRONG");
    expect(screen.getByText("memory-zombie").tagName).toBe("CODE");
    expect(screen.getAllByRole("listitem").map((item) => item.textContent)).toEqual([
      "last termination reason: OOMKilled",
      "7 restarts",
    ]);
    // The header's lines stay apart, as the Markdown line breaks say.
    expect(container.querySelectorAll("br")).toHaveLength(2);
    expect(container.textContent).not.toContain("**");
    expect(container.textContent).not.toContain("`");
  });

  it("keeps a nested item under its item, and writes no em dash", () => {
    render(
      <ReportView
        markdown={[
          "## Actions taken",
          "",
          "- `applied`: rolled back — the old image works",
          "  - container app image: busybox:2.0-cursed → busybox:1.36",
        ].join("\n")}
      />,
    );
    const [item, nested] = screen.getAllByRole("listitem");
    expect(item).toHaveTextContent("applied: rolled back, the old image works");
    expect(nested).toHaveTextContent("container app image: busybox:2.0-cursed → busybox:1.36");
    expect(nested).toHaveClass("list-[circle]");
    expect(item).not.toHaveClass("list-[circle]");
  });

  it("never takes HTML from the report", () => {
    const { container } = render(
      <ReportView markdown={'<img src=x onerror="alert(1)"> and **<b>bold</b>**'} />,
    );
    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("b")).toBeNull();
    expect(container.textContent).toContain('<img src=x onerror="alert(1)">');
  });
});
