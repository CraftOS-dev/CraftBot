// GFM autolink literals run until whitespace, so in text without spaces (Japanese,
// Chinese) a bare URL swallows the full-width punctuation and the sentence that
// follows it. This cuts a bare autolink at the first CJK character or full-width
// punctuation mark and leaves the rest as plain text. Links written as
// [text](url) or <url> are not touched.

const CJK_OR_FULLWIDTH = /[　-ヿ㐀-䶿一-鿿＀-￯]/

interface MdNode {
  type: string
  value?: string
  url?: string
  children?: MdNode[]
  position?: { start: { offset?: number } }
}

function trimChildren(parent: MdNode, source: string): void {
  const children = parent.children
  if (!children) return
  for (let i = 0; i < children.length; i++) {
    const node = children[i]
    if (node.type === 'link' && node.children?.length === 1 && node.children[0].type === 'text') {
      const first = source[node.position?.start.offset ?? -1]
      const text = node.children[0]
      const value = text.value ?? ''
      const url = node.url ?? ''
      const cut = value.search(CJK_OR_FULLWIDTH)
      // A bare autolink starts with its own text; [label](url) and <url> start
      // with "[" or "<".
      if (cut > 0 && first !== '[' && first !== '<' && url.endsWith(value)) {
        node.url = url.slice(0, url.length - (value.length - cut))
        text.value = value.slice(0, cut)
        children.splice(i + 1, 0, { type: 'text', value: value.slice(cut) })
        i++
      }
    } else {
      trimChildren(node, source)
    }
  }
}

export function remarkTrimAutolink() {
  return (tree: MdNode, file: { toString(): string }) => {
    trimChildren(tree, String(file))
  }
}
