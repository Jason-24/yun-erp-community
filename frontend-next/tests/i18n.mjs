import assert from 'node:assert/strict'
import { readdirSync, readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { join } from 'node:path'

const src = fileURLToPath(new URL('../src/', import.meta.url))
const dir = join(src, 'i18n')
const source = file => readFileSync(join(src, file), 'utf8')
const keys = new Set()
for (const file of readdirSync(src, { recursive: true }).filter(f => /\.(ts|vue)$/.test(f))) {
  const code = source(file)
  for (const match of code.matchAll(/\bt\(\s*(['"])(.*?)\1/g)) keys.add(match[2])
}
// Page metadata is translated at render time.
for (const match of source('router/index.ts').matchAll(/(?:title|group): '([^']+)'/g)) keys.add(match[1])
const catalogs = readdirSync(dir).filter(f => f.endsWith('.json')).map(file => ({
  file, messages: JSON.parse(readFileSync(join(dir, file), 'utf8')),
}))
for (const { messages } of catalogs) {
  for (const key of Object.keys(messages)) keys.add(key)
}
const placeholders = text => (text.match(/\{\w+\}/g) || []).sort()
for (const { file, messages } of catalogs) {
  for (const key of keys) {
    assert.ok(messages[key]?.trim(), file + ' missing translation for ' + key)
    assert.deepEqual(placeholders(messages[key]), placeholders(key), file + ' placeholders for ' + key)
  }
}
console.log('Validated', keys.size, 'messages in', catalogs.map(c => c.file).join(', '))
