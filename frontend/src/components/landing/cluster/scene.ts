/**
 * The hero's 3D scene (the owner's request, after a reference picture of glowing
 * clusters around a hub): customer traffic streams through the ingress to four
 * apps; a pod of payments stops answering and its requests fail; the alert runs to
 * Argus, which flies over, scans the pod and restarts it; the platform glows white
 * again. It loops.
 *
 * Drawn on ink with the page's three colours: white for what is healthy, orange for
 * the failure, Argus and its fix. The glow is additive light on soft halos (one
 * small gradient texture), so no post-processing library is needed.
 *
 * Plain three.js with named imports, so the bundle keeps only what the scene uses.
 * Steering design.md, 3D rules: geometry made in code (about 25k triangles), device
 * pixel ratio at most 1.5, no text in the scene (the cards are HTML), nothing drawn
 * while paused.
 */
import {
  AdditiveBlending,
  AmbientLight,
  BoxGeometry,
  CanvasTexture,
  CatmullRomCurve3,
  Color,
  ConeGeometry,
  CylinderGeometry,
  DirectionalLight,
  DoubleSide,
  GridHelper,
  Group,
  InstancedMesh,
  Mesh,
  MeshBasicMaterial,
  MeshStandardMaterial,
  NoToneMapping,
  Object3D,
  PerspectiveCamera,
  PlaneGeometry,
  RingGeometry,
  Scene,
  SphereGeometry,
  TorusGeometry,
  TubeGeometry,
  Vector3,
  WebGLRenderer,
  type BufferGeometry,
  type Material,
} from "three";
import { RoundedBoxGeometry } from "three/addons/geometries/RoundedBoxGeometry.js";

import { failingAppAt, LOOP_SECONDS, T, stepAt, type AppHealth } from "./story";

const INK = 0x0c0a09;
const COLOR = {
  white: new Color("#ffffff"),
  pod: new Color("#f5f5f4"),
  deck: new Color("#1c1917"),
  frozen: new Color("#292524"),
  orange: new Color("#ea580c"),
  glow: new Color("#fb923c"),
  halo: new Color("#e7e5e4"),
};

// ── Layout (y up). The ingress sits in the middle, the four apps around it, and the
// traffic comes in from the left between the two left platforms. ────────────────
const HUB = new Vector3(0.5, 0, 0.1);
const DECK = { width: 2.7, depth: 2.0, height: 0.24 };
const DECK_TOP = DECK.height;
const CUBE = 0.52;
/** The four apps, as the status card lists them; payments is the one that fails. */
const APPS: readonly { x: number; z: number }[] = [
  { x: 3.4, z: -2.05 }, // checkout, back right
  { x: -2.4, z: -2.05 }, // payments, back left
  { x: -2.4, z: 2.15 }, // search, front left
  { x: 3.4, z: 2.15 }, // cart, front right
];
const FAILING = 1;
/** Which of payments' four pods freezes: the one nearest the ingress. */
const FROZEN_POD = 3;
const OWL_HOME = new Vector3(HUB.x, 2.5, HUB.z);
const POD_OFFSETS: readonly (readonly [number, number])[] = [
  [-0.4, -0.36],
  [0.4, -0.36],
  [-0.4, 0.36],
  [0.4, 0.36],
];
const failingApp = APPS[FAILING] ?? { x: 0, z: 0 };
const frozenOffset = POD_OFFSETS[FROZEN_POD] ?? [0, 0];
const FROZEN = new Vector3(failingApp.x + frozenOffset[0], DECK_TOP + CUBE / 2, failingApp.z + frozenOffset[1]);
const OWL_WORK = new Vector3(FROZEN.x, 2.0, FROZEN.z);

const CAMERA_FOV = 30;
/** A little right of the ingress: the stream needs the room on the left. */
const CAMERA_TARGET = new Vector3(0.75, 0, 0.55);
const CAMERA_FROM = new Vector3(0, 10.9, 13.3);

const STREAM_START_X = -9;
const LANES = [-0.16, 0, 0.16];
const MAX_PACKETS = 96;
const SPAWN_EVERY = 0.055;
const STREAM_SECONDS = 1.3;
const LINK_SECONDS = 1.1;
const FALL_SECONDS = 0.8;
const SAMPLES = 64;
const MAX_PIXEL_RATIO = 1.5;

