import type { ReactNode } from "react";

import { withoutDashes } from "../../lib/format";

/**
 * The incident report, which the backend writes in Markdown, drawn as text:
 * headings, paragraphs, lists (one level of nesting), bold and code. Nothing
 * else of Markdown is needed, and no HTML is ever taken from it: React writes
 * every word as text.
 */

interface Item {
  text: string;
  nested: boolean;
}

function inline(text: string, key: string): ReactNode[] {
  return text
    .split(/(\*\*[^*]+\*\*|`[^`]+`)/g)
    .filter((part) => part !== "")
    .map((part, index) => {
      if (part.length > 4 && part.startsWith("**") && part.endsWith("**")) {
        return (
          <strong key={`${key}-${index}`} className="font-semibold text-foreground">
            {part.slice(2, -2)}
          </strong>
        );
      }
      if (part.length > 2 && part.startsWith("`") && part.endsWith("`")) {
        return (
          <code key={`${key}-${index}`} className="rounded bg-muted px-1 py-0.5 font-mono text-[0.9em]">
            {part.slice(1, -1)}
          </code>
        );
      }
      return part;
    });
}

const HEADING = /^(#{1,3})\s+(.*)$/;
const ITEM = /^(\s*)[-*]\s+(.*)$/;

export function ReportView({ markdown }: { markdown: string }) {
  const blocks: ReactNode[] = [];
  let paragraph: string[] = [];
  let items: Item[] = [];

  const flushParagraph = () => {
    if (paragraph.length > 0) {
      const key = `p${blocks.length}`;
      blocks.push(
        <p key={key}>
          {paragraph.flatMap((line, index) =>
            index === 0
              ? inline(line, `${key}-${index}`)
              : [<br key={`${key}-br${index}`} />, ...inline(line, `${key}-${index}`)],
          )}
        </p>,
      );
      paragraph = [];
    }
  };
  const flushItems = () => {
    if (items.length > 0) {
      const key = `l${blocks.length}`;
      blocks.push(
        <ul key={key} className="flex list-disc flex-col gap-1 pl-5">
          {items.map((item, index) => (
            <li key={`${key}-${index}`} className={item.nested ? "ml-5 list-[circle]" : undefined}>
              {inline(item.text, `${key}-${index}`)}
            </li>
          ))}
        </ul>,
      );
      items = [];
    }
  };

  for (const raw of withoutDashes(markdown).split("\n")) {
    const line = raw.trimEnd();
    const heading = HEADING.exec(line);
    if (heading) {
      flushParagraph();
      flushItems();
      const level = (heading[1] ?? "").length;
      const text = heading[2] ?? "";
      const key = `h${blocks.length}`;
      // A first-level heading is left out: the panel has its own title.
      if (level === 2) {
        blocks.push(
          <h3 key={key} className="pt-2 text-sm font-semibold text-foreground">
            {inline(text, key)}
          </h3>,
        );
      } else if (level === 3) {
        blocks.push(
          <h4 key={key} className="text-xs font-medium tracking-wider text-faint uppercase">
            {inline(text, key)}
          </h4>,
        );
      }
      continue;
    }
    const item = ITEM.exec(line);
    if (item) {
      flushParagraph();
      items.push({ text: item[2] ?? "", nested: (item[1] ?? "").length >= 2 });
      continue;
    }
    if (line.trim() === "") {
      flushParagraph();
      flushItems();
      continue;
    }
    flushItems();
    paragraph.push(line.trim());
  }
  flushParagraph();
  flushItems();

  return (
    <div className="flex flex-col gap-3 text-sm leading-relaxed text-muted-foreground">
      {blocks}
    </div>
  );
}
