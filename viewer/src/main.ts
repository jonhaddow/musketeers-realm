import * as THREE from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';

interface LegoBrick {
  x: number;
  y: number;
  z: number;
  w: number;
  d: number;
  h: number;
  colorHex: string;
  colorName: string;
  partType: string;
  hasStuds: boolean;
  block: string;
}

interface LegoPayload {
  meta: {
    name: string;
    origin: { x: number; y: number; z: number };
    worldBounds: {
      xMin: number;
      xMax: number;
      yMin: number;
      yMax: number;
      zMin: number;
      zMax: number;
    };
    size: { x: number; y: number; z: number };
    stats: {
      rawVoxels: number;
      visibleVoxels: number;
      culledVoxels: number;
      brickCount: number;
      packingRatio: number;
    };
  };
  bricks: LegoBrick[];
}

const canvas = document.getElementById('canvas') as HTMLCanvasElement;
const statsLine = document.getElementById('stats-line') as HTMLParagraphElement;
const layerSlider = document.getElementById('layer-slider') as HTMLInputElement;
const layerValue = document.getElementById('layer-value') as HTMLElement;
const visibleBricksEl = document.getElementById('visible-bricks') as HTMLSpanElement;
const playBtn = document.getElementById('play-btn') as HTMLButtonElement;
const studsBtn = document.getElementById('studs-btn') as HTMLButtonElement;
const resetBtn = document.getElementById('reset-btn') as HTMLButtonElement;

const inspector = document.getElementById('inspector') as HTMLElement;
const inspectorBadge = document.getElementById('inspector-badge') as HTMLSpanElement;
const inspectorClear = document.getElementById('inspector-clear') as HTMLButtonElement;
const swatchEl = document.getElementById('swatch') as HTMLSpanElement;
const partTitleEl = document.getElementById('part-title') as HTMLDivElement;
const colorLabelEl = document.getElementById('color-label') as HTMLDivElement;
const worldXyzEl = document.getElementById('world-xyz') as HTMLElement;
const footprintEl = document.getElementById('footprint') as HTMLElement;
const mcBlockEl = document.getElementById('mc-block') as HTMLElement;

// Scene, camera, renderer
const scene = new THREE.Scene();
scene.background = new THREE.Color(0x0f131a);

const camera = new THREE.PerspectiveCamera(45, window.innerWidth / window.innerHeight, 0.5, 500);
const renderer = new THREE.WebGLRenderer({ canvas, antialias: true });
renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
renderer.setSize(window.innerWidth, window.innerHeight);
renderer.shadowMap.enabled = true;
renderer.shadowMap.type = THREE.PCFSoftShadowMap;
renderer.toneMapping = THREE.ACESFilmicToneMapping;
renderer.toneMappingExposure = 1.05;

const controls = new OrbitControls(camera, canvas);
controls.enableDamping = true;
controls.dampingFactor = 0.08;
controls.maxPolarAngle = Math.PI * 0.495;

// Studio lighting
const hemi = new THREE.HemisphereLight(0xdce8ff, 0x2a303c, 0.9);
scene.add(hemi);

const dirLight = new THREE.DirectionalLight(0xfff8eb, 1.4);
dirLight.position.set(55, 95, 60);
dirLight.castShadow = true;
dirLight.shadow.mapSize.set(2048, 2048);
dirLight.shadow.camera.near = 10;
dirLight.shadow.camera.far = 250;
const dCam = 55;
dirLight.shadow.camera.left = -dCam;
dirLight.shadow.camera.right = dCam;
dirLight.shadow.camera.top = dCam;
dirLight.shadow.camera.bottom = -dCam;
dirLight.shadow.bias = -0.0005;
scene.add(dirLight);

const rimLight = new THREE.DirectionalLight(0x88b4ff, 0.45);
rimLight.position.set(-50, 40, -55);
scene.add(rimLight);

// Selection highlight wireframe
const highlightGeo = new THREE.EdgesGeometry(new THREE.BoxGeometry(1, 1, 1));
const highlightMat = new THREE.LineBasicMaterial({ color: 0xf5c518 });
const highlightBox = new THREE.LineSegments(highlightGeo, highlightMat);
highlightBox.visible = false;
scene.add(highlightBox);