const clamp01 = (v: number) => Math.min(1, Math.max(0, v));
const between = (t: number, from: number, to: number) => clamp01((t - from) / (to - from));
const smooth = (v: number) => v * v * (3 - 2 * v);

/**
 * Requests to the frozen pod's app fail from the freeze until Argus steps in; while
 * it restarts the pod, payments' other three pods serve its traffic.
 */
const failingAt = (t: number) => t >= T.dies && t < T.argus;

function sample(curve: CatmullRomCurve3): Float32Array {
  const points = new Float32Array((SAMPLES + 1) * 3);
  for (let i = 0; i <= SAMPLES; i += 1) {
    const p = curve.getPointAt(i / SAMPLES);
    points[i * 3] = p.x;
    points[i * 3 + 1] = p.y;
    points[i * 3 + 2] = p.z;
  }
  return points;
}

function at(points: Float32Array, progress: number, out: Vector3): Vector3 {
  const f = clamp01(progress) * SAMPLES;
  const k = Math.min(Math.floor(f), SAMPLES - 1);
  const frac = f - k;
  const a = k * 3;
  const b = a + 3;
  return out.set(
    (points[a] ?? 0) + ((points[b] ?? 0) - (points[a] ?? 0)) * frac,
    (points[a + 1] ?? 0) + ((points[b + 1] ?? 0) - (points[a + 1] ?? 0)) * frac,
    (points[a + 2] ?? 0) + ((points[b + 2] ?? 0) - (points[a + 2] ?? 0)) * frac,
  );
}

/** A soft round light: white in the middle, nothing at the edge. Tinted by the material. */
function glowTexture(): CanvasTexture {
  const size = 128;
  const canvas = document.createElement("canvas");
  canvas.width = size;
  canvas.height = size;
  const context = canvas.getContext("2d");
  if (context) {
    const gradient = context.createRadialGradient(size / 2, size / 2, 0, size / 2, size / 2, size / 2);
    gradient.addColorStop(0, "rgba(255,255,255,1)");
    gradient.addColorStop(0.3, "rgba(255,255,255,0.5)");
    gradient.addColorStop(1, "rgba(255,255,255,0)");
    context.fillStyle = gradient;
    context.fillRect(0, 0, size, size);
  }
  return new CanvasTexture(canvas);
}

export interface ClusterSceneHandle {
  /** Draw frames again (on screen). */
  start(): void;
  /** Stop drawing (off screen). */
  stop(): void;
  /** The drawing area changed size, in CSS pixels. */
  resize(width: number, height: number): void;
  /** Free the GPU memory; the scene cannot be used again. */
  dispose(): void;
}

export interface ClusterSceneCallbacks {
  /** A caption changes: the index into CLUSTER_STORY. */
  onStep(step: number): void;
  /** What the status card says about payments changes. */
  onHealth(health: AppHealth): void;
  /** The first frame is on screen. */
  onReady(): void;
}

