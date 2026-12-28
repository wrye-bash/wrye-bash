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
"""The Mod Information pane of the Installers tab, in place of the Comments
box: a package's Mod ID, Version, Author and Custom URL, then its
Description, or the user's own text (the package's comments)."""
import threading
import webbrowser

from ..bosh import mod_info
from ..bosh.bbcode import bbcode_to_html, link_target
from ..gui import CENTER, Button, CheckBox, GridLayout, HLayout, \
    HtmlDisplay, Label, LayoutOptions, TextArea, TextField, VLayout, \
    call_after

def _custom_url_target(text):
    """The web address Custom URL opens, or '' if it is not one: it can come
    from the package, so it must never start a program or open a file. The
    https:// may be left out."""
    text = text.strip()
    if target := link_target(text):
        return target
    if not text or ':' in text or '\\' in text or text.startswith('/'):
        return ''
    return link_target(f'https://{text}')

class ModInfoPane:
    """Builds the pane in parent and shows the package set_package gives.
    on_change is called when something was saved in a package."""

    def __init__(self, parent, on_change):
        self._parent = parent
        self._on_change = on_change
        self._inst = None
        self._read = None # what came from the package's info.xml
        self._read_serial = 0 # only the newest background read is used
        self._fields = {}
        self._sources = {}
        rows = []
        for k, title in (('mod_id', _('Mod ID:')),
                         ('version', _('Version:')),
                         ('author', _('Author:'))):
            rows.append(self._field_row(parent, k, title))
        self._use_url = CheckBox(parent, _('Use Custom URL'))
        self._use_url.on_checked.subscribe(self._on_use_url)
        self._open_url = Button(parent, _('Open At..'),
                                on_click=self._on_open_url)
        url_label, _url_field, url_source = self._field_row(parent, 'url',
            _('Custom URL:'))
        url_field = self._fields['url']
        self._fields['url'].on_text_changed.subscribe(
            lambda _text: self._update_open_url())
        self._desc_source = Label(parent, '')
        self._desc_source.enabled = False # shown grey
        self.comments = TextArea(parent)
        # The package's Description, formatted - read-only
        self._description = HtmlDisplay(parent, on_link=self._on_link)
        self._description.visible = False
        center = LayoutOptions(v_align=CENTER)
        grid = GridLayout(h_spacing=4, v_spacing=2, stretch_cols=[1],
            items=[*rows, (None, (self._use_url, center)),
                   (url_label, (HLayout(spacing=4, items=[
                       (url_field, LayoutOptions(expand=True, weight=1)),
                       self._open_url]), LayoutOptions(expand=True)),
                    url_source)])
        VLayout(spacing=2, items=[
            Label(parent, _('Mod Information')),
            (grid, LayoutOptions(expand=True)),
            HLayout(spacing=4, items=[Label(parent, _('Description:')),
                                      self._desc_source]),
            (self.comments, LayoutOptions(expand=True, weight=1)),
            (self._description, LayoutOptions(expand=True, weight=1)),
        ]).apply_to(parent)

    def _field_row(self, parent, key, title):
        center = LayoutOptions(v_align=CENTER)
        fld = TextField(parent, on_enter=lambda: self._save_field(key))
        fld.on_focus_lost.subscribe(lambda: self._save_field(key))
        source = Label(parent, '')
        source.enabled = False # shown grey
        self._fields[key] = fld
        self._sources[key] = source
        return ((Label(parent, title), center),
                (fld, LayoutOptions(expand=True)),
                (source, center))

    # Showing -----------------------------------------------------------------
    def set_package(self, inst):
        """Show this package (None: show nothing)."""
        self._inst = inst
        self._read = None
        self._read_serial += 1
        if inst is not None and (info_xml := mod_info.find_info_xml(inst)):
            self._read = mod_info.cached_read(inst)
            if self._read is None:
                self._start_read(inst, info_xml)
        self._show()

    def _start_read(self, inst, info_xml):
        serial = self._read_serial
        size_time = inst.fsize, inst.ftime
        def _read():
            read = mod_info.read_info_xml(inst, info_xml)
            call_after(self._read_done, serial, inst, size_time, read)
        threading.Thread(target=_read, daemon=True).start()

    def _read_done(self, serial, inst, size_time, read):
        try:
            self._apply_read(serial, inst, size_time, read)
        except RuntimeError: # the pane is gone - Wrye Bash is closing
            pass

    def _apply_read(self, serial, inst, size_time, read):
        if (inst.fsize, inst.ftime) != size_time:
            return # changed while we read it, read again when selected
        if read is None:
            return # could not be read, try again when selected
        mod_info.store_read(inst, read)
        self._on_change()
        if serial == self._read_serial:
            self._read = read
            self._show(keep_typed=True)

    def _show(self, keep_typed=False):
        """Fill the pane. With keep_typed, leave alone what was typed and
        not saved yet."""
        inst = self._inst
        info = mod_info.resolve(inst, self._read) if inst else None
        is_info = info is not None and not inst.is_marker
        for k, fld in self._fields.items():
            if keep_typed and fld.modified:
                continue
            f = getattr(info, k) if info else mod_info.Field()
            fld.text_content = f.value
            fld.modified = False
            fld.enabled = is_info
            self._sources[k].label_text = f.source
        self._use_url.is_checked = bool(info and info.use_url)
        self._use_url.enabled = is_info
        self._update_open_url()
        if not keep_typed or not self.comments.modified:
            self._show_description(info)
        # The grey labels change width with their text
        self._parent.update_layout()

    def _show_description(self, info):
        """The package's Description, read-only; else the user's own text
        (the comments), which can be typed in - also on top of a
        Description, if the comments have text."""
        comments = self._inst.comments if self._inst else ''
        desc = info.description if info else mod_info.Field()
        show_desc = bool(desc.value and not comments)
        self.comments.visible = not show_desc
        self._description.visible = show_desc
        if show_desc:
            self._description.set_html(bbcode_to_html(desc.value))
            self.comments.text_content = ''
            self.comments.editable = False
            self._desc_source.label_text = desc.source
        else:
            self.comments.text_content = comments
            self.comments.editable = self._inst is not None
            if comments:
                self._desc_source.label_text = _('your text')
            elif self._inst is not None:
                self._desc_source.label_text = _(
                    'None in this package. Type here to add your own.')
            else:
                self._desc_source.label_text = ''
        self.comments.modified = False

    def _update_open_url(self):
        self._open_url.enabled = (self._use_url.is_checked and
            self._use_url.enabled and
            bool(_custom_url_target(self._fields['url'].text_content)))

    # Saving ------------------------------------------------------------------
    def _save_field(self, key):
        fld = self._fields[key]
        if self._inst is None or not fld.modified:
            return
        fld.modified = False
        if mod_info.set_edit(self._inst, key, fld.text_content, self._read):
            self._on_change()
        self._show(keep_typed=True)

    def _on_use_url(self, checked):
        if self._inst is not None and mod_info.set_edit(
                self._inst, 'use_url', checked, self._read):
            self._on_change()
        self._update_open_url()

    @staticmethod
    def _on_link(address):
        if target := link_target(address):
            webbrowser.open(target)

    def _on_open_url(self):
        self._save_field('url')
        if target := _custom_url_target(self._fields['url'].text_content):
            webbrowser.open(target)

    def save(self, inst):
        """Save what was typed and not saved yet into inst, the package
        shown as it is now in the data store (None if it is gone)."""
        if inst is None or self._inst is None or \
                inst.fn_key != self._inst.fn_key:
            return
        self._inst = inst
        for k in self._fields:
            self._save_field(k)
        if self.comments.modified and self.comments.editable:
            self._inst.comments = self.comments.text_content
            self._on_change()
            self.comments.modified = False
