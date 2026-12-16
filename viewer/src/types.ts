export interface SignInfo {
  x: number;
  y: number;
  z: number;
  text: string;
}

export interface WorldBounds3D {
  xMin: number;
  xMax: number;
  yMin: number;
  yMax: number;
  zMin: number;
  zMax: number;
}

export interface BuildingSummary {
  id: string;
  name: string;
  bounds: WorldBounds3D;
  center: { x: number; z: number };
  polygon: [number, number][];
  brickCount: number;
  topColors: string[];
  signs: SignInfo[];
  file: string;
}

export interface TownManifest {
  townName: string;
  bounds: {
    xMin: number;
    xMax: number;
    zMin: number;
    zMax: number;
  };
  image: {
    path: string;
    width: number;
    height: number;
  };
  signs: SignInfo[];
  buildings: BuildingSummary[];
}

export interface LegoBrick {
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

export interface LegoPayload {
  meta: {
    id?: string;
    name: string;
    origin: { x: number; y: number; z: number };
    worldBounds: WorldBounds3D;
    size: { x: number; y: number; z: number };
    signs?: SignInfo[];
    stats: {
      rawVoxels: number;
      visibleVoxels: number;
      culledVoxels: number;
      brickCount: number;
      packingRatio: number;
      topParts?: Record<string, number>;
      topColors?: Record<string, number>;
    };
  };
  bricks: LegoBrick[];
}

export interface PartEntry {
  key: string;
  partLabel: string;
  colorName: string;
  colorHex: string;
  count: number;
}
