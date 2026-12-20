import * as THREE from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import type { BuildingSummary, LegoBrick, LegoPayload, PartEntry } from './types';

interface StudItem {
  x: number;
  y: number;
  z: number;
  colorHex: string;
  ly: number;
}

const DIM_TARGET = new THREE.Color(0x232b38);

export class BlueprintView {
  private root: HTMLElement;
  private onBack: () => void;

  private canvas: HTMLCanvasElement;
  private titleEl: HTMLElement;
  private statsLine: HTMLElement;
  private layerSlider: HTMLInputElement;
  private layerValue: HTMLElement;
  private visibleBricksEl: HTMLElement;
  private playBtn: HTMLButtonElement;
  private prevStepBtn: HTMLButtonElement;
  private nextStepBtn: HTMLButtonElement;
  private instructionBtn: HTMLButtonElement;
  private studsBtn: HTMLButtonElement;
  private resetBtn: HTMLButtonElement;
  private partsToggleBtn: HTMLButtonElement;
  private partsCloseBtn: HTMLButtonElement;
  private partsPanel: HTMLElement;
  private partsListEl: HTMLElement;
  private partsTabStep: HTMLButtonElement;
  private partsTabTotal: HTMLButtonElement;
  private partsHeadingEl: HTMLElement;

  private inspector: HTMLElement;
  private inspectorBadge: HTMLElement;
  private inspectorClear: HTMLButtonElement;
  private swatchEl: HTMLElement;
  private partTitleEl: HTMLElement;
  private colorLabelEl: HTMLElement;
  private worldXyzEl: HTMLElement;
  private footprintEl: HTMLElement;
  private mcBlockEl: HTMLElement;

  private scene: THREE.Scene;
  private camera: THREE.PerspectiveCamera;
  private renderer: THREE.WebGLRenderer;
  private controls: OrbitControls;
  private highlightBox: THREE.LineSegments;
  private modelGroup: THREE.Group;

  private payload: LegoPayload | null = null;
  private opaqueMesh: THREE.InstancedMesh | null = null;
  private transMesh: THREE.InstancedMesh | null = null;
  private studMesh: THREE.InstancedMesh | null = null;

  private opaqueBricks: LegoBrick[] = [];
  private transBricks: LegoBrick[] = [];
  private studList: StudItem[] = [];
  private opaqueEndByLayer: number[] = [];
  private transEndByLayer: number[] = [];
  private studEndByLayer: number[] = [];
  private partsByLayer: PartEntry[][] = [];
  private totalParts: PartEntry[] = [];

  private currentLayer = 1;
  private maxLayer = 1;
  private isPlaying = false;
  private playAccumulator = 0;
  private showStuds = true;
  private instructionMode = true;
  private activePartsTab: 'step' | 'total' = 'step';

  private pinnedBrick: LegoBrick | null = null;
  private hoveredBrick: LegoBrick | null = null;
  private pointerDownPos = { x: 0, y: 0 };
  private activePointers = new Set<number>();
  private hadMultiTouch = false;
  private raycaster = new THREE.Raycaster();
  private pointer = new THREE.Vector2();
  private rafId: number | null = null;
  private lastTime = performance.now();
  private loadToken = 0;

