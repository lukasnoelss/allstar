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
async function place(url, offset) {
  const gltf = await loader.loadAsync(url);
  return { obj: gltf.scene, offset };
}
Promise.all([place('models/motherboard-10port.glb'), place('models/orientation-sensor.glb')]).then(([board, sensor]) => {
  const g = new THREE.Group();
  g.add(board.obj);
  // sensor module on top of the board (approximate seat; the twin shows orientation, not layout)
  const bb = new THREE.Box3().setFromObject(board.obj);
  sensor.obj.position.set(0, bb.max.y, 0);
  g.add(sensor.obj);
  const box = new THREE.Box3().setFromObject(g);
  const size = box.getSize(new THREE.Vector3()), c = box.getCenter(new THREE.Vector3());
  g.position.sub(c);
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
  renderer.render(scene, camera);
  requestAnimationFrame(loop);
}
loop();
