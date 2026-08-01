import katex from "katex";
import MarkdownIt from "markdown-it";
import texmath from "markdown-it-texmath";

const markdown = new MarkdownIt({
  breaks: true,
  html: false,
  linkify: true,
  typographer: true
}).use(texmath, {
  delimiters: ["dollars", "brackets"],
  engine: katex,
  katexOptions: {
    output: "htmlAndMathml",
    strict: "ignore",
    throwOnError: false,
    trust: false
  }
});

markdown.renderer.rules.table_open = () =>
  '<div class="markdown-table-wrap"><table>';
markdown.renderer.rules.table_close = () => "</table></div>";

export function renderMarkdown(content: string): string {
  return markdown.render(content);
}
