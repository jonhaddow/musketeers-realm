import type { BuildingSummary, TownManifest } from './types';

const COLOR_NAME_HEX: Record<string, string> = {
  White: '#F4F4F4',
  'Light Bluish Gray': '#A0A5A9',
  'Dark Bluish Gray': '#6C6E68',
  Black: '#1B2A34',
  Tan: '#E4CD9E',
  'Dark Tan': '#958A73',
  'Reddish Brown': '#582A12',
  'Dark Brown': '#352100',
  'Medium Nougat': '#D09168',
  'Bright Green': '#4B9F4A',
  'Dark Green': '#184632',
  'Sand Green': '#A0BCAC',
  'Olive Green': '#9B9A5A',
  'Bright Blue': '#0055BF',
  'Medium Azure': '#36AEBF',
  'Dark Blue': '#0A3463',
  'Bright Red': '#C91A09',
  'Dark Red': '#720E0F',
  Orange: '#FE8A18',
  Yellow: '#F2CD37',
  'Pearl Gold': '#B48455',
  'Dark Purple': '#81007B',
  Magenta: '#923978',
  'Bright Pink': '#FC97AC',
  Lime: '#BBE90B',
  Copper: '#B46A00',
  'Trans-Clear': '#D8EEFF',
  'Trans-Light Blue': '#2C9CE6',
  'Trans-Yellow': '#F5CD2F',
  'Trans-Orange': '#F08F1C',
};

const SVG_NS = 'http://www.w3.org/2000/svg';

export class TownMapView {
  private root: HTMLElement;
  private manifest: TownManifest;
  private onSelectBuilding: (building: BuildingSummary) => void;

  private viewportEl: HTMLElement;
  private stageEl: HTMLElement;
  private svgEl: SVGSVGElement;
  private tooltipEl: HTMLElement;
  private searchInput: HTMLInputElement;
  private listEl: HTMLElement;
  private countLabelEl: HTMLElement;
  private sidebarEl: HTMLElement;
  private sidebarBackdropEl: HTMLElement;
  private sidebarToggleBtn: HTMLButtonElement;
  private sidebarCloseBtn: HTMLButtonElement;
  private mobileCardEl: HTMLElement;
  private mobileCardTitleEl: HTMLElement;
  private mobileCardMetaEl: HTMLElement;
  private mobileCardSignEl: HTMLElement;
  private mobileCardOpenBtn: HTMLButtonElement;
  private mobileCardCloseBtn: HTMLButtonElement;

  private polyById = new Map<string, SVGPolygonElement>();
  private itemById = new Map<string, HTMLElement>();
  private selectedBuilding: BuildingSummary | null = null;

  // Pan & zoom state
  private scale = 1;
  private minScale = 0.25;
  private maxScale = 18;
  private tx = 0;
  private ty = 0;
  private isPanning = false;
  private panMoved = false;
  private panStart = { x: 0, y: 0, tx: 0, ty: 0 };
  private activePointers = new Map<number, { x: number; y: number }>();
  private pinchStartDist = 0;
  private pinchStartScale = 1;
  private pinchPrevMid: { x: number; y: number } | null = null;
  private lastViewportWidth = 0;

  constructor(
    root: HTMLElement,
    manifest: TownManifest,
    onSelectBuilding: (building: BuildingSummary) => void
  ) {
    this.root = root;
    this.manifest = manifest;
    this.onSelectBuilding = onSelectBuilding;

    this.viewportEl = root.querySelector('#map-viewport') as HTMLElement;
    this.stageEl = root.querySelector('#map-stage') as HTMLElement;
    this.svgEl = root.querySelector('#map-overlay') as unknown as SVGSVGElement;
    this.tooltipEl = root.querySelector('#map-tooltip') as HTMLElement;
    this.searchInput = root.querySelector('#building-search') as HTMLInputElement;
    this.listEl = root.querySelector('#building-list') as HTMLElement;
    this.countLabelEl = root.querySelector('#town-summary') as HTMLElement;
    this.sidebarEl = root.querySelector('#map-sidebar') as HTMLElement;
    this.sidebarBackdropEl = root.querySelector('#sidebar-backdrop') as HTMLElement;
    this.sidebarToggleBtn = root.querySelector('#sidebar-toggle') as HTMLButtonElement;
    this.sidebarCloseBtn = root.querySelector('#sidebar-close') as HTMLButtonElement;
    this.mobileCardEl = root.querySelector('#mobile-building-card') as HTMLElement;
    this.mobileCardTitleEl = root.querySelector('#mobile-card-title') as HTMLElement;
    this.mobileCardMetaEl = root.querySelector('#mobile-card-meta') as HTMLElement;
    this.mobileCardSignEl = root.querySelector('#mobile-card-sign') as HTMLElement;
    this.mobileCardOpenBtn = root.querySelector('#mobile-card-open') as HTMLButtonElement;
    this.mobileCardCloseBtn = root.querySelector('#mobile-card-close') as HTMLButtonElement;

    this.initMap();
    this.renderSidebar('');
    this.bindEvents();
    this.fitToViewport();
  }

