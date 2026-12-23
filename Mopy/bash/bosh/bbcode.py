# -*- coding: utf-8 -*-
#
# GPL License and Copyright Notice ============================================
#  This file is part of Wrye Bash.
#
#  Wrye Bash is free software: you can redistribute it and/or
#  modify it under the terms of the GNU General Public License
#  as published by the Free Software Foundation, either version 3
#  of the License, or (at your option) any later version.
#
#  Wrye Bash is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU General Public License for more details.
#
#  You should have received a copy of the GNU General Public License
#  along with Wrye Bash.  If not, see <https://www.gnu.org/licenses/>.
#
#  Wrye Bash copyright (C) 2005-2009 Wrye, 2010-2026 Wrye Bash Team
#  https://github.com/wrye-bash
#
# =============================================================================
"""Nexus BBCode (a package's fomod\\info.xml Description) as the simple HTML
wx's HtmlWindow shows. The text is escaped first, so no HTML in it gets
through, except Nexus's own <br />. [img] and [youtube] become links -
nothing is fetched - and links only go to http(s), www. and mailto. Tags
Nexus does not have stay as typed; an unclosed tag ends with the text."""
import re

_BLOCKS = frozenset(('center', 'left', 'right', 'quote', 'spoiler', 'code',
    'heading', 'line', 'list', 'ul', 'ol', 'li', '*', 'table', 'tr', 'th',
    'td', 'hr'))
# Closing one of these with nothing open drops it
_INLINE = frozenset(('b', 'i', 'u', 's', 'sub', 'sup', 'size', 'color',
    'font', 'url', 'img', 'email', 'youtube'))
_SIMPLE = frozenset(('b', 'i', 'u', 's', 'sub', 'sup', 'tr', 'th', 'td'))

# Nexus's line breaks: '<br />' in any spelling; one right after a newline
# is the same break (the Nexus API writes '\n<br />')
_BR = re.compile(r'\n?<br\s*/?>', re.I)
# [tag], [/tag], [tag=value], [img width=1,height=2]
_TOKEN = re.compile(
    r'\[(/?)([A-Za-z]+|\*)(?:=([^\]\n]*)|\s+[^\]\n=]*=[^\]\n]*)?\]')
_LINK_OK = re.compile(r'^(https?://|mailto:)\S+$', re.I)
_HEX = re.compile(r'^#?([0-9A-Fa-f]{3}|[0-9A-Fa-f]{6})$')
_NAME = re.compile(r'^[A-Za-z]+$')
_FAMILY = re.compile(r'^[A-Za-z0-9 _-]+$')

def _esc(text):
    return (text.replace('&', '&amp;').replace('<', '&lt;')
            .replace('>', '&gt;').replace('"', '&quot;'))

def link_target(url: str) -> str:
    """The address a link may open, or '' for anything else."""
    url = url.strip()
    if len(url) >= 2 and url[0] in '"\'' and url[-1] == url[0]:
        url = url[1:-1].strip()
    if url.lower().startswith('www.'):
        url = 'https://' + url
    return url if _LINK_OK.match(url) else ''

def _anchor(url, text_html):
    if target := link_target(url):
        return f'<a href="{_esc(target)}">{text_html}</a>'
    return text_html

def _color(value):
    """A #RGB / #RRGGBB, bare hex as Nexus writes it, or a name."""
    if ma := _HEX.match(value):
        return '#' + ma.group(1)
    return value if _NAME.match(value) else ''