  constructor(root: HTMLElement, onBack: () => void) {
    this.root = root;
    this.onBack = onBack;

    this.canvas = root.querySelector('#canvas') as HTMLCanvasElement;
    this.titleEl = root.querySelector('#bp-title') as HTMLElement;
    this.statsLine = root.querySelector('#stats-line') as HTMLElement;
    this.layerSlider = root.querySelector('#layer-slider') as HTMLInputElement;
    this.layerValue = root.querySelector('#layer-value') as HTMLElement;
    this.visibleBricksEl = root.querySelector('#visible-bricks') as HTMLElement;
    this.playBtn = root.querySelector('#play-btn') as HTMLButtonElement;
    this.prevStepBtn = root.querySelector('#prev-step-btn') as HTMLButtonElement;
    this.nextStepBtn = root.querySelector('#next-step-btn') as HTMLButtonElement;
    this.instructionBtn = root.querySelector('#instruction-btn') as HTMLButtonElement;
    this.studsBtn = root.querySelector('#studs-btn') as HTMLButtonElement;
    this.resetBtn = root.querySelector('#reset-btn') as HTMLButtonElement;
    this.partsToggleBtn = root.querySelector('#parts-toggle-btn') as HTMLButtonElement;
    this.partsCloseBtn = root.querySelector('#parts-close-btn') as HTMLButtonElement;
    this.partsPanel = root.querySelector('#parts-panel') as HTMLElement;
    this.partsListEl = root.querySelector('#parts-list') as HTMLElement;
    this.partsTabStep = root.querySelector('#parts-tab-step') as HTMLButtonElement;
    this.partsTabTotal = root.querySelector('#parts-tab-total') as HTMLButtonElement;
    this.partsHeadingEl = root.querySelector('#parts-heading') as HTMLElement;

    this.inspector = root.querySelector('#inspector') as HTMLElement;
    this.inspectorBadge = root.querySelector('#inspector-badge') as HTMLElement;
    this.inspectorClear = root.querySelector('#inspector-clear') as HTMLButtonElement;
    this.swatchEl = root.querySelector('#swatch') as HTMLElement;
    this.partTitleEl = root.querySelector('#part-title') as HTMLElement;
    this.colorLabelEl = root.querySelector('#color-label') as HTMLElement;
    this.worldXyzEl = root.querySelector('#world-xyz') as HTMLElement;
    this.footprintEl = root.querySelector('#footprint') as HTMLElement;
    this.mcBlockEl = root.querySelector('#mc-block') as HTMLElement;

    this.scene = new THREE.Scene();
    this.scene.background = new THREE.Color(0x0f131a);

    this.camera = new THREE.PerspectiveCamera(45, window.innerWidth / window.innerHeight, 0.5, 900);
    this.renderer = new THREE.WebGLRenderer({ canvas: this.canvas, antialias: true });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    this.renderer.setSize(window.innerWidth, window.innerHeight);
    this.renderer.shadowMap.enabled = true;
    this.renderer.shadowMap.type = THREE.PCFSoftShadowMap;
    this.renderer.toneMapping = THREE.ACESFilmicToneMapping;
    this.renderer.toneMappingExposure = 1.05;

    this.controls = new OrbitControls(this.camera, this.canvas);
    this.controls.enableDamping = true;
    this.controls.dampingFactor = 0.08;
    this.controls.maxPolarAngle = Math.PI * 0.495;

    // Studio lighting
    const hemi = new THREE.HemisphereLight(0xdce8ff, 0x2a303c, 0.95);
    this.scene.add(hemi);

    const dirLight = new THREE.DirectionalLight(0xfff8eb, 1.4);
    dirLight.position.set(65, 110, 70);
    dirLight.castShadow = true;
    dirLight.shadow.mapSize.set(2048, 2048);
    dirLight.shadow.camera.near = 10;
    dirLight.shadow.camera.far = 350;
    const dCam = 80;
    dirLight.shadow.camera.left = -dCam;
    dirLight.shadow.camera.right = dCam;
    dirLight.shadow.camera.top = dCam;
    dirLight.shadow.camera.bottom = -dCam;
    dirLight.shadow.bias = -0.0005;
    this.scene.add(dirLight);

    const rimLight = new THREE.DirectionalLight(0x88b4ff, 0.45);
    rimLight.position.set(-60, 50, -65);
    this.scene.add(rimLight);

    this.modelGroup = new THREE.Group();
    this.scene.add(this.modelGroup);

    const highlightGeo = new THREE.EdgesGeometry(new THREE.BoxGeometry(1, 1, 1));
    const highlightMat = new THREE.LineBasicMaterial({ color: 0xf5c518 });
    this.highlightBox = new THREE.LineSegments(highlightGeo, highlightMat);
    this.highlightBox.visible = false;
    this.scene.add(this.highlightBox);

    this.bindEvents();
  }

  public async openBuilding(building: BuildingSummary): Promise<void> {
    this.root.classList.remove('hidden');
    this.resizeRenderer();
    this.startLoop();

    const token = ++this.loadToken;
    this.isPlaying = false;
    this.playBtn.textContent = 'Play';
    this.pinnedBrick = null;
    this.hoveredBrick = null;
    this.showInspector(null, false);
    this.partsPanel.classList.toggle('open', window.innerWidth > 768);

    this.titleEl.textContent = building.name;
    this.statsLine.textContent = `Loading ${building.brickCount.toLocaleString()} bricks…`;
    this.clearModel();

    try {
      const res = await fetch(building.file);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = (await res.json()) as LegoPayload;
      if (token !== this.loadToken) return;
      this.buildDiorama(data);
    } catch (err) {
      if (token !== this.loadToken) return;
      this.statsLine.textContent = `Failed to load blueprint: ${String(err)}`;
    }
  }