  public show(): void {
    this.root.classList.remove('hidden');
    requestAnimationFrame(() => this.fitToViewport());
  }

  public hide(): void {
    this.root.classList.add('hidden');
    this.hideTooltip();
    this.setSidebarOpen(false);
    this.selectMobileBuilding(null);
  }

  private isTouchLayout(): boolean {
    return window.matchMedia('(pointer: coarse)').matches || window.innerWidth <= 768;
  }

  private setSidebarOpen(open: boolean): void {
    this.sidebarEl.classList.toggle('open', open);
    this.sidebarBackdropEl.classList.toggle('hidden', !open);
  }

  private selectMobileBuilding(b: BuildingSummary | null): void {
    if (this.selectedBuilding && this.selectedBuilding.id !== b?.id) {
      this.setHighlighted(this.selectedBuilding.id, false);
    }
    this.selectedBuilding = b;
    if (!b) {
      this.mobileCardEl.classList.add('hidden');
      return;
    }

    this.setHighlighted(b.id, true);
    const w = b.bounds.xMax - b.bounds.xMin + 1;
    const h = b.bounds.yMax - b.bounds.yMin + 1;
    const d = b.bounds.zMax - b.bounds.zMin + 1;
    this.mobileCardTitleEl.textContent = b.name;
    this.mobileCardMetaEl.textContent = `${b.brickCount.toLocaleString()} bricks · ${w}×${h}×${d}`;
    if (b.signs.length > 0) {
      this.mobileCardSignEl.textContent = b.signs[0].text;
      this.mobileCardSignEl.classList.remove('hidden');
    } else {
      this.mobileCardSignEl.classList.add('hidden');
    }
    this.mobileCardEl.classList.remove('hidden');
  }

