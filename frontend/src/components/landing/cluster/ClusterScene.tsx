import { useEffect, useRef } from "react";

import { createClusterScene, type ClusterSceneHandle } from "./scene";
import type { AppHealth } from "./story";

export interface ClusterSceneProps {
  /** False pauses the scene (off-screen): no frames are drawn. */
  running: boolean;
  /** A caption changes: the index into CLUSTER_STORY. */
  onStep: (step: number) => void;
  /** What the status card says about payments changes. */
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
export default function ClusterScene({
  running,
  onStep,
  onHealth,
  onReady,
  onError,
}: ClusterSceneProps) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const handle = useRef<ClusterSceneHandle | null>(null);
  // The latest callbacks, without rebuilding the scene when they change.
  const callbacks = useRef({ onStep, onHealth, onReady, onError });
  callbacks.current = { onStep, onHealth, onReady, onError };

  useEffect(() => {
    const element = canvas.current;
    if (!element) return;
    let scene: ClusterSceneHandle;
    try {
      scene = createClusterScene(element, {
        onStep: (step) => callbacks.current.onStep(step),
        onHealth: (health) => callbacks.current.onHealth(health),
        onReady: () => callbacks.current.onReady(),
      });
    } catch {
      // A browser may still refuse the context (a lost GPU, a blocklist).
      callbacks.current.onError();
      return;
    }
    handle.current = scene;
    const observer = new ResizeObserver(([entry]) => {
      if (entry) scene.resize(entry.contentRect.width, entry.contentRect.height);
    });
    observer.observe(element);
    scene.resize(element.clientWidth, element.clientHeight);
    return () => {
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
