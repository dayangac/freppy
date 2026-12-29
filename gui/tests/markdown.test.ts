import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { parseMarkdown } from '../src/lib/markdown'
import { Markdown } from '../src/ui/Markdown'

const html = (text: string) => renderToStaticMarkup(createElement(Markdown, { text })).replace(/^<div class="md">|<\/div>$/g, '')

describe('markdown from the agent', () => {
  it('draws the common forms', () => {
    expect(html('A **bold _and_ thin** word with `x < y`')).toBe('<p>A <strong>bold <em>and</em> thin</strong> word with <code>x &lt; y</code></p>')
    expect(html('# Top\n\n- one\n- [x] two\n\n3. three')).toContain('<ol start="3"><li>three</li></ol>')
    expect(html('| A | B |\n|---|---|\n| 1 | a\\|b |')).toContain('<td>a|b</td>')
  })
  it('never lets HTML, scripts or remote pictures through', () => {
    const out = html('<img src=x onerror=alert(1)> <script>x</script> ![pic](https://e.com/a.png) [go](javascript:alert(1)) [data](data:text/html,x)')
    expect(out).not.toMatch(/<img|<script|javascript:|href="data/)
    expect(out).toContain('&lt;img src=x')
    expect(out).toContain('<a href="https://e.com/a.png"')
  })
  it('opens links outside the page without a referrer', () => {
    expect(html('see https://e.com/a.pdf.')).toContain('<a href="https://e.com/a.pdf" title="https://e.com/a.pdf" target="_blank" rel="noopener noreferrer">')
  })
  it('undoes the escapes that the report uses', () => {
    expect(html('U\\_1 &lt;b&gt; \\*not bold\\*')).toBe('<p>U_1 &lt;b&gt; *not bold*</p>')
  })
  it('leaves net names with underscores and stars alone', () => {
    expect(html('SPI_MOSI_1 and 2 * 3 * 4')).toBe('<p>SPI_MOSI_1 and 2 * 3 * 4</p>')
  })
  it('stays fast on hostile text', () => {
    const t0 = performance.now()
    for (const s of ['*'.repeat(20_000), '['.repeat(20_000), '`'.repeat(20_001), '**a'.repeat(6000), '|-'.repeat(8000), '_a '.repeat(7000)]) parseMarkdown(s)
    expect(performance.now() - t0).toBeLessThan(1500)
  })
})
