# Check for benchmark task T10 (board_markdown.py). Run from bench/board_src: python3 ../verify/T10.py
import sys

sys.path.insert(0, ".")
import board_markdown as m  # noqa: E402

cases = [
    ("# Title", "<h1>Title</h1>"),
    ("### Small", "<h3>Small</h3>"),
    ("####### no", "<p>####### no</p>"),
    ("#nospace", "<p>#nospace</p>"),
    ("line one\nline two\n\nnext", "<p>line one line two</p>\n<p>next</p>"),
    ("- a\n- b\n* c", "<ul>\n<li>a</li>\n<li>b</li>\n<li>c</li>\n</ul>"),
    ("1. x\n2. y", "<ol>\n<li>x</li>\n<li>y</li>\n</ol>"),
    ("para\n- item", "<p>para</p>\n<ul>\n<li>item</li>\n</ul>"),
    ("- a\n1. b", "<ul>\n<li>a</li>\n</ul>\n<ol>\n<li>b</li>\n</ol>"),
    ("```py\nx = 1 < 2\n```", '<pre><code class="language-py">x = 1 &lt; 2\n</code></pre>'),
    ("```\n**not bold**\n\n# not a heading\n```", "<pre><code>**not bold**\n\n# not a heading\n</code></pre>"),
    ("```\nopen to the end", "<pre><code>open to the end\n</code></pre>"),
    ("use `a<b` and **bold** and *em*", "<p>use <code>a&lt;b</code> and <strong>bold</strong> and <em>em</em></p>"),
    ("`**x**`", "<p><code>**x**</code></p>"),
    ("[site](https://ex.com/a?b=1&c=2)", '<p><a href="https://ex.com/a?b=1&amp;c=2">site</a></p>'),
    ("[x](docs/a.md)", '<p><a href="docs/a.md">x</a></p>'),
    ("[top](#intro) and [root](/x)", '<p><a href="#intro">top</a> and <a href="/x">root</a></p>'),
    ("[bad](javascript:void0)", "<p>bad</p>"),
    ('a & b <i> "q"', "<p>a &amp; b &lt;i&gt; &quot;q&quot;</p>"),
    ("## **B** `c`", "<h2><strong>B</strong> <code>c</code></h2>"),
    ("- **a** [l](http://x.y)", '<ul>\n<li><strong>a</strong> <a href="http://x.y">l</a></li>\n</ul>'),
    ("", ""),
    ("\n\n  \n", ""),
    ("# T\n\ntext\n- a\n\n```\nc\n```\nend",
     "<h1>T</h1>\n<p>text</p>\n<ul>\n<li>a</li>\n</ul>\n<pre><code>c\n</code></pre>\n<p>end</p>"),
    ("  indented   words  \nnext line", "<p>indented   words next line</p>"),
]
for src, want in cases:
    got = m.render(src)
    assert got == want, "render(%r)\n got  %r\n want %r" % (src, got, want)
print("T10 ok")
