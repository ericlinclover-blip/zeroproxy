#!/usr/bin/env node
'use strict';

const fs = require('node:fs');
const path = require('node:path');

const root = __dirname;
const expected = Object.freeze({
  libboxVersion: '1.14.10',
  aarName: 'libbox.aar',
  aarSize: 120030612,
  aarSha256: 'f5cc11c29327651560d78cb1d70d46625d9da042c72099148e97b1215eca0fa7',
});

let checks = 0;
function requireCondition(condition, message) {
  if (!condition) throw new Error(message);
  checks += 1;
}

function read(relativePath) {
  return fs.readFileSync(path.join(root, relativePath), 'utf8');
}

function offline() {
  const required = [
    'FEATURE_MAP.md',
    'settings.gradle.kts',
    'build.gradle.kts',
    'gradle.properties',
    'app/build.gradle.kts',
    'app/src/main/AndroidManifest.xml',
    'app/src/main/java/com/zeroproxy/android/MainActivity.kt',
    'app/src/main/res/xml/file_paths.xml',
    'ensure_libbox.sh',
  ];
  for (const name of required) {
    requireCondition(fs.existsSync(path.join(root, name)), `missing ${name}`);
  }
  const settings = read('settings.gradle.kts');
  const appGradle = read('app/build.gradle.kts');
  const manifest = read('app/src/main/AndroidManifest.xml');
  const ensureLibbox = read('ensure_libbox.sh');
  requireCondition(settings.includes('https://jitpack.io'), 'JitPack repository missing');
  requireCondition(ensureLibbox.includes(`releases/download/${expected.libboxVersion}/`), 'libbox version is not pinned');
  requireCondition(appGradle.includes('arm64-v8a'), 'arm64-v8a ABI filter missing');
  requireCondition(appGradle.includes('minSdk = 26'), 'minSdk 26 missing (Android 8+ / java.util.Base64)');
  requireCondition(appGradle.includes('implementation(files(libboxAar))'), 'pinned libbox AAR dependency missing');
  requireCondition(!appGradle.includes('com.github.singbox-libbox:libbox-android:'), 'libbox dependency fallback must not change artifact source');
  requireCondition(manifest.includes('VpnService'), 'VpnService declaration missing');
  console.log(JSON.stringify({ mode: 'offline', ok: true, checks }));
}

async function online() {
  const releaseUrl = `https://api.github.com/repos/singbox-libbox/libbox-android/releases/tags/${expected.libboxVersion}`;
  const releaseResponse = await fetch(releaseUrl, { headers: { Accept: 'application/vnd.github+json' } });
  requireCondition(releaseResponse.ok, `Release metadata HTTP ${releaseResponse.status}`);
  const release = await releaseResponse.json();
  requireCondition(release.tag_name === expected.libboxVersion, 'unexpected Release tag');
  const asset = release.assets.find((item) => item.name === expected.aarName);
  requireCondition(asset, 'libbox AAR asset missing');
  requireCondition(asset.size === expected.aarSize, `unexpected AAR size: ${asset.size}`);
  const shaResponse = await fetch(`${asset.browser_download_url}.sha256`);
  requireCondition(shaResponse.ok, `SHA-256 HTTP ${shaResponse.status}`);
  const sha256 = (await shaResponse.text()).trim().toLowerCase();
  requireCondition(sha256 === expected.aarSha256, `unexpected AAR SHA-256: ${sha256}`);
  console.log(JSON.stringify({ mode: 'online', ok: true, version: expected.libboxVersion, size: asset.size, sha256 }));
}

(async () => {
  if (process.argv.includes('--online')) await online();
  else offline();
})().catch((error) => {
  console.error(error.message);
  process.exitCode = 1;
});