  public hide(): void {
    this.isPlaying = false;
    this.playBtn.textContent = 'Play';
    this.root.classList.add('hidden');
    if (this.rafId !== null) {
      cancelAnimationFrame(this.rafId);
      this.rafId = null;
    }
  }

  private clearModel(): void {
    while (this.modelGroup.children.length > 0) {
      const child = this.modelGroup.children[0];
      this.modelGroup.remove(child);
      if (child instanceof THREE.Mesh) {
        child.geometry.dispose();
        if (Array.isArray(child.material)) {
          child.material.forEach((m) => m.dispose());
        } else {
          child.material.dispose();
        }
      }
    }
    this.opaqueMesh = null;
    this.transMesh = null;
    this.studMesh = null;
    this.opaqueBricks = [];
    this.transBricks = [];
    this.studList = [];
    this.payload = null;
  }

  private buildDiorama(data: LegoPayload): void {
    this.payload = data;
    const { size, stats } = data.meta;
    const halfX = size.x / 2;
    const halfZ = size.z / 2;

    // Baseplate
    const baseGeo = new THREE.BoxGeometry(size.x + 1.2, 0.5, size.z + 1.2);
    const baseMat = new THREE.MeshStandardMaterial({
      color: 0x1e2530,
      roughness: 0.7,
      metalness: 0.05,
    });
    const baseplate = new THREE.Mesh(baseGeo, baseMat);
    baseplate.position.set(0, -0.26, 0);
    baseplate.receiveShadow = true;
    this.modelGroup.add(baseplate);

    this.opaqueBricks = [];
    this.transBricks = [];
    this.studList = [];

    // Aggregate Step Parts List and Total Build BrickList
    const layerMaps: Map<string, PartEntry>[] = Array.from({ length: size.y }, () => new Map());
    const totalMap = new Map<string, PartEntry>();

    for (const b of data.bricks) {
      const dimLabel = `${Math.min(b.w, b.d)}×${Math.max(b.w, b.d)}`;
      const partLabel = `${dimLabel} ${b.partType.replace('_', ' ')}`;
      const key = `${partLabel}|${b.colorName}|${b.colorHex}`;

      if (b.y >= 0 && b.y < size.y) {
        const lm = layerMaps[b.y];
        const existing = lm.get(key);
        if (existing) existing.count += 1;
        else lm.set(key, { key, partLabel, colorName: b.colorName, colorHex: b.colorHex, count: 1 });
      }
      const tot = totalMap.get(key);
      if (tot) tot.count += 1;
      else totalMap.set(key, { key, partLabel, colorName: b.colorName, colorHex: b.colorHex, count: 1 });

      if (b.partType === 'trans_brick') {
        this.transBricks.push(b);
      } else {
        this.opaqueBricks.push(b);
        if (b.hasStuds) {
          for (let dx = 0; dx < b.w; dx++) {
            for (let dz = 0; dz < b.d; dz++) {
              this.studList.push({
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

    this.partsByLayer = layerMaps.map((m) =>
      [...m.values()].sort((a, b) => b.count - a.count || a.partLabel.localeCompare(b.partLabel))
    );
    this.totalParts = [...totalMap.values()].sort(
      (a, b) => b.count - a.count || a.partLabel.localeCompare(b.partLabel)
    );

    this.opaqueEndByLayer = new Array<number>(size.y).fill(0);
    this.transEndByLayer = new Array<number>(size.y).fill(0);
    this.studEndByLayer = new Array<number>(size.y).fill(0);

    let opCursor = 0;
    let trCursor = 0;
    let stCursor = 0;
    for (let ly = 0; ly < size.y; ly++) {
      while (opCursor < this.opaqueBricks.length && this.opaqueBricks[opCursor].y <= ly) opCursor++;
      while (trCursor < this.transBricks.length && this.transBricks[trCursor].y <= ly) trCursor++;
      while (stCursor < this.studList.length && this.studList[stCursor].ly <= ly) stCursor++;
      this.opaqueEndByLayer[ly] = opCursor;
      this.transEndByLayer[ly] = trCursor;
      this.studEndByLayer[ly] = stCursor;
    }

    const dummy = new THREE.Object3D();
    const boxGeo = new THREE.BoxGeometry(1, 1, 1);

    // Opaque bricks
    const opaqueMat = new THREE.MeshStandardMaterial({ roughness: 0.34, metalness: 0.04 });
    this.opaqueMesh = new THREE.InstancedMesh(boxGeo, opaqueMat, this.opaqueBricks.length);
    this.opaqueMesh.castShadow = true;
    this.opaqueMesh.receiveShadow = true;
    this.opaqueBricks.forEach((b, i) => {
      dummy.position.set(b.x + b.w / 2 - halfX, b.y + b.h / 2, b.z + b.d / 2 - halfZ);
      dummy.scale.set(b.w - 0.04, b.h - 0.02, b.d - 0.04);
      dummy.updateMatrix();
      this.opaqueMesh!.setMatrixAt(i, dummy.matrix);
    });
    this.opaqueMesh.instanceMatrix.needsUpdate = true;
    this.modelGroup.add(this.opaqueMesh);

    // Translucent bricks
    const transMat = new THREE.MeshPhysicalMaterial({
      transparent: true,
      opacity: 0.56,
      roughness: 0.14,
      metalness: 0.0,
      depthWrite: false,
    });
    this.transMesh = new THREE.InstancedMesh(boxGeo.clone(), transMat, this.transBricks.length);
    this.transBricks.forEach((b, i) => {
      dummy.position.set(b.x + b.w / 2 - halfX, b.y + b.h / 2, b.z + b.d / 2 - halfZ);
      dummy.scale.set(b.w - 0.04, b.h - 0.02, b.d - 0.04);
      dummy.updateMatrix();
      this.transMesh!.setMatrixAt(i, dummy.matrix);
    });
    this.transMesh.instanceMatrix.needsUpdate = true;
    this.modelGroup.add(this.transMesh);

    // Studs
    const studGeo = new THREE.CylinderGeometry(0.28, 0.28, 0.18, 10);
    const studMat = new THREE.MeshStandardMaterial({ roughness: 0.3, metalness: 0.05 });
    this.studMesh = new THREE.InstancedMesh(studGeo, studMat, this.studList.length);
    this.studList.forEach((s, i) => {
      dummy.position.set(s.x, s.y, s.z);
      dummy.scale.set(1, 1, 1);
      dummy.updateMatrix();
      this.studMesh!.setMatrixAt(i, dummy.matrix);
    });
    this.studMesh.instanceMatrix.needsUpdate = true;
    this.modelGroup.add(this.studMesh);

    let maxNonEmptyLayer = size.y;
    while (maxNonEmptyLayer > 1 && (this.partsByLayer[maxNonEmptyLayer - 1]?.length ?? 0) === 0) {
      maxNonEmptyLayer--;
    }

    this.maxLayer = maxNonEmptyLayer;
    this.layerSlider.min = '1';
    this.layerSlider.max = String(this.maxLayer);
    this.statsLine.textContent = `${stats.brickCount.toLocaleString()} bricks · ${size.x}×${this.maxLayer}×${size.z} · ${stats.packingRatio}× packed`;

    this.setLayer(this.maxLayer);
    this.resetCamera();
  }

  private applyLayerColors(): void {
    if (!this.payload) return;
    const activeLy = this.currentLayer - 1;
    const dimPrevious = this.instructionMode && this.currentLayer < this.maxLayer;
    const color = new THREE.Color();

    if (this.opaqueMesh) {
      const opCount = this.opaqueEndByLayer[activeLy] ?? 0;
      for (let i = 0; i < opCount; i++) {
        const b = this.opaqueBricks[i];
        color.set(b.colorHex);
        if (dimPrevious && b.y < activeLy) {
          color.lerp(DIM_TARGET, 0.52);
        } else if (dimPrevious && b.y === activeLy) {
          color.offsetHSL(0, 0.05, 0.06);
        }
        this.opaqueMesh.setColorAt(i, color);
      }
      if (this.opaqueMesh.instanceColor) this.opaqueMesh.instanceColor.needsUpdate = true;
    }

    if (this.transMesh) {
      const trCount = this.transEndByLayer[activeLy] ?? 0;
      for (let i = 0; i < trCount; i++) {
        const b = this.transBricks[i];
        color.set(b.colorHex);
        if (dimPrevious && b.y < activeLy) {
          color.lerp(DIM_TARGET, 0.5);
        }
        this.transMesh.setColorAt(i, color);
      }
      if (this.transMesh.instanceColor) this.transMesh.instanceColor.needsUpdate = true;
    }

    if (this.studMesh) {
      const stCount = this.studEndByLayer[activeLy] ?? 0;
      for (let i = 0; i < stCount; i++) {
        const s = this.studList[i];
        color.set(s.colorHex);
        if (dimPrevious && s.ly < activeLy) {
          color.lerp(DIM_TARGET, 0.52);
        } else if (dimPrevious && s.ly === activeLy) {
          color.offsetHSL(0, 0.05, 0.06);
        }
        this.studMesh.setColorAt(i, color);
      }
      if (this.studMesh.instanceColor) this.studMesh.instanceColor.needsUpdate = true;
    }
  }

  private setLayer(layer: number): void {
    if (!this.payload) return;
    const maxLayer = this.maxLayer;
    this.currentLayer = Math.max(1, Math.min(maxLayer, layer));
    this.layerSlider.value = String(this.currentLayer);

    const worldY = this.payload.meta.origin.y + this.currentLayer - 1;
    this.layerValue.textContent = `Step ${this.currentLayer}/${maxLayer} (Y=${worldY})`;

    const idx = this.currentLayer - 1;
    const opCount = this.opaqueEndByLayer[idx] ?? 0;
    const trCount = this.transEndByLayer[idx] ?? 0;
    const stCount = this.studEndByLayer[idx] ?? 0;

    if (this.opaqueMesh) this.opaqueMesh.count = opCount;
    if (this.transMesh) this.transMesh.count = trCount;
    if (this.studMesh) this.studMesh.count = this.showStuds ? stCount : 0;

    this.applyLayerColors();

    const stepCount = (this.partsByLayer[idx] ?? []).reduce((acc, p) => acc + p.count, 0);
    this.visibleBricksEl.textContent = `${(opCount + trCount).toLocaleString()} / ${this.payload.bricks.length.toLocaleString()} bricks (${stepCount} in step)`;

    this.renderPartsList();
  }

  private renderPartsList(): void {
    if (!this.payload) return;
    const idx = this.currentLayer - 1;
    const worldY = this.payload.meta.origin.y + idx;

    this.partsTabStep.classList.toggle('active', this.activePartsTab === 'step');
    this.partsTabTotal.classList.toggle('active', this.activePartsTab === 'total');

    const entries = this.activePartsTab === 'step' ? (this.partsByLayer[idx] ?? []) : this.totalParts;
    const totalCount = entries.reduce((sum, p) => sum + p.count, 0);

    this.partsHeadingEl.textContent =
      this.activePartsTab === 'step'
        ? `Step ${this.currentLayer} (Y=${worldY}) · ${totalCount.toLocaleString()} pcs`
        : `Full Build · ${totalCount.toLocaleString()} pcs`;

    this.partsListEl.innerHTML = '';
    if (entries.length === 0) {
      const empty = document.createElement('div');
      empty.className = 'empty-state';
      empty.textContent = 'No new bricks placed on this layer.';
      this.partsListEl.appendChild(empty);
      return;
    }

    for (const p of entries) {
      const row = document.createElement('div');
      row.className = 'part-row';
      const safeHex = /^#[0-9a-fA-F]{3,8}$/.test(p.colorHex) ? p.colorHex : '#8892a4';
      row.innerHTML = `
        <span class="part-swatch" style="background:${safeHex}"></span>
        <div class="part-info">
          <div class="part-name">${this.escapeHtml(p.partLabel)}</div>
          <div class="part-color">${this.escapeHtml(p.colorName)}</div>
        </div>
        <span class="part-qty">×${p.count.toLocaleString()}</span>
      `;
      this.partsListEl.appendChild(row);
    }
  }

  private resetCamera(): void {
    if (!this.payload) return;
    const { x, y, z } = this.payload.meta.size;
    const aspect = Math.max(0.4, this.camera.aspect);
    const portraitScale = aspect < 1 ? 1 / Math.sqrt(aspect) : 1;
    const span = Math.max(x, z, y * 0.8, 12) * portraitScale;
    this.controls.target.set(0, y * 0.3, 0);
    this.camera.position.set(span * 1.15, Math.max(y * 1.1, span * 0.85), span * 1.15);
    this.controls.update();
  }

  private showInspector(brick: LegoBrick | null, pinned: boolean): void {
    if (!brick || !this.payload) {
      this.inspector.classList.add('hidden');
      this.highlightBox.visible = false;
      return;
    }

    this.inspector.classList.remove('hidden');
    this.inspectorBadge.textContent = pinned ? 'Selected' : 'Hover';
    this.inspectorClear.classList.toggle('hidden', !pinned);

    const dimLabel = `${Math.min(brick.w, brick.d)}×${Math.max(brick.w, brick.d)}`;
    const nicePart = brick.partType.replace('_', ' ');
    this.swatchEl.style.backgroundColor = brick.colorHex;
    this.partTitleEl.textContent = `${dimLabel} ${nicePart}`;
    this.colorLabelEl.textContent = `${brick.colorName} (${brick.colorHex})`;

    const wx = this.payload.meta.origin.x + brick.x;
    const wy = this.payload.meta.origin.y + brick.y;
    const wz = this.payload.meta.origin.z + brick.z;
    this.worldXyzEl.textContent = `${wx}, ${wy}, ${wz}`;
    this.footprintEl.textContent = `${brick.w}×${brick.d} × ${brick.h}h`;
    this.mcBlockEl.textContent = brick.block;

    const halfX = this.payload.meta.size.x / 2;
    const halfZ = this.payload.meta.size.z / 2;
    this.highlightBox.position.set(
      brick.x + brick.w / 2 - halfX,
      brick.y + brick.h / 2,
      brick.z + brick.d / 2 - halfZ
    );
    this.highlightBox.scale.set(brick.w + 0.04, brick.h + 0.04, brick.d + 0.04);
    this.highlightBox.visible = true;
  }

  private pickBrick(clientX: number, clientY: number): LegoBrick | null {
    if (!this.opaqueMesh || !this.transMesh) return null;
    const rect = this.canvas.getBoundingClientRect();
    this.pointer.x = ((clientX - rect.left) / rect.width) * 2 - 1;
    this.pointer.y = -((clientY - rect.top) / rect.height) * 2 + 1;

    this.raycaster.setFromCamera(this.pointer, this.camera);
    const hits = this.raycaster.intersectObjects([this.opaqueMesh, this.transMesh], false);
    if (hits.length === 0) return null;

    const hit = hits[0];
    if (hit.instanceId === undefined) return null;
    if (hit.object === this.opaqueMesh) {
      return this.opaqueBricks[hit.instanceId] ?? null;
    }
    return this.transBricks[hit.instanceId] ?? null;
  }

  private resizeRenderer(): void {
    const w = window.innerWidth;
    const h = window.innerHeight;
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
    this.renderer.setSize(w, h);
  }

  private startLoop(): void {
    if (this.rafId !== null) return;
    this.lastTime = performance.now();
    const animate = (now: number) => {
      this.rafId = requestAnimationFrame(animate);
      const dt = Math.min(0.1, (now - this.lastTime) / 1000);
      this.lastTime = now;

      if (this.isPlaying && this.payload) {
        this.playAccumulator += dt;
        if (this.playAccumulator >= 0.35) {
          this.playAccumulator = 0;
          if (this.currentLayer < this.maxLayer) {
            this.setLayer(this.currentLayer + 1);
          } else {
            this.isPlaying = false;
            this.playBtn.textContent = 'Play';
          }
        }
      }

      this.controls.update();
      this.renderer.render(this.scene, this.camera);
    };
    this.rafId = requestAnimationFrame(animate);
  }

  private bindEvents(): void {
    this.root.querySelector('#back-to-map-btn')?.addEventListener('click', () => {
      this.onBack();
    });

    this.layerSlider.addEventListener('input', () => {
      this.isPlaying = false;
      this.playBtn.textContent = 'Play';
      this.setLayer(Number(this.layerSlider.value));
    });

    this.prevStepBtn.addEventListener('click', () => {
      this.isPlaying = false;
      this.playBtn.textContent = 'Play';
      this.setLayer(this.currentLayer - 1);
    });

    this.nextStepBtn.addEventListener('click', () => {
      this.isPlaying = false;
      this.playBtn.textContent = 'Play';
      this.setLayer(this.currentLayer + 1);
    });

    this.playBtn.addEventListener('click', () => {
      if (!this.payload) return;
      if (!this.isPlaying && this.currentLayer >= this.maxLayer) {
        this.setLayer(1);
      }
      this.isPlaying = !this.isPlaying;
      this.playBtn.textContent = this.isPlaying ? 'Pause' : 'Play';
    });

    this.instructionBtn.addEventListener('click', () => {
      this.instructionMode = !this.instructionMode;
      this.instructionBtn.textContent = this.instructionMode ? 'Highlight: On' : 'Highlight: Off';
      this.instructionBtn.classList.toggle('btn-active', this.instructionMode);
      if (this.instructionMode && this.payload && this.currentLayer === this.maxLayer && this.maxLayer > 1) {
        this.setLayer(1);
      } else {
        this.applyLayerColors();
      }
    });

    this.studsBtn.addEventListener('click', () => {
      this.showStuds = !this.showStuds;
      this.studsBtn.textContent = this.showStuds ? 'Studs: On' : 'Studs: Off';
      this.setLayer(this.currentLayer);
    });

    this.resetBtn.addEventListener('click', () => this.resetCamera());

    this.partsToggleBtn.addEventListener('click', () => {
      const opening = !this.partsPanel.classList.contains('open');
      this.partsPanel.classList.toggle('open', opening);
      if (opening && window.innerWidth <= 768 && this.pinnedBrick) {
        this.pinnedBrick = null;
        this.showInspector(null, false);
      }
    });

    this.partsCloseBtn.addEventListener('click', () => {
      this.partsPanel.classList.remove('open');
    });

    this.partsTabStep.addEventListener('click', () => {
      this.activePartsTab = 'step';
      this.renderPartsList();
    });
    this.partsTabTotal.addEventListener('click', () => {
      this.activePartsTab = 'total';
      this.renderPartsList();
    });

    this.inspectorClear.addEventListener('click', () => {
      this.pinnedBrick = null;
      this.showInspector(this.hoveredBrick, false);
    });

    this.canvas.addEventListener('pointerdown', (e) => {
      this.activePointers.add(e.pointerId);
      if (this.activePointers.size > 1) {
        this.hadMultiTouch = true;
      } else {
        this.pointerDownPos = { x: e.clientX, y: e.clientY };
      }
    });

    this.canvas.addEventListener('pointerup', (e) => {
      this.activePointers.delete(e.pointerId);
      const wasMulti = this.hadMultiTouch;
      if (this.activePointers.size === 0) {
        this.hadMultiTouch = false;
      }
      if (wasMulti) return;
      const dist = Math.hypot(e.clientX - this.pointerDownPos.x, e.clientY - this.pointerDownPos.y);
      const tapThreshold = e.pointerType === 'touch' ? 10 : 5;
      if (dist > tapThreshold) return;
      const hit = this.pickBrick(e.clientX, e.clientY);
      this.pinnedBrick = hit;
      if (hit && window.innerWidth <= 768) {
        this.partsPanel.classList.remove('open');
      }
      this.showInspector(this.pinnedBrick, Boolean(this.pinnedBrick));
    });

    this.canvas.addEventListener('pointercancel', (e) => {
      this.activePointers.delete(e.pointerId);
      if (this.activePointers.size === 0) {
        this.hadMultiTouch = false;
      }
    });

    this.canvas.addEventListener('pointermove', (e) => {
      if (e.pointerType !== 'mouse' || this.pinnedBrick) return;
      const hit = this.pickBrick(e.clientX, e.clientY);
      if (hit !== this.hoveredBrick) {
        this.hoveredBrick = hit;
        this.showInspector(this.hoveredBrick, false);
      }
    });

    window.addEventListener('resize', () => {
      if (!this.root.classList.contains('hidden')) {
        this.resizeRenderer();
      }
    });
  }

  private escapeHtml(str: string): string {
    return str
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }
}
