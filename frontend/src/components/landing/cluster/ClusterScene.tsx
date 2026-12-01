import { useEffect, useRef } from "react";

import { createClusterScene, type ClusterSceneHandle } from "./scene";
import type { AppHealth, Beat } from "./story";

export interface ClusterSceneProps {
  /** False pauses the scene (off-screen): no frames are drawn. */
  running: boolean;
  /** The story reaches a new beat: the status card's words change. */
  onBeat: (beat: Beat) => void;
  /** What the app list says about payments changes. */
  onHealth: (health: AppHealth) => void;
  /** The first frame is on screen. */
  onReady: () => void;
  /** The scene could not be built (no WebGL context): the still picture stays. */
  onError: () => void;
}

/**
 * The canvas of the hero's 3D story (scene.ts draws it). Loaded lazily by
 * ClusterHero, so three.js is fetched only where the scene is shown.
 */
export default function ClusterScene({ running, onBeat, onHealth, onReady, onError }: ClusterSceneProps) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const handle = useRef<ClusterSceneHandle | null>(null);
  // The latest callbacks, without rebuilding the scene when they change.
  const callbacks = useRef({ onBeat, onHealth, onReady, onError });
  callbacks.current = { onBeat, onHealth, onReady, onError };

  useEffect(() => {
    const element = canvas.current;
    if (!element) return;
    let scene: ClusterSceneHandle;
    try {
      scene = createClusterScene(element, {
        onBeat: (beat) => callbacks.current.onBeat(beat),
        onHealth: (health) => callbacks.current.onHealth(health),
        onReady: () => callbacks.current.onReady(),
      });
    } catch {
      // A browser may still refuse the context (a lost GPU, a blocklist).
      callbacks.current.onError();
      return;
    }
    handle.current = scene;
    const onContextLost = () => callbacks.current.onError();
    element.addEventListener("webglcontextlost", onContextLost);
    const observer = new ResizeObserver(([entry]) => {
      if (entry) scene.resize(entry.contentRect.width, entry.contentRect.height);
    });
    observer.observe(element);
    scene.resize(element.clientWidth, element.clientHeight);
    return () => {
      element.removeEventListener("webglcontextlost", onContextLost);
      observer.disconnect();
      scene.dispose();
      handle.current = null;
    };
  }, []);

  useEffect(() => {
    if (running) handle.current?.start();
    else handle.current?.stop();
  }, [running]);

  return <canvas ref={canvas} className="block h-full w-full" />;
}