let payload: LegoPayload | null = null;
let opaqueMesh: THREE.InstancedMesh | null = null;
let transMesh: THREE.InstancedMesh | null = null;
let studMesh: THREE.InstancedMesh | null = null;

let opaqueBricks: LegoBrick[] = [];
let transBricks: LegoBrick[] = [];
let opaqueEndByLayer: number[] = [];
let transEndByLayer: number[] = [];
let studEndByLayer: number[] = [];

let currentLayer = 1;
let isPlaying = false;
let playAccumulator = 0;
let showStuds = true;

let pinnedBrick: LegoBrick | null = null;
let hoveredBrick: LegoBrick | null = null;

const raycaster = new THREE.Raycaster();
const pointer = new THREE.Vector2();
let pointerDownPos = { x: 0, y: 0 };

function resetCamera(): void {
  if (!payload) return;
  const { x, y, z } = payload.meta.size;
  controls.target.set(0, y * 0.28, 0);
  camera.position.set(x * 0.95, y * 1.15 + 24, z * 0.95);
  controls.update();
}

function setLayer(layer: number): void {
  if (!payload) return;
  const maxLayer = payload.meta.size.y;
  currentLayer = Math.max(1, Math.min(maxLayer, layer));
  layerSlider.value = String(currentLayer);

  const worldY = payload.meta.origin.y + currentLayer - 1;
  layerValue.textContent = `${currentLayer}/${maxLayer} (Y=${worldY})`;

  const idx = currentLayer - 1;
  const opCount = opaqueEndByLayer[idx] ?? 0;
  const trCount = transEndByLayer[idx] ?? 0;
  const stCount = studEndByLayer[idx] ?? 0;

  if (opaqueMesh) opaqueMesh.count = opCount;
  if (transMesh) transMesh.count = trCount;
  if (studMesh) studMesh.count = showStuds ? stCount : 0;

  visibleBricksEl.textContent = `${(opCount + trCount).toLocaleString()} / ${payload.bricks.length.toLocaleString()} bricks`;
}

function showInspector(brick: LegoBrick | null, pinned: boolean): void {
  if (!brick || !payload) {
    inspector.classList.add('hidden');
    highlightBox.visible = false;
    return;
  }

  inspector.classList.remove('hidden');
  inspectorBadge.textContent = pinned ? 'Selected' : 'Hover';
  inspectorClear.classList.toggle('hidden', !pinned);

  const dimLabel = `${Math.min(brick.w, brick.d)}×${Math.max(brick.w, brick.d)}`;
  const nicePart = brick.partType.replace('_', ' ');
  swatchEl.style.backgroundColor = brick.colorHex;
  partTitleEl.textContent = `${dimLabel} ${nicePart}`;
  colorLabelEl.textContent = `${brick.colorName} (${brick.colorHex})`;

  const wx = payload.meta.origin.x + brick.x;
  const wy = payload.meta.origin.y + brick.y;
  const wz = payload.meta.origin.z + brick.z;
  worldXyzEl.textContent = `${wx}, ${wy}, ${wz}`;
  footprintEl.textContent = `${brick.w}×${brick.d} × ${brick.h}h`;
  mcBlockEl.textContent = brick.block;

  const halfX = payload.meta.size.x / 2;
  const halfZ = payload.meta.size.z / 2;
  highlightBox.position.set(
    brick.x + brick.w / 2 - halfX,
    brick.y + brick.h / 2,
    brick.z + brick.d / 2 - halfZ
  );
  highlightBox.scale.set(brick.w + 0.04, brick.h + 0.04, brick.d + 0.04);
  highlightBox.visible = true;
}

