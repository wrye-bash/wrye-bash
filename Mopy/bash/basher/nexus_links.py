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
"""Menu items of the Installers tab that deal with Nexus Mods: the Nexus menu
of the tab and the Nexus.. submenu of a package. They run the Wrye Bash
Nexus Downloader, which does all the talking to Nexus and writes what it
learns to wbnexus.json in Bash Installers. Shown only for games that have
a Nexus site."""
import os

from . import Installers_Link
from .. import balt, bass, bush
from ..balt import AppendableLink, EnabledLink, OneItemLink
from ..bosh import mod_info, wbnexus
from ..exception import CancelError
from ..paths import FName

__all__ = ['Installer_NexusMenu', 'Installer_ResetModID',
           'Installer_GetModID', 'Installer_IgnoreUpdate',
           'Installer_CheckForUpdates', 'Installer_ResumeUpdateChecks',
           'Installer_StopIgnoringUpdates', 'Installers_CheckForUpdates',
           'Installers_SetDownloaderLocation', 'Installer_DownloadUpdate',
           'Installers_DownloadUpdates', 'has_nexus']

_DOWNLOADER_KEY = 'bash.installers.nexus.downloader'
_DOWNLOADER_NAME = 'Wrye Bash Nexus Downloader.exe'

def has_nexus():
    return bool(bush.game.nexusUrl)

def _downloader_path() -> str:
    """The downloader the user picked, else the one in Mopy\\Apps, if
    there; '' if neither is."""
    if (picked := bass.settings.get(_DOWNLOADER_KEY, '')) and \
            os.path.isfile(picked):
        return picked
    in_apps = bass.dirs['mopy'].join('Apps', _DOWNLOADER_NAME)
    return in_apps.s if in_apps.is_file() else ''

def _update_files(insts, have_name) -> list[tuple[int, int]]:
    """(Mod ID, file ID) of the update each of these packages' arrows
    shows, each once."""
    return list(dict.fromkeys(f for inst in insts if (
        f := wbnexus.update_file(inst, have_name)) is not None))

class _NexusLink(Installers_Link):
    """Runs the downloader: its update check, or its downloads."""
    _check_title = _('Check for Updates')
    _download_title = _('Download Updates')

    def _pick_downloader(self) -> str:
        """Ask for the downloader's .exe; '' if the user cancelled."""
        current = _downloader_path()
        start_dir = os.path.dirname(current) if current else \
            bass.dirs['mopy'].join('Apps').s
        picked = self._askOpen(title=_('Choose the Wrye Bash Nexus '
                                       'Downloader'),
                               defaultDir=start_dir,
                               defaultFile=_DOWNLOADER_NAME,
                               wildcard='*.exe')
        if not picked:
            return ''
        bass.settings[_DOWNLOADER_KEY] = picked.s
        return picked.s

    def _run_check(self, packages, doing=''):
        """Have the downloader check these packages - (name, Mod ID or 0) -
        under a progress dialog that says what it is doing and the package
        it is on.
        Returns the exit code (None if it did not run or was cancelled),
        the result it sent (None if none) and its other messages."""
        if not (exe := _downloader_path() or self._pick_downloader()):
            return None, None, ''
        doing = doing or _('Checking for updates on Nexus…')
        with balt.Progress(self._check_title, abort=True) as progress:
            try:
                code, result, other = wbnexus.run_check(exe,
                    bass.dirs['installers'],
                    wbnexus.game_domain(bush.game.nexusUrl), packages,
                    wait=lambda step: progress.pulse(f'{doing}\n{step}'))
            except CancelError:
                return None, None, ''
            except OSError as e:
                self._showError(_('Could not start %(exe)s:\n%(error)s') % {
                    'exe': exe, 'error': e}, title=self._check_title)
                return None, None, ''
        return code, result, other

    def _download(self, files):
        """Have the downloader download these files - (Mod ID, file ID) -
        into Bash Installers, in its own window."""
        if not (exe := _downloader_path() or self._pick_downloader()):
            return
        try:
            wbnexus.start_downloads(exe, bass.dirs['installers'],
                wbnexus.game_domain(bush.game.nexusUrl), files)
        except OSError as e:
            self._showError(_('Could not start %(exe)s:\n%(error)s') % {
                'exe': exe, 'error': e}, title=self._download_title)

    def _report(self, code, result, other, summary='', left_out=()):
        """Tell the user how the check went.

        :param left_out: (title, names) of packages that were not sent."""
        if result is None:
            self._showError(_('The Wrye Bash Nexus Downloader could not '
                              'run the check:') + f'\n\n{other.strip()}',
                            title=self._check_title)
            return
        head = summary or (_('All packages were checked.') if code == 0
                           else _('Some packages could not be checked - '
                                  'see "Not checked" below. Run the check '
                                  'again later.'))
        lines = [head, '']
        for title, items in [*wbnexus.report_groups(result, self._files_of),
                             *left_out]:
            lines.append(f'{title}: {len(items)}')
            lines.extend(f'  {i}' for i in items)
        if other.strip():
            lines += ['', other.strip()]
        self._showLog('\n'.join(lines), title=self._check_title)

    def _inst_of(self, name):
        return self.idata.get(FName(name))

    def _files_of(self, name):
        if (inst := self._inst_of(name)) is None:
            return '', []
        return wbnexus.package_files(inst, self._have_name)

    def _refresh_list(self):
        self.window.RefreshUI(
            detail_item=self.iPanel.detailsPanel.detail_fn)

    def _have_name(self, name):
        return FName(name) in self.idata

