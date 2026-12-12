import { ZOOM_IN, ZOOM_OUT } from "./mapZoom";
import {
  ACESFilmicToneMapping, AmbientLight, Box3, Color, DirectionalLight, GridHelper, HemisphereLight,
  LoadingManager, Mesh, MeshStandardMaterial, OrthographicCamera, PCFShadowMap, PlaneGeometry,
  Raycaster, Scene, ShadowMaterial, Vector2, Vector3, WebGLRenderer,
  type Material, type Object3D,
} from "three";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";

export type BayControls = {
  update: (selected: string, active: Set<string>) => void;
  reset: () => void;
  zoom: (scale: number) => void;
  dispose: () => void;
};

// Each shell instance shares its geometry and the PPC colors. Only the material
// used for a selection or highlighted work changes between renders.
function free(root: Object3D) {
  const materials = new Set<Material>();
  const geometries = new Set<Mesh["geometry"]>();
  root.traverse((part) => {
    if (part instanceof Mesh || part instanceof GridHelper) {
      geometries.add(part.geometry);
      for (const m of [part.material].flat()) materials.add(m);
    }
  });
  materials.forEach((m) => m.dispose());
  geometries.forEach((g) => g.dispose());
}

export async function createBay(
  canvas: HTMLCanvasElement, context: WebGL2RenderingContext, bytes: ArrayBuffer,
  tags: string[], pick: (tag: string) => void, signal: AbortSignal,
): Promise<BayControls | null> {
  const manager = new LoadingManager();
  manager.setURLModifier(() => { throw new Error("Expected a self-contained PPC model"); });
  const { scene: model } = await new GLTFLoader(manager).parseAsync(bytes, "");
  if (signal.aborted) { free(model); return null; }

  const scene = new Scene();
  scene.add(model);
  const centers = new Map<string, Vector3>();
  const parts = new Map<Mesh, { tag: string; steel: MeshStandardMaterial }>();
  for (const tag of tags) {
    const shell = model.getObjectByName(tag);
    if (!shell) { free(scene); throw new Error("Shell missing from PPC model"); }
    centers.set(tag, new Box3().setFromObject(shell).getCenter(new Vector3()));
    shell.traverse((part) => {
      if (!(part instanceof Mesh) || !(part.material instanceof MeshStandardMaterial)) return;
      const steel = part.material;
      steel.metalness = .16;
      steel.roughness = .48;
      parts.set(part, { tag, steel });
      part.castShadow = true;
      part.receiveShadow = true;
    });
  }
  const selected = new MeshStandardMaterial({ color: 0x129dd7, metalness: .28, roughness: .4 });
  const planned = new MeshStandardMaterial({ color: 0xdd9435, metalness: .28, roughness: .5 });

  const bounds = new Box3().setFromObject(model);
  const center = bounds.getCenter(new Vector3());
  const size = bounds.getSize(new Vector3());
  const span = Math.max(size.x, size.y, size.z);
  const camera = new OrthographicCamera(-1, 1, 1, -1, .05, span * 8);
  const renderer = new WebGLRenderer({ canvas, context, alpha: true, antialias: true });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
  renderer.toneMapping = ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.16;
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = PCFShadowMap;
  renderer.shadowMap.autoUpdate = false;
  renderer.shadowMap.needsUpdate = true;
  const sun = new DirectionalLight(0xfff2de, 3.3);
  sun.position.set(-6, 18, 12);
  sun.castShadow = true;
  sun.shadow.mapSize.set(1024, 1024);
  Object.assign(sun.shadow.camera, {
    left: -span * .65, right: span * .65, top: span * .65, bottom: -span * .65,
  });
  sun.shadow.camera.updateProjectionMatrix();
  sun.shadow.bias = -.00035;
  const rim = new DirectionalLight(0x9bcfff, 2.3);
  rim.position.set(2, 6, -10);
  scene.add(sun, rim, new HemisphereLight(0xecfaff, 0x526882, 1.5), new AmbientLight(0x99a4b4, .36));
  const ground = new Mesh(new PlaneGeometry(span * 3, span * 3),
    new ShadowMaterial({ color: new Color(0x02060f), opacity: .64 }));
  ground.rotation.x = -Math.PI / 2;
  ground.receiveShadow = true;
  ground.position.y = bounds.min.y - .004;
  const grid = new GridHelper(span * 3, 48, 0x365368, 0x243746);
  grid.position.y = bounds.min.y - .007;
  scene.add(ground, grid);

  const controls = new OrbitControls(camera, canvas);
  controls.enablePan = false;
  controls.minPolarAngle = .16;
  controls.maxPolarAngle = Math.PI / 2 - .015;
  controls.minZoom = .68;
  controls.maxZoom = 5;
  controls.target.copy(center);
  camera.position.copy(center).addScaledVector(new Vector3(-.59, .57, .80).normalize(), span * 1.45);
  controls.update();
  controls.saveState();

  let focused = center;
  function render() {
    // As the user zooms, keep the chosen shell in frame. Translate the
    // camera with the orbit target so zooming never changes its angle.
    const target = center.clone().lerp(focused, Math.max(0, Math.min(1, (camera.zoom - 1) * 2)));
    camera.position.sub(controls.target).add(target);
    controls.target.copy(target);
    renderer.render(scene, camera);
  }
  function zoom(scale: number) {
    camera.zoom = Math.min(controls.maxZoom, Math.max(controls.minZoom, camera.zoom * scale));
    camera.updateProjectionMatrix();
    render();
  }
  function onKey(event: KeyboardEvent) {
    if (event.altKey || event.metaKey || event.ctrlKey) return;
    const step = Math.PI / 12;
    switch (event.key) {
      case "ArrowLeft": controls.rotateLeft(step); break;
      case "ArrowRight": controls.rotateLeft(-step); break;
      case "ArrowUp": controls.rotateUp(step); break;
      case "ArrowDown": controls.rotateUp(-step); break;
      case "+":
      case "=": zoom(ZOOM_IN); break;
      case "-": zoom(ZOOM_OUT); break;
      case "Home": controls.reset(); break;
      default: return;
    }
    event.preventDefault();
    event.stopPropagation();
  }
  function resize() {
    const { clientWidth: width, clientHeight: height } = canvas;
    if (!width || !height) return;
    const aspect = width / height;
    const half = span * Math.max(.53, .24 * aspect);
    camera.left = -half;
    camera.right = half;
    camera.top = half / aspect;
    camera.bottom = -camera.top;
    camera.updateProjectionMatrix();
    renderer.setSize(width, height, false);
    render();
  }
  const observer = new ResizeObserver(resize);
  observer.observe(canvas);
  controls.addEventListener("change", render);

  // A short press selects. A drag only moves the camera.
  const ray = new Raycaster();
  let start: Vector2 | null = null;
  function down(event: PointerEvent) {
    start = event.isPrimary && event.button === 0 ? new Vector2(event.clientX, event.clientY) : null;
  }
  function up(event: PointerEvent) {
    if (!start || start.distanceTo(new Vector2(event.clientX, event.clientY)) > 5) return;
    const rect = canvas.getBoundingClientRect();
    ray.setFromCamera(new Vector2(2 * (event.clientX - rect.left) / rect.width - 1,
      1 - 2 * (event.clientY - rect.top) / rect.height), camera);
    const hit = ray.intersectObject(model, true)[0];
    const part = hit?.object instanceof Mesh && parts.get(hit.object);
    if (part) pick(part.tag);
  }
  canvas.addEventListener("keydown", onKey);
  canvas.addEventListener("pointerdown", down);
  canvas.addEventListener("pointerup", up);
  resize();
  let lastSelection = "";
  return {
    update(tag, active) {
      const selection = [tag, ...tags.filter((id) => id !== tag && active.has(id))].join("|");
      if (selection === lastSelection) return;
      lastSelection = selection;
      focused = centers.get(tag) ?? center;
      parts.forEach(({ tag: id, steel }, mesh) => {
        // Leave foundations and fasteners in the parent palette.
        mesh.material = /^(Shell|Channel|Head)/.test(mesh.name)
          ? id === tag ? selected : active.has(id) ? planned : steel
          : steel;
      });
      render();
    },
    zoom,
    reset: () => controls.reset(),
    dispose() {
      observer.disconnect();
      controls.removeEventListener("change", render);
      controls.dispose();
      canvas.removeEventListener("keydown", onKey);
      canvas.removeEventListener("pointerdown", down);
      canvas.removeEventListener("pointerup", up);
      sun.shadow.dispose();
      parts.forEach(({ steel }, mesh) => { mesh.material = steel; });
      free(scene);
      selected.dispose();
      planned.dispose();
      renderer.dispose();
    },
  };
}
