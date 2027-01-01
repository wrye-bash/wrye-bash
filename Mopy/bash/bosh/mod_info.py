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
"""Mod Information for the Installers tab: a package's Mod ID, Version,
Author, Custom URL and Description, and where each came from. A field is
what the user typed, else what the package's fomod\\info.xml says, else (Mod
ID only) the number in the package's name. meta.ini is never read.

Stored in the package's extras_dict:
 - 'mod_info': what the user typed, by field ('mod_id', 'version', 'author',
   'url', 'use_url'). A field that is not there was not typed.
 - 'mod_info_read': what was read from info.xml, with the package's size and
   modified time; read again when those change.
 - 'mod_info_nexus': the Mod ID (and file ID) the Wrye Bash Nexus Downloader
   found for the package; used before info.xml and the name.
Both dicts are replaced, never changed in place: Duplicate makes a shallow
copy of extras_dict, so the two packages share them."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from xml.etree import ElementTree as etree

from ..bolt import deprint
from ..wbtemp import cleanup_temp_dir

EDITS_KEY = 'mod_info'
READ_KEY = 'mod_info_read'
NEXUS_KEY = 'mod_info_nexus'
TEXT_FIELDS = ('mod_id', 'version', 'author', 'url')

# info.xml with a long Description is a few KB
_MAX_BYTES = 1 << 20
_INFO_XML = os.path.join('fomod', 'info.xml').lower()
# The info.xml elements we use, by our name. Read ignoring case: FOMM wrote
# them in lower case, Nexus Mod Manager and Vortex capitalized.
_XML_FIELDS = {'mod_id': 'id', 'version': 'version', 'author': 'author',
               'url': 'website', 'description': 'description',
               'file_id': 'downloadid'}

def _is_number(text): return text.isascii() and text.isdigit()

def _src_xml(): return _('from info.xml')
def src_name(): return _('from name')
def _src_nexus(): return _('from Nexus')
def _src_edit(): return _('your edit')

@dataclass(slots=True)
class Field:
    """One field's value and where it came from - empty with no value."""
    value: str = ''
    source: str = ''

@dataclass(slots=True)
class ModInfo:
    """What the Mod Information pane shows for a package."""
    mod_id: Field = field(default_factory=Field)
    version: Field = field(default_factory=Field)
    author: Field = field(default_factory=Field)
    url: Field = field(default_factory=Field)
    use_url: bool = False
    # The package's Description (Nexus BBCode), never the user's text
    description: Field = field(default_factory=Field)
    # From the package alone: what clearing a typed field goes back to
    read: dict[str, Field] = field(default_factory=dict)

    def custom_url(self):
        """The Custom URL if Use Custom URL is ticked, else ''."""
        return self.url.value if self.use_url else ''

def find_info_xml(inst) -> str:
    """The path of the package's fomod\\info.xml as it is in the package,
    ignoring case: under the package's root (like fomod\\ModuleConfig.xml),
    else at the top. '' if there is none."""
    if inst.is_marker:
        return ''
    root = inst.extras_dict.get('root_path', '').lower()
    at_top = ''
    for full, _size, _crc in inst.fileSizeCrcs:
        full_lower = full.lower()
        if full_lower == root + _INFO_XML:
            return full
        if not at_top and full_lower == _INFO_XML:
            at_top = full
    return at_top

def parse_info_xml(data: bytes) -> dict[str, str]:
    """The fields of an info.xml, by our names; empty ones left out. Bytes,
    so that the parser picks the encoding - Nexus Mod Manager wrote UTF-16
    with no XML declaration. A file that is not XML gives nothing."""
    try:
        root = etree.fromstring(data)
    except (etree.ParseError, ValueError):
        return {}
    by_tag = {}
    for child in root:
        if isinstance(child.tag, str):
            by_tag.setdefault(child.tag.lower(), child)
    read = {}
    for our_name, tag in _XML_FIELDS.items():
        if (elem := by_tag.get(tag)) is None:
            continue
        if text := ''.join(elem.itertext()).strip():
            read[our_name] = text
    # Nexus Mod Manager wrote -1 for no number; a Mod ID is only digits
    for k in ('mod_id', 'file_id'):
        if k in read and (not _is_number(read[k]) or int(read[k]) == 0):
            del read[k]
    return read

