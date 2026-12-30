// Run with `npm test` (Node's own test runner, which reads TypeScript directly).
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { csvText } from '../src/lib/csv.ts'
import { mm, prob, windowLabel } from '../src/lib/format.ts'

const cols = [{ key: 'a', label: 'A' }, { key: 'b', label: 'B' }]

test('CSV quotes separators and line breaks', () => {
  assert.equal(csvText(cols, [{ a: 'x,y', b: 'say "hi"\rthere' }]), 'A,B\r\n"x,y","say ""hi""\rthere"')
})

test('CSV text from the public cannot run as a spreadsheet formula', () => {
  for (const bad of ['=HYPERLINK("http://x")', '+cmd', '-1+1', '@SUM(A1)', ' =1', '\t=1'])
    assert.match(csvText(cols, [{ a: bad, b: '' }]).split('\r\n')[1], /^"?'/, bad)
})

test('CSV keeps ordinary and negative numbers', () => {
  assert.equal(csvText(cols, [{ a: -3.5, b: '-12' }]), 'A,B\r\n-3.5,-12')
})

test('missing values are never shown as zero', () => {
  assert.equal(prob(null), '–')
  assert.equal(mm(undefined), '–')
  assert.equal(prob(0.004), '<1%')
  assert.equal(windowLabel('2026-12-09', '2026-12-11'), '9–11 Dec 2026')
})
