import { useEffect, useRef, useState, type ReactNode } from "react";

/** Mounted only near the viewport. The animated image also works when autoplay is blocked. */
export function LoopingPreview({
  src,
  className,
  fallback,
}: {
  src: string;
  className: string;
  fallback: ReactNode;
}) {
  const video = useRef<HTMLVideoElement>(null);
  const [useImage, setUseImage] = useState(false);

  useEffect(() => {
    const player = video.current;
    if (!player) return;
    let mounted = true;
    // Set the DOM property before play() so Safari can start inline without a gesture.
    player.muted = true;
    void player.play().catch(() => {
      if (mounted) setUseImage(true);
    });
    return () => { mounted = false; };
  }, [src]);

  return useImage ? fallback : (
    <video
      ref={video}
      src={src}
      aria-hidden="true"
      className={className}
      muted
      loop
      playsInline
      onError={() => setUseImage(true)}
    />
  );
}
