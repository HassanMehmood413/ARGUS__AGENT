/**
 * The hero's 3D scene (the owner's request): customer traffic flows into four
 * pods; one stops answering and its requests fail; Argus flies over, finds the
 * cause and restarts it; traffic flows to all four again. It loops.
 *
 * Plain three.js with named imports, so the bundle keeps only what the scene uses.
 * Steering design.md, 3D rules: geometry made in code (about 6k triangles), device
 * pixel ratio at most 1.5, no text in the scene, nothing drawn while paused.
 */
import {
  AmbientLight,
  BoxGeometry,
  CatmullRomCurve3,
  Color,
  ConeGeometry,
  CylinderGeometry,
  DirectionalLight,
  DoubleSide,
  Group,
  IcosahedronGeometry,
  InstancedMesh,
  Mesh,
  MeshBasicMaterial,
  MeshStandardMaterial,
  NoToneMapping,
  Object3D,
  OrthographicCamera,
  PCFSoftShadowMap,
  PlaneGeometry,
  RingGeometry,
  Scene,
  ShadowMaterial,
  SphereGeometry,
  TorusGeometry,
  Vector3,
  WebGLRenderer,
  type BufferGeometry,
  type Material,
} from "three";
import { RoundedBoxGeometry } from "three/addons/geometries/RoundedBoxGeometry.js";

import { LOOP_SECONDS, T, stepAt } from "./story";

const COLOR = {
  white: new Color("#ffffff"),
  stone: new Color("#f5f5f4"),
  frozen: new Color("#57534e"),
  ink: new Color("#1c1917"),
  orange: new Color("#ea580c"),
  glow: new Color("#fb923c"),
  off: new Color("#000000"),
};

// The traffic runs along the view's diagonal, from the internet at the back left to
// the cluster at the front right, so the scene fills a frame a little taller than
// wide.
const GROUND_Y = -0.13;
const PLATFORM = { x: 1.4, z: 1.0, size: 4.6, height: 0.26 };
const PLATFORM_TOP = GROUND_Y + PLATFORM.height;
const POD = 1.1;
const POD_Y = PLATFORM_TOP + POD / 2;
/** Pod positions (x, z) on the platform, back row first. */
const PODS: readonly (readonly [number, number])[] = [
  [PLATFORM.x - 1.05, PLATFORM.z - 1.05],
  [PLATFORM.x + 1.05, PLATFORM.z - 1.05],
  [PLATFORM.x - 1.05, PLATFORM.z + 1.05],
  [PLATFORM.x + 1.05, PLATFORM.z + 1.05],
];
/** The pod that stops answering: front right, nearest the viewer. */
const FROZEN = 3;
const FROZEN_X = PODS[FROZEN]?.[0] ?? 0;
const FROZEN_Z = PODS[FROZEN]?.[1] ?? 0;
const OWL_HOME = new Vector3(PLATFORM.x, 3.3, PLATFORM.z);
const OWL_WORK = new Vector3(FROZEN_X, 2.75, FROZEN_Z);
const GLOBE = new Vector3(-3.6, 1.0, -2.6);
const LOAD_BALANCER = new Vector3(-1.85, GROUND_Y + 0.25, -1.3);
/** The load balancer stands across the traffic. */
const BALANCER_TURN = -Math.atan2(PLATFORM.z - GLOBE.z, PLATFORM.x - GLOBE.x);
/** The camera: from the front right and above, looking at the middle of the scene. */
const LOOK_AT = new Vector3(0.3, 0.5, -0.45);
const CAMERA_OFFSET = new Vector3(6, 9, 13);
/** The owl faces the camera. */
const FACING = Math.atan2(CAMERA_OFFSET.x, CAMERA_OFFSET.z);

const MAX_PACKETS = 48;
const SPAWN_EVERY = 0.11;
const TRIP_SECONDS = 2.4;
const FALL_SECONDS = 0.8;
const SAMPLES = 96;
const MAX_PIXEL_RATIO = 1.5;

const clamp01 = (v: number) => Math.min(1, Math.max(0, v));
const between = (t: number, from: number, to: number) => clamp01((t - from) / (to - from));
const smooth = (v: number) => v * v * (3 - 2 * v);

/** Requests to the frozen pod fail from the moment it freezes until Argus restarts it. */
const frozenAt = (t: number) => t >= T.dies && t < T.restart;
/** Argus (and the readiness check) take it out of service until it is verified. */
const inService = (pod: number, t: number) => pod !== FROZEN || t < T.argus || t >= T.verified;

