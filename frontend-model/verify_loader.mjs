import { readFile } from 'node:fs/promises';
import { resolve } from 'node:path';
import * as THREE from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';

/** 使用实际的 Three.js GLTFLoader 解析并核对运行时模型。 */
async function verifyLoader() {
  const path = resolve(import.meta.dirname, '../museum/static/models/signal-moth-studio.glb');
  const bytes = await readFile(path);
  const buffer = bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength);
  const asset = await new GLTFLoader().parseAsync(buffer, '');
  const skinned = [];
  asset.scene.traverse((node) => { if (node.isSkinnedMesh) skinned.push(node); });
  const bones = new Set();
  skinned.forEach((mesh) => mesh.skeleton.bones.forEach((bone) => bones.add(bone.name)));
  if (skinned.length < 12 || bones.size < 8 || asset.animations.length < 1) throw new Error('Three.js did not load the expected skin and animation.');
  const mixer = new THREE.AnimationMixer(asset.scene);
  const action = mixer.clipAction(asset.animations[0]);
  action.play(); mixer.update(0.25);
  console.log(`Three.js GLTFLoader verified: ${skinned.length} skinned meshes, ${bones.size} joints, ${asset.animations.length} animation clip`);
}

verifyLoader().catch((error) => { console.error(error); process.exitCode = 1; });
