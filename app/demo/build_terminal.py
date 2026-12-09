"""Render real command output (captured in demo/) into a terminal-style page for the demo video."""
import html
from pathlib import Path

D = Path(__file__).resolve().parent
digest = (D / "replay-output.md").read_text().split("## Everything else")[0].strip()
mcp = (D / "mcp-output.json").read_text().strip()
page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Recordkeeper agent</title>
<style>body{{margin:0;background:#0b0d12;color:#e6e8ee;font:15px/1.45 ui-monospace,Menlo,monospace;padding:28px 36px}}
.p{{color:#5b8cff}}.c{{color:#9aa1b1}}pre{{white-space:pre-wrap;margin:6px 0 22px}}h2{{font:600 13px system-ui;color:#9aa1b1;margin:0}}</style>
</head><body>
<h2>1 · The agent replays Dec 1 → now against a watched treasury (hypothetical holdings)</h2>
<pre><span class="p">$</span> python3 -m recordkeeper replay --start 2026-12-01T00:00:00Z --portfolio portfolio.example.json
{html.escape(digest)}</pre>
<h2 id="mcp">2 · Another agent calls the MCP tool before settling</h2>
<pre><span class="p">→</span> tools/call check_intent {{"token": "PFEc", "intent": "settle", "raw_amount": "40"}}
{html.escape(mcp)}</pre>
</body></html>"""
(D / "terminal.html").write_text(page)
print("wrote", D / "terminal.html")