  private initMap(): void {
    const { width, height, path } = this.manifest.image;
    const { xMin, zMin } = this.manifest.bounds;

    const totalBricks = this.manifest.buildings.reduce((s, b) => s + b.brickCount, 0);
    this.countLabelEl.textContent = `${this.manifest.buildings.length} buildings · ${totalBricks.toLocaleString()} LEGO bricks`;

    this.stageEl.style.width = `${width}px`;
    this.stageEl.style.height = `${height}px`;

    const imgEl = this.root.querySelector('#map-image') as HTMLImageElement;
    imgEl.src = path;
    imgEl.width = width;
    imgEl.height = height;

    this.svgEl.setAttribute('viewBox', `0 0 ${width} ${height}`);
    this.svgEl.innerHTML = '';
    this.polyById.clear();

    // Draw larger buildings first so smaller nested/adjacent ones stay clickable on top
    const ordered = [...this.manifest.buildings].sort((a, b) => b.brickCount - a.brickCount);
    for (const b of ordered) {
      const poly = document.createElementNS(SVG_NS, 'polygon');
      const pts =
        b.polygon.length >= 3
          ? b.polygon.map(([wx, wz]) => `${wx - xMin + 0.5},${wz - zMin + 0.5}`).join(' ')
          : [
              `${b.bounds.xMin - xMin},${b.bounds.zMin - zMin}`,
              `${b.bounds.xMax - xMin + 1},${b.bounds.zMin - zMin}`,
              `${b.bounds.xMax - xMin + 1},${b.bounds.zMax - zMin + 1}`,
              `${b.bounds.xMin - xMin},${b.bounds.zMax - zMin + 1}`,
            ].join(' ');

      poly.setAttribute('points', pts);
      poly.setAttribute('class', 'building-poly');
      poly.dataset.id = b.id;

      poly.addEventListener('pointerenter', (e) => {
        if (e.pointerType !== 'mouse') return;
        this.setHighlighted(b.id, true);
        this.showTooltip(b, e.clientX, e.clientY);
      });
      poly.addEventListener('pointermove', (e) => {
        if (e.pointerType !== 'mouse') return;
        this.moveTooltip(e.clientX, e.clientY);
      });
      poly.addEventListener('pointerleave', (e) => {
        if (e.pointerType !== 'mouse') return;
        if (this.selectedBuilding?.id !== b.id) {
          this.setHighlighted(b.id, false);
        }
        this.hideTooltip();
      });
      poly.addEventListener('click', (e) => {
        if (this.panMoved) return;
        e.stopPropagation();
        if (this.isTouchLayout()) {
          if (this.selectedBuilding?.id === b.id) {
            this.onSelectBuilding(b);
          } else {
            this.selectMobileBuilding(b);
          }
          return;
        }
        this.onSelectBuilding(b);
      });

      this.svgEl.appendChild(poly);
      this.polyById.set(b.id, poly);
    }
  }

  private renderSidebar(query: string): void {
    const q = query.trim().toLowerCase();
    const filtered = this.manifest.buildings.filter((b) => {
      if (!q) return true;
      if (b.name.toLowerCase().includes(q) || b.id.includes(q)) return true;
      return b.signs.some((s) => s.text.toLowerCase().includes(q));
    });

    this.listEl.innerHTML = '';
    this.itemById.clear();

    if (filtered.length === 0) {
      const empty = document.createElement('div');
      empty.className = 'empty-state';
      empty.textContent = 'No matching buildings found.';
      this.listEl.appendChild(empty);
      return;
    }

    for (const b of filtered) {
      const item = document.createElement('button');
      item.type = 'button';
      item.className = 'building-item';
      item.dataset.id = b.id;

      const w = b.bounds.xMax - b.bounds.xMin + 1;
      const h = b.bounds.yMax - b.bounds.yMin + 1;
      const d = b.bounds.zMax - b.bounds.zMin + 1;

      const swatchesHtml = b.topColors
        .slice(0, 4)
        .map((c) => {
          const hex = COLOR_NAME_HEX[c] ?? '#8892a4';
          return `<span class="mini-swatch" style="background:${hex}" title="${this.escapeHtml(c)}"></span>`;
        })
        .join('');

      item.innerHTML = `
        <div class="building-item-top">
          <span class="building-name">${this.escapeHtml(b.name)}</span>
          <span class="brick-pill">${b.brickCount.toLocaleString()}</span>
        </div>
        <div class="building-item-meta">
          <span>${w}×${h}×${d}</span>
          <span class="swatch-strip">${swatchesHtml}</span>
        </div>
      `;

      item.addEventListener('mouseenter', () => {
        this.setHighlighted(b.id, true);
      });
      item.addEventListener('mouseleave', () => {
        this.setHighlighted(b.id, false);
      });
      item.addEventListener('click', () => {
        this.setSidebarOpen(false);
        this.onSelectBuilding(b);
      });

      this.listEl.appendChild(item);
      this.itemById.set(b.id, item);
    }
  }

  private setHighlighted(id: string, active: boolean): void {
    const poly = this.polyById.get(id);
    if (poly) poly.classList.toggle('active', active);
    const item = this.itemById.get(id);
    if (item) item.classList.toggle('active', active);
  }

