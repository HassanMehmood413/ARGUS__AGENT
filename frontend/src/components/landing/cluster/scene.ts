/**
 * The hero's 3D scene (the owner's request, after a reference picture of clusters
 * around a hub): customer traffic streams through the ingress to four apps; a pod
 * of payments stops answering and the requests sent to it wait in a queue; the alert
 * runs to Argus, which flies over, scans the pod and restarts it; the waiting
 * requests go through. It loops.
 *
 * A light, porcelain look in the page's three colours: matte white platforms and
 * pods with soft shadows on a dotted floor, ink for the traffic and for Argus, and
 * orange only for the failure, Argus's eyes and its fix. The camera drifts slowly,
 * so the depth is felt.
 *
 * Plain three.js with named imports, so the bundle keeps only what the scene uses.
 * Steering design.md, 3D rules: geometry made in code (about 25k triangles), device
 * pixel ratio at most 1.5, no text in the scene (the cards are HTML), nothing drawn
 * while paused.
 */
import {
  AmbientLight,
  BoxGeometry,
  BufferGeometry,
  CanvasTexture,
  CatmullRomCurve3,
  Color,
  ConeGeometry,
  CylinderGeometry,
  DirectionalLight,
  DoubleSide,
  Float32BufferAttribute,
  Group,
  HemisphereLight,
  InstancedMesh,
  Mesh,
  MeshBasicMaterial,
  MeshStandardMaterial,
  NoToneMapping,
  Object3D,
  PCFShadowMap,
  PerspectiveCamera,
  PlaneGeometry,
  Points,
  PointsMaterial,
  RingGeometry,
  Scene,
  ShadowMaterial,
  SphereGeometry,
  TorusGeometry,
  TubeGeometry,
  Vector3,
  WebGLRenderer,
  type Material,
} from "three";
import { RoundedBoxGeometry } from "three/addons/geometries/RoundedBoxGeometry.js";

import { beatAt, failingAppAt, LOOP_SECONDS, T, type AppHealth, type Beat } from "./story";

const COLOR = {
  white: new Color("#ffffff"),
  porcelain: new Color("#fafaf9"),
  slab: new Color("#f5f5f4"),
  line: new Color("#d6d3d1"),
  dot: new Color("#c9c4c0"),
  ink: new Color("#1c1917"),
  orange: new Color("#ea580c"),
  glow: new Color("#fb923c"),
};

// ── Layout (y up). The ingress sits in the middle, the four apps around it, and the
// traffic comes in from the left between the two left platforms. ────────────────
const HUB = new Vector3(0.5, 0, 0.1);
const DECK = { width: 2.7, depth: 2.0, height: 0.24 };
const DECK_TOP = DECK.height;
const CUBE = 0.52;
/** The four apps, as the app list names them; payments is the one that fails. */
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
const CAMERA_TARGET = new Vector3(0.75, 0, 0.55);
const CAMERA_FROM = new Vector3(0, 10.9, 13.3);
/** The camera's slow drift round the scene: a few degrees each way. */
const DRIFT = { radians: 0.07, speed: 0.22 };
/** Argus faces the camera; told of a failure, it turns its head a little towards payments. */
const OWL_FACING = Math.atan2(CAMERA_FROM.x, CAMERA_FROM.z);
const OWL_LOOK = -0.45;

const STREAM_START_X = -9;
const LANES = [-0.16, 0, 0.16];
const MAX_PACKETS = 110;
const SPAWN_EVERY = 0.055;
const STREAM_SECONDS = 1.3;
const LINK_SECONDS = 1.1;
/** Where on payments' line the requests stop and wait while its pod is frozen. */
const QUEUE_AT = 0.86;
const QUEUE_ROWS = 8;
const QUEUE_COLUMNS = 3;
const QUEUE_SLOTS = QUEUE_ROWS * QUEUE_COLUMNS;
const DRAIN_SECONDS = 0.45;
const SAMPLES = 64;
const MAX_PIXEL_RATIO = 1.5;

