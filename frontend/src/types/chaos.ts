/**
 * The demo's chaos buttons (`GET /api/v1/chaos`, `POST /api/v1/chaos/{app}`).
 * Mirrors the Chaos* models in backend/app/api/schemas.py.
 */

export interface ChaosRecipe {
  app: string;
  /** The button's words, such as "Memory leak". */
  name: string;
  /** What the button does, in one sentence. */
  effect: string;
  /** What Argus is expected to do about it. */
  then: string;
  /** How long until it may be used again; 0 when it may be now. */
  waitSeconds: number;
}

export interface ChaosList {
  namespace: string;
  recipes: ChaosRecipe[];
}

export interface ChaosDone {
  app: string;
  namespace: string;
  recipe: string;
  effect: string;
  then: string;
}