# The tab's Nexus menu --------------------------------------------------------
class Installers_CheckForUpdates(_NexusLink):
    """Check every archive in Bash Installers for newer files on Nexus."""
    _text = _('Check for Updates…')
    _help = _('Check Nexus for newer versions of the archives in Bash '
              'Installers. Uses the Wrye Bash Nexus Downloader and your '
              'Nexus API key. A large folder can use up the Nexus hourly '
              'request limit.')

    @balt.conversation
    def Execute(self):
        packages, no_id, skipped = [], [], []
        for name, inst in self.idata.items():
            if not inst.is_archive:
                continue
            if not (mid := mod_info.mod_id(inst)):
                no_id.append(str(name))
            elif wbnexus.skips_checks(inst, mid):
                skipped.append(str(name))
            else:
                packages.append((str(name), mid))
        packages.sort(key=lambda p: p[0].lower())
        code, result, other = self._run_check(packages)
        if code is None:
            return
        self._refresh_list()
        self._report(code, result, other, left_out=[
            (_('No Mod ID - use Get Mod ID from Nexus'),
             sorted(no_id, key=str.lower)),
            (_('Excluded - Nexus reports mod not found'),
             sorted(skipped, key=str.lower))])

class Installers_DownloadUpdates(_NexusLink):
    """Download the update of every package that shows an arrow."""
    _text = _('Download Updated Packages')
    _help = _('Download the update of every package with an update mark, '
              'using the Wrye Bash Nexus Downloader. Requires a Nexus '
              'Premium account.')

    def Execute(self):
        if not (files := _update_files(self.idata.values(),
                                       self._have_name)):
            self._showInfo(_('No package has an update to download.'),
                           title=self._download_title)
            return
        self._download(files)

class Installers_SetDownloaderLocation(_NexusLink):
    """Pick the Wrye Bash Nexus Downloader's .exe."""
    _text = _('Set Downloader Location…')

    @property
    def link_help(self):
        return _('Choose the Wrye Bash Nexus Downloader to use. Currently: '
                 '%(exe)s') % {'exe': _downloader_path() or _('none')}

    def Execute(self):
        self._pick_downloader()

# A package's Nexus.. submenu -------------------------------------------------
class Installer_NexusMenu(AppendableLink, balt.MenuLink):
    """The Nexus.. submenu of a package."""
    _text = _('Nexus..')

    def _append(self, window): return has_nexus()

class _NexusPackageLink(_NexusLink, EnabledLink):
    """A Nexus.. item that changes what the selected packages remember."""

    def _selected_packages(self):
        """(name, Mod ID or 0) of each selected package, to check."""
        return [(str(name), mod_info.mod_id(self.idata[name]))
                for name in self.selected]

    def _changed(self):
        self.idata.hasChanged = True
        self._refresh_list()

class Installer_CheckForUpdates(_NexusPackageLink):
    """Check only the selected archives for newer files on Nexus."""
    _text = _('Check for Updates…')
    _help = _('Check Nexus for newer versions of the selected archives. '
              'Uses the Wrye Bash Nexus Downloader and your Nexus API key.')

    def _enable(self):
        return all(inst.is_archive for inst in self.iselected_infos())

    @balt.conversation
    def Execute(self):
        code, result, other = self._run_check(self._selected_packages())
        if code is None:
            return
        self._refresh_list()
        self._report(code, result, other)