const clamp01 = (v: number) => Math.min(1, Math.max(0, v));
const between = (t: number, from: number, to: number) => clamp01((t - from) / (to - from));
const smooth = (v: number) => v * v * (3 - 2 * v);

/** payments' requests wait from the freeze until the restarted pod is checked. */
const waitingAt = (t: number) => t >= T.dies && t < T.verified;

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

/** A soft round light: full in the middle, nothing at the edge. Tinted by the material. */
function glowTexture(): CanvasTexture {
  const size = 128;
  const canvas = document.createElement("canvas");
  canvas.width = size;
  canvas.height = size;
  const context = canvas.getContext("2d");
  if (context) {
    const gradient = context.createRadialGradient(size / 2, size / 2, 0, size / 2, size / 2, size / 2);
    gradient.addColorStop(0, "rgba(255,255,255,1)");
    gradient.addColorStop(0.35, "rgba(255,255,255,0.45)");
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
  /** The story reaches a new beat: the status card's words change. */
  onBeat(beat: Beat): void;
  /** What the app list says about payments changes. */
  onHealth(health: AppHealth): void;
  /** The first frame is on screen. */
  onReady(): void;
}

/** Build the scene on *canvas*. It draws nothing until start() is called. */
export function createClusterScene(
  canvas: HTMLCanvasElement,
  { onBeat, onHealth, onReady }: ClusterSceneCallbacks,
): ClusterSceneHandle {
  const renderer = new WebGLRenderer({
    canvas,
    antialias: true,
    alpha: true,
    powerPreference: "high-performance",
  });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, MAX_PIXEL_RATIO));
  renderer.toneMapping = NoToneMapping;
  renderer.setClearColor(0xffffff, 0);
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = PCFShadowMap;

  const scene = new Scene();
  const camera = new PerspectiveCamera(CAMERA_FOV, 1, 0.1, 100);

  // Everything made here is freed by dispose().
  const geometries: BufferGeometry[] = [];
  const materials: Material[] = [];
  const geo = <G extends BufferGeometry>(g: G) => (geometries.push(g), g);
  const mat = <M extends Material>(m: M) => (materials.push(m), m);
  const porcelain = (color: Color, roughness = 0.6) =>
    mat(new MeshStandardMaterial({ color: color.clone(), roughness }));
  const flat = (color: Color, opacity = 1) =>
    mat(new MeshBasicMaterial({ color: color.clone(), transparent: opacity < 1, opacity }));
  const glowMap = glowTexture();
  /** A soft tint on the floor: orange light under Argus and under the failure. */
  const pool = (size: number, color: Color, opacity: number) => {
    const material = mat(
      new MeshBasicMaterial({ color: color.clone(), map: glowMap, transparent: true, opacity, depthWrite: false }),
    );
    const plane = new Mesh(geo(new PlaneGeometry(size, size)), material);
    plane.rotation.x = -Math.PI / 2;
    plane.position.y = 0.005;
    return { plane, material };
  };
  const solid = (mesh: Mesh, cast = true, receive = true) => {
    mesh.castShadow = cast;
    mesh.receiveShadow = receive;
    return mesh;
  };

  // ── Light, floor ────────────────────────────────────────────────────────────
  // Less fill and a stronger sun than a flat white scene would get, so the porcelain
  // keeps its shape against the white panel.
  scene.add(new HemisphereLight(0xffffff, 0xd6d3d1, 1.05));
  scene.add(new AmbientLight(0xffffff, 0.25));
  const sun = new DirectionalLight(0xffffff, 2.6);
  sun.position.set(5, 12, 8);
  sun.castShadow = true;
  sun.shadow.mapSize.set(1024, 1024);
  sun.shadow.camera.left = -9;
  sun.shadow.camera.right = 9;
  sun.shadow.camera.top = 9;
  sun.shadow.camera.bottom = -9;
  sun.shadow.bias = -0.0005;
  scene.add(sun);

  const ground = new Mesh(geo(new PlaneGeometry(40, 40)), mat(new ShadowMaterial({ opacity: 0.13 })));
  ground.rotation.x = -Math.PI / 2;
  ground.receiveShadow = true;
  scene.add(ground);

  // A dotted floor, like squared paper.
  const dots: number[] = [];
  for (let x = -16; x <= 16; x += 0.75) {
    for (let z = -12; z <= 12; z += 0.75) dots.push(x, 0.002, z);
  }
  const dotGeometry = geo(new BufferGeometry());
  dotGeometry.setAttribute("position", new Float32BufferAttribute(dots, 3));
  scene.add(
    new Points(
      dotGeometry,
      mat(new PointsMaterial({ color: COLOR.dot, size: 2.2, sizeAttenuation: false, transparent: true, opacity: 0.9 })),
    ),
  );

  // ── The ingress: where the customers' requests arrive ──────────────────────
  const hub = new Group();
  hub.position.copy(HUB);
  const hubDeck = solid(new Mesh(geo(new CylinderGeometry(1.05, 1.12, 0.3, 64)), porcelain(COLOR.white, 0.55)));
  hubDeck.position.y = 0.15;
  const hubRing = new Mesh(geo(new TorusGeometry(1.02, 0.028, 10, 96)), flat(COLOR.ink));
  hubRing.rotation.x = Math.PI / 2;
  hubRing.position.y = 0.305;
  // Argus's perch: an orange ring in the ingress's middle.
  const perchMaterial = mat(
    new MeshStandardMaterial({ color: COLOR.orange.clone(), emissive: COLOR.glow.clone(), emissiveIntensity: 0.35 }),
  );
  const perch = new Mesh(geo(new TorusGeometry(0.6, 0.03, 8, 72)), perchMaterial);
  perch.rotation.x = Math.PI / 2;
  perch.position.y = 0.31;
  const hubPool = pool(4.2, COLOR.glow, 0.18);
  hub.add(hubDeck, hubRing, perch, hubPool.plane);
  scene.add(hub);

  // ── The four apps: a platform each, with four pods ──────────────────────────
  const deckGeometry = geo(new RoundedBoxGeometry(DECK.width, DECK.height, DECK.depth, 2, 0.1));
  const rimGeometry = geo(new RoundedBoxGeometry(DECK.width + 0.05, 0.03, DECK.depth + 0.05, 2, 0.1));
  const cubeGeometry = geo(new RoundedBoxGeometry(CUBE, CUBE, CUBE, 2, 0.08));
  const deckMaterial = porcelain(COLOR.line, 0.8);
  const podMaterial = porcelain(COLOR.white, 0.45);
  const apps = APPS.map(({ x, z }, index) => {
    const group = new Group();
    group.position.set(x, 0, z);
    const deck = solid(new Mesh(deckGeometry, deckMaterial), false, true);
    deck.position.y = DECK.height / 2;
    const rimMaterial = flat(COLOR.slab);
    const rim = new Mesh(rimGeometry, rimMaterial);
    rim.position.y = DECK_TOP - 0.02;
    const warm = pool(4.6, COLOR.glow, 0);
    group.add(deck, rim, warm.plane);
    const pods = POD_OFFSETS.map(([px, pz], podIndex) => {
      const frozen = index === FAILING && podIndex === FROZEN_POD;
      const pod = solid(
        new Mesh(
          cubeGeometry,
          frozen
            ? mat(new MeshStandardMaterial({ color: COLOR.white.clone(), roughness: 0.45, emissive: COLOR.orange.clone(), emissiveIntensity: 0 }))
            : podMaterial,
        ),
      );
      pod.position.set(px, DECK_TOP + CUBE / 2, pz);
      group.add(pod);
      return pod;
    });
    scene.add(group);
    return { rimMaterial, warm: warm.material, pods };
  });
  const frozenPod = apps[FAILING]?.pods[FROZEN_POD];
  const frozenMaterial = frozenPod?.material as MeshStandardMaterial | undefined;

  // The X on the frozen pod, and the restart's ring around it.
  const cross = new Group();
  const barGeometry = geo(new BoxGeometry(0.36, 0.025, 0.06));
  const crossMaterial = flat(COLOR.white);
  for (const angle of [Math.PI / 4, -Math.PI / 4]) {
    const bar = new Mesh(barGeometry, crossMaterial);
    bar.rotation.y = angle;
    cross.add(bar);
  }
  cross.position.set(FROZEN.x, FROZEN.y + CUBE / 2 + 0.02, FROZEN.z);
  cross.visible = false;
  scene.add(cross);
  const ringMaterial = flat(COLOR.orange, 0);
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
  const laneMaterial = porcelain(COLOR.line, 0.5);
  for (const curve of streamCurves) {
    scene.add(new Mesh(geo(new TubeGeometry(curve, 48, 0.012, 6, false)), laneMaterial));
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
    const material = porcelain(COLOR.line, 0.5);
    scene.add(solid(new Mesh(geo(new TubeGeometry(curve, 40, 0.026, 6, false)), material), true, false));
    return material;
  });

  // Where payments' requests wait: rows of three, back along its line.
  const queueSlots: Vector3[] = [];
  const failingLink = links[FAILING];
  if (failingLink) {
    const head = at(failingLink, QUEUE_AT, new Vector3());
    const behind = at(failingLink, QUEUE_AT - 0.06, new Vector3());
    const back = behind.clone().sub(head).setY(0).normalize();
    const side = new Vector3(-back.z, 0, back.x);
    for (let row = 0; row < QUEUE_ROWS; row += 1) {
      for (let column = 0; column < QUEUE_COLUMNS; column += 1) {
        queueSlots.push(
          head
            .clone()
            .addScaledVector(back, row * 0.15)
            .addScaledVector(side, (column - 1) * 0.15)
            .setY(head.y + 0.08),
        );
      }
    }
  }
  const failingEntry = failingLink ? at(failingLink, 1, new Vector3()) : new Vector3();

  // The alert, a bright bead running from payments to Argus.
  const alert = new Mesh(geo(new SphereGeometry(0.1, 14, 12)), flat(COLOR.orange));
  alert.visible = false;
  scene.add(alert);

  // Argus's scan, from its eyes down to the pod it is reading.
  const scanMaterial = mat(
    new MeshBasicMaterial({ color: COLOR.glow.clone(), transparent: true, opacity: 0, side: DoubleSide, depthWrite: false }),
  );
  const scan = new Mesh(geo(new ConeGeometry(0.55, 1, 40, 1, true)), scanMaterial);
  scan.visible = false;
  scene.add(scan);

  // ── Argus: an ink owl with orange eyes, over the ingress ────────────────────
  const owl = new Group();
  owl.position.copy(OWL_HOME);
  owl.rotation.y = OWL_FACING;
  const feathers = porcelain(COLOR.ink, 0.45);
  owl.add(solid(new Mesh(geo(new RoundedBoxGeometry(0.82, 0.76, 0.64, 3, 0.25)), feathers), true, false));
  const earGeometry = geo(new ConeGeometry(0.11, 0.28, 4));
  for (const x of [-0.25, 0.25]) {
    const ear = solid(new Mesh(earGeometry, feathers), true, false);
    ear.position.set(x, 0.46, 0);
    ear.rotation.z = x > 0 ? -0.35 : 0.35;
    owl.add(ear);
  }
  const eyes = new Group();
  eyes.position.set(0, 0.07, 0.33);
  const eyeWhite = porcelain(COLOR.white, 0.3);
  const irisMaterial = mat(
    new MeshStandardMaterial({ color: COLOR.orange.clone(), emissive: COLOR.glow.clone(), emissiveIntensity: 0.5 }),
  );
  const socketGeometry = geo(new CylinderGeometry(0.16, 0.16, 0.03, 28));
  const irisGeometry = geo(new CylinderGeometry(0.085, 0.085, 0.02, 24));
  for (const x of [-0.17, 0.17]) {
    const eye = new Group();
    eye.position.x = x;
    eye.rotation.x = Math.PI / 2;
    eye.add(new Mesh(socketGeometry, eyeWhite));
    const iris = new Mesh(irisGeometry, irisMaterial);
    iris.position.y = 0.02;
    eye.add(iris);
    eyes.add(eye);
  }
  owl.add(eyes);
  const beak = new Mesh(geo(new ConeGeometry(0.06, 0.13, 4)), flat(COLOR.orange));
  beak.position.set(0, -0.12, 0.34);
  beak.rotation.x = Math.PI;
  owl.add(beak);
  scene.add(owl);

  // ── The customers' requests: one instanced mesh for all of them ──────────────
  const packets = new InstancedMesh(geo(new SphereGeometry(0.05, 10, 8)), mat(new MeshBasicMaterial()), MAX_PACKETS);
  packets.frustumCulled = false;
  scene.add(packets);

  // Everything a frame changes lives here, so a frame allocates nothing.
  const sim = {
    clock: 0,
    spawnClock: 0,
    nextApp: 0,
    nextLane: 0,
    queued: 0,
    beat: "" as Beat | "",
    health: "" as AppHealth | "",
    ready: false,
    lane: new Int8Array(MAX_PACKETS).fill(-1),
    app: new Int8Array(MAX_PACKETS).fill(-1),
    progress: new Float32Array(MAX_PACKETS), // 0..1 on the stream, 1..2 on the line
    slot: new Int8Array(MAX_PACKETS).fill(-1), // its place in payments' queue
    drain: new Float32Array(MAX_PACKETS).fill(-1), // seconds into its way out of the queue
  };
  const dummy = new Object3D();
  const point = new Vector3();
  for (let i = 0; i < MAX_PACKETS; i += 1) {
    dummy.scale.setScalar(0);
    dummy.updateMatrix();
    packets.setMatrixAt(i, dummy.matrix);
    packets.setColorAt(i, COLOR.ink);
  }

  function hide(i: number) {
    dummy.position.set(0, -10, 0);
    dummy.scale.setScalar(0);
    dummy.updateMatrix();
    packets.setMatrixAt(i, dummy.matrix);
  }

  function moveTraffic(t: number, dt: number) {
    sim.spawnClock += dt;
    while (sim.spawnClock >= SPAWN_EVERY) {
      sim.spawnClock -= SPAWN_EVERY;
      const free = sim.app.indexOf(-1);
      if (free === -1) break;
      let app = sim.nextApp;
      // A full queue: the ingress sends the next requests to the other apps.
      if (app === FAILING && waitingAt(t) && sim.queued >= QUEUE_SLOTS) app = (app + 1) % APPS.length;
      sim.app[free] = app;
      sim.lane[free] = sim.nextLane;
      sim.progress[free] = 0;
      sim.slot[free] = -1;
      sim.drain[free] = -1;
      sim.nextApp = (app + 1) % APPS.length;
      sim.nextLane = (sim.nextLane + 1) % LANES.length;
    }

    const released = !waitingAt(t);
    for (let i = 0; i < MAX_PACKETS; i += 1) {
      const app = sim.app[i] ?? -1;
      if (app === -1) {
        hide(i);
        continue;
      }
      const slot = sim.slot[i] ?? -1;
      if (slot >= 0) {
        const place = queueSlots[slot];
        const drain = sim.drain[i] ?? -1;
        if (released && drain === -1) {
          // The pod is back: the queue goes through, front rows first (a small
          // negative start is the wait for its turn; -1 means "still waiting").
          sim.drain[i] = -Math.floor(slot / QUEUE_COLUMNS) * 0.07 - 0.001;
        }
        if ((sim.drain[i] ?? -1) > -1 && released) {
          const d = (sim.drain[i] ?? 0) + dt;
          sim.drain[i] = d;
          if (d >= DRAIN_SECONDS) {
            sim.app[i] = -1;
            sim.slot[i] = -1;
            sim.queued = Math.max(0, sim.queued - 1);
            hide(i);
            continue;
          }
          if (place) point.copy(place).lerp(failingEntry, smooth(clamp01(d / DRAIN_SECONDS)));
          packets.setColorAt(i, COLOR.ink);
          dummy.scale.setScalar(1);
        } else if (place) {
          // Waiting: a little pulse, in orange.
          point.copy(place);
          point.y += Math.sin(sim.clock * 5 + slot) * 0.015;
          packets.setColorAt(i, COLOR.orange);
          dummy.scale.setScalar(1.1 + Math.sin(sim.clock * 6 + slot * 0.7) * 0.12);
        }
        dummy.position.copy(point);
        dummy.updateMatrix();
        packets.setMatrixAt(i, dummy.matrix);
        continue;
      }

      const onStream = (sim.progress[i] ?? 0) < 1;
      const progress = (sim.progress[i] ?? 0) + dt / (onStream ? STREAM_SECONDS : LINK_SECONDS);
      sim.progress[i] = progress;
      const stream = streams[sim.lane[i] ?? 0];
      const link = links[app];
      if (progress < 1 && stream) at(stream, progress, point);
      else if (link) at(link, progress - 1, point);

      if (app === FAILING && waitingAt(t) && progress >= 1 + QUEUE_AT && sim.queued < QUEUE_SLOTS) {
        sim.slot[i] = sim.queued;
        sim.queued += 1;
      } else if (progress >= 2) {
        sim.app[i] = -1;
        hide(i);
        continue;
      }
      packets.setColorAt(i, COLOR.ink);
      dummy.position.copy(point);
      dummy.scale.setScalar(1);
      dummy.updateMatrix();
      packets.setMatrixAt(i, dummy.matrix);
    }
    packets.instanceMatrix.needsUpdate = true;
    if (packets.instanceColor) packets.instanceColor.needsUpdate = true;
  }

  function movePlatforms(t: number) {
    const failing = between(t, T.dies, T.dies + 0.3) * (1 - between(t, T.verified, T.verified + 0.5));
    const pulse = 0.7 + Math.sin(sim.clock * 6) * 0.3;
    apps.forEach(({ rimMaterial, warm }, index) => {
      const hot = index === FAILING ? failing : 0;
      rimMaterial.color.copy(COLOR.slab).lerp(COLOR.orange, hot);
      warm.opacity = 0.28 * hot * pulse;
    });
    linkMaterials.forEach((material, index) => {
      const hot = index === FAILING ? failing : 0;
      material.color.copy(COLOR.line).lerp(COLOR.orange, hot);
    });

    // The frozen pod: orange with a white X, then it sinks and a new one rises.
    if (frozenPod && frozenMaterial) {
      const frozen = smooth(between(t, T.dies, T.dies + 0.4)) * (t < T.restart ? 1 : 0);
      let sink = 0;
      if (t >= T.restart && t < T.rises) sink = smooth(between(t, T.restart, T.rises));
      else if (t >= T.rises && t < T.verified) sink = 1 - smooth(between(t, T.rises, T.verified));
      const leaving = t >= T.restart && t < T.rises;
      const orange = leaving ? 1 : frozen;
      frozenPod.position.y = DECK_TOP + CUBE / 2 - sink * (CUBE + 0.1);
      frozenPod.scale.setScalar(1 - 0.3 * sink);
      frozenMaterial.color.copy(COLOR.white).lerp(COLOR.orange, orange);
      frozenMaterial.emissiveIntensity = 0.25 * orange * pulse;
      cross.visible = frozen > 0.05 && t < T.restart;
      cross.position.y = frozenPod.position.y + CUBE / 2 + 0.02;
    }

    const p = between(t, T.rises, T.verified + 0.6);
    ring.visible = p > 0 && p < 1;
    ring.scale.setScalar(1 + 1.6 * p);
    ringMaterial.opacity = 0.9 * (1 - p);
  }

  function moveArgus(t: number) {
    // The alert runs along payments' line to the ingress, where Argus is.
    const run = between(t, T.alert, T.alerted);
    alert.visible = run > 0 && run < 1 && !!failingLink;
    if (failingLink) at(failingLink, 1 - run, alert.position);
    alert.scale.setScalar(1 + Math.sin(sim.clock * 18) * 0.2);

    const out = smooth(between(t, T.argus, T.scan));
    const back = smooth(between(t, T.verified + 0.4, T.home));
    owl.position.lerpVectors(OWL_HOME, OWL_WORK, t < T.verified + 0.4 ? out : 1 - back);
    owl.position.y += Math.sin(sim.clock * 1.7) * 0.06;
    owl.rotation.z = Math.sin(sim.clock * 1.1) * 0.03;
    // From the alert until it is home again, Argus looks towards payments.
    const look =
      smooth(between(t, T.alerted - 0.3, T.alerted + 0.3)) * (1 - smooth(between(t, T.verified + 0.4, T.home)));
    owl.rotation.y = OWL_FACING + OWL_LOOK * look;
    const awake = between(t, T.alert, T.alerted) * (1 - between(t, T.verified + 0.4, T.home));
    irisMaterial.emissiveIntensity = 0.5 + 1.0 * awake;
    eyes.scale.y = sim.clock % 3.7 < 0.12 ? 0.12 : 1; // a blink

    const on = between(t, T.scan, T.scan + 0.25) * (1 - between(t, T.verified, T.verified + 0.35));
    scanMaterial.opacity = on * (0.2 + Math.sin(sim.clock * 11) * 0.05);
    scan.visible = on > 0.001;
    const top = owl.position.y - 0.36;
    const bottom = DECK_TOP + CUBE + 0.02;
    const height = Math.max(0.01, top - bottom);
    scan.position.set(FROZEN.x, bottom + height / 2, FROZEN.z);
    scan.scale.set(1, height, 1);

    // Argus's perch breathes slowly while it watches.
    perchMaterial.emissiveIntensity = 0.3 + Math.sin(sim.clock * 2.2) * 0.15;
    hubPool.material.opacity = 0.14 + Math.sin(sim.clock * 2.2) * 0.04;
  }

  function moveCamera() {
    const angle = Math.sin(sim.clock * DRIFT.speed) * DRIFT.radians;
    const cos = Math.cos(angle);
    const sin = Math.sin(angle);
    camera.position.set(
      CAMERA_TARGET.x + CAMERA_FROM.x * cos + CAMERA_FROM.z * sin,
      CAMERA_TARGET.y + CAMERA_FROM.y,
      CAMERA_TARGET.z - CAMERA_FROM.x * sin + CAMERA_FROM.z * cos,
    );
    camera.lookAt(CAMERA_TARGET);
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

    const beat = beatAt(t);
    if (beat !== sim.beat) {
      sim.beat = beat;
      onBeat(beat);
    }
    const health = failingAppAt(t);
    if (health !== sim.health) {
      sim.health = health;
      onHealth(health);
    }
    moveTraffic(t, dt);
    movePlatforms(t);
    moveArgus(t);
    moveCamera();

    renderer.render(scene, camera);
    if (!sim.ready) {
      sim.ready = true;
      onReady();
    }
    frame = requestAnimationFrame(draw);
  }

  moveCamera();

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
