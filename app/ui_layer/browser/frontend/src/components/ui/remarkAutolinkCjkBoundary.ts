import type { Link, Parent, Root, Text } from 'mdast'

// The longest run of characters allowed in a URL by RFC 3986 (section 2:
// unreserved, reserved and "%" for percent-encoding). GFM's autolink
// literal only stops at whitespace or "<", so in text without spaces
// (Japanese, Chinese, Korean, Thai, ...) a URL ran on over the following
// punctuation and words (issue #550). A bare URL now ends at the first
// character outside this set; percent-encoded URLs are unaffected.
const RFC3986_URL_CHARACTERS = /^[A-Za-z0-9\-._~:/?#[\]@!$&'()*+,;=%]*/

// Trailing punctuation GFM leaves out of a bare URL.
const TRAILING_PUNCTUATION = /[.,:;!?]+$/

// What is left must still be a link: a scheme or "www." followed by a host.
const USABLE = /^(?:[a-z][a-z0-9+.-]*:\/\/|www\.)[^/?#.]/i

// A bare autolink literal ("http://…", "www.…", "a@b.c") starts at the
// same place as its text. "<url>" starts one character earlier (at "<"),
// and "[text](url)" at "[", so those are never changed.
function bareLiteralText(link: Link): Text | undefined {
  const [child] = link.children
  if (link.children.length !== 1 || child.type !== 'text') return undefined
  const start = link.position?.start.offset
  if (start === undefined || start !== child.position?.start.offset) return undefined
  // GFM's href is the text with a prefix ("http://" for www., "mailto:").
  return link.url.endsWith(child.value) ? child : undefined
}

// Cut a bare URL at its first character not allowed in a URL; the rest
// goes back into the paragraph as plain text after the link.
function splitLink(link: Link): Array<Link | Text> | undefined {
  const text = bareLiteralText(link)
  if (!text) return undefined
  const cut = RFC3986_URL_CHARACTERS.exec(text.value)![0].length
  if (cut === text.value.length) return undefined

  const head = text.value.slice(0, cut)
  const kept = head.replace(TRAILING_PUNCTUATION, '')
  const rest = text.value.slice(kept.length)
  if (!USABLE.test(kept)) return [{ type: 'text', value: text.value }]

  const prefix = link.url.slice(0, link.url.length - text.value.length)
  return [
    { ...link, url: prefix + kept, children: [{ type: 'text', value: kept }], position: undefined },
    { type: 'text', value: rest },
  ]
}

function visit(parent: Parent): void {
  for (let i = 0; i < parent.children.length; i++) {
    const node = parent.children[i]
    if (node.type === 'link') {
      const replacement = splitLink(node)
      if (replacement) {
        parent.children.splice(i, 1, ...replacement)
        i += replacement.length - 1
      }
    } else if ('children' in node) {
      visit(node)
    }
  }
}

// Remark plugin; use after remark-gfm.
export function remarkAutolinkCjkBoundary() {
  return (tree: Root) => visit(tree)
}