  private showTooltip(b: BuildingSummary, x: number, y: number): void {
    const w = b.bounds.xMax - b.bounds.xMin + 1;
    const h = b.bounds.yMax - b.bounds.yMin + 1;
    const d = b.bounds.zMax - b.bounds.zMin + 1;
    const signHint =
      b.signs.length > 0
        ? `<div class="tooltip-sign">${this.escapeHtml(b.signs[0].text)}</div>`
        : '';

    this.tooltipEl.innerHTML = `
      <div class="tooltip-title">${this.escapeHtml(b.name)}</div>
      <div class="tooltip-meta">${b.brickCount.toLocaleString()} bricks · ${w}×${h}×${d}</div>
      ${signHint}
      <div class="tooltip-cta">Click to open 3D LEGO blueprint</div>
    `;
    this.tooltipEl.classList.remove('hidden');
    this.moveTooltip(x, y);
  }

  private moveTooltip(x: number, y: number): void {
    const pad = 14;
    const rect = this.tooltipEl.getBoundingClientRect();
    let left = x + pad;
    let top = y + pad;
    if (left + rect.width > window.innerWidth - 10) {
      left = Math.max(10, x - rect.width - pad);
    }
    if (top + rect.height > window.innerHeight - 10) {
      top = Math.max(10, y - rect.height - pad);
    }
    this.tooltipEl.style.left = `${left}px`;
    this.tooltipEl.style.top = `${top}px`;
  }

  private hideTooltip(): void {
    this.tooltipEl.classList.add('hidden');
  }

  private applyTransform(): void {
    this.stageEl.style.transform = `translate(${this.tx}px, ${this.ty}px) scale(${this.scale})`;
  }

  public fitToViewport(): void {
    const rect = this.viewportEl.getBoundingClientRect();
    if (rect.width === 0 || rect.height === 0) return;
    this.lastViewportWidth = rect.width;
    const { width, height } = this.manifest.image;
    const pad = rect.width <= 768 ? 12 : 32;
    const sx = (rect.width - pad) / width;
    const sy = (rect.height - pad) / height;
    this.scale = Math.max(0.25, Math.min(sx, sy));
    this.minScale = Math.min(0.4, this.scale * 0.5);
    this.tx = (rect.width - width * this.scale) / 2;
    this.ty = (rect.height - height * this.scale) / 2;
    this.applyTransform();
  }

  private zoomAt(factor: number, clientX: number, clientY: number): void {
    const rect = this.viewportEl.getBoundingClientRect();
    const px = clientX - rect.left;
    const py = clientY - rect.top;

    const newScale = Math.max(this.minScale, Math.min(this.maxScale, this.scale * factor));
    const ratio = newScale / this.scale;
    this.tx = px - (px - this.tx) * ratio;
    this.ty = py - (py - this.ty) * ratio;
    this.scale = newScale;
    this.applyTransform();
  }

