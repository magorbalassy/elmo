// Minimal Markdown to HTML for LLM answers: code blocks, inline code, bold / italic, headings, lists, links, paragraphs.
// The text is HTML-escaped first, so nothing from the answer can inject markup (Angular sanitizes [innerHTML] too).

function escape(text: string): string {
  return text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

function inline(text: string): string {
  return text
    .replace(/`([^`]+)`/g, '<code>$1</code>')
    .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
    .replace(/(^|[^*])\*([^*\s][^*]*)\*/g, '$1<em>$2</em>')
    .replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>');
}

export function renderMarkdown(source: string): string {
  const out: string[] = [];
  const parts = escape(source).split(/^```[^\n]*\n?/m);
  // even parts: text, odd parts: code blocks (an unclosed block while streaming is still shown as code)
  parts.forEach((part, i) => {
    if (i % 2 === 1) {
      out.push(`<pre><code>${part.replace(/\n$/, '')}</code></pre>`);
      return;
    }
    let list: 'ul' | 'ol' | null = null;
    let para: string[] = [];
    const flush = () => {
      if (para.length) out.push(`<p>${inline(para.join('<br>'))}</p>`);
      para = [];
    };
    const closeList = () => {
      if (list) out.push(`</${list}>`);
      list = null;
    };
    for (const line of part.split('\n')) {
      const heading = line.match(/^(#{1,4})\s+(.*)$/);
      const bullet = line.match(/^\s*[-*]\s+(.*)$/);
      const numbered = line.match(/^\s*\d+[.)]\s+(.*)$/);
      if (heading) {
        flush(); closeList();
        out.push(`<h${heading[1].length + 2}>${inline(heading[2])}</h${heading[1].length + 2}>`);
      } else if (bullet || numbered) {
        flush();
        const kind = bullet ? 'ul' : 'ol';
        if (list !== kind) { closeList(); out.push(`<${kind}>`); list = kind; }
        out.push(`<li>${inline((bullet ?? numbered)![1])}</li>`);
      } else if (!line.trim()) {
        flush(); closeList();
      } else {
        closeList();
        para.push(line);
      }
    }
    flush(); closeList();
  });
  return out.join('');
}
