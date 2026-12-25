import * as THREE from "three";
import { OrbitControls } from "./vendor/three/jsm/controls/OrbitControls.js";
import { RoomEnvironment } from "./vendor/three/jsm/environments/RoomEnvironment.js";
import { DRACOLoader } from "./vendor/three/jsm/loaders/DRACOLoader.js";
import { GLTFLoader } from "./vendor/three/jsm/loaders/GLTFLoader.js";

const toWeb = ([x, y, z]) => new THREE.Vector3(x, z, -y); // Blender는 z가 위, three.js는 y가 위

/** 같은 모양이 여러 번 나오면(의자 등) 한 번에 그리도록 묶는다. 면은 줄이지 않는다. */
function gather(root) {
  root.updateMatrixWorld(true);
  const groups = new Map();
  root.traverse(o => {
    if (!o.isMesh) return;
    const id = `${o.geometry.uuid}/${o.material.uuid}`;
    if (!groups.has(id)) groups.set(id, []);
    groups.get(id).push(o);
  });
  const out = new THREE.Group();
  for (const same of groups.values()) {
    const { geometry, material } = same[0];
    material.side = THREE.DoubleSide;
    if (same.length === 1) {
      const mesh = new THREE.Mesh(geometry, material);
      mesh.applyMatrix4(same[0].matrixWorld);
      out.add(mesh);
      continue;
    }
    const mesh = new THREE.InstancedMesh(geometry, material, same.length);
    same.forEach((o, i) => mesh.setMatrixAt(i, o.matrixWorld));
    out.add(mesh);
  }
  return out;
}

/** 모델 바로 앞까지 시야를 당긴다. 가까운 한계가 너무 작으면 멀리 겹친 면이 줄무늬로 깜빡인다. */
export function nearPlane(box, position) {
  return Math.max(box.distanceToPoint(position) * 0.8, box.getSize(new THREE.Vector3()).length() / 2000);
}

/** 3D를 연다. ratio 1이면 자르지 않고, 0.8이면 높이의 80%까지만 보인다. */
export async function openViewer(canvas, url, saved, ratio = 1) {
  const renderer = new THREE.WebGLRenderer({ canvas, antialias: true });
  const draco = new DRACOLoader();
  let scene, controls, observer, frame = 0, dead = false;
  const dispose = () => {
    dead = true;
    cancelAnimationFrame(frame);
    observer?.disconnect();
    controls?.dispose();
    draco.dispose();
    scene?.traverse(o => {
      o.geometry?.dispose();
      for (const m of [o.material].flat().filter(Boolean)) { for (const x of Object.values(m)) if (x?.isTexture) x.dispose(); m.dispose(); }
    });
    renderer.dispose();
  };
  try {
    const gltf = await new GLTFLoader().setDRACOLoader(draco).loadAsync(url);
    const model = gather(gltf.scene);
    scene = new THREE.Scene();
    scene.background = new THREE.Color(0xf2f2f2);
    const light = new THREE.PMREMGenerator(renderer);
    scene.environment = light.fromScene(new RoomEnvironment(), 0.04).texture;
    scene.environmentIntensity = 0.65;
    light.dispose();
    scene.add(model);

    const box = saved ? new THREE.Box3().setFromPoints(saved.bounds.map(toWeb)) : new THREE.Box3().setFromObject(model);
    const whole = new THREE.Box3().setFromObject(model);
    const size = box.getSize(new THREE.Vector3()).length();
    const camera = new THREE.PerspectiveCamera(30, 4 / 3, size / 2000, size * 40);
    controls = new OrbitControls(camera, canvas);
    const middle = box.getCenter(new THREE.Vector3());
    if (saved) { // 사진과 같은 자리에서 같은 방향을 본다
      const [x, y, z] = saved.rotation;
      const ahead = toWeb(new THREE.Vector3(0, 0, -1).applyEuler(new THREE.Euler(x, y, z, "ZYX")).toArray());
      camera.position.copy(toWeb(saved.location));
      controls.target.copy(camera.position).addScaledVector(ahead, middle.sub(camera.position).dot(ahead));
    } else {
      controls.target.copy(middle);
      camera.position.copy(middle).add(new THREE.Vector3(-0.5, 0.5, 0.85).multiplyScalar(size * 1.6));
    }
    controls.maxDistance = size * 6;
    controls.zoomToCursor = true;
    const plane = new THREE.Plane(new THREE.Vector3(0, -1, 0), 0);

    const render = () => {
      frame = 0;
      camera.near = nearPlane(whole, camera.position);
      camera.updateProjectionMatrix();
      renderer.render(scene, camera);
    };
    const draw = () => { // 움직일 때만 그려 배터리를 아낀다
      if (!frame && !dead) frame = requestAnimationFrame(render);
    };
    const fit = () => {
      const { clientWidth: w, clientHeight: t } = canvas.parentElement;
      if (!w || !t) return;
      renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
      renderer.setSize(w, t, false);
      camera.aspect = w / t;
      camera.fov = 2 * THREE.MathUtils.radToDeg(Math.atan(18 / (saved?.lens ?? 50) / camera.aspect)); // Blender의 36mm 센서와 같은 시야
      camera.updateProjectionMatrix();
      draw();
    };
    const setCut = r => {
      plane.constant = box.min.y + r * (box.max.y - box.min.y);
      renderer.clippingPlanes = r < 1 ? [plane] : [];
      draw();
    };
    controls.addEventListener("change", draw);
    observer = new ResizeObserver(fit);
    observer.observe(canvas.parentElement);
    controls.update();
    fit();
    setCut(ratio);
    render();
    return { setCut, dispose };
  } catch (error) {
    dispose();
    throw error;
  }
}