def bbcode_to_html(bbcode: str) -> str:
    src = bbcode.replace('\r\n', '\n').replace('\r', '\n')
    src = _BR.sub('\n', src)
    out = []
    opened = [] # (tag, closing html)
    drop_newline = False # right after a block tag
    def _text(t):
        nonlocal drop_newline
        if drop_newline and t.startswith('\n'):
            t = t[1:]
        drop_newline = False
        out.append(_esc(t).replace('\n', '<br>'))
    def _block_starts(): # a block tag ends the line before it
        if (so_far := ''.join(out)).endswith('<br>'):
            out[:] = [so_far[:-4]]
    def _push(tag, open_html, close_html):
        out.append(open_html)
        opened.append((tag, close_html))
    pos = 0
    for ma in _TOKEN.finditer(src):
        if ma.start() < pos:
            continue # inside a tag's content already used
        _text(src[pos:ma.start()])
        pos = ma.end()
        closing = bool(ma.group(1))
        tag = ma.group(2).lower()
        has_value = ma.group(3) is not None
        value = (ma.group(3) or '').strip()
        if tag in _BLOCKS:
            _block_starts()
        if closing:
            # Close it and whatever was left open inside it
            for i in range(len(opened) - 1, -1, -1):
                if opened[i][0] == tag:
                    while len(opened) > i:
                        out.append(opened.pop()[1])
                    break
            else:
                if tag not in _BLOCKS and tag not in _INLINE:
                    out.append(_esc(ma.group(0)))
            drop_newline = tag in _BLOCKS
            continue
        # Tags whose content is a URL or plain text, not more BBCode
        if (tag in ('img', 'youtube', 'code') or
                (tag in ('url', 'email') and not has_value)):
            close = re.compile(re.escape(f'[/{tag}]'), re.I).search(src, pos)
            content = src[pos:close.start()] if close else src[pos:]
            pos = close.end() if close else len(src)
            if tag == 'code':
                out.append(f'<pre>{_esc(content)}</pre>')
                drop_newline = True
            elif tag == 'youtube':
                url = 'https://www.youtube.com/watch?v=' + content.strip()
                out.append(_anchor(url, _esc(url)))
            elif tag == 'email':
                out.append(_anchor('mailto:' + content.strip(),
                                   _esc(content.strip())))
            else:
                out.append(_anchor(content, _esc(content.strip())))
            continue
        if tag in _SIMPLE:
            _push(tag, f'<{tag}>', f'</{tag}>')
        elif tag == 'size':
            ok = value.isascii() and value.isdigit() and 1 <= int(value) <= 7
            _push(tag, f'<font size="{value}">' if ok else '<font>',
                  '</font>')
        elif tag == 'color':
            c = _color(value)
            _push(tag, f'<font color="{c}">' if c else '<font>', '</font>')
        elif tag == 'font':
            _push(tag, f'<font face="{value}">' if _FAMILY.match(value)
                  else '<font>', '</font>')
        elif tag in ('center', 'left', 'right'):
            _push(tag, f'<div align="{tag}">', '</div>')
        elif tag == 'quote':
            who = f'<i>{_esc(value)}</i><br>' if value else ''
            _push(tag, f'<blockquote>{who}', '</blockquote>')
        elif tag == 'spoiler':
            _push(tag, f'<p><b>{_esc(_("Spoiler:"))}</b></p><blockquote>',
                  '</blockquote>')
        elif tag == 'heading':
            _push(tag, '<h2>', '</h2>')
        elif tag in ('line', 'hr'):
            out.append('<hr>')
        elif tag in ('list', 'ul', 'ol'):
            numbered = tag == 'ol' or (tag == 'list' and has_value)
            _push(tag, '<ol>' if numbered else '<ul>',
                  '</ol>' if numbered else '</ul>')
        elif tag == '*':
            out.append('<li>')
        elif tag == 'li':
            _push(tag, '<li>', '</li>')
        elif tag == 'table':
            _push(tag, '<table border="1" cellspacing="0" cellpadding="3">',
                  '</table>')
        elif tag in ('url', 'email'): # with a value
            target = link_target('mailto:' + value if tag == 'email'
                                 else value)
            if target:
                _push(tag, f'<a href="{_esc(target)}">', '</a>')
            else:
                _push(tag, '', '')
        else:
            out.append(_esc(ma.group(0))) # not a tag Nexus has: as typed
            continue
        drop_newline = tag in _BLOCKS
    _text(src[pos:])
    while opened:
        out.append(opened.pop()[1])
    return ''.join(out)
