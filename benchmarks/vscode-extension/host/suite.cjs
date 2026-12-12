/**
 * Runs inside the real extension host, called by `run.mjs`.
 *
 * The extension manifest loaded here has `activationEvents: []`, so the host
 * has not activated it yet when this function starts; the `activate()` call
 * below is therefore the real one, measured end to end.
 */
const vscode = require('vscode');

const EXTENSION_ID = 'aletheore.aletheore-vscode';

exports.run = async function run() {
  const out = process.env.ALETHEORE_HOST_OUT;
  if (!out) {
    throw new Error('ALETHEORE_HOST_OUT is not set; run this suite through host/run.mjs');
  }
  const extension = vscode.extensions.getExtension(EXTENSION_ID);
  if (!extension) {
    throw new Error(`${EXTENSION_ID} is not loaded in this host`);
  }

  const alreadyActive = extension.isActive;
  const heapBefore = process.memoryUsage();
  const started = performance.now();
  await extension.activate();
  const activateMs = performance.now() - started;
  const heapAfter = process.memoryUsage();

  const result = {
    vscodeVersion: vscode.version,
    node: process.versions.node,
    electron: process.versions.electron,
    platform: `${process.platform}-${process.arch}`,
    extensionId: extension.id,
    extensionVersion: extension.packageJSON.version,
    // False is the measurement: the manifest could not auto-activate.
    alreadyActiveAtStart: alreadyActive,
    activateMs: Math.round(activateMs * 100) / 100,
    hostHeapUsedMb: {
      before: Math.round(heapBefore.heapUsed / 1024 / 1024 * 100) / 100,
      after: Math.round(heapAfter.heapUsed / 1024 / 1024 * 100) / 100,
    },
    hostRssMb: Math.round(heapAfter.rss / 1024 / 1024 * 100) / 100,
    hostUptimeMs: Math.round(process.uptime() * 1000),
    loadedExtensions: vscode.extensions.all.length,
  };

  require('fs').writeFileSync(out, `${JSON.stringify(result, null, 2)}\n`);
  console.log('host measurement:', JSON.stringify(result));
};
