const fs = require('node:fs');
const path = require('node:path');
const validator = require('gltf-validator');

/** 使用 Khronos glTF Validator 检查输出资产。 */
async function validateModel() {
  const modelPath = path.resolve(__dirname, '../museum/static/models/signal-moth-studio.glb');
  const bytes = new Uint8Array(fs.readFileSync(modelPath));
  const report = await validator.validateBytes(bytes, { uri: modelPath, maxIssues: 100 });
  console.log(`Khronos GLB validation: ${report.issues.numErrors} errors, ${report.issues.numWarnings} warnings, ${report.issues.numInfos} infos`);
  for (const issue of report.issues.messages) console.log(`${issue.severity}: ${issue.code} · ${issue.message}`);
  if (report.issues.numErrors > 0) process.exitCode = 1;
}

validateModel().catch((error) => { console.error(error); process.exitCode = 1; });