/** Build the scene on *canvas*. It draws nothing until start() is called. */
export function createClusterScene(
  canvas: HTMLCanvasElement,
  { onStep, onHealth, onReady }: ClusterSceneCallbacks,
): ClusterSceneHandle {
  const renderer = new WebGLRenderer({ canvas, antialias: true, powerPreference: "high-performance" });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, MAX_PIXEL_RATIO));
  renderer.toneMapping = NoToneMapping;
  renderer.setClearColor(INK, 1);

  const scene = new Scene();
  const camera = new PerspectiveCamera(CAMERA_FOV, 1, 0.1, 100);
  camera.position.copy(CAMERA_TARGET).add(CAMERA_FROM);
  camera.lookAt(CAMERA_TARGET);

  // Everything made here is freed by dispose().
  const geometries: BufferGeometry[] = [];
  const materials: Material[] = [];
  const geo = <G extends BufferGeometry>(g: G) => (geometries.push(g), g);
  const mat = <M extends Material>(m: M) => (materials.push(m), m);
  const glowMap = glowTexture();
  /** A light that adds to what is behind it: the glow of a platform, a line, an eye. */
  const additive = (color: Color, opacity: number, map = false) =>
    mat(
      new MeshBasicMaterial({
        color,
        opacity,
        transparent: true,
        depthWrite: false,
        blending: AdditiveBlending,
        ...(map ? { map: glowMap } : {}),
      }),
    );
  const halo = (size: number, color: Color, opacity: number) => {
    const plane = new Mesh(geo(new PlaneGeometry(size, size)), additive(color, opacity, true));
    plane.rotation.x = -Math.PI / 2;
    return plane;
  };

  // ── Light, floor ────────────────────────────────────────────────────────────
  scene.add(new AmbientLight(0xffffff, 0.75));
  const sun = new DirectionalLight(0xffffff, 1.9);
  sun.position.set(4, 10, 7);
  scene.add(sun);

  const grid = new GridHelper(34, 34, 0x3a3532, 0x24201e);
  const gridMaterial = grid.material as Material;
  gridMaterial.transparent = true;
  gridMaterial.opacity = 0.55;
  materials.push(gridMaterial);
  geometries.push(grid.geometry);
  grid.position.y = -0.01;
  scene.add(grid);

  // ── The ingress: where the customers' requests arrive ──────────────────────
  const hub = new Group();
  hub.position.copy(HUB);
  const hubDeck = new Mesh(
    geo(new CylinderGeometry(1.05, 1.15, 0.3, 48)),
    mat(new MeshStandardMaterial({ color: COLOR.deck, roughness: 0.6 })),
  );
  hubDeck.position.y = 0.15;
  // The ingress glows white like everything that is healthy; the orange inner ring
  // is Argus's perch.
  const hubRing = new Mesh(geo(new TorusGeometry(1.02, 0.03, 10, 96)), additive(COLOR.white, 0.9));
  hubRing.rotation.x = Math.PI / 2;
  hubRing.position.y = 0.31;
  const hubInner = new Mesh(geo(new TorusGeometry(0.6, 0.025, 8, 72)), additive(COLOR.glow, 0.85));
  hubInner.rotation.x = Math.PI / 2;
  hubInner.position.y = 0.31;
  const hubGlow = halo(4.6, COLOR.halo, 0.16);
  hubGlow.position.y = 0.02;
  hub.add(hubDeck, hubRing, hubInner, hubGlow);
  scene.add(hub);

  // ── The four apps: a platform each, with four pods ──────────────────────────
  const deckGeometry = geo(new RoundedBoxGeometry(DECK.width, DECK.height, DECK.depth, 2, 0.1));
  // A thin neon line round the platform's top: a slightly larger, very flat box.
  const rimGeometry = geo(new RoundedBoxGeometry(DECK.width + 0.05, 0.03, DECK.depth + 0.05, 2, 0.1));
  const cubeGeometry = geo(new RoundedBoxGeometry(CUBE, CUBE, CUBE, 2, 0.08));
  const deckMaterial = mat(new MeshStandardMaterial({ color: COLOR.deck, roughness: 0.65 }));
  const podMaterial = mat(
    new MeshStandardMaterial({ color: COLOR.pod, roughness: 0.45, emissive: COLOR.white, emissiveIntensity: 0.06 }),
  );
  const apps = APPS.map(({ x, z }, index) => {
    const group = new Group();
    group.position.set(x, 0, z);
    const deck = new Mesh(deckGeometry, deckMaterial);
    deck.position.y = DECK.height / 2;
    const rimMaterial = additive(COLOR.halo, 0.9);
    const rim = new Mesh(rimGeometry, rimMaterial);
    rim.position.y = DECK_TOP - 0.03;
    const floorGlow = halo(4.6, COLOR.halo, 0.2);
    floorGlow.position.y = 0.01;
    group.add(deck, rim, floorGlow);
    const pods = POD_OFFSETS.map(([px, pz], podIndex) => {
      const frozen = index === FAILING && podIndex === FROZEN_POD;
      const pod = new Mesh(
        cubeGeometry,
        frozen
          ? mat(new MeshStandardMaterial({ color: COLOR.pod.clone(), roughness: 0.45, emissive: COLOR.white.clone(), emissiveIntensity: 0.06 }))
          : podMaterial,
      );
      pod.position.set(px, DECK_TOP + CUBE / 2, pz);
      group.add(pod);
      return pod;
    });
    scene.add(group);
    return { group, rimMaterial, floorGlow: floorGlow.material as MeshBasicMaterial, pods };
  });
  const frozenPod = apps[FAILING]?.pods[FROZEN_POD];
  const frozenMaterial = frozenPod?.material as MeshStandardMaterial | undefined;

  // The X on the frozen pod, and the restart's ring around it.
  const cross = new Group();
  const barGeometry = geo(new BoxGeometry(0.36, 0.02, 0.06));
  const crossMaterial = additive(COLOR.glow, 1);
  for (const angle of [Math.PI / 4, -Math.PI / 4]) {
    const bar = new Mesh(barGeometry, crossMaterial);
    bar.rotation.y = angle;
    cross.add(bar);
  }
  cross.position.set(FROZEN.x, FROZEN.y + CUBE / 2 + 0.02, FROZEN.z);
  cross.visible = false;
  scene.add(cross);
  const ringMaterial = additive(COLOR.glow, 0);
  const ring = new Mesh(geo(new RingGeometry(0.42, 0.5, 48)), ringMaterial);
  ring.rotation.x = -Math.PI / 2;
  ring.position.set(FROZEN.x, DECK_TOP + 0.01, FROZEN.z);
  ring.visible = false;
  scene.add(ring);

  // ── The lines: the incoming stream, and the ingress to each app ─────────────
  const streamCurves = LANES.map(
    (dz) =>
      new CatmullRomCurve3([
        new Vector3(STREAM_START_X, 0.55, HUB.z + dz * 2.2),
        new Vector3(-4.5, 0.5, HUB.z + dz * 1.6),
        new Vector3(-1.6, 0.45, HUB.z + dz),
        new Vector3(HUB.x - 0.95, 0.4, HUB.z + dz * 0.6),
      ]),
  );
  const streams = streamCurves.map(sample);
  const lineCore = additive(COLOR.white, 0.55);
  for (const curve of streamCurves) {
    scene.add(new Mesh(geo(new TubeGeometry(curve, 48, 0.014, 6, false)), lineCore));
  }
  const middleStream = streamCurves[1];
  if (middleStream) {
    scene.add(new Mesh(geo(new TubeGeometry(middleStream, 48, 0.3, 10, false)), additive(COLOR.white, 0.05)));
  }

  const linkCurves = APPS.map(({ x, z }) => {
    const toward = new Vector3(x - HUB.x, 0, z - HUB.z).normalize();
    const start = new Vector3(HUB.x + toward.x * 1.0, 0.38, HUB.z + toward.z * 1.0);
    const end = new Vector3(x - toward.x * 1.25, 0.34, z - toward.z * 0.95);
    const middle = start.clone().lerp(end, 0.5).setY(0.75);
    return new CatmullRomCurve3([start, middle, end]);
  });
  const links = linkCurves.map(sample);
  const linkMaterials = linkCurves.map((curve) => {
    const core = additive(COLOR.white, 0.7);
    const glow = additive(COLOR.white, 0.1);
    scene.add(new Mesh(geo(new TubeGeometry(curve, 40, 0.028, 6, false)), core));
    scene.add(new Mesh(geo(new TubeGeometry(curve, 40, 0.11, 8, false)), glow));
    return { core, glow };
  });

  // The alert, a bright bead running from payments to Argus.
  const alertMaterial = additive(COLOR.glow, 1);
  const alert = new Mesh(geo(new SphereGeometry(0.09, 12, 10)), alertMaterial);
  const alertHalo = new Mesh(geo(new PlaneGeometry(0.9, 0.9)), additive(COLOR.glow, 0.9, true));
  alert.add(alertHalo);
  alert.visible = false;
  scene.add(alert);

  // Argus's scan, from its eyes down to the pod it is reading.
  const scanMaterial = mat(
    new MeshBasicMaterial({
      color: COLOR.glow,
      transparent: true,
      opacity: 0,
      side: DoubleSide,
      depthWrite: false,
      blending: AdditiveBlending,
    }),
  );
  const scan = new Mesh(geo(new ConeGeometry(0.55, 1, 40, 1, true)), scanMaterial);
  scan.visible = false;
  scene.add(scan);

  // ── Argus: a light owl with orange eyes, over the ingress ───────────────────
  const owl = new Group();
  owl.position.copy(OWL_HOME);
  owl.rotation.y = Math.atan2(CAMERA_FROM.x, CAMERA_FROM.z);
  const feathers = mat(new MeshStandardMaterial({ color: COLOR.pod, roughness: 0.5, emissive: COLOR.white, emissiveIntensity: 0.08 }));
  owl.add(new Mesh(geo(new RoundedBoxGeometry(0.82, 0.76, 0.64, 3, 0.25)), feathers));
  const earGeometry = geo(new ConeGeometry(0.11, 0.28, 4));
  for (const x of [-0.25, 0.25]) {
    const ear = new Mesh(earGeometry, feathers);
    ear.position.set(x, 0.46, 0);
    ear.rotation.z = x > 0 ? -0.35 : 0.35;
    owl.add(ear);
  }
  const eyes = new Group();
  eyes.position.set(0, 0.07, 0.33);
  const socketMaterial = mat(new MeshBasicMaterial({ color: COLOR.deck }));
  const irisMaterial = additive(COLOR.glow, 1);
  const socketGeometry = geo(new CylinderGeometry(0.16, 0.16, 0.03, 28));
  const irisGeometry = geo(new CylinderGeometry(0.085, 0.085, 0.02, 24));
  for (const x of [-0.17, 0.17]) {
    const eye = new Group();
    eye.position.x = x;
    eye.rotation.x = Math.PI / 2;
    eye.add(new Mesh(socketGeometry, socketMaterial));
    const iris = new Mesh(irisGeometry, irisMaterial);
    iris.position.y = 0.02;
    eye.add(iris);
    eyes.add(eye);
  }
  owl.add(eyes);
  const beak = new Mesh(geo(new ConeGeometry(0.06, 0.13, 4)), additive(COLOR.glow, 0.95));
  beak.position.set(0, -0.12, 0.34);
  beak.rotation.x = Math.PI;
  owl.add(beak);
  const owlGlowMaterial = additive(COLOR.glow, 0.0, true);
  const owlGlow = new Mesh(geo(new PlaneGeometry(2.4, 2.4)), owlGlowMaterial);
  owlGlow.position.z = -0.4;
  owl.add(owlGlow);
  scene.add(owl);

  // ── The customers' requests: one instanced mesh for all of them ──────────────
  const packets = new InstancedMesh(geo(new SphereGeometry(0.05, 8, 6)), mat(new MeshBasicMaterial()), MAX_PACKETS);
  packets.frustumCulled = false;
  scene.add(packets);

  // Everything a frame changes lives here, so a frame allocates nothing.
  const sim = {
    clock: 0,
    spawnClock: 0,
    nextApp: 0,
    nextLane: 0,
    step: -1,
    health: "" as AppHealth | "",
    ready: false,
    lane: new Int8Array(MAX_PACKETS).fill(-1),
    app: new Int8Array(MAX_PACKETS).fill(-1),
    progress: new Float32Array(MAX_PACKETS), // 0..1 on the stream, 1..2 on the link
    fall: new Float32Array(MAX_PACKETS * 5), // x, y, z, vy, age (-1: flying)
  };
  const dummy = new Object3D();
  const point = new Vector3();
  for (let i = 0; i < MAX_PACKETS; i += 1) {
    dummy.scale.setScalar(0);
    dummy.updateMatrix();
    packets.setMatrixAt(i, dummy.matrix);
    packets.setColorAt(i, COLOR.white);
    sim.fall[i * 5 + 4] = -1;
  }

  function moveTraffic(t: number, dt: number) {
    sim.spawnClock += dt;
    while (sim.spawnClock >= SPAWN_EVERY) {
      sim.spawnClock -= SPAWN_EVERY;
      const free = sim.app.indexOf(-1);
      if (free === -1) break;
      sim.app[free] = sim.nextApp;
      sim.lane[free] = sim.nextLane;
      sim.progress[free] = 0;
      sim.fall[free * 5 + 4] = -1;
      sim.nextApp = (sim.nextApp + 1) % APPS.length;
      sim.nextLane = (sim.nextLane + 1) % LANES.length;
    }

    for (let i = 0; i < MAX_PACKETS; i += 1) {
      const app = sim.app[i] ?? -1;
      const f = i * 5;
      if (app === -1) {
        dummy.scale.setScalar(0);
      } else if ((sim.fall[f + 4] ?? -1) >= 0) {
        // A failed request: it drops out of the line and fades.
        const vy = (sim.fall[f + 3] ?? 0) - 7 * dt;
        sim.fall[f + 3] = vy;
        sim.fall[f + 1] = Math.max(0.02, (sim.fall[f + 1] ?? 0) + vy * dt);
        const age = (sim.fall[f + 4] ?? 0) + dt;
        sim.fall[f + 4] = age;
        dummy.position.set(sim.fall[f] ?? 0, sim.fall[f + 1] ?? 0, sim.fall[f + 2] ?? 0);
        dummy.scale.setScalar(Math.max(0, 1 - age / FALL_SECONDS) * 1.3);
        if (age >= FALL_SECONDS) sim.app[i] = -1;
      } else {
        const onStream = (sim.progress[i] ?? 0) < 1;
        const progress = (sim.progress[i] ?? 0) + dt / (onStream ? STREAM_SECONDS : LINK_SECONDS);
        sim.progress[i] = progress;
        const stream = streams[sim.lane[i] ?? 0];
        const link = links[app];
        if (progress < 1 && stream) {
          at(stream, progress, point);
        } else if (link) {
          at(link, progress - 1, point);
        }
        // payments' share of the traffic: lost while the pod is frozen, sent to its
        // other pods (the platform) while Argus restarts it.
        if (app === FAILING && failingAt(t) && progress >= 1.6 && progress < 1.66) {
          sim.fall[f] = point.x;
          sim.fall[f + 1] = point.y;
          sim.fall[f + 2] = point.z;
          sim.fall[f + 3] = 0.6;
          sim.fall[f + 4] = 0;
          packets.setColorAt(i, COLOR.glow);
        } else if (progress >= 2) {
          sim.app[i] = -1;
          dummy.scale.setScalar(0);
          dummy.updateMatrix();
          packets.setMatrixAt(i, dummy.matrix);
          continue;
        } else {
          packets.setColorAt(i, COLOR.white);
        }
        dummy.position.copy(point);
        dummy.scale.setScalar(1);
      }
      dummy.updateMatrix();
      packets.setMatrixAt(i, dummy.matrix);
    }
    packets.instanceMatrix.needsUpdate = true;
    if (packets.instanceColor) packets.instanceColor.needsUpdate = true;
  }

  function movePlatforms(t: number) {
    const failing = between(t, T.dies, T.dies + 0.3) * (1 - between(t, T.verified, T.verified + 0.5));
    const pulse = 0.75 + Math.sin(sim.clock * 7) * 0.25;
    apps.forEach(({ rimMaterial, floorGlow }, index) => {
      const hot = index === FAILING ? failing : 0;
      rimMaterial.color.copy(COLOR.halo).lerp(COLOR.glow, hot);
      rimMaterial.opacity = 0.9 * (hot > 0 ? pulse : 1);
      floorGlow.color.copy(COLOR.halo).lerp(COLOR.glow, hot);
      floorGlow.opacity = 0.2 + 0.2 * hot * pulse;
    });
    linkMaterials.forEach(({ core, glow }, index) => {
      const hot = index === FAILING ? failing : 0;
      core.color.copy(COLOR.white).lerp(COLOR.glow, hot);
      glow.color.copy(COLOR.white).lerp(COLOR.glow, hot);
      glow.opacity = 0.1 + 0.12 * hot;
    });

    // The frozen pod: dark with an orange X, then it sinks and a new one rises.
    if (frozenPod && frozenMaterial) {
      const frozen = smooth(between(t, T.dies, T.dies + 0.4)) * (1 - between(t, T.restart, T.restart + 0.01));
      let sink = 0;
      if (t >= T.restart && t < T.rises) sink = smooth(between(t, T.restart, T.rises));
      else if (t >= T.rises && t < T.verified) sink = 1 - smooth(between(t, T.rises, T.verified));
      const leaving = t >= T.restart && t < T.rises;
      frozenPod.position.y = DECK_TOP + CUBE / 2 - sink * (CUBE + 0.1);
      frozenPod.scale.setScalar(1 - 0.3 * sink);
      frozenMaterial.color.copy(COLOR.pod).lerp(COLOR.frozen, leaving ? 1 : frozen);
      frozenMaterial.emissive.copy(COLOR.white).lerp(COLOR.glow, leaving ? 1 : frozen);
      frozenMaterial.emissiveIntensity = 0.06 + 0.5 * (leaving ? 1 : frozen) * pulse;
      cross.visible = frozen > 0.05 && t < T.restart;
      cross.position.y = frozenPod.position.y + CUBE / 2 + 0.02;
    }

    const p = between(t, T.rises, T.verified + 0.6);
    ring.visible = p > 0 && p < 1;
    ring.scale.setScalar(1 + 1.6 * p);
    ringMaterial.opacity = 0.95 * (1 - p);
  }

  function moveArgus(t: number) {
    // The alert runs along payments' line to the ingress, where Argus is.
    const run = between(t, T.alert, T.argus);
    const failingLink = links[FAILING];
    alert.visible = run > 0 && run < 1 && !!failingLink;
    if (failingLink) at(failingLink, 1 - run, alert.position);
    alertHalo.quaternion.copy(camera.quaternion);

    const out = smooth(between(t, T.argus, T.scan));
    const back = smooth(between(t, T.verified + 0.4, T.home));
    owl.position.lerpVectors(OWL_HOME, OWL_WORK, t < T.verified + 0.4 ? out : 1 - back);
    owl.position.y += Math.sin(sim.clock * 1.7) * 0.06;
    owl.rotation.z = Math.sin(sim.clock * 1.1) * 0.03;
    const awake = between(t, T.dies + 0.4, T.argus) * (1 - between(t, T.verified + 0.4, T.home));
    owlGlowMaterial.opacity = 0.18 + 0.45 * awake;
    irisMaterial.opacity = 0.75 + 0.25 * Math.max(awake, 0.3);
    eyes.scale.y = sim.clock % 3.7 < 0.12 ? 0.12 : 1; // a blink

    const on = between(t, T.scan, T.scan + 0.25) * (1 - between(t, T.verified, T.verified + 0.35));
    scanMaterial.opacity = on * (0.22 + Math.sin(sim.clock * 11) * 0.05);
    scan.visible = on > 0.001;
    const top = owl.position.y - 0.36;
    const bottom = DECK_TOP + CUBE + 0.02;
    const height = Math.max(0.01, top - bottom);
    scan.position.set(FROZEN.x, bottom + height / 2, FROZEN.z);
    scan.scale.set(1, height, 1);

    // Argus's perch breathes slowly while it watches.
    const breathe = 0.8 + Math.sin(sim.clock * 2.2) * 0.2;
    (hubInner.material as MeshBasicMaterial).opacity = 0.85 * breathe;
  }

  let frame = 0;
  let last = 0;
  let disposed = false;

  function draw(now: number) {
    // A paused or hidden tab gives one huge delta when it resumes: never jump.
    const dt = last === 0 ? 0 : Math.min((now - last) / 1000, 0.05);
    last = now;
    sim.clock += dt;
    const t = sim.clock % LOOP_SECONDS;

    const step = stepAt(t);
    if (step !== sim.step) {
      sim.step = step;
      onStep(step);
    }
    const health = failingAppAt(t);
    if (health !== sim.health) {
      sim.health = health;
      onHealth(health);
    }
    moveTraffic(t, dt);
    movePlatforms(t);
    moveArgus(t);

    renderer.render(scene, camera);
    if (!sim.ready) {
      sim.ready = true;
      onReady();
    }
    frame = requestAnimationFrame(draw);
  }

  return {
    start() {
      if (disposed || frame !== 0) return;
      last = 0;
      frame = requestAnimationFrame(draw);
    },
    stop() {
      cancelAnimationFrame(frame);
      frame = 0;
    },
    resize(width: number, height: number) {
      if (disposed || width === 0 || height === 0) return;
      renderer.setSize(width, height, false);
      camera.aspect = width / height;
      camera.updateProjectionMatrix();
      if (frame === 0) renderer.render(scene, camera);
    },
    dispose() {
      disposed = true;
      cancelAnimationFrame(frame);
      frame = 0;
      geometries.forEach((g) => g.dispose());
      materials.forEach((m) => m.dispose());
      glowMap.dispose();
      packets.dispose();
      renderer.dispose();
    },
  };
}
