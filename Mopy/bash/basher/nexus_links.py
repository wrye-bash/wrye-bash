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
"""Menu items of the Installers tab that deal with Nexus Mods: the Nexus..
submenu of a package. Shown only for games that have a Nexus site."""
from . import Installers_Link
from .. import balt, bush
from ..balt import AppendableLink, EnabledLink, OneItemLink
from ..bosh import mod_info

__all__ = ['Installer_NexusMenu', 'Installer_ResetModID']

def _has_nexus():
    return bool(bush.game.nexusUrl)

class Installer_NexusMenu(AppendableLink, balt.MenuLink):
    """The Nexus.. submenu of a package."""
    _text = _('Nexus..')

    def _append(self, window): return _has_nexus()

class _NexusPackageLink(Installers_Link, EnabledLink):
    """A Nexus.. item that changes what the selected packages remember."""

    def _refresh_details(self):
        self.idata.hasChanged = True
        self.window.RefreshUI(
            detail_item=self.iPanel.detailsPanel.detail_fn)

class Installer_ResetModID(OneItemLink, _NexusPackageLink):
    """Forget the Mod ID typed in Mod Information or found on Nexus."""
    _text = _('Reset Mod ID')
    _help = _('Forget the Mod ID you typed or Nexus found for this package, '
              'so the one it comes with (fomod\\info.xml or its name) is '
              'used again.')

    def _enable(self):
        return super()._enable() and mod_info.has_saved_mod_id(
            self._selected_info)

    def Execute(self):
        if mod_info.reset_mod_id(self._selected_info):
            self._refresh_details()