def read_info_xml(inst, info_xml: str) -> dict[str, str] | None:
    """Read the package's info.xml (at the path find_info_xml gave) - from
    the folder for a project, unpacked to a temporary folder for an
    archive. None if it could not be read. Slow for a solid archive: call
    it from a background thread."""
    unpack_dir = None
    try:
        if inst.is_archive:
            unpack_dir = inst.unpackToTemp([info_xml])
            path = os.path.join(unpack_dir, info_xml)
        else:
            path = os.path.join(inst.abs_path, info_xml)
        with open(path, 'rb') as ins:
            data = ins.read(_MAX_BYTES + 1)
    except Exception: # an archive that will not open raises many things
        deprint(f'Could not read {info_xml} of {inst.fn_key}', traceback=True)
        return None
    finally:
        if unpack_dir is not None:
            cleanup_temp_dir(unpack_dir)
    return {} if len(data) > _MAX_BYTES else parse_info_xml(data)

def cached_read(inst) -> dict[str, str] | None:
    """What was read from the package, if it was read at its current size
    and modified time, else None."""
    cache = inst.extras_dict.get(READ_KEY)
    if (cache and cache.get('size') == inst.fsize and
            cache.get('mtime') == inst.ftime):
        return cache.get('fields', {})
    return None

def store_read(inst, read: dict[str, str]):
    inst.extras_dict[READ_KEY] = {'size': inst.fsize, 'mtime': inst.ftime,
                                  'fields': dict(read)}

def _mod_id_from_name(inst) -> str:
    from . import reTesNexus # bosh imports this module's users
    ma = reTesNexus.search(str(inst.fn_key))
    return ma.group(2) if ma else ''

def resolve(inst, read: dict[str, str] | None) -> ModInfo:
    """Work out each field, strongest source first. read is what came from
    the package's info.xml (None or {} if nothing did)."""
    info = ModInfo()
    if inst.is_marker:
        return info
    read = read or {}
    xml = _src_xml()
    def _read_field(k):
        return Field(read[k], xml) if read.get(k) else Field()
    pkg = info.read
    nexus_id = inst.extras_dict.get(NEXUS_KEY, {}).get('mod_id')
    pkg['mod_id'] = (Field(str(nexus_id), _src_nexus()) if nexus_id else
                     _read_field('mod_id'))
    if not pkg['mod_id'].value and (from_name := _mod_id_from_name(inst)):
        pkg['mod_id'] = Field(from_name, src_name())
    for k in ('version', 'author', 'url'):
        pkg[k] = _read_field(k)
    info.description = _read_field('description')
    edits = inst.extras_dict.get(EDITS_KEY, {})
    yours = _src_edit()
    for k in TEXT_FIELDS:
        setattr(info, k, Field(edits[k], yours) if edits.get(k) else pkg[k])
    info.use_url = edits.get('use_url', bool(info.url.value))
    return info

def set_edit(inst, key: str, value, read: dict[str, str] | None) -> bool:
    """Save what the user typed in a field (or the Use Custom URL tick).
    A text field left empty, or the same as the package says, is not an
    edit: the next source shows again. True if anything changed."""
    edits = dict(inst.extras_dict.get(EDITS_KEY, {}))
    old = edits.get(key)
    if key == 'use_url':
        edits[key] = bool(value)
    else:
        value = value.strip()
        if key == 'mod_id' and not _is_number(value):
            value = ''
        if value and value != resolve(inst, read).read[key].value:
            edits[key] = value
        else:
            edits.pop(key, None)
    if edits.get(key) == old:
        return False
    if edits:
        inst.extras_dict[EDITS_KEY] = edits
    else:
        inst.extras_dict.pop(EDITS_KEY, None)
    return True

def set_nexus_ids(inst, mod_id: int, file_id: int = 0):
    """Save the Mod ID (and file ID, 0 if not known) Nexus gave for the
    package."""
    ids = {'mod_id': mod_id}
    if file_id:
        ids['file_id'] = file_id
    inst.extras_dict[NEXUS_KEY] = ids

def has_saved_mod_id(inst) -> bool:
    """True if the package has a Mod ID the user typed or Nexus gave."""
    return bool(inst.extras_dict.get(NEXUS_KEY, {}).get('mod_id') or
                inst.extras_dict.get(EDITS_KEY, {}).get('mod_id'))

def reset_mod_id(inst) -> bool:
    """Forget the Mod ID the user typed and the one Nexus gave, so the
    package's own (info.xml, then name) shows again. True if anything was
    forgotten."""
    changed = inst.extras_dict.pop(NEXUS_KEY, None) is not None
    edits = inst.extras_dict.get(EDITS_KEY, {})
    if 'mod_id' in edits:
        edits = {k: v for k, v in edits.items() if k != 'mod_id'}
        if edits:
            inst.extras_dict[EDITS_KEY] = edits
        else:
            del inst.extras_dict[EDITS_KEY]
        changed = True
    return changed

def mod_id(inst) -> int:
    """The package's Mod ID from its strongest source - typed, from Nexus,
    from info.xml or from its name - as a number; 0 if none."""
    value = resolve(inst, cached_read(inst)).mod_id.value
    return int(value) if _is_number(value) else 0
