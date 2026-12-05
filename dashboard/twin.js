// Live 3D twin: the Atech 10-port board model (from the Atech SDK) tilts with the
// board's pitch/roll; tinted red during a freeze, blue while the beat plays.
import * as THREE from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { MeshoptDecoder } from 'three/addons/libs/meshopt_decoder.module.js';
import { RoomEnvironment } from 'three/addons/environments/RoomEnvironment.js';

const host = document.getElementById('twin');
const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
renderer.setPixelRatio(window.devicePixelRatio || 1);
host.appendChild(renderer.domElement);
const scene = new THREE.Scene();
scene.environment = new THREE.PMREMGenerator(renderer).fromScene(new RoomEnvironment(), 0.04).texture;
const camera = new THREE.PerspectiveCamera(35, 1, 0.01, 100);
camera.position.set(0, 1.6, 2.6);
camera.lookAt(0, 0, 0);
scene.add(new THREE.HemisphereLight(0xffffff, 0x222233, 1.2));

const pivot = new THREE.Group();
scene.add(pivot);
const glow = new THREE.Mesh(new THREE.CircleGeometry(0.9, 48), new THREE.MeshBasicMaterial({ color: 0x0aac23, transparent: true, opacity: 0.18 }));
glow.rotation.x = -Math.PI / 2; glow.position.y = -0.35;
scene.add(glow);

const loader = new GLTFLoader();
loader.setMeshoptDecoder(MeshoptDecoder);

// Our real board, laid out by the Atech SDK's own placement code (dashboard/make_twin_scene.py ->
// models/twin_scene.json): screen 1+2, button 3, speaker 4+5, light grid 6, orientation sensor 7
// (back face), USB-C 10. Poses are in the board's asset frame (metres, +z up); each GLB is glTF +y up
// and gets a quarter turn about x, exactly as the SDK's `atech view` page does.
const ledMaterials = [];
function atRest(inner) {          // as atech view: hide screen flipbook frames and the lit ring
  inner.traverse((o) => {
    if (/^screen_f\d+$/.test(o.name) && o.name !== 'screen_f0') o.visible = false;
    if (o.name === 'ring_lit') o.visible = false;
    if (!o.isMesh) return;
    for (const m of Array.isArray(o.material) ? o.material : [o.material]) {
      if (m && /^led_[0-8]$/.test(m.name || '')) ledMaterials.push(m);   // tinted with the live state
    }
  });
}
async function loadEntry(e) {
  const gltf = await loader.loadAsync(e.glb);
  const inner = gltf.scene;
  inner.traverse((o) => { if (o.isMesh && o.geometry && !o.geometry.attributes.normal) o.geometry.computeVertexNormals(); });
  atRest(inner);
  inner.rotation.x = Math.PI / 2;                 // glTF +y up -> asset +z up
  const node = new THREE.Group();
  node.position.set(...e.pos);
  const [w, x, y, z] = e.quat;
  node.quaternion.set(x, y, z, w);
  node.add(inner);
  return node;
}
fetch('models/twin_scene.json').then((r) => r.json()).then((sc) => Promise.all(sc.entries.map(loadEntry))).then((nodes) => {
  const world = new THREE.Group();
  world.rotation.x = -Math.PI / 2;                // asset +z up -> three.js +y up
  nodes.forEach((n) => world.add(n));
  const g = new THREE.Group(); g.add(world);
  const box = new THREE.Box3().setFromObject(g);
  const size = box.getSize(new THREE.Vector3()), c = box.getCenter(new THREE.Vector3());
  world.position.sub(c);
  const s = 1.4 / Math.max(size.x, size.y, size.z);
  const wrap = new THREE.Group(); wrap.scale.setScalar(s); wrap.add(g);
  pivot.add(wrap);
}).catch((e) => { document.getElementById('twinText').textContent = '3D model failed to load: ' + e.message; });

let target = { pitch: 0, roll: 0 }, seen = false;
window.addEventListener('twin', (e) => {
  const d = e.detail;
  if (d.pitch == null) return;
  target = { pitch: d.pitch, roll: d.roll };
  if (!seen) seen = true;
  document.getElementById('twinText').textContent = `pitch ${d.pitch.toFixed(0)}° · roll ${d.roll.toFixed(0)}° · tilt ${(d.tilt ?? 0).toFixed(0)}°`;
});

const badge = document.getElementById('stateBadge');
function resize() {
  const w = host.clientWidth, h = host.clientHeight;
  renderer.setSize(w, h, false);
  renderer.domElement.style.width = w + 'px'; renderer.domElement.style.height = h + 'px';
  camera.aspect = w / h; camera.updateProjectionMatrix();
}
new ResizeObserver(resize).observe(host);
resize();

const D = Math.PI / 180;
function loop() {
  pivot.rotation.x += (target.pitch * D - pivot.rotation.x) * 0.2;
  pivot.rotation.z += (-target.roll * D - pivot.rotation.z) * 0.2;
  if (!seen) pivot.rotation.y += 0.004;
  const st = badge.classList.contains('cue') ? 0x338ced : badge.classList.contains('freeze') ? 0xeb6263 : 0x0aac23;
  glow.material.color.setHex(st);
  for (const m of ledMaterials) {                 // the twin's light grid shows the same colour as the real one
    m.color.setHex(st);
    if (m.emissive) { m.emissive.setHex(st); m.emissiveIntensity = 0.8; }
  }
  renderer.render(scene, camera);
  requestAnimationFrame(loop);
}
loop();
