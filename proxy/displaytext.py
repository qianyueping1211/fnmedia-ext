"""Plain descriptions for native clients; never change stored source records."""
import html
import re
from html.parser import HTMLParser


class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts=[]
        self.hidden=[]

    def handle_starttag(self,tag,attrs):
        if tag in ('script','style'):
            self.hidden.append(tag)
        elif not self.hidden and tag in ('p','br','div','li','tr','h1','h2','h3','hr'):
            self.parts.append('\n')

    def handle_endtag(self,tag):
        if self.hidden:
            if tag==self.hidden[-1]:self.hidden.pop()
        elif tag in ('p','div','li','tr','h1','h2','h3'):
            self.parts.append('\n')

    def handle_data(self,data):
        if not self.hidden:self.parts.append(data)


def plain(value):
    text=str(value or '')
    # CMS feeds sometimes encode the same HTML twice.
    for _ in range(3):
        decoded=html.unescape(text)
        if decoded==text:break
        text=decoded
    parser=_Text()
    parser.feed(text)
    parser.close()
    lines=[]
    for line in ''.join(parser.parts).splitlines():
        line=re.sub(r'[\s\u200b\ufeff]+',' ',line).strip()
        if line:lines.append(line)
    return '\n'.join(lines)
