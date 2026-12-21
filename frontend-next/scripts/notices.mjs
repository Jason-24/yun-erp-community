// Carry the installed license text with each distribution, including Docker builds.
import { readFileSync, readdirSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = dirname(dirname(fileURLToPath(import.meta.url)))
const read = (...parts) => readFileSync(join(root, ...parts), 'utf8').trim()
const { packages } = JSON.parse(read('package-lock.json'))
const fallback = new Map([
  ['@vue/devtools-api@6.6.4', 'vue-devtools-api-6.6.4.txt'],
  ['lodash-unified@1.0.3', 'lodash-unified-1.0.3.txt'],
])
const notices = new Map()
for (const [path, entry] of Object.entries(packages)) {
  if (!path || entry.dev) continue
  const dir = join(root, path)
  const pkg = JSON.parse(read(path, 'package.json'))
  const id = pkg.name + '@' + pkg.version
  if (pkg.version !== entry.version) throw new Error('Version mismatch for ' + path)
  const texts = readdirSync(dir)
    .filter(name => /^(?:licen[cs]e|copying|notice)(?:[.-].+)?$/i.test(name))
    .sort()
    .map(name => read(path, name))
  if (!texts.length && fallback.has(id)) texts.push(read('licenses', fallback.get(id)))
  if (!texts.some(text => text.length > 200)) throw new Error('License missing for ' + id)
  notices.set(id, texts.join('\n\n'))
}
const entries = Array.from(notices.keys()).sort().map(id => id + '\n\n' + notices.get(id))
const title = 'Yun-ERP web application | Runtime dependencies and notices'
writeFileSync(join(root, 'dist', 'THIRD_PARTY_NOTICES.txt'), [title, ...entries].join('\n\n' + '-'.repeat(72) + '\n\n') + '\n')
console.log('Included license texts for ' + notices.size + ' frontend packages')
