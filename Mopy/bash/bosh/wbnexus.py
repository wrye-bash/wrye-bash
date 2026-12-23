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
"""Reads wbnexus.json, the file the Wrye Bash Nexus Downloader writes to the
Bash Installers folder when it checks the packages there for updates. Only
the downloader writes it: Wrye Bash only reads it."""
from __future__ import annotations

import json
import os
import time

RESULTS_NAME = 'wbnexus.json'
_FORMAT = 1
# The file IDs of newer files the user chose to ignore, in the package's
# extras_dict - not in the results file, which the downloader rewrites
IGNORED_KEY = 'nexus_ignored'
# The marks on a package's icon
UPDATE = '.upd'
MAYBE = '.maybe'

def game_domain(nexus_url: str) -> str:
    """The game's name in Nexus addresses: the last part of its Nexus URL
    (e.g. https://www.nexusmods.com/examplegame/ -> examplegame)."""
    return nexus_url.rstrip('/').rsplit('/', 1)[-1] if nexus_url else ''

class NexusResults:
    """What the last check learned about each archive, by its file name.
    Reads the file again only when it has changed on disk. A missing or
    broken file, one of an unknown format or one for another game is the
    same as no file."""

    def __init__(self, installers_dir, game_domain: str,
                 min_interval: float = 1.0):
        """min_interval: seconds between looks at the file on disk - the
        Installers tab asks once per package when it draws the list."""
        self._path = os.path.join(os.fspath(installers_dir), RESULTS_NAME)
        self._game_domain = game_domain
        self._min_interval = min_interval
        self._looked = None
        self._stamp = None
        self._packages = {}

    def _refresh(self):
        now = time.monotonic()
        if self._looked is not None and now - self._looked < \
                self._min_interval:
            return
        self._looked = now
        try:
            st = os.stat(self._path)
            stamp = st.st_mtime_ns, st.st_size
        except OSError:
            stamp = None
        if stamp == self._stamp:
            return
        self._stamp = stamp
        self._packages = self._read() if stamp else {}

    def _read(self):
        try:
            with open(self._path, encoding='utf-8') as ins:
                data = json.load(ins)
            if (data['format'] != _FORMAT or
                    data['game_domain'] != self._game_domain):
                return {}
            # Names are compared ignoring case, like FName
            return {k.lower(): v for k, v in data['packages'].items()
                    if isinstance(v, dict)}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return {}

    def entry(self, archive_name: str, archive_size: int):
        """The entry for an archive, or None if there is none or it was
        written for an archive of another size."""
        self._refresh()
        ent = self._packages.get(str(archive_name).lower())
        if ent is not None and ent.get('size') == archive_size:
            return ent
        return None

def ignored_file_ids(inst) -> frozenset[int]:
    return frozenset(inst.extras_dict.get(IGNORED_KEY, ()))

def _newer(item):
    """A newer file of an entry, if it is one: (file ID, name, version)."""
    if isinstance(item, dict) and isinstance(fid := item.get('file_id'),
            int) and isinstance(name := item.get('file_name'), str):
        return fid, name, str(item.get('version', ''))
    return None

def nexus_mark(entry, ignored, have_name) -> tuple[str, list[tuple]]:
    """The mark for a package's icon from its entry: UPDATE with the file
    that replaces it, MAYBE with the newer files its page has, or '' -
    leaving out ignored files and files already in Bash Installers.

    :param ignored: the file IDs the user chose to ignore.
    :param have_name: tells if a file name is in Bash Installers.
    :return: the mark and a list of (file ID, name, version)."""
    if not entry:
        return '', []
    def _wanted(new):
        return new and new[0] not in ignored and not have_name(new[1])
    if (upd := _newer(entry.get('update'))) is not None:
        return (UPDATE, [upd]) if _wanted(upd) else ('', [])
    maybe = entry.get('maybe')
    maybe = [n for n in map(_newer, maybe if isinstance(maybe, list) else ())
             if _wanted(n)]
    return (MAYBE, maybe) if maybe else ('', [])

_results_cache = {}
def results_for(installers_dir, game_domain_: str) -> NexusResults | None:
    """The one NexusResults for this folder and game; None for a game with
    no Nexus site."""
    if not game_domain_:
        return None
    key = os.fspath(installers_dir), game_domain_
    if (res := _results_cache.get(key)) is None:
        res = _results_cache[key] = NexusResults(*key)
    return res

def package_mark(inst, have_name) -> tuple[str, str]:
    """The mark for a package's icon in this game's Bash Installers, and the
    text that tells what it means ('' and '' for none).

    :param have_name: tells if a file name is in Bash Installers."""
    from .. import bass, bush
    res = results_for(bass.dirs['installers'],
                      game_domain(bush.game.nexusUrl))
    if res is None or inst.is_marker:
        return '', ''
    mark, files = nexus_mark(res.entry(inst.fn_key, inst.fsize),
                             ignored_file_ids(inst), have_name)
    if mark == UPDATE:
        _fid, name, version = files[0]
        return mark, _('Update on Nexus: %(file_name)s (version '
                       '%(version)s).') % {'file_name': name,
                                           'version': version}
    if mark == MAYBE:
        listed = ', '.join(f'{n} ({v})' for _f, n, v in files)
        return mark, _('Newer files on its Nexus page: %(files)s.') % {
            'files': listed}
    return '', ''
