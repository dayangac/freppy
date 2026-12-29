import { AmbientLight, Box3, BufferGeometry, Color, DirectionalLight, DoubleSide, Group, Mesh, MeshStandardMaterial, OrthographicCamera, Scene, Vector3, WebGLRenderer, type Object3D } from 'three'
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js'
import { mergeGeometries } from 'three/examples/jsm/utils/BufferGeometryUtils.js'
import { isGreen, type Camera } from './logic'

export interface Stage { look: (c: Camera) => void; parts: (on: boolean) => void; pick: (ref: string | null, color: string) => void; close: () => void }

// KiCad writes one mesh for each face, thousands on a small board, so faces of one colour are joined.
function joined(from: Object3D, mask: Color): Group {
  const by = new Map<string, { color: Color; list: BufferGeometry[] }>()
  from.updateWorldMatrix(true, true)
  from.traverse((o) => {
    if (!(o instanceof Mesh)) return
    const own = (Array.isArray(o.material) ? o.material[0] : o.material) as MeshStandardMaterial
    const color = isGreen(own.color.r, own.color.g, own.color.b) && from.name.startsWith('=>') ? mask : own.color
    const g = (o.geometry as BufferGeometry).clone().applyMatrix4(o.matrixWorld)
    for (const name of Object.keys(g.attributes)) if (name !== 'position' && name !== 'normal') g.deleteAttribute(name)
    if (!g.attributes.normal) g.computeVertexNormals()
    const flat = g.index ? g.toNonIndexed() : g
    const key = color.getHexString()
    const group = by.get(key) ?? { color, list: [] }
    group.list.push(flat)
    by.set(key, group)
  })
  const out = new Group()
  for (const { color, list } of by.values()) {
    const all = mergeGeometries(list)
    for (const g of list) g.dispose()
    if (all) out.add(new Mesh(all, new MeshStandardMaterial({ color, metalness: 0.05, roughness: 0.6, side: DoubleSide })))
  }
  return out
}

export async function openStage(canvas: HTMLCanvasElement, file: ArrayBuffer, maskColor: string, first: Camera): Promise<Stage> {
  const renderer = new WebGLRenderer({ canvas, antialias: true, alpha: true })
  renderer.setPixelRatio(Math.min(2, window.devicePixelRatio || 1))
  const { scene: read } = await new GLTFLoader().parseAsync(file, '').catch((e: unknown) => { renderer.dispose(); throw e })
  const mask = new Color(maskColor)
  const board = new Group()
  const parts = new Group()
  // three replaces some characters in names, but keeps the original beside them.
  const nameOf = (o: Object3D) => String((o.userData as { name?: unknown }).name ?? o.name)
  const top = read.children.length === 1 && read.children[0]!.children.length ? read.children[0]! : read
  for (const node of [...top.children]) {
    const name = nameOf(node)
    node.name = name
    const made = joined(node, mask)
    made.name = name
    ;(name.startsWith('=>') ? board : parts).add(made)
  }
  const scene = new Scene()
  scene.add(board, parts, new AmbientLight(0xffffff, 1.6))
  const sun = new DirectionalLight(0xffffff, 2.2)
  scene.add(sun, sun.target)
  const box = new Box3().setFromObject(scene)
  const centre = box.getCenter(new Vector3())
  const radius = Math.max(1e-4, box.getSize(new Vector3()).length() / 2)
  const camera = new OrthographicCamera()
  let at = first
  let frame = 0
  let open = true
  const draw = () => {
    frame = 0
    if (!open) return
    const w = canvas.clientWidth || 1
    const h = canvas.clientHeight || 1
    renderer.setSize(w, h, false)
    const half = (radius * 1.05) / at.zoom
    const wide = w >= h ? [half * (w / h), half] as const : [half, half * (h / w)] as const
    Object.assign(camera, { left: -wide[0], right: wide[0], top: wide[1], bottom: -wide[1], near: radius * 0.01, far: radius * 8 })
    const out = new Vector3(Math.sin(at.around) * Math.cos(at.up), Math.sin(at.up), Math.cos(at.around) * Math.cos(at.up))
    // "Up" on the screen is the far edge of the board, also when the view is straight from above.
    camera.up.set(-Math.sin(at.around) * Math.sin(at.up), Math.cos(at.up), -Math.cos(at.around) * Math.sin(at.up))
    camera.position.copy(centre).addScaledVector(out, radius * 4)
    camera.lookAt(centre)
    camera.updateProjectionMatrix()
    sun.target.position.copy(centre)
    sun.position.copy(camera.position).addScaledVector(camera.up, radius * 2)
    renderer.render(scene, camera)
  }
  const ask = () => { frame ||= requestAnimationFrame(draw) }
  const sizes = new ResizeObserver(ask)
  sizes.observe(canvas)
  draw()
  return {
    look: (c) => { at = c; ask() },
    parts: (on) => { parts.visible = on; ask() },
    pick: (ref, color) => {
      for (const p of parts.children) p.traverse((o) => { if (o instanceof Mesh) (o.material as MeshStandardMaterial).emissive.set(p.name === ref ? color : '#000').multiplyScalar(0.6) })
      ask()
    },
    close: () => {
      open = false
      cancelAnimationFrame(frame)
      sizes.disconnect()
      scene.traverse((o) => { if (o instanceof Mesh) { o.geometry.dispose(); (o.material as MeshStandardMaterial).dispose() } })
      renderer.dispose()
    },
  }
}
