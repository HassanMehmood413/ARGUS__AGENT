import { GIF_GUTTER, LandingGifCard, useLandingGifs } from "./LandingGifCard";

const CLIPS = {
  problem: {
    id: "aOpgzxbKLSYfHLf6P3",
    title: "Sleepy cat with an alarm clock",
    caption: "There goes sleep",
    side: "right",
  },
  numbers: {
    id: "RgbxwGbdUNqtWWo79S",
    title: "Cat surrounded by calculations",
    caption: "Doing the math",
    side: "left",
  },
  how: {
    id: "xkAl6i4S4dPPad1LZi",
    title: "Animated detective cat",
    caption: "On the bug trail",
    side: "right",
  },
  telegram: {
    id: "PWcfz9foMPKlQEGpzS",
    title: "Cat checking a phone",
    caption: "On-call ping",
    side: "left",
  },
  incident: {
    id: "AmcvdfW5Ubzux1yoy9",
    title: "Cat checking its notes",
    caption: "Incident receipts",
    side: "right",
  },
  safety: {
    id: "FpxOAPDeyE6NvSX7hz",
    title: "Cat with a button it should not press",
    caption: "Approval first",
    side: "left",
  },
  built: {
    id: "5vlqsvkApaFjtvL6CZ",
    title: "Cat studying a book",
    caption: "Specs first",
    side: "right",
  },
  connect: {
    id: "umxRbhpV3joNMeS4Xx",
    title: "Cat shaking hands",
    caption: "Handshake",
    side: "left",
  },
  cta: {
    id: "Yv6DLgMkUQszCRog9U",
    title: "Cat sleeping soundly",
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
  title: string;
  caption: string;
  position: string;
}[]>> = {
  problem: [
    {
      id: "gKIyqq4JESg4p3RW8V",
      title: "Impatient cat waiting with crossed arms",
      caption: "Checkout stuck",
      position: "top-4 left-5 -rotate-6 min-[1360px]:top-16 min-[1360px]:left-(--gif-offset)",
    },
    {
      id: "QxpsxQzaJ70QFCEf5U",
      title: "Stressed cat typing at a laptop",
      caption: "3 AM debugging",
      position: "top-2 left-36 rotate-4 min-[1360px]:top-80 min-[1360px]:left-(--gif-offset)",
    },
    {
      id: "VThThqyz3g0QTIQkh6",
      title: "Cat sleeping while Argus handles the incident",
      caption: "Dev still asleep",
      position: "top-2 right-36 -rotate-4 min-[1360px]:top-80 min-[1360px]:right-(--gif-offset)",
    },
  ],
  incident: [
    {
      id: "yScooNo2jY6vQ8Vx8d",
      title: "Dancing cat celebrating a verified fix",
      caption: "Le Argus: fixed!",
      position: POSITIONS.left,
    },
    {
      id: "3o6EQaVtm2A0ZdEljy",
      title: "Cat holding a wrench beside a car",
      caption: "Pods purring",
      position: "right-5 bottom-3 -rotate-4 min-[1360px]:right-(--gif-offset) min-[1360px]:bottom-6",
    },
  ],
  connect: [
    {
      id: "3UkqVq3F50bVCi9URl",
      title: "Dancing cat celebrating a successful setup",
      caption: "Setup dance!",
      position: POSITIONS.right,
    },
  ],
};

export function SectionGif({ section }: { section: Section }) {
  if (!useLandingGifs()) return null;

  const { side, ...clip } = CLIPS[section];
  return (
    <div
      aria-hidden="true"
      data-section-gif={section}
      className={`pointer-events-none absolute inset-0 overflow-hidden ${GIF_GUTTER}`}
    >
      <LandingGifCard {...clip} position={POSITIONS[side]} tone={section === "cta" ? "dark" : "light"} />
      {EXTRA_CLIPS[section]?.map((extra, index) => (
        <LandingGifCard key={extra.id} {...extra} delay={(index + 1) * 0.6} />
      ))}
    </div>
  );
}
