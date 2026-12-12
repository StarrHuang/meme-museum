import * as THREE from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';

(() => {
  const stage = document.getElementById('viewer-stage');
  const fallback = document.getElementById('moth-viewer');
  if (!stage || !fallback || (!window.WebGLRenderingContext && !window.WebGL2RenderingContext)) return;
  let renderer;
  try {
    renderer = new THREE.WebGLRenderer({ antialias: true, alpha: false, powerPreference: 'low-power' });
  } catch {
    return;
  }
  renderer.domElement.className = 'webgl-canvas';
  renderer.domElement.setAttribute('aria-label', fallback.getAttribute('aria-label') || 'Interactive Signal Moth model');
  renderer.domElement.tabIndex = 0;
  stage.append(renderer.domElement);
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.5));
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.12;

  const scene = new THREE.Scene();
  scene.background = new THREE.Color('#f4f3ed');
  const camera = new THREE.PerspectiveCamera(34, 1100 / 760, 0.1, 40);
  camera.position.set(0, 0.05, 5.4);
  const controls = new OrbitControls(camera, renderer.domElement);
  controls.enableDamping = true;
  controls.dampingFactor = 0.07;
  controls.enablePan = false;
  controls.minDistance = 3.6;
  controls.maxDistance = 8;
  controls.target.set(0, 0.02, 0);

  scene.add(new THREE.HemisphereLight('#fbffe9', '#8490a0', 2.1));
  const keyLight = new THREE.DirectionalLight('#fff3d2', 3.0);
  keyLight.position.set(-3.8, 5, 5.5);
  scene.add(keyLight);
  const rimLight = new THREE.DirectionalLight('#9cf2d1', 1.55);
  rimLight.position.set(3.5, 2.5, -4);
  scene.add(rimLight);

  const grid = new THREE.GridHelper(7, 20, '#c6cfb8', '#d7ddcf');
  grid.position.y = -1.18;
  grid.material.transparent = true;
  grid.material.opacity = 0.65;
  scene.add(grid);

  const clock = new THREE.Clock();
  let mixer = null;
  let playing = false;
  let loaded = false;
  let failed = false;
  const poseButton = document.getElementById('play-pose');
  const zoomControl = document.getElementById('zoom-control');
  const autoRotate = document.getElementById('auto-rotate');
  const errorMessage = document.createElement('p');
  errorMessage.className = 'viewer-load-error';
  errorMessage.setAttribute('role', 'status');
  errorMessage.hidden = true;
  stage.append(errorMessage);

  function resize() {
    const width = Math.max(1, stage.clientWidth);
    const height = Math.max(1, stage.clientHeight);
    camera.aspect = width / height;
    camera.updateProjectionMatrix();
    renderer.setSize(width, height, false);
  }

  function setPoseButton() {
    if (!poseButton) return;
    poseButton.dataset.playing = String(playing);
    const label = playing ? poseButton.dataset.pauseLabel : poseButton.dataset.playLabel;
    poseButton.textContent = `${playing ? 'Ⅱ' : '▶'} ${label}`;
  }

  function showAngle(angle) {
    const distance = camera.position.distanceTo(controls.target) || 5.4;
    const positions = { front: [0, 0.05, distance], side: [distance, 0.05, 0], back: [0, 0.05, -distance] };
    camera.position.set(...positions[angle]);
    controls.target.set(0, 0.02, 0);
    controls.update();
  }

  function animate() {
    const delta = Math.min(clock.getDelta(), 0.05);
    if (mixer && playing) mixer.update(delta);
    controls.update();
    renderer.render(scene, camera);
  }

  const loader = new GLTFLoader();
  loader.load(stage.dataset.modelUrl, (gltf) => {
    const model = gltf.scene;
    model.traverse((part) => {
      if (!part.isMesh) return;
      part.castShadow = true;
      part.receiveShadow = true;
      if (part.material) part.material.needsUpdate = true;
    });
    scene.add(model);
    if (gltf.animations?.length) {
      mixer = new THREE.AnimationMixer(model);
      gltf.animations.forEach((clip) => mixer.clipAction(clip).play());
      mixer.timeScale = 0;
    }
    loaded = true;
    fallback.classList.add('fallback-hidden');
    errorMessage.hidden = true;
    resize();
    setPoseButton();
  }, undefined, () => {
    if (loaded || failed) return;
    failed = true;
    errorMessage.textContent = stage.dataset.fallbackLabel || 'Interactive model unavailable. Showing the 2D study.';
    errorMessage.hidden = false;
    renderer.setAnimationLoop(null);
    renderer.domElement.remove();
    renderer.dispose();
    observer.disconnect();
  });

  document.querySelectorAll('[data-view]').forEach((button) => button.addEventListener('click', () => showAngle(button.dataset.view)));
  document.getElementById('reset-view')?.addEventListener('click', () => {
    camera.position.set(0, 0.05, 5.4);
    controls.target.set(0, 0.02, 0);
    controls.reset();
    if (zoomControl) zoomControl.value = '100';
  });
  zoomControl?.addEventListener('input', (event) => {
    const value = Number(event.target.value) / 100;
    const direction = camera.position.clone().sub(controls.target).normalize();
    camera.position.copy(controls.target).addScaledVector(direction, 5.4 / value);
  });
  autoRotate?.addEventListener('change', () => { controls.autoRotate = autoRotate.checked; controls.autoRotateSpeed = 1.1; });
  poseButton?.addEventListener('click', () => {
    if (!mixer) return;
    playing = !playing;
    mixer.timeScale = playing ? 1 : 0;
    setPoseButton();
  });

  const observer = new ResizeObserver(resize);
  observer.observe(stage);
  resize();
  renderer.setAnimationLoop(animate);
})();
