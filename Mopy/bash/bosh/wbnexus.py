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
import threading
import time

from . import mod_info

RESULTS_NAME = 'wbnexus.json'
_FORMAT = 1
# The file IDs of newer files the user chose to ignore, in the package's
# extras_dict - not in the results file, which the downloader rewrites
IGNORED_KEY = 'nexus_ignored'
# The Mod ID of a package whose mod Nexus reported not found, in its
# extras_dict: full checks leave the package out while it has that Mod ID,
# until a check of it alone finds it or the user resumes its checks
NOT_FOUND_KEY = 'nexus_not_found'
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

    def look_again(self):
        """Look at the file on disk at the next entry() call - right after
        the downloader wrote it."""
        self._looked = None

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

def game_results() -> NexusResults | None:
    """The results file of this game's Bash Installers; None for a game with
    no Nexus site."""
    from .. import bass, bush
    return results_for(bass.dirs['installers'],
                       game_domain(bush.game.nexusUrl))

def package_entry(inst):
    """The package's entry in this game's results file, or None."""
    if inst.is_marker or (res := game_results()) is None:
        return None
    return res.entry(inst.fn_key, inst.fsize)

def package_files(inst, have_name) -> tuple[str, list[tuple]]:
    """nexus_mark for a package in this game's Bash Installers."""
    return nexus_mark(package_entry(inst), ignored_file_ids(inst), have_name)

def skips_checks(inst, mod_id: int | None = None) -> bool:
    """True if full checks leave this package out: Nexus reported its mod
    not found, for the Mod ID it has now (mod_id, if given)."""
    if not (flag := inst.extras_dict.get(NOT_FOUND_KEY)):
        return False
    return flag == (mod_info.mod_id(inst) if mod_id is None else mod_id)

def package_mark(inst, have_name) -> tuple[str, str]:
    """The mark for a package's icon in this game's Bash Installers, and the
    text that tells what it means ('' and '' for none).

    :param have_name: tells if a file name is in Bash Installers."""
    mark, files = package_files(inst, have_name)
    if mark == UPDATE:
        _fid, name, version = files[0]
        return mark, _('Update on Nexus: %(file_name)s (version '
                       '%(version)s).') % {'file_name': name,
                                           'version': version}
    if mark == MAYBE:
        listed = ', '.join(f'{n} ({v})' for _f, n, v in files)
        return mark, _('Newer files on its Nexus page: %(files)s.') % {
            'files': listed}
    if skips_checks(inst):
        return '', _('Nexus reports mod not found: Check for Updates leaves '
                     'it out.')
    return '', ''

def run_check(exe: str, installers_dir, domain: str,
              packages: list[tuple[str, int]], wait=None
              ) -> tuple[int | None, dict | None, str]:
    """Have the downloader check these packages of Bash Installers for newer
    files on Nexus, and wait for it to end. It is given the list as JSON on
    its standard input and answers with a JSON object per line.

    :param packages: (archive name, Mod ID or 0) of each package to check;
        one without a Mod ID is looked up by its MD5.
    :param wait: called about ten times a second while it runs, with the
        step it is on (e.g. '12/340 Example.7z', '' before the first); if
        it raises, the downloader is stopped and the exception goes on.
    :return: the exit code (0 all checked, 1 some not, 2 could not start),
        the result it sent (None if it sent none) and its other messages.
        OSError if it could not be started."""
    import subprocess
    from ..env import popen_common
    request = json.dumps({'folder': os.fspath(installers_dir),
                          'game': domain, 'packages': [
        {'name': str(n), 'mod_id': i} for n, i in packages]})
    result, other, step = [None], [], ['']
    def _read(lines):
        for line in lines:
            try:
                msg = json.loads(line)
            except ValueError:
                msg = None
            if not isinstance(msg, dict):
                if line.strip(): # e.g. a crash's traceback
                    other.append(line.rstrip())
            elif msg.get('type') == 'progress':
                step[0] = f'{msg.get("done")}/{msg.get("total")} ' \
                          f'{msg.get("name")}'
            elif msg.get('type') == 'result':
                result[0] = msg
            else:
                other.append(str(msg.get('message', line)).rstrip())
    def _send(pipe):
        try:
            with pipe:
                pipe.write(request)
        except OSError:
            pass # it ended without reading it: what it printed tells why
    proc = popen_common([exe, '--check-list'], stdin=subprocess.PIPE,
                        cwd=os.path.dirname(exe) or None, encoding='utf-8',
                        errors='replace')
    # Write and read in threads, so that a full pipe never stops either side
    # and the user can always cancel
    threads = [threading.Thread(target=_send, args=(proc.stdin,),
                                daemon=True),
               threading.Thread(target=_read, args=(proc.stdout,),
                                daemon=True)]
    for t in threads:
        t.start()
    try:
        while proc.poll() is None:
            if wait:
                wait(step[0])
            time.sleep(0.1)
    except BaseException:
        proc.terminate()
        proc.wait()
        raise
    threads[1].join(5)
    if (res := results_for(installers_dir, domain)) is not None:
        res.look_again()
    return proc.returncode, result[0], '\n'.join(other)

def note_not_found(packages: list[tuple[str, int]], result: dict,
                   inst_of) -> bool:
    """After a check, remember the Mod ID of each package whose mod Nexus
    reported not found, and forget it for each package Nexus answered for.

    :param packages: what was checked: (archive name, Mod ID or 0).
    :param inst_of: archive name -> its package, or None.
    :return: True if any package changed."""
    sent = {str(n).lower(): i for n, i in packages}
    changed = False
    for name in result.get('mod_not_found', ()):
        if (inst := inst_of(name)) is not None and (
                mid := sent.get(name.lower())):
            changed |= inst.extras_dict.get(NOT_FOUND_KEY) != mid
            inst.extras_dict[NOT_FOUND_KEY] = mid
    for name in (*result.get('checked', ()), *result.get('unidentified', ())):
        if (inst := inst_of(name)) is not None:
            changed |= inst.extras_dict.pop(NOT_FOUND_KEY, None) is not None
    return changed

def report_groups(result: dict, files_of) -> list[tuple[str, list[str]]]:
    """The groups of a check's report: (title, lines).

    :param files_of: archive name -> the nexus_mark of its package."""
    update, maybe, current = [], [], []
    for name in result.get('checked', ()):
        mark, files = files_of(name)
        if mark == UPDATE:
            update.append(f'{name}\n      -> {files[0][1]}')
        elif mark == MAYBE:
            maybe.append('\n      ?  '.join([name, *(f[1] for f in files)]))
        else:
            current.append(name)
    return [
        (_('Update available'), update),
        (_('Newer files, not marked as an update'), maybe),
        (_('No newer file'), current),
        (_('Not identified on its Nexus page'),
         list(result.get('unidentified', ()))),
        (_('Not found on Nexus by MD5'), list(result.get('no_md5_match', ()))),
        (_('Nexus reports mod not found'),
         list(result.get('mod_not_found', ()))),
        (_('Not checked'), [f'{n}: {why}' for n, why in result.get(
            'not_checked', ())]),
    ]