function buildDiorama(data: LegoPayload): void {
  payload = data;
  const { size, stats } = data.meta;
  const halfX = size.x / 2;
  const halfZ = size.z / 2;

  // Baseplate under the 64x64 diorama
  const baseGeo = new THREE.BoxGeometry(size.x + 1.2, 0.5, size.z + 1.2);
  const baseMat = new THREE.MeshStandardMaterial({
    color: 0x1e2530,
    roughness: 0.7,
    metalness: 0.05,
  });
  const baseplate = new THREE.Mesh(baseGeo, baseMat);
  baseplate.position.set(0, -0.26, 0);
  baseplate.receiveShadow = true;
  scene.add(baseplate);

  opaqueBricks = [];
  transBricks = [];
  const studList: { x: number; y: number; z: number; colorHex: string; ly: number }[] = [];

  for (const b of data.bricks) {
    if (b.partType === 'trans_brick') {
      transBricks.push(b);
    } else {
      opaqueBricks.push(b);
      if (b.hasStuds) {
        for (let dx = 0; dx < b.w; dx++) {
          for (let dz = 0; dz < b.d; dz++) {
            studList.push({
              x: b.x + dx + 0.5 - halfX,
              y: b.y + b.h + 0.08,
              z: b.z + dz + 0.5 - halfZ,
              colorHex: b.colorHex,
              ly: b.y,
            });
          }
        }
      }
    }
  }

  // Bricks are already sorted by y ascending in the JSON
  opaqueEndByLayer = new Array<number>(size.y).fill(0);
  transEndByLayer = new Array<number>(size.y).fill(0);
  studEndByLayer = new Array<number>(size.y).fill(0);

  let opCursor = 0;
  let trCursor = 0;
  let stCursor = 0;
  for (let ly = 0; ly < size.y; ly++) {
    while (opCursor < opaqueBricks.length && opaqueBricks[opCursor].y <= ly) opCursor++;
    while (trCursor < transBricks.length && transBricks[trCursor].y <= ly) trCursor++;
    while (stCursor < studList.length && studList[stCursor].ly <= ly) stCursor++;
    opaqueEndByLayer[ly] = opCursor;
    transEndByLayer[ly] = trCursor;
    studEndByLayer[ly] = stCursor;
  }

  const dummy = new THREE.Object3D();
  const color = new THREE.Color();

  // Opaque InstancedMesh
  const boxGeo = new THREE.BoxGeometry(1, 1, 1);
  const opaqueMat = new THREE.MeshStandardMaterial({
    roughness: 0.34,
    metalness: 0.04,
  });
  opaqueMesh = new THREE.InstancedMesh(boxGeo, opaqueMat, opaqueBricks.length);
  opaqueMesh.castShadow = true;
  opaqueMesh.receiveShadow = true;
  opaqueBricks.forEach((b, i) => {
    dummy.position.set(b.x + b.w / 2 - halfX, b.y + b.h / 2, b.z + b.d / 2 - halfZ);
    dummy.scale.set(b.w - 0.04, b.h - 0.02, b.d - 0.04);
    dummy.updateMatrix();
    opaqueMesh!.setMatrixAt(i, dummy.matrix);
    color.set(b.colorHex);
    opaqueMesh!.setColorAt(i, color);
  });
  opaqueMesh.instanceMatrix.needsUpdate = true;
  if (opaqueMesh.instanceColor) opaqueMesh.instanceColor.needsUpdate = true;
  scene.add(opaqueMesh);

  // Translucent InstancedMesh
  const transMat = new THREE.MeshPhysicalMaterial({
    transparent: true,
    opacity: 0.56,
    roughness: 0.14,
    metalness: 0.0,
    depthWrite: false,
  });
  transMesh = new THREE.InstancedMesh(boxGeo, transMat, transBricks.length);
  transBricks.forEach((b, i) => {
    dummy.position.set(b.x + b.w / 2 - halfX, b.y + b.h / 2, b.z + b.d / 2 - halfZ);
    dummy.scale.set(b.w - 0.04, b.h - 0.02, b.d - 0.04);
    dummy.updateMatrix();
    transMesh!.setMatrixAt(i, dummy.matrix);
    color.set(b.colorHex);
    transMesh!.setColorAt(i, color);
  });
  transMesh.instanceMatrix.needsUpdate = true;
  if (transMesh.instanceColor) transMesh.instanceColor.needsUpdate = true;
  scene.add(transMesh);

  // Studs InstancedMesh
  const studGeo = new THREE.CylinderGeometry(0.28, 0.28, 0.18, 10);
  const studMat = new THREE.MeshStandardMaterial({
    roughness: 0.3,
    metalness: 0.05,
  });
  studMesh = new THREE.InstancedMesh(studGeo, studMat, studList.length);
  studList.forEach((s, i) => {
    dummy.position.set(s.x, s.y, s.z);
    dummy.scale.set(1, 1, 1);
    dummy.updateMatrix();
    studMesh!.setMatrixAt(i, dummy.matrix);
    color.set(s.colorHex);
    studMesh!.setColorAt(i, color);
  });
  studMesh.instanceMatrix.needsUpdate = true;
  if (studMesh.instanceColor) studMesh.instanceColor.needsUpdate = true;
  scene.add(studMesh);

  // UI setup
  layerSlider.min = '1';
  layerSlider.max = String(size.y);
  statsLine.textContent = `${stats.brickCount.toLocaleString()} bricks · ${size.x}×${size.y}×${size.z} · ${stats.packingRatio}× packed`;

  setLayer(size.y);
  resetCamera();
}

