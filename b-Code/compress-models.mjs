// 使用 Meshopt 压缩 b-Site/assets/models/*.glb（去重、焊接顶点、量化、Meshopt 压缩）。
import { readdir, readFile, writeFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { gzipSync } from 'node:zlib';
import { NodeIO } from '@gltf-transform/core';
import { EXTMeshoptCompression } from '@gltf-transform/extensions';
import { dedup, meshopt, quantize, weld } from '@gltf-transform/functions';
import { MeshoptEncoder } from 'meshoptimizer';

await MeshoptEncoder.ready;
const io = new NodeIO()
  .registerExtensions([EXTMeshoptCompression])
  .registerDependencies({ 'meshopt.encoder': MeshoptEncoder });

const modelsDir = fileURLToPath(new URL('../b-Site/assets/models', import.meta.url));
for (const name of (await readdir(modelsDir)).sort()) {
  if (!name.endsWith('.glb')) continue;
  const file = path.join(modelsDir, name);
  const before = await readFile(file);
  const doc = await io.readBinary(new Uint8Array(before));
  await doc.transform(
    dedup(),
    weld(),
    quantize(),
    meshopt({ encoder: MeshoptEncoder, level: 'medium' }),
  );
  const after = Buffer.from(await io.writeBinary(doc));
  const gzBefore = gzipSync(before, { level: 9 }).length;
  const gzAfter = gzipSync(after, { level: 9 }).length;
  if (after.length < before.length) {
    await writeFile(file, after);
    console.log(`${name}: ${before.length} -> ${after.length} bytes (gz: ${gzBefore} -> ${gzAfter})`);
  } else {
    console.log(`${name}: kept ${before.length} bytes (compressed ${after.length})`);
  }
}