/** A packet's route from the globe, over the load balancer, into a pod: SAMPLES points. */
function route(px: number, pz: number): Float32Array {
  const curve = new CatmullRomCurve3(
    [
      new Vector3(GLOBE.x + 0.62, GLOBE.y - 0.05, GLOBE.z + 0.45),
      new Vector3(LOAD_BALANCER.x - 0.55, 0.85, LOAD_BALANCER.z - 0.4),
      new Vector3(LOAD_BALANCER.x + 0.6, 0.85, LOAD_BALANCER.z + 0.42),
      new Vector3(px - 1.1, 1.65, pz - 0.75),
      new Vector3(px - 0.2, 1.85, pz - 0.12),
      new Vector3(px, POD_Y + 0.15, pz),
    ],
    false,
    "centripetal",
  );
  const points = new Float32Array((SAMPLES + 1) * 3);
  for (let i = 0; i <= SAMPLES; i += 1) {
    const p = curve.getPointAt(i / SAMPLES);
    points[i * 3] = p.x;
    points[i * 3 + 1] = p.y;
    points[i * 3 + 2] = p.z;
  }
  return points;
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
  /** The first frame is on screen. */
  onReady(): void;
}

/** Build the scene on *canvas*. It draws nothing until start() is called. */
export function createClusterScene(
  canvas: HTMLCanvasElement,
  { onStep, onReady }: ClusterSceneCallbacks,
): ClusterSceneHandle {
  const renderer = new WebGLRenderer({
    canvas,
    antialias: true,
    alpha: true,
    powerPreference: "high-performance",
  });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, MAX_PIXEL_RATIO));
  renderer.toneMapping = NoToneMapping;
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = PCFSoftShadowMap;

  const scene = new Scene();
  const camera = new OrthographicCamera(-1, 1, 1, -1, 0.1, 100);
  camera.position.copy(LOOK_AT).add(CAMERA_OFFSET);
  camera.lookAt(LOOK_AT);

  // Everything made here is freed by dispose().
  const geometries: BufferGeometry[] = [];
  const materials: Material[] = [];
  const geo = <G extends BufferGeometry>(g: G) => (geometries.push(g), g);
  const mat = <M extends Material>(m: M) => (materials.push(m), m);
  const standard = (color: Color, roughness = 0.5, emissive?: Color, emissiveIntensity = 0) =>
    mat(
      new MeshStandardMaterial({
        color,
        roughness,
        ...(emissive ? { emissive, emissiveIntensity } : {}),
      }),
    );
  const mesh = (geometry: BufferGeometry, material: Material, shadows = { cast: true, receive: false }) => {
    const m = new Mesh(geometry, material);
    m.castShadow = shadows.cast;
    m.receiveShadow = shadows.receive;
    return m;
  };

  // ── Light ───────────────────────────────────────────────────────────────────
  scene.add(new AmbientLight(0xffffff, 1.5));
  const sun = new DirectionalLight(0xffffff, 2.3);
  sun.position.set(5, 11, 7);
  sun.castShadow = true;
  sun.shadow.mapSize.set(1024, 1024);
  sun.shadow.camera.left = -9;
  sun.shadow.camera.right = 9;
  sun.shadow.camera.top = 9;
  sun.shadow.camera.bottom = -9;
  sun.shadow.bias = -0.0004;
  scene.add(sun);

  // The ground only catches shadows.
  const ground = mesh(geo(new PlaneGeometry(40, 40)), mat(new ShadowMaterial({ opacity: 0.07 })), {
    cast: false,
    receive: true,
  });
  ground.rotation.x = -Math.PI / 2;
  ground.position.y = GROUND_Y;
  scene.add(ground);

  // ── The internet: where the customers' requests come from ───────────────────
  const globeGroup = new Group();
  globeGroup.position.copy(GLOBE);
  const globeMaterial = standard(COLOR.white, 0.6);
  globeMaterial.flatShading = true;
  const globe = mesh(geo(new IcosahedronGeometry(0.72, 1)), globeMaterial);
  const orbit = mesh(
    geo(new TorusGeometry(0.95, 0.022, 8, 64)),
    standard(COLOR.orange, 0.5, COLOR.glow, 0.6),
    { cast: false, receive: false },
  );
  orbit.rotation.set(Math.PI / 2.4, 0, 0.3);
  globeGroup.add(globe, orbit);
  scene.add(globeGroup);

  // ── The load balancer in front of the cluster ────────────────────────────────
  const balancer = new Group();
  balancer.position.copy(LOAD_BALANCER);
  balancer.rotation.y = BALANCER_TURN;
  balancer.add(
    mesh(geo(new RoundedBoxGeometry(0.9, 0.5, 2.2, 3, 0.12)), standard(COLOR.white, 0.5), {
      cast: true,
      receive: true,
    }),
  );
  const stripe = mesh(geo(new BoxGeometry(0.5, 0.03, 1.7)), standard(COLOR.orange, 0.5, COLOR.glow, 0.5), {
    cast: false,
    receive: false,
  });
  stripe.position.y = 0.26;
  balancer.add(stripe);
  scene.add(balancer);

  // ── The cluster and its four pods ────────────────────────────────────────────
  const platform = mesh(
    geo(new RoundedBoxGeometry(PLATFORM.size, PLATFORM.height, PLATFORM.size, 2, 0.1)),
    standard(COLOR.stone, 0.8),
    { cast: false, receive: true },
  );
  platform.position.set(PLATFORM.x, GROUND_Y + PLATFORM.height / 2, PLATFORM.z);
  scene.add(platform);

  const podGeometry = geo(new RoundedBoxGeometry(POD, POD, POD, 3, 0.14));
  const lightGeometry = geo(new CylinderGeometry(0.16, 0.16, 0.05, 24));
  const pods = PODS.map(([x, z]) => {
    const body = standard(COLOR.white.clone(), 0.55);
    const light = standard(COLOR.white.clone(), 0.5, COLOR.white.clone(), 0.35);
    const group = new Group();
    group.position.set(x, POD_Y, z);
    group.add(mesh(podGeometry, body, { cast: true, receive: true }));
    const led = mesh(lightGeometry, light, { cast: false, receive: false });
    led.position.y = POD / 2 + 0.01;
    group.add(led);
    scene.add(group);
    return { group, body, light };
  });

  // The restart's ring, on the platform around the new pod.
  const ringMaterial = mat(
    new MeshBasicMaterial({ color: COLOR.orange, transparent: true, depthWrite: false }),
  );
  const ring = new Mesh(geo(new RingGeometry(0.72, 0.8, 48)), ringMaterial);
  ring.position.set(FROZEN_X, PLATFORM_TOP + 0.01, FROZEN_Z);
  ring.rotation.x = -Math.PI / 2;
  ring.visible = false;
  scene.add(ring);

  // Argus's scan, from its eyes down to the pod it is reading.
  const scanMaterial = mat(
    new MeshBasicMaterial({
      color: COLOR.glow,
      transparent: true,
      opacity: 0,
      side: DoubleSide,
      depthWrite: false,
    }),
  );
  const scan = new Mesh(geo(new ConeGeometry(0.78, 1, 40, 1, true)), scanMaterial);
  scan.visible = false;
  scene.add(scan);

  // ── Argus: an owl made of a few shapes, facing the viewer ────────────────────
  const owl = new Group();
  owl.position.copy(OWL_HOME);
  owl.rotation.y = FACING;
  const ink = standard(COLOR.ink, 0.45);
  owl.add(mesh(geo(new RoundedBoxGeometry(1.0, 0.92, 0.78, 3, 0.3)), ink));
  const earGeometry = geo(new ConeGeometry(0.13, 0.34, 4));
  for (const x of [-0.3, 0.3]) {
    const ear = mesh(earGeometry, ink, { cast: true, receive: false });
    ear.position.set(x, 0.55, 0);
    ear.rotation.z = x > 0 ? -0.35 : 0.35;
    owl.add(ear);
  }
  const eyes = new Group();
  eyes.position.set(0, 0.08, 0.4);
  const eyeWhite = standard(COLOR.white, 0.3);
  const pupil = standard(COLOR.orange, 0.4, COLOR.glow, 0.55);
  const eyeGeometry = geo(new CylinderGeometry(0.19, 0.19, 0.04, 28));
  const pupilGeometry = geo(new CylinderGeometry(0.1, 0.1, 0.03, 24));
  for (const x of [-0.21, 0.21]) {
    const eye = new Group();
    eye.position.x = x;
    eye.rotation.x = Math.PI / 2;
    eye.add(mesh(eyeGeometry, eyeWhite, { cast: false, receive: false }));
    const iris = mesh(pupilGeometry, pupil, { cast: false, receive: false });
    iris.position.y = 0.025;
    eye.add(iris);
    eyes.add(eye);
  }
  owl.add(eyes);
  const beak = mesh(geo(new ConeGeometry(0.07, 0.16, 4)), standard(COLOR.orange, 0.5, COLOR.glow, 0.4), {
    cast: false,
    receive: false,
  });
  beak.position.set(0, -0.14, 0.41);
  beak.rotation.x = Math.PI;
  owl.add(beak);
  scene.add(owl);

  // ── The customers' requests: one instanced mesh for all of them ──────────────
  const packets = new InstancedMesh(
    geo(new SphereGeometry(0.085, 10, 8)),
    mat(new MeshStandardMaterial({ roughness: 0.4 })),
    MAX_PACKETS,
  );
  packets.frustumCulled = false;
  scene.add(packets);

  // Everything a frame changes lives here, so a frame allocates nothing.
  const routes = PODS.map(([x, z]) => route(x, z));
  const sim = {
    clock: 0,
    spawnClock: 0,
    nextPod: 0,
    step: -1,
    ready: false,
    progress: new Float32Array(MAX_PACKETS),
    target: new Int8Array(MAX_PACKETS).fill(-1),
    fall: new Float32Array(MAX_PACKETS * 5), // x, y, z, vy, age (-1: flying)
    lastHit: new Float32Array(PODS.length).fill(-10),
  };
  const dummy = new Object3D();
  for (let i = 0; i < MAX_PACKETS; i += 1) {
    dummy.scale.setScalar(0);
    dummy.updateMatrix();
    packets.setMatrixAt(i, dummy.matrix);
    packets.setColorAt(i, COLOR.orange);
    sim.fall[i * 5 + 4] = -1;
  }

  function moveTraffic(t: number, dt: number) {
    sim.spawnClock += dt;
    while (sim.spawnClock >= SPAWN_EVERY) {
      sim.spawnClock -= SPAWN_EVERY;
      const free = sim.target.indexOf(-1);
      if (free === -1) break;
      let pod = sim.nextPod;
      for (let tries = 0; tries < PODS.length && !inService(pod, t); tries += 1) {
        pod = (pod + 1) % PODS.length;
      }
      sim.nextPod = (pod + 1) % PODS.length;
      sim.target[free] = pod;
      sim.progress[free] = 0;
      sim.fall[free * 5 + 4] = -1;
    }

    for (let i = 0; i < MAX_PACKETS; i += 1) {
      const pod = sim.target[i] ?? -1;
      const f = i * 5;
      if (pod === -1) {
        dummy.scale.setScalar(0);
      } else if ((sim.fall[f + 4] ?? -1) >= 0) {
        // A failed request: it drops out of the stream and fades.
        const vy = (sim.fall[f + 3] ?? 0) - 9 * dt;
        sim.fall[f + 3] = vy;
        sim.fall[f + 1] = (sim.fall[f + 1] ?? 0) + vy * dt;
        sim.fall[f] = (sim.fall[f] ?? 0) + 0.6 * dt;
        const age = (sim.fall[f + 4] ?? 0) + dt;
        sim.fall[f + 4] = age;
        dummy.position.set(sim.fall[f] ?? 0, sim.fall[f + 1] ?? 0, sim.fall[f + 2] ?? 0);
        dummy.scale.setScalar(Math.max(0, 1 - age / FALL_SECONDS));
        if (age >= FALL_SECONDS) sim.target[i] = -1;
      } else {
        const progress = (sim.progress[i] ?? 0) + dt / TRIP_SECONDS;
        sim.progress[i] = progress;
        const points = routes[pod];
        if (progress >= 1 || !points) {
          if (pod === FROZEN && frozenAt(t)) {
            sim.fall[f] = FROZEN_X;
            sim.fall[f + 1] = POD_Y + 0.75;
            sim.fall[f + 2] = FROZEN_Z;
            sim.fall[f + 3] = 1.2;
            sim.fall[f + 4] = 0;
            packets.setColorAt(i, COLOR.ink);
          } else {
            sim.lastHit[pod] = sim.clock;
            sim.target[i] = -1;
            packets.setColorAt(i, COLOR.orange);
          }
          dummy.scale.setScalar(0);
        } else {
          const at = progress * SAMPLES;
          const k = Math.floor(at);
          const frac = at - k;
          const a = k * 3;
          const b = Math.min(k + 1, SAMPLES) * 3;
          dummy.position.set(
            (points[a] ?? 0) + ((points[b] ?? 0) - (points[a] ?? 0)) * frac,
            (points[a + 1] ?? 0) + ((points[b + 1] ?? 0) - (points[a + 1] ?? 0)) * frac,
            (points[a + 2] ?? 0) + ((points[b + 2] ?? 0) - (points[a + 2] ?? 0)) * frac,
          );
          dummy.scale.setScalar(1);
          packets.setColorAt(i, COLOR.orange);
        }
      }
      dummy.updateMatrix();
      packets.setMatrixAt(i, dummy.matrix);
    }
    packets.instanceMatrix.needsUpdate = true;
    if (packets.instanceColor) packets.instanceColor.needsUpdate = true;
  }

  function movePods(t: number) {
    pods.forEach(({ group, body, light }, index) => {
      const flash = clamp01(1 - (sim.clock - (sim.lastHit[index] ?? -10)) / 0.3);
      let sink = 0;
      let scale = 1;
      let frozen = 0;
      if (index === FROZEN) {
        if (t >= T.dies && t < T.restart) {
          frozen = smooth(between(t, T.dies, T.dies + 0.4));
        } else if (t >= T.restart && t < T.rises) {
          const s = smooth(between(t, T.restart, T.rises));
          frozen = 1;
          sink = s;
          scale = 1 - 0.35 * s;
        } else if (t >= T.rises && t < T.verified) {
          const s = smooth(between(t, T.rises, T.verified));
          sink = 1 - s;
          scale = 0.65 + 0.35 * s;
        }
      }
      group.position.y = POD_Y - sink * 1.3;
      group.scale.setScalar(scale);
      group.rotation.z = frozen * -0.06;
      body.color.copy(COLOR.white).lerp(COLOR.frozen, frozen);
      if (index === FROZEN && t >= T.rises && t < T.verified) {
        light.color.copy(COLOR.glow);
        light.emissive.copy(COLOR.glow);
        light.emissiveIntensity = 1.6;
      } else if (frozen > 0) {
        // Its light is out.
        light.color.copy(COLOR.white).lerp(COLOR.ink, frozen);
        light.emissive.copy(COLOR.off);
        light.emissiveIntensity = 0;
      } else {
        light.color.copy(COLOR.white);
        light.emissive.copy(COLOR.white).lerp(COLOR.glow, flash);
        light.emissiveIntensity = 0.35 + 1.3 * flash;
      }
    });
  }

  function moveArgus(t: number) {
    const out = smooth(between(t, T.argus, T.scan));
    const back = smooth(between(t, T.verified + 0.4, T.home));
    owl.position.lerpVectors(OWL_HOME, OWL_WORK, t < T.verified + 0.4 ? out : 1 - back);
    owl.position.y += Math.sin(sim.clock * 1.7) * 0.07;
    owl.rotation.z = Math.sin(sim.clock * 1.1) * 0.03;
    const alert = t >= T.dies + 0.3 && t < T.home;
    // Bright enough to read as awake, low enough to stay orange.
    pupil.emissiveIntensity = alert ? 1.25 + Math.sin(sim.clock * 9) * 0.25 : 0.55;
    eyes.scale.y = sim.clock % 3.7 < 0.12 ? 0.12 : 1; // a blink

    const on = between(t, T.scan, T.scan + 0.25) * (1 - between(t, T.verified, T.verified + 0.35));
    scanMaterial.opacity = on * (0.2 + Math.sin(sim.clock * 11) * 0.04);
    scan.visible = on > 0.001;
    const top = owl.position.y - 0.42;
    const bottom = POD_Y + POD / 2;
    const height = Math.max(0.01, top - bottom);
    scan.position.set(FROZEN_X, bottom + height / 2, FROZEN_Z);
    scan.scale.set(1, height, 1);

    const p = between(t, T.rises, T.verified + 0.6);
    ring.visible = p > 0 && p < 1;
    ring.scale.setScalar(0.9 + 1.3 * p);
    ringMaterial.opacity = 0.9 * (1 - p);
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
    moveTraffic(t, dt);
    movePods(t);
    moveArgus(t);
    globe.rotation.y += dt * 0.25;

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
      camera.left = -width / 2;
      camera.right = width / 2;
      camera.top = height / 2;
      camera.bottom = -height / 2;
      camera.zoom = Math.min(width / 7.9, height / 7.0);
      camera.updateProjectionMatrix();
      if (frame === 0) renderer.render(scene, camera);
    },
    dispose() {
      disposed = true;
      cancelAnimationFrame(frame);
      frame = 0;
      geometries.forEach((g) => g.dispose());
      materials.forEach((m) => m.dispose());
      packets.dispose();
      renderer.dispose();
    },
  };
}
