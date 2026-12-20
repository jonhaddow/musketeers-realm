import { BlueprintView } from './blueprintView';
import { TownMapView } from './mapView';
import type { BuildingSummary, TownManifest } from './types';

async function bootstrap(): Promise<void> {
  const mapViewEl = document.getElementById('map-view') as HTMLElement;
  const bpViewEl = document.getElementById('blueprint-view') as HTMLElement;
  const summaryEl = document.getElementById('town-summary') as HTMLElement;

  let manifest: TownManifest;
  try {
    const res = await fetch('town/manifest.json');
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    manifest = (await res.json()) as TownManifest;
  } catch (err) {
    summaryEl.textContent = `Failed to load town manifest: ${String(err)}`;
    return;
  }

  const buildingById = new Map<string, BuildingSummary>();
  for (const b of manifest.buildings) {
    buildingById.set(b.id, b);
  }

  let mapView: TownMapView | null = null;
  const blueprintView = new BlueprintView(bpViewEl, () => {
    if (window.location.hash) {
      history.pushState(null, '', window.location.pathname + window.location.search);
    }
    showMap();
  });

  const openBuilding = (building: BuildingSummary, updateHash = true): void => {
    mapView?.hide();
    if (updateHash) {
      const targetHash = `#build/${encodeURIComponent(building.id)}`;
      if (window.location.hash !== targetHash) {
        history.pushState(null, '', targetHash);
      }
    }
    void blueprintView.openBuilding(building);
  };

  const showMap = (): void => {
    blueprintView.hide();
    mapView?.show();
  };

  mapView = new TownMapView(mapViewEl, manifest, (building) => openBuilding(building, true));

  const syncFromHash = (): void => {
    const match = /^#build\/(.+)$/.exec(window.location.hash);
    if (match) {
      let id: string;
      try {
        id = decodeURIComponent(match[1]);
      } catch {
        showMap();
        return;
      }
      const found = buildingById.get(id);
      if (found) {
        openBuilding(found, false);
        return;
      }
    }
    showMap();
  };

  window.addEventListener('hashchange', syncFromHash);
  window.addEventListener('popstate', syncFromHash);
  window.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && !bpViewEl.classList.contains('hidden')) {
      history.pushState(null, '', window.location.pathname + window.location.search);
      showMap();
    }
  });

  syncFromHash();
}

void bootstrap();