function pickBrick(clientX: number, clientY: number): LegoBrick | null {
  if (!opaqueMesh || !transMesh) return null;
  const rect = canvas.getBoundingClientRect();
  pointer.x = ((clientX - rect.left) / rect.width) * 2 - 1;
  pointer.y = -((clientY - rect.top) / rect.height) * 2 + 1;

  raycaster.setFromCamera(pointer, camera);
  const hits = raycaster.intersectObjects([opaqueMesh, transMesh], false);
  if (hits.length === 0) return null;

  const hit = hits[0];
  if (hit.instanceId === undefined) return null;
  if (hit.object === opaqueMesh) {
    return opaqueBricks[hit.instanceId] ?? null;
  }
  return transBricks[hit.instanceId] ?? null;
}

// Event listeners
layerSlider.addEventListener('input', () => {
  isPlaying = false;
  playBtn.textContent = 'Play';
  setLayer(Number(layerSlider.value));
});

playBtn.addEventListener('click', () => {
  if (!payload) return;
  if (!isPlaying && currentLayer >= payload.meta.size.y) {
    setLayer(1);
  }
  isPlaying = !isPlaying;
  playBtn.textContent = isPlaying ? 'Pause' : 'Play';
});

studsBtn.addEventListener('click', () => {
  showStuds = !showStuds;
  studsBtn.textContent = showStuds ? 'Studs: On' : 'Studs: Off';
  setLayer(currentLayer);
});

resetBtn.addEventListener('click', resetCamera);

inspectorClear.addEventListener('click', () => {
  pinnedBrick = null;
  showInspector(hoveredBrick, false);
});

canvas.addEventListener('pointerdown', (e) => {
  pointerDownPos = { x: e.clientX, y: e.clientY };
});

canvas.addEventListener('pointerup', (e) => {
  const dist = Math.hypot(e.clientX - pointerDownPos.x, e.clientY - pointerDownPos.y);
  if (dist > 5) return; // drag/orbit, not click
  const hit = pickBrick(e.clientX, e.clientY);
  pinnedBrick = hit;
  showInspector(pinnedBrick, Boolean(pinnedBrick));
});

canvas.addEventListener('pointermove', (e) => {
  if (pinnedBrick) return;
  const hit = pickBrick(e.clientX, e.clientY);
  if (hit !== hoveredBrick) {
    hoveredBrick = hit;
    showInspector(hoveredBrick, false);
  }
});

window.addEventListener('resize', () => {
  camera.aspect = window.innerWidth / window.innerHeight;
  camera.updateProjectionMatrix();
  renderer.setSize(window.innerWidth, window.innerHeight);
});

// Animation loop
let lastTime = performance.now();
function animate(now: number): void {
  requestAnimationFrame(animate);
  const dt = (now - lastTime) / 1000;
  lastTime = now;

  if (isPlaying && payload) {
    playAccumulator += dt;
    if (playAccumulator >= 0.09) {
      playAccumulator = 0;
      if (currentLayer < payload.meta.size.y) {
        setLayer(currentLayer + 1);
      } else {
        isPlaying = false;
        playBtn.textContent = 'Play';
      }
    }
  }

  controls.update();
  renderer.render(scene, camera);
}
requestAnimationFrame(animate);

// Load exported diorama JSON
fetch('/slateport_lego.json')
  .then((res) => {
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return res.json() as Promise<LegoPayload>;
  })
  .then(buildDiorama)
  .catch((err) => {
    statsLine.textContent = `Failed to load slateport_lego.json: ${String(err)}`;
  });
