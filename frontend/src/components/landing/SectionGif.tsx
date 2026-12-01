import { LandingGifCard, LandingGifGroup } from "./LandingGifCard";

const CLIPS = {
  problem: {
    id: "aOpgzxbKLSYfHLf6P3",
    caption: "There goes sleep",
    side: "right",
  },
  numbers: {
    id: "RgbxwGbdUNqtWWo79S",
    caption: "Doing the math",
    side: "left",
  },
  how: {
    id: "xkAl6i4S4dPPad1LZi",
    caption: "On the bug trail",
    side: "right",
  },
  telegram: {
    id: "PWcfz9foMPKlQEGpzS",
    caption: "On-call ping",
    side: "left",
  },
  incident: {
    id: "AmcvdfW5Ubzux1yoy9",
    caption: "Incident receipts",
    side: "right",
  },
  safety: {
    id: "FpxOAPDeyE6NvSX7hz",
    caption: "Approval first",
    side: "left",
  },
  built: {
    id: "5vlqsvkApaFjtvL6CZ",
    caption: "Specs first",
    side: "right",
  },
  connect: {
    id: "umxRbhpV3joNMeS4Xx",
    caption: "Handshake",
    side: "left",
  },
  cta: {
    id: "Yv6DLgMkUQszCRog9U",
    caption: "Sleep unlocked",
    side: "right",
  },
} as const;

const POSITIONS = {
  left: "top-3 left-5 -rotate-5 min-[1360px]:top-9 min-[1360px]:left-(--gif-offset)",
  right: "top-3 right-5 rotate-5 min-[1360px]:top-9 min-[1360px]:right-(--gif-offset)",
} as const;

type Section = keyof typeof CLIPS;

const EXTRA_CLIPS: Partial<Record<Section, readonly {
  id: string;
  caption: string;
  position: string;
}[]>> = {
  problem: [
    {
      id: "gKIyqq4JESg4p3RW8V",
      caption: "Checkout stuck",
      position: "top-4 left-5 -rotate-6 min-[1360px]:top-16 min-[1360px]:left-(--gif-offset)",
    },
    {
      id: "QxpsxQzaJ70QFCEf5U",
      caption: "3 AM debugging",
      position: "top-2 left-36 rotate-4 min-[1360px]:top-80 min-[1360px]:left-(--gif-offset)",
    },
    {
      id: "VThThqyz3g0QTIQkh6",
      caption: "Dev still asleep",
      position: "top-2 right-36 -rotate-4 min-[1360px]:top-80 min-[1360px]:right-(--gif-offset)",
    },
  ],
  incident: [
    {
      id: "yScooNo2jY6vQ8Vx8d",
      caption: "Le Argus: fixed!",
      position: POSITIONS.left,
    },
    {
      id: "3o6EQaVtm2A0ZdEljy",
      caption: "Pods purring",
      position: "right-5 bottom-3 -rotate-4 min-[1360px]:right-(--gif-offset) min-[1360px]:bottom-6",
    },
  ],
  connect: [
    {
      id: "3UkqVq3F50bVCi9URl",
      caption: "Setup dance!",
      position: POSITIONS.right,
    },
  ],
};

export function SectionGif({ section, className }: { section: Section; className?: string }) {
  const { side, ...clip } = CLIPS[section];
  return (
    <LandingGifGroup section={section} className={className}>
      <LandingGifCard {...clip} position={POSITIONS[side]} tone={section === "cta" ? "dark" : "light"} />
      {EXTRA_CLIPS[section]?.map((extra, index) => (
        <LandingGifCard key={extra.id} {...extra} delay={(index + 1) * 0.6} />
      ))}
    </LandingGifGroup>
  );
}