  private bindEvents(): void {
    this.searchInput.addEventListener('input', () => {
      this.renderSidebar(this.searchInput.value);
    });

    this.sidebarToggleBtn.addEventListener('click', () => {
      const nextOpen = !this.sidebarEl.classList.contains('open');
      this.setSidebarOpen(nextOpen);
    });
    this.sidebarCloseBtn.addEventListener('click', () => {
      this.setSidebarOpen(false);
    });
    this.sidebarBackdropEl.addEventListener('click', () => {
      this.setSidebarOpen(false);
    });

    this.mobileCardOpenBtn.addEventListener('click', () => {
      if (this.selectedBuilding) {
        this.onSelectBuilding(this.selectedBuilding);
      }
    });
    this.mobileCardCloseBtn.addEventListener('click', () => {
      this.selectMobileBuilding(null);
    });

    this.viewportEl.addEventListener('click', (e) => {
      if (this.panMoved) return;
      const target = e.target as HTMLElement | null;
      if (target?.closest('.hud, #mobile-building-card, .building-poly')) return;
      this.selectMobileBuilding(null);
    });

    this.root.querySelector('#zoom-in-btn')?.addEventListener('click', () => {
      const rect = this.viewportEl.getBoundingClientRect();
      this.zoomAt(1.3, rect.left + rect.width / 2, rect.top + rect.height / 2);
    });
    this.root.querySelector('#zoom-out-btn')?.addEventListener('click', () => {
      const rect = this.viewportEl.getBoundingClientRect();
      this.zoomAt(1 / 1.3, rect.left + rect.width / 2, rect.top + rect.height / 2);
    });
    this.root.querySelector('#zoom-fit-btn')?.addEventListener('click', () => {
      this.fitToViewport();
    });

    this.viewportEl.addEventListener(
      'wheel',
      (e) => {
        e.preventDefault();
        const factor = e.deltaY < 0 ? 1.15 : 1 / 1.15;
        this.zoomAt(factor, e.clientX, e.clientY);
      },
      { passive: false }
    );

    this.viewportEl.addEventListener('pointerdown', (e) => {
      if (e.button !== 0 && e.pointerType === 'mouse') return;
      const target = e.target as HTMLElement | null;
      if (target?.closest('.hud, #mobile-building-card')) return;

      this.activePointers.set(e.pointerId, { x: e.clientX, y: e.clientY });

      if (this.activePointers.size === 1) {
        this.isPanning = true;
        this.panMoved = false;
        this.panStart = { x: e.clientX, y: e.clientY, tx: this.tx, ty: this.ty };
      } else if (this.activePointers.size === 2) {
        this.isPanning = false;
        this.panMoved = true;
        const pts = [...this.activePointers.values()];
        this.pinchStartDist = Math.hypot(pts[1].x - pts[0].x, pts[1].y - pts[0].y);
        this.pinchStartScale = this.scale;
        this.pinchPrevMid = {
          x: (pts[0].x + pts[1].x) / 2,
          y: (pts[0].y + pts[1].y) / 2,
        };
      }
    });

    this.viewportEl.addEventListener('pointermove', (e) => {
      if (!this.activePointers.has(e.pointerId)) return;
      this.activePointers.set(e.pointerId, { x: e.clientX, y: e.clientY });

      if (this.activePointers.size === 2 && this.pinchStartDist > 0) {
        const pts = [...this.activePointers.values()];
        const dist = Math.hypot(pts[1].x - pts[0].x, pts[1].y - pts[0].y);
        const midX = (pts[0].x + pts[1].x) / 2;
        const midY = (pts[0].y + pts[1].y) / 2;
        if (this.pinchPrevMid) {
          this.tx += midX - this.pinchPrevMid.x;
          this.ty += midY - this.pinchPrevMid.y;
        }
        this.pinchPrevMid = { x: midX, y: midY };
        const targetScale = Math.max(
          this.minScale,
          Math.min(this.maxScale, this.pinchStartScale * (dist / this.pinchStartDist))
        );
        this.zoomAt(targetScale / this.scale, midX, midY);
        this.panMoved = true;
        return;
      }

      if (!this.isPanning) return;
      const dx = e.clientX - this.panStart.x;
      const dy = e.clientY - this.panStart.y;
      const threshold = e.pointerType === 'touch' ? 10 : 4;
      if (!this.panMoved && Math.hypot(dx, dy) > threshold) {
        this.panMoved = true;
        try {
          this.viewportEl.setPointerCapture(e.pointerId);
        } catch {
          // Ignore if pointer cannot be captured
        }
      }
      if (!this.panMoved) return;
      this.tx = this.panStart.tx + dx;
      this.ty = this.panStart.ty + dy;
      this.applyTransform();
    });

    const endPointer = (e: PointerEvent) => {
      this.activePointers.delete(e.pointerId);
      if (this.activePointers.size < 2) {
        this.pinchStartDist = 0;
        this.pinchPrevMid = null;
      }
      if (this.activePointers.size === 1) {
        const [remaining] = this.activePointers.values();
        this.isPanning = true;
        this.panStart = { x: remaining.x, y: remaining.y, tx: this.tx, ty: this.ty };
      } else if (this.activePointers.size === 0) {
        this.isPanning = false;
        setTimeout(() => {
          this.panMoved = false;
        }, 0);
      }
    };
    this.viewportEl.addEventListener('pointerup', endPointer);
    this.viewportEl.addEventListener('pointercancel', endPointer);

    window.addEventListener('resize', () => {
      if (this.root.classList.contains('hidden')) return;
      const width = this.viewportEl.getBoundingClientRect().width;
      if (width > 0 && Math.abs(width - this.lastViewportWidth) > 1) {
        this.fitToViewport();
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
