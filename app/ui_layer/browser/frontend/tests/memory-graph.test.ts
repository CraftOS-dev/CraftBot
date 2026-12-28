import { expect, test, type Page } from '@playwright/test'

// Files are nodes, and so is each memory from one. AGENT.md is a default file;
// USER.md is one too, but what it says is the user's own and always shows.
const file = (path: string, core: boolean, memories: number) => [
  { id: `f:${path}`, kind: 'file', label: path, community: 0, core },
  ...Array.from({ length: memories }, (_, i) => ({ id: `i:${path}${i}`, kind: 'item', label: `${path} part ${i}`, community: 0, source: 'file', file: path, core })),
]
const graph = {
  nodes: [...file('AGENT.md', true, 40), ...file('USER.md', true, 1), ...file('notes.md', false, 2),
    { id: 'i:own', kind: 'item', label: 'Likes tea', community: 0, source: 'memory' }],
  edges: [], stats: {},
}
const receive = (page: Page, type: string, data: unknown) => page.evaluate(({ type, data }) => (window as any).memoryReceive({ type, data }), { type, data })
/** Every number of memories and files the page showed, in order. */
const shown = (page: Page) => page.evaluate(() => (window as any).shown as string[])

test('hidden default files never show while the page loads, whichever reply comes first', async ({ page }) => {
  await page.goto('/tests/memory-graph.html')
  await expect(page.getByRole('button', { name: /^0 memories/ })).toBeVisible()
  await page.evaluate(() => {
    const read = () => [...document.querySelectorAll('button')].map(b => b.textContent ?? '').filter(text => /^\d+ (memories|files)/.test(text)).join(', ')
    const w = window as any
    w.shown = [read()]
    new MutationObserver(() => { if (read() !== w.shown.at(-1)) w.shown.push(read()) }).observe(document.body, { subtree: true, childList: true, characterData: true })
  })
  await receive(page, 'memory_graph_get', { success: true, graph })
  await expect(page.getByRole('button', { name: /^4 memories/ })).toBeVisible()
  await expect(page.getByText('AGENT.md part 0')).toHaveCount(0)
  await receive(page, 'memory_indexed_files_get', { success: true, candidates: [], files: [
    { path: 'AGENT.md', core: true, exists: true, chunk_count: 40, indexed_at: '' },
    { path: 'USER.md', core: true, exists: true, chunk_count: 1, indexed_at: '' },
    { path: 'notes.md', core: false, exists: true, chunk_count: 2, indexed_at: '' },
  ] })
  await expect(page.getByText('notes.md', { exact: true }).last()).toBeVisible()
  expect(await shown(page)).toEqual(['0 memories, 0 files', '4 memories, 2 files'])

  // The person can still show them, and hide them again.
  const toggle = page.getByRole('button', { name: /default files/i })
  await toggle.click()
  await expect(page.getByRole('button', { name: /^44 memories/ })).toBeVisible()
  await toggle.click()
  await expect(page.getByRole('button', { name: /^4 memories/ })).toBeVisible()
})
