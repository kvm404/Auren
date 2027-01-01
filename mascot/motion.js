.pragma library

// How fast a throw is, and which screen a place is on. Places are px in the layout of all screens together.

const RECENT = 90      // ms: a throw is as fast as the pointer moved just before letting go

/// The pointer's path with one more place in it, without what is too old to count.
function follow(path, now, x, y) {
  return path.concat([[now, x, y]]).filter(p => now - p[0] < RECENT)
}

/// How fast the pointer moved along that path, px a second, at most `most` each way.
function velocity(path, most) {
  if (path.length < 2) return { x: 0, y: 0 }
  const a = path[0], b = path[path.length - 1], t = Math.max(0.016, (b[0] - a[0]) / 1000)
  const clip = v => Math.max(-most, Math.min(most, v))
  return { x: clip((b[1] - a[1]) / t), y: clip((b[2] - a[2]) / t) }
}

// A fast slide along an edge can be felt even with very little speed into it.
function noticeable(normal, tangent) { return normal > 150 || (normal > 0 && tangent > 300) }

/// The screen with this place on it, or the nearest one.
function screenAt(screens, x, y) {
  let best = null, away = Infinity
  for (let i = 0; i < screens.length; i++) {
    const s = screens[i]
    if (x >= s.x && x < s.x + s.width && y >= s.y && y < s.y + s.height) return s
    const d = Math.hypot(Math.max(s.x - x, 0, x - s.x - s.width), Math.max(s.y - y, 0, y - s.y - s.height))
    if (d < away) { best = s; away = d }
  }
  return best
}

/// v between low and high, or halfway when there is no room between them.
function within(low, high, v) { return low > high ? (low + high) / 2 : Math.max(low, Math.min(high, v)) }
