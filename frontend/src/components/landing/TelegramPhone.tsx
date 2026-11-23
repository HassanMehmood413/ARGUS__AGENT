import { ChevronLeft } from "lucide-react";

import { AnimatedList } from "@/components/magicui/animated-list";
import { OwlMark } from "@/components/OwlMark";
import { Iphone } from "@/components/magicui/iphone";
import { cn } from "@/lib/utils";

import { CHAT, type ChatMessage } from "./content";

const ACCENT: Record<ChatMessage["tone"], string> = {
  fixed: "border-l-ecto",
  ask: "border-l-pumpkin",
  approved: "border-l-spectral",
  human: "border-l-red-400",
};

function Bubble({ message }: { message: ChatMessage }) {
  return (
    <div className="w-full">
      <div
        className={cn(
          "rounded-2xl rounded-bl-md border-l-2 bg-[#182533] px-3 py-2 text-left text-[11.5px] leading-snug text-[#e9eef5] shadow-md",
          ACCENT[message.tone],
        )}
      >
        {message.reply && (
          <p className="mb-1.5 border-l-2 border-spectral/70 pl-2 text-[10.5px] text-[#9fb4c9]">
            ↩ memory-zombie in crypt needs your OK
          </p>
        )}
        <p className="font-semibold">{message.headline}</p>
        {message.lines.map((line) => (
          <p key={line.text} className="mt-1">
            {line.label && <span className="font-semibold">{line.label}: </span>}
            {line.text}
          </p>
        ))}
        <p className="mt-1 text-right text-[10px] text-[#7d8fa3]">03:07</p>
      </div>
      {message.buttons && (
        <div aria-hidden="true" className="mt-1 grid grid-cols-2 gap-1 text-[11px] font-medium">
          <span className="rounded-lg bg-[#2b5278]/70 py-1.5 text-center text-white">✅ Approve</span>
          <span className="rounded-lg bg-[#2b5278]/70 py-1.5 text-center text-white">❌ Reject</span>
        </div>
      )}
    </div>
  );
}

/**
 * The Telegram conversation of the exit check, in a phone: a fix applied by
 * itself, a request with buttons, the answer, the result, a hand-over to a human.
 */
export function TelegramPhone({ className }: { className?: string }) {
  return (
    <figure className={cn("relative mx-auto w-full max-w-[300px]", className)}>
      <div
        aria-hidden="true"
        className="absolute -inset-10 -z-10 rounded-full bg-spectral-deep/25 blur-3xl"
      />
      <Iphone>
        <div className="flex size-full flex-col bg-[#0e1621]">
          <div className="flex items-center gap-2 bg-[#17212b] px-3 pt-9 pb-2.5 text-[#e9eef5]">
            <ChevronLeft aria-hidden="true" className="size-4 text-[#7d8fa3]" />
            <span className="grid size-7 place-items-center rounded-full bg-spectral-deep">
              <OwlMark className="size-4 text-white" />
            </span>
            <span className="leading-tight">
              <span className="block text-[12px] font-semibold">Argus Agent</span>
              <span className="block text-[10px] text-[#7d8fa3]">bot</span>
            </span>
          </div>
          <div className="flex min-h-0 flex-1 flex-col justify-end overflow-hidden px-2.5 pb-4">
            <AnimatedList delay={1900} newestFirst={false} loopAfter={6000} className="gap-2">
              {CHAT.map((message) => (
                <Bubble key={message.id} message={message} />
              ))}
            </AnimatedList>
          </div>
        </div>
      </Iphone>
      <figcaption className="sr-only">
        Argus's messages in Telegram during the exit check: frozen-specter fixed by itself;
        memory-zombie needs your OK, with Approve and Reject buttons; approved; memory-zombie
        healthy again; crash-wraith handed to a human.
      </figcaption>
    </figure>
  );
}
