import QtQuick
import "motion.js" as Motion

// Moves the mascot when nobody holds it: thrown, it keeps its speed, slows down and bounces off the edges of
// the screens, then drifts to `home`, the nearest place where all of it fits, and rests.
// px/py is the middle of its body, in px in the layout of all screens together.
Item {
  id: flight

  property var screens: []
  property real halfW: 48            // from the middle of the body to its side: where it touches an edge
  property real halfH: 39
  property rect room: Qt.rect(72, 75, 144, 114)    // the whole mascot around that middle (x and y: left of and above it)
  property bool held: false          // the pointer has it

  property real px: 0
  property real py: 0
  property real vx: 0
  property real vy: 0
  property point home: Qt.point(0, 0)
  property bool flung: false
  property real brace: 0
  onFlungChanged: if (!flung) brace = 0
  property bool resting: true

  // px a second. Moving it somewhere, people let go while the hand still brakes: only a fast release is a throw.
  readonly property real throwSpeed: 1000
  readonly property real slow: 45    // a throw slower than this is over
  readonly property real fastest: 3800

  signal moved(real x, real y)
  signal bumped(real hitX, real hitY) // incoming velocity on each reflected axis
  signal throwFinished()
  signal settled()                   // it is home and still

  /// The nearest place on a screen where all of the mascot fits.
  function restAt(x, y, screen) {
    const s = screen || Motion.screenAt(screens, x, y)
    if (!s) return Qt.point(x, y)
    return Qt.point(Motion.within(s.x + room.x, s.x + s.width - (room.width - room.x), x),
                    Motion.within(s.y + room.y, s.y + s.height - (room.height - room.y), y))
  }
  /// Let go at this place with this speed. Put down gently, it stays on `screen`.
  function release(x, y, speedX, speedY, screen) {
    px = x; py = y
    flung = Math.hypot(speedX, speedY) >= throwSpeed
    vx = flung ? speedX : 0; vy = flung ? speedY : 0
    home = restAt(x, y, flung ? null : screen)
    if (flung) walls(true)
    resting = false
  }
  /// The pointer has it. True when that stopped a throw.
  function grab() {
    const flew = flung
    if (flew) { flung = false; home = restAt(px, py) }
    vx = vy = 0
    return flew
  }
  function halt() { flung = false; vx = vy = 0; resting = true }

  FrameAnimation { running: !flight.resting && !flight.held; onTriggered: flight.step(Math.min(frameTime, 0.05)) }

  function step(dt) {
    if (resting || held) return
    if (flung) {
      const drag = Math.exp(-1.9 * dt)
      vx *= drag; vy *= drag
      if (Math.hypot(vx, vy) < slow) {
        flung = false
        home = restAt(px + vx * 0.28, py + vy * 0.28)
        throwFinished()
      }
    } else {
      const dx = home.x - px, dy = home.y - py
      if (Math.hypot(dx, dy) < 0.5 && Math.hypot(vx, vy) < 8) {
        px = home.x; py = home.y
        halt()
        moved(px, py)
        settled()
        return
      }
      vx += (dx * 30 - vx * 8.5) * dt; vy += (dy * 30 - vy * 8.5) * dt       // a soft spring
    }
    px += vx * dt; py += vy * dt
    if (flung) walls()
    moved(px, py)
  }

  // From one screen to the next, but not out of them all.
  function walls(predictOnly) {
    const at = Motion.screenAt(screens, px, py)
    if (!at) { brace = 0; return }
    function open(x, y) {
      for (let i = 0; i < screens.length; i++) {
        const q = screens[i]
        if (q !== at && x >= q.x && x < q.x + q.width && y >= q.y && y < q.y + q.height) return true
      }
      return false
    }
    // Through a side only where the whole body fits through.
    const sideways = (x, y) => open(x, y - halfH) && open(x, y + halfH)
    const upright = (x, y) => open(x - halfW, y) && open(x + halfW, y)
    const left = at.x + halfW, right = at.x + at.width - halfW, top = at.y + halfH, bottom = at.y + at.height - halfH
    if (!predictOnly) {
      let hitX = 0, hitY = 0
      if (left > right) px = (left + right) / 2
      else if (px < left && !sideways(at.x - 1, py)) { px = left; if (vx < 0) hitX = vx }
      else if (px > right && !sideways(at.x + at.width, py)) { px = right; if (vx > 0) hitX = vx }
      if (top > bottom) py = (top + bottom) / 2
      else if (py < top && !upright(px, at.y - 1)) { py = top; if (vy < 0) hitY = vy }
      else if (py > bottom && !upright(px, at.y + at.height)) { py = bottom; if (vy > 0) hitY = vy }
      if (hitX) vx *= -0.55
      if (hitY) vy *= -0.55
      if (hitX || hitY) bumped(hitX, hitY)
    }

    // Both axes lose speed alike. Distance / velocity is the same drag integral
    // on both axes at contact, so test the seam there, even on a diagonal.
    const horizon = (1 - Math.exp(-1.9 * 0.06)) / 1.9
    let nearest = horizon
    const dx = ((vx < 0 ? left : right) - px) / vx
    const dy = ((vy < 0 ? top : bottom) - py) / vy
    const crossX = vx ? dx + halfW / Math.abs(vx) : Infinity
    const crossY = vy ? dy + halfH / Math.abs(vy) : Infinity
    const end = Math.min(horizon, crossX, crossY)
    // While straddling a seam the opening can close again. Allow 4 ms for a
    // barely clipped corner to clear, then sample until the centre changes screens.
    function predict(start, normal, tangent, clear) {
      if (!(start < end && start < nearest)) return
      for (let d = Math.max(0, start); d < end && d < nearest; d += 0.004) {
        const probe = Math.min(d + 0.004, end)
        const drag = 1 - 1.9 * d
        if (!Motion.noticeable(Math.abs(normal) * drag, Math.abs(tangent) * drag)) return
        if (!clear(probe)) { nearest = d; return }
      }
    }
    if (left <= right) predict(dx, vx, vy, d => sideways(vx < 0 ? at.x - 1 : at.x + at.width, py + vy * d))
    if (top <= bottom) predict(dy, vy, vx, d => upright(px + vx * d, vy < 0 ? at.y - 1 : at.y + at.height))
    brace = 1 - nearest / horizon
  }
}
