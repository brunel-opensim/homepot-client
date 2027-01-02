import { describe, it, expect } from 'vitest'
import {
  boundsFitWorkArea,
  centeredWindowBounds,
  clampWindowBounds,
  PREFERRED_WINDOW_HEIGHT,
  PREFERRED_WINDOW_WIDTH,
} from '../../electron/windowBounds'

describe('window bounds normalization', () => {
  it('centres the preferred frame in a large work area', () => {
    expect(centeredWindowBounds({ x: 0, y: 0, width: 1920, height: 1080 })).toEqual({
      x: 750,
      y: 170,
      width: PREFERRED_WINDOW_WIDTH,
      height: PREFERRED_WINDOW_HEIGHT,
    })
  })

  it('handles work areas with a non-zero origin on multi-monitor desktops', () => {
    expect(centeredWindowBounds({ x: -1280, y: 40, width: 1280, height: 984 })).toEqual({
      x: -850,
      y: 162,
      width: 420,
      height: 740,
    })
  })

  it('shrinks to fit a small or scaled display without exceeding the work area', () => {
    expect(centeredWindowBounds({ x: 0, y: 0, width: 640, height: 480 })).toEqual({
      x: 110,
      y: 16,
      width: 420,
      height: 448,
    })
    expect(centeredWindowBounds({ x: 0, y: 0, width: 320, height: 400 })).toEqual({
      x: 16,
      y: 16,
      width: 288,
      height: 368,
    })
  })

  it('clamps oversized or off-screen bounds back into the display', () => {
    expect(
      clampWindowBounds(
        { x: 700, y: 500, width: 900, height: 1000 },
        { x: 0, y: 0, width: 800, height: 600 },
      ),
    ).toEqual({ x: 380, y: 32, width: 420, height: 568 })
  })

  it('reports whether bounds are bounded and inside the work area', () => {
    const workArea = { x: 0, y: 0, width: 1024, height: 768 }
    expect(boundsFitWorkArea({ x: 302, y: 14, width: 420, height: 740 }, workArea)).toBe(true)
    expect(boundsFitWorkArea({ x: 700, y: 14, width: 420, height: 740 }, workArea)).toBe(false)
    expect(boundsFitWorkArea({ x: 0, y: 0, width: 500, height: 740 }, workArea)).toBe(false)
  })
})
