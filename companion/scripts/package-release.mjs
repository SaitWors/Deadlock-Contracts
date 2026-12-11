import crypto from 'node:crypto'
import fs from 'node:fs'
import path from 'node:path'
import process from 'node:process'
import { execFileSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const releaseMetadata = JSON.parse(fs.readFileSync(path.join(root, 'release.json'), 'utf8'))
const release = String(releaseMetadata.product_version || releaseMetadata.companion_version || '')
const manifestVersion = String(releaseMetadata.manifest_version || releaseMetadata.companion_manifest_version || '')
if (!release) throw new Error('release.json product_version is required')
if (!manifestVersion) throw new Error('release.json manifest_version is required')

const qaOrigin = process.env.COMPANION_QA_ORIGIN
if (qaOrigin && !/^https:\/\/qa\.deadlock-contracts\.online$|^http:\/\/127\.0\.0\.1:\d{1,5}$/.test(qaOrigin)) {
  throw new Error('COMPANION_QA_ORIGIN must be https://qa.deadlock-contracts.online or a local 127.0.0.1 HTTP origin')
}
if (qaOrigin) new URL(qaOrigin)
const packageName = `Deadlock-Contracts-Companion-${release}${qaOrigin ? '-QA-standalone' : ''}`
const dist = path.join(root, 'dist', qaOrigin ? 'qa' : '')
const staging = path.join(dist, '.opk-staging')
const opk = path.join(dist, `${packageName}.opk`)
const sbom = path.join(dist, `${packageName}.cdx.json`)
const checksum = path.join(dist, 'SHA256SUMS.txt')
const archiveEpoch = new Date('2000-01-01T00:00:00.000Z')

const runtimeFiles = [
  'manifest.json',
  'background.html',
  'index.html',
  'overlay.html',
  'uninstall.html',
  'THIRD_PARTY_NOTICES.txt',
]
const runtimeDirectories = ['src', 'styles', 'assets', 'licenses']

function sortedEntries(directory) {
  return fs.readdirSync(directory, { withFileTypes: true }).sort((a, b) => a.name.localeCompare(b.name, 'en'))
}

function normalizeArchiveTree(directory) {
  for (const entry of sortedEntries(directory)) {
    const target = path.join(directory, entry.name)
    if (entry.isSymbolicLink()) throw new Error(`symlinks are not allowed in the OPK: ${target}`)
    if (entry.isDirectory()) {
      normalizeArchiveTree(target)
      fs.chmodSync(target, 0o755)
    } else if (entry.isFile()) {
      fs.chmodSync(target, 0o644)
    } else {
      throw new Error(`unsupported OPK entry: ${target}`)
    }
    fs.utimesSync(target, archiveEpoch, archiveEpoch)
  }
}

function archiveFileList(directory, prefix = '') {
  const files = []
  for (const entry of sortedEntries(directory)) {
    const relative = prefix ? `${prefix}/${entry.name}` : entry.name
    if (entry.isDirectory()) files.push(...archiveFileList(path.join(directory, entry.name), relative))
    else if (entry.isFile()) files.push(relative)
  }
  return files
}

execFileSync(process.execPath, [path.join(root, 'scripts/check-release.mjs')], { stdio: 'inherit' })
fs.rmSync(staging, { recursive: true, force: true })
fs.rmSync(opk, { force: true })
fs.mkdirSync(staging, { recursive: true })

for (const relative of runtimeFiles) {
  const source = path.join(root, relative)
  if (!fs.existsSync(source)) throw new Error(`missing runtime file: ${relative}`)
  const destination = path.join(staging, relative)
  fs.mkdirSync(path.dirname(destination), { recursive: true })
  fs.copyFileSync(source, destination)
}
for (const relative of runtimeDirectories) {
  const source = path.join(root, relative)
  if (!fs.existsSync(source)) throw new Error(`missing runtime directory: ${relative}`)
  fs.cpSync(source, path.join(staging, relative), { recursive: true })
}

if (qaOrigin) {
  const metadataFile = path.join(staging, 'src/release-meta.js')
  const metadataSource = fs.readFileSync(metadataFile, 'utf8')
  const publicOrigin = 'https://deadlock-contracts.online'
  const originSetting = `serverOrigin: '${publicOrigin}'`
  if (!metadataSource.includes(originSetting)) throw new Error('Public API origin setting is missing from release-meta.js')
  fs.writeFileSync(metadataFile, metadataSource.replace(originSetting, `serverOrigin: ${JSON.stringify(qaOrigin)}`))
  for (const relative of ['background.html', 'index.html']) {
    const file = path.join(staging, relative)
    const source = fs.readFileSync(file, 'utf8')
    const cspOrigin = `connect-src 'self' ${publicOrigin}`
    if (!source.includes(cspOrigin)) throw new Error(`Public API is missing from the CSP in ${relative}`)
    let html = source.replace(cspOrigin, `connect-src 'self' ${qaOrigin}`)
    if (relative === 'index.html') {
      const adsEntry = '<script src="src/desktop-ads.js"></script>'
      if (!html.includes(adsEntry)) throw new Error('Desktop Ads SDK loader is missing from index.html')
      html = html.replace(adsEntry, `<script src="src/qa-test-ads.js"></script>\n  ${adsEntry}`)
    }
    fs.writeFileSync(file, html)
  }
  fs.writeFileSync(path.join(staging, 'src/qa-test-ads.js'), `if (typeof overwolf !== 'undefined') {
  window.DCAdsQaReady = false
  try {
    localStorage.owAdTestAd = true
    window.DCAdsQaReady = localStorage.getItem('owAdTestAd') === 'true'
  } catch (error) {
    console.warn('Overwolf QA test ad mode unavailable', error)
  }
}
`)
}

normalizeArchiveTree(staging)
const archiveFiles = archiveFileList(staging)
if (!archiveFiles.length) throw new Error('refusing to build an empty OPK')

const rootBomRef = `pkg:generic/deadlock-contracts-companion@${release}`
const fileComponents = archiveFiles.map(relative => ({
  type: 'file',
  'bom-ref': `file:${relative}`,
  name: relative,
  hashes: [{
    alg: 'SHA-256',
    content: crypto.createHash('sha256').update(fs.readFileSync(path.join(staging, relative))).digest('hex'),
  }],
}))
const cyclonedx = {
  bomFormat: 'CycloneDX',
  specVersion: '1.6',
  version: 1,
  metadata: {
    component: {
      type: 'application',
      'bom-ref': rootBomRef,
      group: 'Mandarin Creator Group',
      name: 'Deadlock Contracts Companion',
      version: release,
      properties: [
        { name: 'deadlock-contracts:manifest-version', value: manifestVersion },
        { name: 'deadlock-contracts:api-origin', value: qaOrigin || 'https://deadlock-contracts.online' },
        { name: 'deadlock-contracts:runtime-dependencies', value: 'none; bundled runtime files are enumerated below' },
      ],
    },
  },
  components: fileComponents,
  dependencies: [{ ref: rootBomRef, dependsOn: fileComponents.map(component => component['bom-ref']) }],
}
fs.writeFileSync(sbom, `${JSON.stringify(cyclonedx, null, 2)}\n`, 'utf8')

try {
  execFileSync('zip', ['-X', '-6', '-q', opk, ...archiveFiles], {
    cwd: staging,
    env: { ...process.env, TZ: 'UTC' },
    stdio: 'inherit',
  })
} catch (error) {
  throw new Error('Deterministic OPK packaging requires the standard `zip` utility (CI/Linux builder).', { cause: error })
}

const archive = fs.readFileSync(opk)
const digest = crypto.createHash('sha256').update(archive).digest('hex')
const sbomDigest = crypto.createHash('sha256').update(fs.readFileSync(sbom)).digest('hex')
fs.writeFileSync(checksum, `${digest}  ${path.basename(opk)}\n${sbomDigest}  ${path.basename(sbom)}\n`, 'utf8')
fs.rmSync(staging, { recursive: true, force: true })

console.log(`OPK=${opk}`)
console.log(`SHA256=${digest}`)
console.log(`SBOM=${sbom}`)
console.log(`SIZE=${archive.length}`)
