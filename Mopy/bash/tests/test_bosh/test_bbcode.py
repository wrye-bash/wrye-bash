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
"""Tests for the bbcode module. All text is made up."""
from ...bosh.bbcode import bbcode_to_html as html

def test_description():
    src = ('[center][b][size=5][color=0066CC]Example Mod - Special '
           'Edition[/color][/size][/b][/center]\nA made-up mod.\nIts story: '
           '...\n\nThe end.')
    assert html(src) == (
        '<div align="center"><b><font size="5"><font color="#0066CC">'
        'Example Mod - Special Edition</font></font></b></div>A made-up '
        'mod.<br>Its story: ...<br><br>The end.')

def test_nexus_line_breaks():
    src = ('[b]Please Read[/b]\n<br />\n<br />One line.\n<br />\n<br />'
           'Credits\n<br />first<BR>second<br/>end')
    assert html(src) == ('<b>Please Read</b><br><br>One line.<br><br>'
                         'Credits<br>first<br>second<br>end')
    # Only <br> is HTML here: anything else stays text
    assert html('a<br />b <i>c</i>') == 'a<br>b &lt;i&gt;c&lt;/i&gt;'

def test_text_is_escaped():
    assert html('<script>alert(1)</script> & "x"') == (
        '&lt;script&gt;alert(1)&lt;/script&gt; &amp; &quot;x&quot;')
    # A colour or font that is not one is dropped, not passed through
    assert html('[color=red" onclick="x]a[/color]') == '<font>a</font>'
    assert html('[font=Arial;color:red]a[/font]') == '<font>a</font>'
    assert html('[font=Arial]a[/font]') == '<font face="Arial">a</font>'
    assert html('[color=#fff]a[/color]') == '<font color="#fff">a</font>'
    assert html('[color=Gold]a[/color]') == '<font color="Gold">a</font>'

def test_links_open_only_web_pages():
    assert html('[url]https://example.com/[/url]') == (
        '<a href="https://example.com/">https://example.com/</a>')
    assert html('[url=www.example.com]Ex[/url]') == (
        '<a href="https://www.example.com">Ex</a>')
    assert html('[URL="https://a.example/?x=1&y=2"]A[/URL]') == (
        '<a href="https://a.example/?x=1&amp;y=2">A</a>')
    assert html('[url=javascript:alert(1)]no[/url]') == 'no'
    assert html('[url]file:///C:/x[/url]') == 'file:///C:/x'
    assert html('[email=a@b.example]me[/email]') == (
        '<a href="mailto:a@b.example">me</a>')

def test_images_and_videos_are_links():
    assert html('[img]https://i.example/a.png[/img]') == (
        '<a href="https://i.example/a.png">https://i.example/a.png</a>')
    assert html('[img width=10,height=20]https://i.example/a.png[/img]') == (
        '<a href="https://i.example/a.png">https://i.example/a.png</a>')
    assert html('[youtube]abc[/youtube]') == (
        '<a href="https://www.youtube.com/watch?v=abc">'
        'https://www.youtube.com/watch?v=abc</a>')

def test_lists_and_blocks_keep_no_stray_breaks():
    assert html('Needs:\n[list]\n[*]One\n[*]Two\n[/list]\nDone') == (
        'Needs:<ul><li>One<li>Two</ul>Done')
    assert html('[list=1][*]a[/list]') == '<ol><li>a</ol>'
    assert html('a\n[line]\nb') == 'a<hr>b'
    assert html('[quote=Someone]hi[/quote]') == (
        '<blockquote><i>Someone</i><br>hi</blockquote>')
    assert html('[spoiler]x[/spoiler]') == (
        '<p><b>Spoiler:</b></p><blockquote>x</blockquote>')

def test_unknown_and_unclosed_tags():
    assert html('[shadow]x[/shadow] [1] [b]bold') == (
        '[shadow]x[/shadow] [1] <b>bold</b>')
    # Closed out of order: what was open inside is closed with it
    assert html('[b][i]x[/b]y[/i]') == '<b><i>x</i></b>y'
    assert html('[size=big]x[/size]') == '<font>x</font>'

def test_code_is_shown_as_typed():
    assert html('[code][b]x[/b] <y>[/code]\nz') == (
        '<pre>[b]x[/b] &lt;y&gt;</pre>z')

def test_unclosed_url_runs_to_end():
    assert html('[url]https://example.com') == (
        '<a href="https://example.com">https://example.com</a>')