class Installer_DownloadUpdate(_NexusPackageLink):
    """Download the updates the arrows of the selected packages show."""
    _text = _('Download Update')
    _help = _('Download the updates of the selected packages, using the '
              'Wrye Bash Nexus Downloader. Requires a Nexus Premium '
              'account.')

    def _files(self):
        return _update_files(self.iselected_infos(), self._have_name)

    def _enable(self):
        return bool(self._files())

    def Execute(self):
        self._download(self._files())

class Installer_GetModID(_NexusPackageLink):
    """Find the selected archives' Mod IDs on Nexus and remember them."""
    _text = _('Get Mod ID from Nexus')
    _help = _('Look up the selected archives on Nexus, by Mod ID if they '
              'have one and by MD5 hash if not, and save the Mod ID for '
              'Check for Updates and Open At.. to use.')

    def _enable(self):
        return all(inst.is_archive for inst in self.iselected_infos())

    @balt.conversation
    def Execute(self):
        names = list(self.selected)
        code, result, other = self._run_check(self._selected_packages(),
            doing=_('Looking up Mod IDs on Nexus…'))
        if code is None:
            return
        if result is None:
            self._report(code, result, other)
            return
        answered = {FName(n) for n in (*result.get('checked', ()),
                                       *result.get('unidentified', ()))}
        found, missing = [], []
        for name in names:
            inst = self.idata[name]
            ent = wbnexus.package_entry(inst)
            if name in answered and ent and isinstance(
                    mid := ent.get('mod_id'), int) and mid > 0:
                fid = ent.get('file_id')
                mod_info.set_nexus_ids(inst, mid,
                                       fid if isinstance(fid, int) else 0)
                found.append(f'{name}: {mid}')
            else:
                missing.append(str(name))
        if found:
            self.idata.hasChanged = True
        summary = '\n'.join([
            _('Mod IDs found: %(num)d') % {'num': len(found)}, *found,
            _('Not found: %(num)d') % {'num': len(missing)}, *missing])
        self._refresh_list()
        self._report(code, result, other, summary=summary)

class Installer_ResetModID(OneItemLink, _NexusPackageLink):
    """Forget the Mod ID typed in Mod Information or found on Nexus."""
    _text = _('Reset Mod ID')
    _help = _('Discard the Mod ID you typed or Nexus found for this '
              'package, and use the one from its fomod\\info.xml or file '
              'name instead.')

    def _enable(self):
        return super()._enable() and mod_info.has_saved_mod_id(
            self._selected_info)

    def Execute(self):
        if mod_info.reset_mod_id(self._selected_info):
            self._changed()

class Installer_IgnoreUpdate(_NexusPackageLink):
    """Hide the arrow or question mark of the selected packages until a
    newer file than those shown now is uploaded."""
    _text = _('Ignore Update')
    _help = _('Hide the update mark on the selected packages. It returns if '
              'a newer file is uploaded.')

    def _marked(self):
        for inst in self.iselected_infos():
            mark, files = wbnexus.package_files(inst, self._have_name)
            if mark:
                yield inst, files

    def _enable(self):
        return any(True for _m in self._marked())

    def Execute(self):
        for inst, files in list(self._marked()):
            ignored = wbnexus.ignored_file_ids(inst) | {f[0] for f in files}
            inst.extras_dict[wbnexus.IGNORED_KEY] = sorted(ignored)
        self._changed()

class Installer_StopIgnoringUpdates(_NexusPackageLink):
    """Show the update marks the user ignored on the selected packages
    again."""
    _text = _('Stop Ignoring Updates')
    _help = _('Show the ignored update marks on the selected packages '
              'again.')

    def _enable(self):
        return any(wbnexus.ignored_file_ids(inst)
                   for inst in self.iselected_infos())

    def Execute(self):
        for inst in self.iselected_infos():
            inst.extras_dict.pop(wbnexus.IGNORED_KEY, None)
        self._changed()

class Installer_ResumeUpdateChecks(_NexusPackageLink):
    """Let Check for Updates include the selected packages again, after
    Nexus reported their mod not found."""
    _text = _('Resume Update Checks')
    _help = _('Include the selected packages in Check for Updates again. '
              'They are excluded because Nexus reports their mod not '
              'found.')

    def _enable(self):
        return any(wbnexus.skips_checks(inst)
                   for inst in self.iselected_infos())

    def Execute(self):
        for inst in self.iselected_infos():
            wbnexus.resume_checks(inst)
        self._changed()
