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
# When Nexus reports a package's mod not found, the downloader notes it in
# the package's entry, with the time of that check. Once the user resumes the
# package's checks, that time is in its extras_dict: a later check that
# reports the mod not found again notes another time, and full checks leave
# the package out again
RESUMED_KEY = 'nexus_resumed'
# The marks on a package's icon
UPDATE = '.upd'
MAYBE = '.maybe'
# The characters Windows forbids in file names: the downloader saves a file
# of Nexus with each replaced by '_' (safe_filename there) - keep in step
_ILLEGAL_NAME_CHARS = str.maketrans({c: '_' for c in '<>:"/\\|?*'})

def saved_name(nexus_file_name: str) -> str:
    """The name a file of Nexus is saved under in Bash Installers."""
    return nexus_file_name.translate(_ILLEGAL_NAME_CHARS)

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

def _updates_of(entry) -> list[tuple]:
    """The files that replace a package, from its entry: its update, or the
    choices when the author marked its file as replaced by several - the
    downloader asks which to download. As (file ID, name, version)."""
    choices = entry.get('choices')
    if isinstance(choices, list) and (
            files := [n for n in map(_newer, choices) if n is not None]):
        return files
    upd = _newer(entry.get('update'))
    return [] if upd is None else [upd]

def nexus_mark(entry, ignored, have_name) -> tuple[str, list[tuple]]:
    """The mark for a package's icon from its entry: UPDATE with the files
    that replace it (_updates_of), MAYBE with the newer files its page has,
    or '' - leaving out ignored files, and files already in Bash
    Installers: one of a choice there means the choice was made.

    :param ignored: the file IDs the user chose to ignore.
    :param have_name: tells if a file name is in Bash Installers.
    :return: the mark and a list of (file ID, name, version)."""
    if not entry:
        return '', []
    def _wanted(new):
        return new and new[0] not in ignored and not have_name(
            saved_name(new[1]))
    if updates := _updates_of(entry):
        if any(have_name(saved_name(n)) for _f, n, _v in updates):
            return '', []
        updates = [u for u in updates if u[0] not in ignored]
        return (UPDATE, updates) if updates else ('', [])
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

def _have_nothing(_name):
    return False

def download_item(inst, have_name, again=False) -> dict | None:
    """What to ask the downloader for, for the update the package's arrow
    shows: {'mod_id', 'file_id'}; for several files {'mod_id', 'package',
    'choices'}, and the downloader asks which to download. None if the
    arrow shows none. With again, also when an update is in Bash
    Installers already, which hides the arrow: the user may want it
    again. The downloader never overwrites a file that is there."""
    mark, files = package_files(inst, _have_nothing if again else have_name)
    if mark != UPDATE:
        return None
    mod_id = package_entry(inst).get('mod_id')
    if not isinstance(mod_id, int) or isinstance(mod_id, bool) or \
            mod_id <= 0:
        return None
    if len(files) == 1:
        return {'mod_id': mod_id, 'file_id': files[0][0]}
    return {'mod_id': mod_id, 'package': str(inst.fn_key), 'choices': [
        {'file_id': f, 'file_name': n, 'version': v} for f, n, v in files]}

def download_items(insts, have_name, again=False) -> list[dict]:
    """download_item for each of these packages, each file once."""
    items = {}
    for inst in insts:
        if (item := download_item(inst, have_name, again)) is not None:
            items.setdefault((item['mod_id'], item.get('file_id') or tuple(
                c['file_id'] for c in item['choices'])), item)
    return list(items.values())

def skips_checks(inst, mod_id: int | None = None) -> bool:
    """True if full checks leave this package out: its last check found
    Nexus reporting its mod not found, for the Mod ID it has now (mod_id,
    if given), and the user did not resume its checks since."""
    ent = package_entry(inst)
    if not ent or ent.get('not_found') is not True:
        return False
    if mod_id is None:
        mod_id = mod_info.mod_id(inst)
    return ent.get('mod_id') == mod_id and \
        inst.extras_dict.get(RESUMED_KEY) != ent.get('checked')

def resume_checks(inst) -> bool:
    """Let full checks include this package again, until a check reports
    its mod not found again. Returns True if they left it out."""
    if not skips_checks(inst):
        return False
    inst.extras_dict[RESUMED_KEY] = package_entry(inst).get('checked')
    return True

