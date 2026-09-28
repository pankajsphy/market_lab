import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

// One renderer for everything Claude writes — the structured brief and the
// research answers both come back as markdown and are shown by this.
//
// **Why a library and not the hand parser this replaces.** The brief asked for
// headings, bullets and bold, which twenty lines covered. Tables are where
// that stops being true: a header row, an alignment row, ragged cells and
// inline formatting inside them is the point at which hand-rolling starts
// costing more than it saves. GFM also gives ordered lists and inline code for
// free, both of which the prompts now use.
//
// **Nothing here renders raw HTML.** `react-markdown` disallows it by default
// and no `rehype-raw` is installed, so markup in a model's output arrives as
// text. That matters because some of this content is quoting headlines and
// community posts, which are untrusted.

export default function Markdown({ children }: { children: string }) {
  return (
    <div className="md">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          // Wrapped so a wide table scrolls inside its own box instead of
          // pushing the page sideways.
          table: ({ children }) => (
            <div className="md-table-wrap">
              <table className="data-table">{children}</table>
            </div>
          ),
          // Anything the model links to is external and untrusted.
          a: ({ href, children }) => (
            <a href={href} target="_blank" rel="noopener noreferrer nofollow">{children}</a>
          ),
        }}
      >
        {children}
      </ReactMarkdown>
    </div>
  );
}
