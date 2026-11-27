import { GIF_GUTTER, LandingGifCard, useLandingGifs } from "./LandingGifCard";

const GIFS = [
  {
    id: "D37SXgghDnULXEKI0E",
    title: "Cat looking startled",
    caption: "3 AM. Pod down.",
    position: "top-2 left-4 -rotate-6 min-[1360px]:top-6 min-[1360px]:left-(--gif-offset)",
  },
  {
    id: "qQRfz2VfUbDeebczif",
    title: "Cat typing at a computer",
    caption: "Paws on the logs",
    position: "top-3 left-36 rotate-4 min-[1360px]:top-80 min-[1360px]:left-(--gif-offset)",
  },
  {
    id: "Y7XgnPqBCRa4Yw2OPZ",
    title: "Boxing cat",
    caption: "Argus vs. bugs",
    position: "top-2 right-36 -rotate-4 min-[1360px]:top-24 min-[1360px]:right-(--gif-offset) min-[1360px]:rotate-6",
  },
  {
    id: "l3DFRrJCXDneHAgb6",
    title: "Cat giving a high five",
    caption: "Fix verified!",
    position: "top-3 right-4 rotate-6 min-[1360px]:top-96 min-[1360px]:right-(--gif-offset) min-[1360px]:-rotate-4",
  },
] as const;

export function HeroGifWindows() {
  if (!useLandingGifs()) return null;

  return (
    <div
      aria-hidden="true"
      className={`pointer-events-none absolute inset-0 overflow-hidden ${GIF_GUTTER}`}
    >
      {GIFS.map((gif, index) => (
        <LandingGifCard key={gif.id} {...gif} delay={index * 0.6} />
      ))}
    </div>
  );
}
