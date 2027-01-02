/** Rectangle in Electron display coordinates (device-independent pixels). */
export interface WindowRectangle {
  x: number
  y: number
  width: number
  height: number
}

export const PREFERRED_WINDOW_WIDTH = 420
export const PREFERRED_WINDOW_HEIGHT = 740
export const MIN_WINDOW_WIDTH = 320
export const MIN_WINDOW_HEIGHT = 480
export const WINDOW_DISPLAY_MARGIN = 16

function boundedWidth(
  workArea: WindowRectangle,
  preferred: number,
  margin: number,
): number {
  const usable = Math.max(1, workArea.width > 0 ? workArea.width - margin * 2 : 1)
  return Math.max(1, Math.min(preferred, usable))
}

function boundedHeight(
  workArea: WindowRectangle,
  preferred: number,
  margin: number,
): number {
  const usable = Math.max(1, workArea.height > 0 ? workArea.height - margin * 2 : 1)
  return Math.max(1, Math.min(preferred, usable))
}

/**
 * Compute the preferred window size, clamped to the display work area, and
 * centre it. The preferred 420x740 frame is never allowed to exceed the
 * available space on a smaller or scaled display.
 */
export function centeredWindowBounds(workArea: WindowRectangle): WindowRectangle {
  const width = boundedWidth(workArea, PREFERRED_WINDOW_WIDTH, WINDOW_DISPLAY_MARGIN)
  const height = boundedHeight(workArea, PREFERRED_WINDOW_HEIGHT, WINDOW_DISPLAY_MARGIN)
  return {
    width,
    height,
    x: workArea.x + Math.floor((workArea.width - width) / 2),
    y: workArea.y + Math.floor((workArea.height - height) / 2),
  }
}

/**
 * Keep an existing window bounded and inside its current display's work area.
 * The size is capped to the preferred frame and reduced when the display is
 * smaller; position is clamped without recentring a window that already fits.
 */
export function clampWindowBounds(
  bounds: WindowRectangle,
  workArea: WindowRectangle,
): WindowRectangle {
  const width = Math.max(
    1,
    Math.min(bounds.width, boundedWidth(workArea, PREFERRED_WINDOW_WIDTH, WINDOW_DISPLAY_MARGIN)),
  )
  const height = Math.max(
    1,
    Math.min(
      bounds.height,
      boundedHeight(workArea, PREFERRED_WINDOW_HEIGHT, WINDOW_DISPLAY_MARGIN),
    ),
  )
  const maxX = workArea.x + Math.max(0, workArea.width - width)
  const maxY = workArea.y + Math.max(0, workArea.height - height)
  return {
    width,
    height,
    x: Math.min(Math.max(bounds.x, workArea.x), maxX),
    y: Math.min(Math.max(bounds.y, workArea.y), maxY),
  }
}

/** True when the window is bounded by the preferred frame and inside the work area. */
export function boundsFitWorkArea(
  bounds: WindowRectangle,
  workArea: WindowRectangle,
): boolean {
  return (
    bounds.width <= PREFERRED_WINDOW_WIDTH &&
    bounds.height <= PREFERRED_WINDOW_HEIGHT &&
    bounds.x >= workArea.x &&
    bounds.y >= workArea.y &&
    bounds.x + bounds.width <= workArea.x + workArea.width &&
    bounds.y + bounds.height <= workArea.y + workArea.height
  )
}