def package_mark(inst, have_name) -> tuple[str, str]:
    """The mark for a package's icon in this game's Bash Installers, and the
    text that tells what it means ('' and '' for none).

    :param have_name: tells if a file name is in Bash Installers."""
    mark, files = package_files(inst, have_name)
    if mark == UPDATE and len(files) > 1:
        listed = ', '.join(f'{n} ({v})' for _f, n, v in files)
        return mark, _('Updates on Nexus: %(files)s. Download Update asks '
                       'which to download.') % {'files': listed}
    if mark == UPDATE:
        _fid, name, version = files[0]
        return mark, _('Update on Nexus: %(file_name)s (version '
                       '%(version)s).') % {'file_name': name,
                                           'version': version}
    if mark == MAYBE:
        listed = ', '.join(f'{n} ({v})' for _f, n, v in files)
        return mark, _("Newer files on this mod's Nexus page: "
                       '%(files)s.') % {'files': listed}
    if skips_checks(inst):
        return '', _('Nexus reports mod not found: Check for Updates '
                     'excludes it.')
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

def start_downloads(exe: str, installers_dir, domain: str,
                    files: list[dict]):
    """Have the downloader download these files into Bash Installers, in
    its own window, which comes to the front. Does not wait for it: a
    refresh that finds a new package places it (place_updates).

    :param files: what to download, as download_items gives it.
    :return: the process started; OSError if it could not be started."""
    import subprocess
    from ..env import popen_common
    request = json.dumps({'folder': os.fspath(installers_dir),
                          'game': domain, 'files': files})
    # No startupinfo: the shared one hides the window of what it starts
    proc = popen_common([exe, '--download-list'], stdin=subprocess.PIPE,
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                        startupinfo=None, cwd=os.path.dirname(exe) or None,
                        encoding='utf-8')
    def _send():
        try:
            with proc.stdin as pipe:
                pipe.write(request)
        except OSError:
            pass # it ended without reading it
    # In a thread, so that one that never reads it can not stop Wrye Bash
    threading.Thread(target=_send, daemon=True).start()
    return proc

def place_updates(idata, new_keys) -> set:
    """Put each new archive that is the update a package's entry names
    right below that package - below the lowest one, if several name it -
    and save on it the Mod ID and file ID Nexus gave. Called with the
    packages a refresh added, so that a package is placed once, when it
    first appears, however it got there. Nothing is installed.

    :param idata: the InstallersData.
    :return: the packages whose order changed."""
    new = {str(k).lower(): k for k in new_keys
           if (inst := idata.get(k)) is not None and inst.is_archive}
    if not new:
        return set()
    below = {} # new archive -> (package it updates, its order, IDs)
    for key, inst in idata.items():
        if key in new_keys or (ent := package_entry(inst)) is None:
            continue
        for file_id, name, _version in _updates_of(ent):
            if (fn_new := new.get(saved_name(name).lower())) is None:
                continue
            if (prev := below.get(fn_new)) is None or inst.order > prev[1]:
                below[fn_new] = key, inst.order, ent.get('mod_id'), file_id
    if not below:
        return set()
    orders = {k: v.order for k, v in idata.items()}
    for fn_new, (key, _order, mod_id, file_id) in below.items():
        others = idata.sorted_keys(set(idata) - {fn_new})
        idata.moveArchives([fn_new], others.index(key) + 1)
        if isinstance(mod_id, int) and mod_id > 0:
            mod_info.set_nexus_ids(idata[fn_new], mod_id, file_id)
    return {k for k, v in idata.items() if orders.get(k) != v.order}

def report_groups(result: dict, files_of) -> list[tuple[str, list[str]]]:
    """The groups of a check's report: (title, lines).

    :param files_of: archive name -> the nexus_mark of its package."""
    update, choices, maybe, current = [], [], [], []
    for name in result.get('checked', ()):
        mark, files = files_of(name)
        if mark == UPDATE:
            (update if len(files) == 1 else choices).append(
                '\n      -> '.join([name, *(f[1] for f in files)]))
        elif mark == MAYBE:
            maybe.append('\n      ?  '.join([name, *(f[1] for f in files)]))
        else:
            current.append(name)
    return [
        (_('Update available'), update),
        (_('More than one update - you choose when downloading'),
         choices),
        (_('Newer files, not marked as updates'), maybe),
        (_('Up to date'), current),
        (_('Not matched to a file on its Nexus page'),
         list(result.get('unidentified', ()))),
        (_('No MD5 match on Nexus'), list(result.get('no_md5_match', ()))),
        (_('Nexus reports mod not found'),
         list(result.get('mod_not_found', ()))),
        (_('Not checked'), [f'{n}: {why}' for n, why in result.get(
            'not_checked', ())]),
    ]
