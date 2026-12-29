// The app's icons out of web/icons/icon.svg: `node android/scripts/icons.mjs`. Android wants its own kind of drawing, so
// this turns the shapes of that file into it: ground, drawing, and the outline in one colour (themed icons, status bar).
import { copyFileSync, writeFileSync } from 'node:fs'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

const at = (path) => fileURLToPath(new URL(path, import.meta.url))
const res = (path) => at(`../app/src/main/res/${path}`)
const svg = readFileSync(at('../../web/icons/icon.svg'), 'utf-8')
const attrs = (tag) => Object.fromEntries([...tag.matchAll(/([\w-]+)="([^"]*)"/g)].map(([, key, value]) => [key, value]))

/** «#RGB» or «#RRGGBB» with an opacity as Android's «#AARRGGBB». */
const colour = (hex, opacity = '1') => {
  const full = hex.length === 4 ? [...hex.slice(1)].map((c) => c + c).join('') : hex.slice(1)
  return `#${Math.round(Number(opacity) * 255).toString(16).padStart(2, '0')}${full}`.toUpperCase()
}
/** A rounded box, or an ellipse as the box with the largest corners. */
const box = (x, y, w, h, rx, ry = rx) =>
  `M${x + rx},${y} H${x + w - rx} A${rx},${ry} 0 0 1 ${x + w},${y + ry} V${y + h - ry} A${rx},${ry} 0 0 1 ${x + w - rx},${y + h} H${x + rx} A${rx},${ry} 0 0 1 ${x},${y + h - ry} V${y + ry} A${rx},${ry} 0 0 1 ${x + rx},${y} Z`
const outline = (tag, a) => {
  const n = (key) => Number(a[key] ?? 0)
  if (tag === 'path') return a.d
  return tag === 'ellipse' ? box(n('cx') - n('rx'), n('cy') - n('ry'), 2 * n('rx'), 2 * n('ry'), n('rx'), n('ry')) : box(n('x'), n('y'), n('width'), n('height'), n('rx'))
}
const paint = (a) => [
  a.fill && a.fill !== 'none' && `android:fillColor="${colour(a.fill, a['fill-opacity'] ?? a.opacity)}"`,
  a.stroke && `android:strokeColor="${colour(a.stroke, a['stroke-opacity'])}" android:strokeWidth="${a['stroke-width']}"`,
  a['stroke-linecap'] && `android:strokeLineCap="${a['stroke-linecap']}"`,
].filter(Boolean).join(' ')

/** The shapes in their order, each with what its group says. The first two are the ground and its edge: Android cuts its own. */
const shapes = []
let group = {}
for (const [, close, tag, rest] of svg.replace(/<defs>.*<\/defs>/s, '').matchAll(/<(\/?)(\w+)([^>]*)>/g)) {
  if (tag === 'g') group = close ? {} : attrs(rest)
  else if (['rect', 'ellipse', 'path'].includes(tag)) shapes.push({ tag, mirrored: /scale\(-1/.test(group.transform ?? ''), moved: !!group.transform, ...group, ...attrs(rest) })
}
const drawing = shapes.slice(2)
if (drawing.length < 5 || !shapes[0].fill.startsWith('url')) throw new Error('web/icons/icon.svg is built differently: look at this script')

const path = (shape, style) => {
  const line = `<path ${style} android:pathData="${outline(shape.tag, shape)}" />`
  return shape.moved ? `<group android:scaleX="${shape.mirrored ? -1 : 1}" android:translateX="256">${line}</group>` : line
}
const vector = (note, size, scale, lines) => `<?xml version="1.0" encoding="utf-8"?>
<!-- ${note} Made by android/scripts/icons.mjs out of web/icons/icon.svg. -->
<vector xmlns:android="http://schemas.android.com/apk/res/android"
    android:width="${size}dp"
    android:height="${size}dp"
    android:viewportWidth="${size}"
    android:viewportHeight="${size}">
    <group android:scaleX="${scale}" android:scaleY="${scale}" android:translateX="${(size / 2 - 256 * scale).toFixed(2)}" android:translateY="${(size / 2 - 256 * scale).toFixed(2)}">
        ${lines.join('\n        ')}
    </group>
</vector>
`
/** 72 of an icon's 108 dp are seen at most, and 66 always. */
const SEEN = 0.14
writeFileSync(res('drawable/icon_drawing.xml'), vector('The drawing.', 108, SEEN, drawing.map((s) => path(s, paint(s)))))

const waves = drawing.filter((s) => s.tag === 'path')
/** the white body: the largest box */
const phone = drawing.filter((s) => s.tag === 'rect').sort((a, b) => b.width * b.height - a.width * a.height)[0]
const line = (width) => [...waves, phone].map((s) => path(s, `android:strokeColor="#FFFFFFFF" android:strokeWidth="${width}" android:strokeLineCap="round"`))
writeFileSync(res('drawable/icon_line.xml'), vector('One colour, for themed icons.', 108, SEEN, line(24)))
writeFileSync(res('drawable/ic_stat_alarm.xml'), vector('For the status bar: Android draws only the shape.', 24, 0.066, line(30)))

const stops = [...svg.matchAll(/<stop([^>]*)>/g)].map(([, a]) => attrs(a))
writeFileSync(res('drawable/icon_ground.xml'), `<?xml version="1.0" encoding="utf-8"?>
<!-- The ground. Made by android/scripts/icons.mjs out of web/icons/icon.svg. -->
<shape xmlns:android="http://schemas.android.com/apk/res/android">
    <gradient android:centerX="0.5" android:centerY="0.36" android:endColor="${stops.at(-1)['stop-color']}" android:gradientRadius="80%p" android:startColor="${stops[0]['stop-color']}" android:type="radial" />
</shape>
`)
// Android 7 has no layers: it takes the finished picture
copyFileSync(at('../../web/public/icons/icon-192.png'), res('mipmap-xxxhdpi/ic_launcher.png'))
