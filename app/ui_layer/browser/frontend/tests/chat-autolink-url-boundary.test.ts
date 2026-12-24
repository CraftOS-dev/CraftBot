import { expect, test, type Page } from '@playwright/test'

// Bare URLs end at the first character not allowed in a URL by RFC 3986
// (issue #550), on the real chat page with a fake socket (panel-agent-apps
// harness): no backend processes or user data.
const receive = (page: Page, type: string, data: unknown) => page.evaluate(({ type, data }) => (window as any).panelReceive({ type, data }), { type, data })
const escape = (text: string) => text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')

// Each case is one paragraph: its markdown, the text it shows, and its
// links as [text, href as written]. The text must survive whole, link or not.
const cases: { markdown: string, text: string, links: [string, string][] }[] = [
  // The issue's examples.
  { markdown: 'アプリは（http://127.0.0.1:3110/）で起動しました。', text: 'アプリは（http://127.0.0.1:3110/）で起動しました。', links: [['http://127.0.0.1:3110/', 'http://127.0.0.1:3110/']] },
  { markdown: 'see http://127.0.0.1:3110/。Then', text: 'see http://127.0.0.1:3110/。Then', links: [['http://127.0.0.1:3110/', 'http://127.0.0.1:3110/']] },
  { markdown: 'www.example.com、ok', text: 'www.example.com、ok', links: [['www.example.com', 'http://www.example.com']] },
  // Japanese and Korean words right after the URL, with no punctuation.
  { markdown: 'http://127.0.0.1:3110/で起動しました', text: 'http://127.0.0.1:3110/で起動しました', links: [['http://127.0.0.1:3110/', 'http://127.0.0.1:3110/']] },
  { markdown: '주소는 https://example.com/path에서 확인하세요', text: '주소는 https://example.com/path에서 확인하세요', links: [['https://example.com/path', 'https://example.com/path']] },
  // Any script: Thai right after the URL.
  { markdown: 'ดูที่ https://example.com/pathภาษาไทย', text: 'ดูที่ https://example.com/pathภาษาไทย', links: [['https://example.com/path', 'https://example.com/path']] },
  // Inside bold; trailing ASCII punctuation before the cut is left out.
  { markdown: '**http://x.com/。強調**', text: 'http://x.com/。強調', links: [['http://x.com/', 'http://x.com/']] },
  { markdown: '詳細は https://example.com/a.。です', text: '詳細は https://example.com/a.。です', links: [['https://example.com/a', 'https://example.com/a']] },
  // "www." after full-width punctuation, and a URL in plain brackets: GFM
  // finds these in a second pass that gives the links no source position.
  { markdown: 'アプリは（www.example.com）です。', text: 'アプリは（www.example.com）です。', links: [['www.example.com', 'http://www.example.com']] },
  { markdown: '詳細は「www.example.com/a」です', text: '詳細は「www.example.com/a」です', links: [['www.example.com/a', 'http://www.example.com/a']] },
  { markdown: '[参考: http://127.0.0.1:3110/。次]', text: '[参考: http://127.0.0.1:3110/。次]', links: [['http://127.0.0.1:3110/', 'http://127.0.0.1:3110/']] },
  // ASCII closers before the cut are left out; a ")" that closes a "(" stays.
  { markdown: 'アプリ(http://127.0.0.1:3110/)で起動しました', text: 'アプリ(http://127.0.0.1:3110/)で起動しました', links: [['http://127.0.0.1:3110/', 'http://127.0.0.1:3110/']] },
  { markdown: '(http://127.0.0.1:3110)で', text: '(http://127.0.0.1:3110)で', links: [['http://127.0.0.1:3110', 'http://127.0.0.1:3110']] },
  { markdown: '**http://127.0.0.1:3110/**で起動しました', text: '**http://127.0.0.1:3110/**で起動しました', links: [['http://127.0.0.1:3110/', 'http://127.0.0.1:3110/']] },
  { markdown: 'https://ja.wikipedia.org/wiki/A_(B)です', text: 'https://ja.wikipedia.org/wiki/A_(B)です', links: [['https://ja.wikipedia.org/wiki/A_(B)', 'https://ja.wikipedia.org/wiki/A_(B)']] },
  // Unchanged: ASCII ")" trimmed by GFM, a path/query/fragment, an email.
  { markdown: 'see (http://127.0.0.1:3110/) ok', text: 'see (http://127.0.0.1:3110/) ok', links: [['http://127.0.0.1:3110/', 'http://127.0.0.1:3110/']] },
  { markdown: 'go https://example.com/a/b?q=1&r=2#frag now', text: 'go https://example.com/a/b?q=1&r=2#frag now', links: [['https://example.com/a/b?q=1&r=2#frag', 'https://example.com/a/b?q=1&r=2#frag']] },
  { markdown: 'mail a@example.com。次', text: 'mail a@example.com。次', links: [['a@example.com', 'mailto:a@example.com']] },
  // Unchanged: explicit links keep what their author wrote.
  { markdown: '[テキスト](https://example.com/（括弧）) です', text: 'テキスト です', links: [['テキスト', 'https://example.com/（括弧）']] },
  { markdown: 'angle <https://example.com/）> ok', text: 'angle https://example.com/） ok', links: [['https://example.com/）', 'https://example.com/）']] },
  // Raw non-ASCII ends the link too; percent-encoded it stays in.
  { markdown: 'see https://example.com/café ok', text: 'see https://example.com/café ok', links: [['https://example.com/caf', 'https://example.com/caf']] },
  { markdown: 'see https://example.com/caf%C3%A9 ok', text: 'see https://example.com/caf%C3%A9 ok', links: [['https://example.com/caf%C3%A9', 'https://example.com/caf%C3%A9']] },
  // No host left after the cut: plain text, no link.
  { markdown: 'see http://日本.jp/ ok', text: 'see http://日本.jp/ ok', links: [] },
  { markdown: 'www.日本.jp ok', text: 'www.日本.jp ok', links: [] },
  // Cut inside a longer domain name: plain text, never a link to another host.
  { markdown: 'https://münchen.de/ ok', text: 'https://münchen.de/ ok', links: [] },
  { markdown: 'http://www.日本.jp/ ok', text: 'http://www.日本.jp/ ok', links: [] },
  { markdown: 'https://blog.日本語.jp/ ok', text: 'https://blog.日本語.jp/ ok', links: [] },
  // Words after a whole domain name do not count as more of it.
  { markdown: 'http://example.comです。詳細', text: 'http://example.comです。詳細', links: [['http://example.com', 'http://example.com']] },
  { markdown: 'https://example.comは3.5倍です', text: 'https://example.comは3.5倍です', links: [['https://example.com', 'https://example.com']] },
]

test('a bare URL ends at the first character not allowed in a URL, and other links are unchanged', async ({ page }) => {
  await page.goto('/tests/panel-agent-apps.html')
  await page.waitForFunction(() => typeof (window as any).panelReceive === 'function')
  await receive(page, 'chat_message', {
    messageId: 'url-boundary-links', sessionId: 'dest', sender: 'Agent', style: 'agent', timestamp: Date.now(),
    content: cases.map(c => c.markdown).join('\n\n'),
  })

  for (const { text, links } of cases) {
    const paragraph = page.locator('p').filter({ hasText: new RegExp(`^${escape(text)}$`) })
    await expect(paragraph, text).toHaveCount(1)
    const found = paragraph.getByRole('link')
    await expect(found, text).toHaveCount(links.length)
    for (const [i, [name, href]] of links.entries()) {
      await expect(found.nth(i), text).toHaveText(name)
      // Markdown percent-encodes non-ASCII characters in every href.
      await expect(found.nth(i), text).toHaveAttribute('href', encodeURI(decodeURI(href)))
    }
  }
})
