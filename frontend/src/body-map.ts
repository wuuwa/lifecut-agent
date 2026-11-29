export const bodyAnchors = {
  height: {point: [.026, 1.48, .10], normal: [0, .24, 1], lane: "left", top: 14},
  weight: {point: [-.15, .77, .103], normal: [0, 0, 1], lane: "left", top: 29},
  arm: {point: [-.54, .85, -.102], normal: [-.3, .2, 1], lane: "left", top: 44},
  body_fat: {point: [-.15, .37, .059], normal: [0, 0, 1], lane: "left", top: 59},
  leg: {point: [-.25, -.4, -.005], normal: [-.12, 0, 1], lane: "left", top: 74},
  chest: {point: [.13, .76, .107], normal: [0, 0, 1], lane: "right", top: 22},
  bmi: {point: [.13, .59, .095], normal: [0, 0, 1], lane: "right", top: 37},
  waist: {point: [.12, .35, .064], normal: [0, 0, 1], lane: "right", top: 52},
  hips: {point: [.18, .055, .028], normal: [0, 0, 1], lane: "right", top: 67},
} as const;

export type BodyMetric = keyof typeof bodyAnchors;

export function metricAtSurface(x: number, y: number): BodyMetric {
  if (y >= 1.12) return "height";
  // The arms slope outwards from the shoulders in the normalized D2 Pro mesh.
  if (Math.abs(x) > .37 + Math.max(0, .98 - y) * .25 && y > .17) return "arm";
  if (y < -.105) return "leg";
  if (y < .23) return "hips";
  if (y < .56) return "waist";
  return "chest";
}
