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

"""This package provides the GUI interface for Wrye Bash. (However, the Wrye
Bash application is actually launched by the bash module.)

This module is used to help split basher.py to a package without breaking
the program. basher.py was organized starting with lower level elements,
working up to higher level elements. This was followed by
definition of menus and buttons classes, dialogs, and finally by several
initialization functions. Currently the package structure is:

__init.py__       : this file, basher.py core, must be further split
constants.py      : constants, will grow
*_links.py        : menus and buttons (app_buttons.py)
links_init.py     : the initialization functions for menus, defines menu order
dialogs.py        : subclasses of DialogWindow (except patcher dialog)
frames.py         : subclasses of wx.Frame (except BashFrame)
gui_patchers.py   : the gui patcher classes used by the patcher dialog
patcher_dialog.py : the patcher dialog

The layout is still fluid - there may be a links package, or a package per tab.
A central global variable is balt.Link.Frame, the BashFrame singleton.

Non-GUI objects and functions are provided by the bosh module. Of those, the
primary objects used are the plugins, modInfos and saveInfos singletons -- each
representing external data structures (the plugins.txt file and the Data and
Saves directories respectively). Persistent storage for the app is primarily
provided through the settings singleton (however the modInfos singleton also
has its own data store)."""
from __future__ import annotations

import functools
import os
import sys
import time
from collections import OrderedDict, defaultdict, namedtuple, Counter
from collections.abc import Iterable
from enum import Enum
from functools import partial
from itertools import chain, repeat, starmap, count
# basher-local imports - maybe work towards dropping (some of) these?
from .constants import colorInfo, dark_colors, settingDefaults
from .dialogs import CreateNewPlugin, CreateNewProject, UpdateNotification, \
    DependentsAffectedDialog, MastersAffectedDialog, MultiWarningDialog, \
    LoadOrderSanitizedDialog
from .frames import DocBrowser
from .gui_patchers import init_gui_patchers
from .. import archives, balt, bass, bolt, bosh, bush, env, load_order
from ..balt import AppendableLink, BashStatusBar, CheckLink, ColorChecks, \
    EnabledLink, INIListCtrl, ItemLink, Link, NotebookPanel, Resources, \
    SeparatorLink, UIList, colors
from ..bolt import FName, GPath, RefrIn, RefrData, SubProgress, \
    attrgetter_cache, deprint, dict_sort, fast_cached_property, \
    forward_compat_path_to_fn, round_size, str_to_sig, to_unix_newlines, \
    to_win_newlines, top_level_files
from ..bosh import DataStore, ModInfo, omods, read_dir_tags, read_loot_tags, \
    save_tags_to_dir
from ..exception import BoltError, CancelError, SkipError
from ..gui import CENTER, BusyCursor, Button, CancelButton, CenteredSplash, \
    CheckListBox, Color, CopyOrMovePopup, DateAndTimeDialog, DropDown, \
    EventResult, FileOpen, GlobalMenu, HLayout, Label, LayoutOptions, \
    ListBox, Links, MultiChoicePopup, PanelWin, Picture, PureImageButton, \
    RadioButton, SaveButton, Splitter, Stretch, TabbedPanel, TextArea, \
    DnDNotebook, TextField, VLayout, WindowFrame, WithMouseEvents, \
    get_shift_down, read_files_from_clipboard_cb, showError, askYes, \
    showWarning, askWarning, showOk, BmpFromStream, init_image_resources, \
    get_image, get_installer_color_checks, get_image_dir, \
    copy_text_to_clipboard, is_dark_mode
from ..localize import format_date
from ..plugin_types import active_keys, ST_MERGED
from ..update_checker import LatestVersion, UCThread

#  - Make sure that python root directory is in PATH, so can access dll's.
_env_path = os.environ['PATH']
if sys.prefix not in _env_path.split(';'):
    os.environ['PATH'] = f'{_env_path};{sys.prefix}'

# Settings --------------------------------------------------------------------
settings: bolt.Settings = None

# Links -----------------------------------------------------------------------
#------------------------------------------------------------------------------
class Installers_Link(ItemLink):
    """InstallersData mixin"""
    _dialog_title: str
    window: 'InstallersList'

    @property
    def idata(self):
        """:rtype: bosh.InstallersData"""
        return self._data_store
    @property
    def iPanel(self):
        """:rtype: InstallersPanel"""
        return self.window.panel

    def _askFilename(self, message, filename, *, base_dir=None,
                     inst_type=bosh.InstallerArchive, disallow_overwrite=False,
                     check_exists=True, no_file=False, use_default_ext=True,
                     allowed_exts=None, __7z=archives.defaultExt):
        """:rtype: bolt.FName"""
        if not (result := self._askText(message, title=self._dialog_title,
                                        default=filename)):
            return
        #--Error checking
        warn= False
        if inst_type.file_exts: # it's an archive, we might want to change ext
            allowed_exts = allowed_exts or {*archives.writeExts} # we need a set
            r, e = os.path.splitext(result)
            if use_default_ext and e.lower() not in allowed_exts:
                warn = _('The %(invalid_extension)s extension is unsupported. '
                         'Using %(default_extension)s instead.') % {
                           'invalid_extension': e, 'default_extension': __7z}
                result = r + __7z
        f = inst_type.validate_filename_str if isinstance(inst_type, type) \
            else inst_type.validate_name
        archive_path, msg = f(result, allowed_exts=allowed_exts or frozenset())
        if msg is None:
            self._showError(archive_path) # it's an error message in this case
            return
        if warn:
            self._showWarning(warn) # warn on extension change
        base_dir = base_dir or self.idata.store_dir
        fmt_pf = {'package_filename': archive_path}
        if not disallow_overwrite and base_dir.join(archive_path).is_dir():
            self._showError(_('%(package_filename)s is a directory.') % fmt_pf)
            return
        if no_file and base_dir.join(archive_path).is_file():
            self._showError(_('%(package_filename)s is a file.') % fmt_pf)
            return
        if check_exists and base_dir.join(archive_path).exists():
            if disallow_overwrite:
                self._showError(_('%(package_filename)s already '
                                  'exists.') % fmt_pf)
                return
            msg = _('%(package_filename)s already exists. Overwrite it?'
                    ) % fmt_pf
            if not self._askYes(msg, self._dialog_title, default_is_yes=False):
                return
        return archive_path

#------------------------------------------------------------------------------
# Panels ----------------------------------------------------------------------
#------------------------------------------------------------------------------
_same_file = object() # None already has special meaning, so use this default
class _DetailsViewMixin(NotebookPanel):
    """Mixin to add detailsPanel attribute to a Panel with a details view.

    Mix it in to SashUIListPanel so UILists can call SetDetails and
    ClearDetails on their panels."""
    detailsPanel = None

    def ClearDetails(self):
        self.detailsPanel.SetFile(fileName=None)

    def SetDetails(self, fileName=_same_file):
        self.detailsPanel.SetFile(fileName=fileName)

    def RefreshUIColors(self):
        super(_DetailsViewMixin, self).RefreshUIColors()
        self.detailsPanel.RefreshUIColors()

    def ClosePanel(self, destroy=False):
        self.detailsPanel.ClosePanel(destroy)
        super(_DetailsViewMixin, self).ClosePanel(destroy)

    def ShowPanel(self, **kwargs):
        super(_DetailsViewMixin, self).ShowPanel()
        self.detailsPanel.ShowPanel(**kwargs)

_UIsetting = namedtuple(u'UIsetting', u'default_ get_ set_')
class SashPanel(NotebookPanel):
    """Subclass of Notebook Panel, designed for two pane panel. Overrides
    ShowPanel to do some first show initialization."""
    defaultSashPos = minimumSize = 256
    _sash_gravity = 0
    _ui_settings = {'.sashPos': _UIsetting(lambda self: self.defaultSashPos,
        lambda self: self.splitter.get_sash_pos(),
        lambda self, sashPos: self.splitter.set_sash_pos(sashPos))}

    def __init__(self, parent, isVertical=True):
        super(SashPanel, self).__init__(parent)
        self.splitter = Splitter(self, min_pane_size=self.minimumSize,
                                 sash_gravity=self._sash_gravity)
        self.left, self.right = self.splitter.make_panes(vertically=isVertical)
        self.isVertical = isVertical
        VLayout(item_weight=1, item_expand=True,
                items=[self.splitter]).apply_to(self)

    def ShowPanel(self, **kwargs):
        """Unfortunately can't use EVT_SHOW, as the panel needs to be
        populated for position to be set correctly."""
        if self._firstShow:
            for key, ui_set in self._ui_settings.items():
                sashPos = settings.get(self.__class__.keyPrefix + key,
                                       ui_set.default_(self))
                ui_set.set_(self, sashPos)
            self._firstShow = False

    def ClosePanel(self, destroy=False):
        if not self._firstShow and destroy: # if the panel was shown
            for key, ui_set in self._ui_settings.items():
                settings[self.__class__.keyPrefix + key] = ui_set.get_(self)

class SashUIListPanel(SashPanel):
    """SashPanel featuring a UIList and a corresponding listData datasource."""
    listData = None
    _status_str = 'OVERRIDE: %(status_num)d'
    _ui_list_type: type[UIList] | None = UIList

    def __init__(self, parent, isVertical=True):
        super().__init__(parent, isVertical)
        self.uiList = self._ui_list_type(self.left, keyPrefix=self.keyPrefix,
            listData=self.listData, panel=self, ui_colors=colors,
            ui_settings=bass.settings)

    def SelectUIListItem(self, item, deselectOthers=False):
        self.uiList.SelectAndShowItem(item, deselectOthers=deselectOthers,
                                      focus=True)

    def sb_count_str(self): return self.__class__._status_str % {
        'status_num': len(self.listData)}

    def RefreshUIColors(self):
        self.uiList.RefreshUI(focus_list=False)

    def ShowPanel(self, **kwargs):
        """Resize the columns if auto is on and set Status bar text. Also
        sets the scroll bar and sash positions on first show. Must be _after_
        RefreshUI for scroll bar to be set correctly."""
        if self._firstShow:
            super(SashUIListPanel, self).ShowPanel()
            self.uiList.SetScrollPosition()
        self.uiList.autosizeColumns()
        self.uiList.Focus()
        Link.Frame.set_status_info(self.sb_count_str(), 2, show_panel=True)
        self.uiList.setup_global_menu()

    def ClosePanel(self, destroy=False):
        if not self._firstShow and destroy: # if the panel was shown
            super(SashUIListPanel, self).ClosePanel(destroy)
            self.uiList.SaveScrollPosition(isVertical=self.isVertical)
        self.listData.save_pickle()

class BashTab(_DetailsViewMixin, SashUIListPanel):
    """Wrye Bash Tab, composed of a UIList and a Details panel."""
    _details_panel_type = None # type: type
    defaultSashPos = 512
    minimumSize = 256

    def __init__(self, parent, isVertical=True):
        super(BashTab, self).__init__(parent, isVertical)
        self.detailsPanel = self._details_panel_type(self.right, self)
        #--Layout
        HLayout(item_expand=True, item_weight=1,
                items=[self.detailsPanel]).apply_to(self.right)
        HLayout(item_expand=True, item_weight=2,
                items=[self.uiList]).apply_to(self.left)

#------------------------------------------------------------------------------
class _ModsUIList(UIList):
    _masters_first_cols = UIList.nonReversibleCols
    # True if we should highlight masters whose stored size does not match the
    # size of the plugin on disk
    _do_size_checks = bush.game.Esp.check_master_sizes
    _masters_first_default = True
    _back_key_priority = ('mods.bkgd.size_mismatch', 'mods.bkgd.ghosted',
        'mods.bkgd.doubleTime.exists', 'mods.bkgd.doubleTime.load')
    _back_key_priority = UIList._back_key_priority | {k: j for j, k in
        enumerate(_back_key_priority, 1)}

    def __init__(self, *args, **kwargs):
        self._text_key_priority = {**UIList._text_key_priority, **dict(zip(
            dict.fromkeys(bush.game.mod_keys.values()), count(1)))}
        super().__init__(*args, **kwargs)
        if bush.game.master_flag:
            self._extra_sortings.insert(0, _ModsUIList._sort_masters_first)

    def _cache_rui_structs(self):
        return {'act_dicts': bosh.modInfos.active_statuses}

    def _sort_masters_first(self, items):
        """Conditional sort, performs the actual 'masters-first' sorting if
        needed."""
        if self.masters_first:
            items.sort(key=load_order.master_sort(ds=self.data_store))

    def _activeModsFirst(self, items):
        if self.selectedFirst:
            act_dicts = bosh.modInfos.active_statuses
            def _sel_sort_key(x):
                # First active, then merged, then imported, then inactive
                return active_keys(self._item_name(x), act_dicts, 3)
            items.sort(key=_sel_sort_key)
    _extra_sortings = [_activeModsFirst]

    @property
    def masters_first(self):
        """Whether or not masters should be sorted before non-masters for the
        current sort column."""
        return self.masters_first_required or settings.get(
            f'{self.keyPrefix}.esmsFirst', self._masters_first_default)

    @masters_first.setter
    def masters_first(self, val):
        settings[f'{self.keyPrefix}.esmsFirst'] = val

    @property
    def selectedFirst(self):
        return settings.get(f'{self.keyPrefix}.selectedFirst', False)

    @selectedFirst.setter
    def selectedFirst(self, val):
        settings[f'{self.keyPrefix}.selectedFirst'] = val

    @property
    def masters_first_required(self):
        """Return True if sorting by master status is required for the current
        sort column."""
        return self.sort_column in self._masters_first_cols

    def _item_name(self, x): # hack to centralize some nasty modInfos accesses
        return x

    def set_item_format(self, item_key, **ui_kwargs):
        self.mouseTexts[item_key] = mouseText = []
        minf, item_format = super().set_item_format(item_key, **ui_kwargs)
        if minf:
            if minf.hasActiveTimeConflict():
                item_format.back_key = 'mods.bkgd.doubleTime.load'
                mouseText.append(_('Another plugin has the same timestamp.'))
            elif minf.hasTimeConflict():
                item_format.back_key = 'mods.bkgd.doubleTime.exists'
                mouseText.append(_('Another plugin has the same timestamp.'))
            if minf.is_ghost:
                item_format.back_key = 'mods.bkgd.ghosted'
                mouseText.append(_('Plugin is ghosted.'))
            if msg := minf.has_master_size_mismatch(self._do_size_checks):
                item_format.back_key = 'mods.bkgd.size_mismatch'
                mouseText.append(msg)
            if settings['bash.mods.scanDirty']:
                if msg := minf.getDirtyMessage():
                    mouseText.append(msg)
                    item_format.underline = True
        self.mouseTexts[item_key] = ' '.join(mouseText)
        return minf, item_format

    def _set_icon_text(self, minf, item_format, item_name, *, act_dicts,
                       # we get item_name not item_key so we need _mouse_text
                       _mouse_text, **kwargs):
        status, checkMark = super()._set_icon_text(minf, item_format,
            item_name, act_dicts=act_dicts, **kwargs)
        #--Font color
        # Text foreground - prioritize BP color, then mergeable/NoMerge color
        if item_name in bosh.modInfos.bashed_patches:
            item_format.text_key = 'mods.text.bashedPatch'
            _mouse_text.append(_('Bashed Patch.'))
        for mchk in bush.game.mergeability_checks:
            txtkey, mtext = mchk.display_info(minf, checkMark == ST_MERGED)
            if txtkey:
                item_format.text_key = txtkey
                _mouse_text.append(mtext)
        # ESL, OVERLAY, MID, BLUEPRINT then ESM
        suffix = ''.join(pflag.ui_letter_key for pflag in chain(
            *reversed(bush.game.all_flags)) if pflag.cached_type(minf))
        try:
            item_format.text_key = bush.game.mod_keys[suffix]
            _mouse_text.append(bush.game.plugin_type_text[suffix])
        except KeyError:
            pass
        if 'Deactivate' in minf.getBashTags(): # was for mods only
            item_format.italics = True
        return status, checkMark + 1 # duh - the chekboxes key

#------------------------------------------------------------------------------
class MasterList(_ModsUIList):
    column_links = Links()
    context_links = Links()
    # Since there is no global menu for master lists, bypass the global menu
    # setting (otherwise the user would never be able to access these links)
    _bypass_gm_setting = True
    keyPrefix = u'bash.masters' # use for settings shared among the lists (cols)
    _editLabels = True
    def _item_name(self, x: int):
       return self.data_store[x].curr_name
    #--Sorting
    _sort_keys = {
        'Num': None, # sort by master index, the key itself
        'File': lambda self, a: self._item_name(a).lower(),
        # Missing mods sort last alphabetically
        'Current Order': lambda self, a: self._curr_lo_index[
            self._item_name(a)],
        'Indices': lambda self, a: self._save_lo_real_index[
            self._item_name(a)][0],
        'Current Index': lambda self, a: self._curr_real_index[
            self._item_name(a)],
    }
    _sunkenBorder, _singleCell = False, True
    #--Labels
    labels = {
        'File': lambda self, mi: bosh.modInfos.masterWithVersion(
            self._item_name(mi)),
        'Num': lambda self, mi: f'{mi:02X}',
        'Current Order': lambda self, mi: load_order.cached_active_index_str(
            self._item_name(mi)),
        'Indices': lambda self, mi: self._save_lo_real_index[
            self._item_name(mi)][1],
        'Current Index': lambda self, mi: bosh.modInfos.real_indices[
            self._item_name(mi)][1],
    }
    banned_columns = {'Indices', 'Current Index'} # These are Saves-specific
    # Flip the default for masters, we want to show the order in the save so as
    # to not make renamed/disabled masters 'jump around'
    _masters_first_default = False

    @property
    def cols(self):
        # using self.__class__.keyPrefix for common saves/mods masters settings
        return settings[self.__class__.keyPrefix + u'.cols']

    def __init__(self, parent, keyPrefix=keyPrefix, *, par_details, **kwargs):
        #--Data/Items
        self.edited = False
        self.parent_details: _ModsSavesDetails = par_details
        self.fileInfo = None
        self._curr_lo_index = {} # cache, orders missing last alphabetically
        self._curr_real_index = {}
        # Cache based on SaveHeader.masters_regular and scale_masters
        self._save_lo_real_index = defaultdict(lambda: (sys.maxsize, ''))
        self._allowEditKey = keyPrefix + u'.allowEdit'
        self.is_inaccurate = False # Mirrors SaveInfo.has_inaccurate_masters
        #--Parent init
        super().__init__(parent, keyPrefix=keyPrefix, **kwargs)

    @property
    def allowEdit(self): return bass.settings.get(self._allowEditKey, False)
    @allowEdit.setter
    def allowEdit(self, val):
        if val and (not self.parent_details.allowDetailsEdit or not
            balt.askContinue(self, _(
                'Edit/update the masters list? Note that the update process '
                'may automatically rename some files. Be sure to review the '
                'changes before saving.'), f'{self.keyPrefix}.update.continue',
                   _('Update Masters') + ' - ' + _('BETA'))):
            return
        bass.settings[self._allowEditKey] = val
        if val:
            self.InitEdit()
        else:
            self.SetFileInfo(self.fileInfo)
            self.parent_details.testChanges() # disable buttons if no other edits

    def _handle_select(self, item_key): pass
    def _handle_key_up(self, wrapped_evt): pass

    def OnDClick(self, lb_dex_and_flags):
        """Double click - jump to selected plugin on Mods tab."""
        if self.mouse_index is None or self.mouse_index < 0:
            return # Nothing was clicked
        sel_curr_name = self.data_store[self.mouse_index].curr_name
        if sel_curr_name not in bosh.modInfos:
            return # Master that is not installed was clicked
        balt.Link.Frame.notebook.jump_to('Mods', sel_curr_name)

    #--Set ModInfo
    def SetFileInfo(self,fileInfo):
        self.ClearSelected()
        self.edited = False
        self.fileInfo = fileInfo
        self.data_store.clear()
        self.DeleteAll()
        #--Null fileInfo?
        if not fileInfo:
            return
        #--Fill data and populate
        self._update_real_indices(fileInfo)
        self.is_inaccurate = fileInfo.has_inaccurate_masters
        # info attributes?
        can_have_sizes = isinstance(fileInfo, bosh.ModInfo) and \
            bush.game.Esp.check_master_sizes
        pf_mas_set = {pf: set(v) for pf, v in
                      getattr(fileInfo.header, 'scale_masters', {}).items()}
        all_master_sizes = (fileInfo.header.master_sizes if can_have_sizes
                            else repeat(0))
        for mi, (ma_name, ma_size) in enumerate(
                zip(fileInfo.masterNames, all_master_sizes)):
            self.data_store[mi] = bosh.MasterInfo(parent_minf=fileInfo,
                master_name=ma_name, master_size=ma_size, was_scale={
                    pf for pf, sc_masters in pf_mas_set.items() if
                    ma_name in sc_masters})
        self._reList()

    def set_item_format(self, item_key, **ui_kwargs):
        minf, item_format = super().set_item_format(item_key, **ui_kwargs)
        if minf and self.allowEdit:
            if minf.old_name in settings['bash.mods.renames']:
                item_format.bold = True
        return minf, item_format

    def _set_icon_text(self, masterInfo, item_format, mi, **kwargs):
        mouseText = self.mouseTexts[mi]
        item_name = self._item_name(mi)
        if item_name in bosh.modInfos.activeBad:  # if active, it's in LO
            item_format.back_key = 'mods.bkgd.doubleTime.load'
            mouseText.append(_('Plugin name incompatible, will not load.'))
        if bosh.modInfos.isBadFileName(item_name):  # might not be in LO
            item_format.back_key = 'mods.bkgd.doubleTime.exists'
            mouseText.append(_('Plugin name incompatible, cannot be '
                               'activated.'))
        status, checkMark = super()._set_icon_text(masterInfo, item_format,
            item_name, loadOrderIndex=self._curr_lo_index[item_name],
            mi=mi, _mouse_text=mouseText, **kwargs)
        on_display = self.parent_details.detail_fn
        if status == 30: # master is missing
            mouseText.append(_('Missing master of %(child_plugin_name)s.') % {
                'child_plugin_name': on_display})
        #--HACK - load order status
        elif on_display in bosh.modInfos:
            if status == 20:
                mouseText.append(_('Reordered relative to other masters.'))
            lo_index = load_order.cached_lo_index
            if lo_index(on_display) < lo_index(item_name):
                mouseText.append(_('Loads after %(child_plugin_name)s.') % {
                    'child_plugin_name': on_display})
                status = 20 # paint orange
        return status, checkMark

    #--Relist
    def _reList(self, repopulate=True):
        file_order_names = load_order.cached_sort(
            [v.curr_name for v in self.data_store.values()])
        self._curr_lo_index = {p: i for i, p in enumerate(file_order_names)}
        self._curr_real_index = {p: bosh.modInfos.real_indices[p][0] for p in
                                 file_order_names}
        if repopulate: self.populate_items()

    def _update_real_indices(self, new_file_info):
        """Updates the 'real' indices cache. Does nothing outside of saves."""

    #--InitEdit
    def InitEdit(self):
        #--Pre-clean
        edited = False
        for mi, masterInfo in self.data_store.items():
            newName = settings[u'bash.mods.renames'].get(
                masterInfo.curr_name, None)
            #--Rename only if corresponding modInfo is present
            edited |= bool(masterInfo.rename_if_present(newName))
        #--Done
        if edited: self.SetMasterlistEdited(repopulate=True)

    def SetMasterlistEdited(self, repopulate=False):
        self._reList(repopulate)
        self.edited = True
        self.parent_details.SetEdited() # inform the details panel

    #--Column Menu
    def _pop_menu(self):
        return self.fileInfo and super()._pop_menu()

    def _handle_left_down(self, wrapped_evt, lb_dex_and_flags):
        if self.allowEdit: self.InitEdit()

    #--Events: Label Editing
    def OnBeginEditLabel(self, evt_label, uilist_ctrl):
        if not self.allowEdit: return EventResult.CANCEL
        # pass event on (for label editing)
        return super(MasterList, self).OnBeginEditLabel(evt_label, uilist_ctrl)

    def _check_rename_requirements(self):
        """Check if the operation is allowed and return ModInfo as the item
        type of the selected label to be renamed."""
        to_rename = self.GetSelected()
        if to_rename:
            return ModInfo, ''
        else:
            # I don't see how this would be possible, but just in case...
            return None, _('No items selected for renaming.')

    def OnLabelEdited(self, is_edit_cancelled, evt_label, evt_index, evt_item):
        #--No change?
        masterInfo = self.data_store[evt_item]
        if masterInfo.rename_if_present(evt_label): # evt_label is the new name
            self.SetMasterlistEdited()
            bass.settings[u'bash.mods.renames'][
                masterInfo.old_name] = masterInfo.curr_name
            # populate, refresh must be called last
            self.PopulateItem(evt_index, **self._cache_rui_structs())
        elif evt_label == u'':
            return EventResult.CANCEL
        else:
            showError(self, _('File %(selected_file)s does not exist.') % {
                'selected_file': evt_label})
            return EventResult.CANCEL

    #--GetMasters
    def GetNewMasters(self):
        """Returns new master list."""
        return [v.curr_name for k, v in dict_sort(self.data_store)]

#------------------------------------------------------------------------------
def _ask_info(attr_name, func_args=None, wrap=None):
    """Create a function that takes a UIList and the fn_key to a (present,
    otherwise a KeyError is raised) list info and gets some info from the
    info (an attribute or instance method result)."""
    attget = attrgetter_cache[attr_name]
    if func_args is None:
        lm = lambda self, p: attget(self.data_store[p])
    else:
        lm = lambda self, p: attget(self.data_store[p])(*func_args)
    if wrap is not None:
        return lambda self, p: wrap(lm(self, p))
    return lm

class INIList(UIList):
    column_links = Links()  #--Column menu
    context_links = Links()  #--Single item menu
    global_links = defaultdict(lambda: Links()) # Global menu
    _back_key_priority = {**UIList._back_key_priority, 'ini.bkgd.invalid': 1}
    _sort_keys = {
        'File'     : None,
        'Installer': _ask_info('get_table_prop', ('installer', '')),
    }
    def _sortValidFirst(self, items, *, __lm=_ask_info('info_status', ())):
        if settings[u'bash.ini.sortValid']:
            items.sort(key=lambda a: (__lm(self, a) < 0))
    _extra_sortings = [_sortValidFirst]
    #--Labels
    labels = {'File': lambda self, p: p,
        'Installer': _ask_info('get_table_prop', ('installer', '')),
    }

    def _cache_rui_structs(self):
        return {'target_ini_settings': self.data_store.ini.get_ci_settings()}

    @property
    def current_ini_name(self): return self.panel.detailsPanel.ini_name

    def _set_icon_text(self, iniInfo, item_format, ini_name, *,
            __st_codes=defaultdict(int, {20: 1, 15: 3, 10: 3}), **kwargs):
        status = super()._set_icon_text(iniInfo, item_format, ini_name, **kwargs)
        #--Image
        checkMark = __st_codes[status]
        icon_ = 0    # Ok tweak, not applied
        mousetext = ''
        if status == 20:
            # Valid tweak, applied
            mousetext = _('Tweak is currently applied.')
        elif status == 15:
            # Valid tweak, some settings applied, others are
            # overwritten by values in another tweak from same installer
            mousetext = _('Some settings are applied. Some are overwritten '
                          'by another tweak from the same installer.')
        elif status == 10:
            # Ok tweak, some parts are applied, others not
            icon_ = 10
            mousetext = _('Some settings are changed.')
        elif status < 0:
            # Bad tweak
            if not iniInfo.is_applicable(status):
                icon_ = 20
                mousetext = _('Tweak is invalid.')
            else:
                icon_ = 0
                mousetext = _('Tweak adds new settings.')
        if iniInfo.is_default_tweak:
            def_tweak_text = _('Default Wrye Bash tweak.')
            mousetext = (def_tweak_text + f' {mousetext}'
                         if mousetext else def_tweak_text)
            item_format.italics = True
        self.mouseTexts[ini_name] = mousetext
        #--Font/BG Color
        if status < 0:
            item_format.back_key = 'ini.bkgd.invalid'
        return icon_, checkMark

    # Events ------------------------------------------------------------------
    def _handle_left_down(self, wrapped_evt, lb_dex_and_flags):
        tweak_clicked_on_icon = self._get_info_clicked(lb_dex_and_flags,
                                                       on_icon=True)
        if tweak_clicked_on_icon:
            # Left click on icon - Activate tweak
            if self.apply_tweaks([tweak_clicked_on_icon]):
                self.panel.ShowPanel()
            return EventResult.FINISH
        else:
            tweak_clicked = self._getItemClicked(lb_dex_and_flags)
            if wrapped_evt.is_alt_down and tweak_clicked:
                # Alt+Left click - jump to source
                if self.jump_to_source(tweak_clicked):
                    return EventResult.FINISH

    def OnDClick(self, lb_dex_and_flags):
        """Double click - open selected tweak."""
        tweak_clicked = self._get_info_clicked(lb_dex_and_flags)
        if tweak_clicked and not tweak_clicked.is_default_tweak:
            self.OpenSelected(selected=[tweak_clicked.fn_key])

    def _handle_key_down(self, wrapped_evt):
        kcode = wrapped_evt.key_code
        if kcode in balt.wxReturn:
            # Enter - open selected tweaks
            self.OpenSelected(
                self.data_store.filter_essential(self.GetSelected()))
        else:
            return super()._handle_key_down(wrapped_evt)
        # Otherwise we'd jump to a random tweak that starts with the key code
        return EventResult.FINISH

    # INI-specific methods ----------------------------------------------------
    @classmethod
    def apply_tweaks(cls, tweak_infos, target_ini=None):
        target_ini_file = target_ini or bosh.iniInfos.ini
        if not cls.ask_create_target_ini(target_ini_file, _(
                'The game INI must exist to apply a tweak to it.')):
            return False
        # Default tweaks are tested, so no need to warn about trust and
        # crashes, etc.
        tweaks_are_trusted = all(t.is_default_tweak for t in tweak_infos)
        if not tweaks_are_trusted and not cls._warn_tweak_game_ini(
                target_ini_file.abs_path.stail):
            return False
        needsRefresh = False
        for ini_info in tweak_infos:
            #--No point applying a tweak that's already applied
            if target_ini: # if target was given calculate the status for it
                stat = ini_info.getStatus(target_ini_file)
            else: stat = ini_info.info_status()
            if stat == 20 or not ini_info.is_applicable(stat): continue
            needsRefresh |= target_ini_file.apply_tweak(ini_info)
        return needsRefresh

    @staticmethod
    @balt.conversation
    def ask_create_target_ini(target_ini_file, msg):
        """Check if target ini for operation exists - if not, and the target is
        the game ini, ask if the user wants to create it by copying the default
        ini, unless it is a Custom INI, which writing to it creates."""
        if (ini_exists := target_ini_file.abs_path.is_file()) or (
                target_ini_file is not bosh.oblivionIni):
            return ini_exists
        if target_ini_file.setting_inis[0] is target_ini_file:
            # A Custom INI, which writing creates - copying the default INI
            # into it would freeze the vanilla settings there
            return True
        # Game ini does not exist - try copying the default game ini
        msg = _('%(ini_full_path)s does not exist.') % {
            'ini_full_path': target_ini_file.abs_path} + f'\n\n{msg}\n\n'
        default_ini = bass.dirs[u'app'].join(bush.game.Ini.default_ini_file)
        if default_ini.exists():
            msg += _('Do you want Wrye Bash to create it by copying '
                     '%(default_ini)s ?') % {'default_ini': default_ini}
            if not askYes(None, msg, title=_('Missing Game INI')):
                return False
        else:
            msg += _('Please create it manually to continue.')
            showError(None, msg, title=_('Missing Game INI'))
            return False
        try:
            ini_infos = bosh.iniInfos
            default_ini.copyTo(target_ini_file.abs_path)
            if ini_uilist := balt.Link.Frame.all_uilists[ini_infos]:
                ini_uilist.panel.ShowPanel()
            else:
                ini_infos.refresh(False)
            return True
        except OSError:
            target_ini_pth = target_ini_file.abs_path
            deprint(f'Failed to copy {default_ini} to {target_ini_pth}',
                traceback=True)
            msg = _('Failed to copy %(def_ini_path)s to %(target_ini_pth)s.'
                    ) % {'def_ini_path': default_ini,
                         'target_ini_pth': target_ini_pth}
            showError(None, msg, title=_('Missing Game INI'))
        return False

    @staticmethod
    @balt.conversation
    def _warn_tweak_game_ini(chosen):
        ask = True
        if chosen in bush.game.Ini.dropdown_inis:
            ask = balt.askContinue(balt.Link.Frame,
                _('Apply an INI tweak to %(curr_target_ini)s? Make sure you '
                  'trust the tweak, as incorrect tweaks can cause '
                  'crashes.') % {'curr_target_ini': chosen},
                'bash.iniTweaks.continue', title=_('INI Tweaks'))
        return ask

#------------------------------------------------------------------------------
class INITweakLineCtrl(INIListCtrl):

    def __init__(self, parent, iniContents):
        super(INITweakLineCtrl, self).__init__(parent)
        self.tweakLines = []
        self.iniContents = self._contents = iniContents

    def _get_selected_line(self, index): return self.tweakLines[index][5]

    def refresh_tweak_contents(self, tweakPath):
        # Make sure to freeze/thaw, all the InsertItem calls make the GUI lag
        self.Freeze()
        try:
            # Clear the list, then populate it with the new lines
            self.DeleteAllItems()
            if tweakPath is None:
                return
            self._RefreshTweakLineCtrl(tweakPath)
        finally:
            self.Thaw()

    def _RefreshTweakLineCtrl(self, tweakPath):
        # TODO(ut) avoid if ini tweak did not change
        self.tweakLines = bosh.iniInfos.get_tweak_lines_infos(tweakPath)
        updated_line_nums = set()
        for i, (line, _sec, _sett, _val, status, lineNo, is_del) in enumerate(
                self.tweakLines):
            #--Line
            self.InsertItem(i, line)
            #--Line color
            if status == -10: color = colors[u'tweak.bkgd.invalid']
            elif status == 10: color = colors[u'tweak.bkgd.mismatched']
            elif status == 20: color = colors[u'tweak.bkgd.matched']
            elif is_del: color = colors['tweak.bkgd.mismatched']
            else: color = Color.from_wx(self.GetBackgroundColour())
            color = color.to_rgba_tuple()
            self.SetItemBackgroundColour(i, color)
            #--Set iniContents color
            if lineNo != -1:
                self.iniContents.SetItemBackgroundColour(lineNo,color)
                updated_line_nums.add(lineNo)
        #--Reset line color for other iniContents lines
        background_color = self.iniContents.GetBackgroundColour()
        for i in range(self.iniContents.GetItemCount()):
            if i in updated_line_nums: continue
            if self.iniContents.GetItemBackgroundColour(i) != background_color:
                self.iniContents.SetItemBackgroundColour(i, background_color)
        #--Refresh column width
        self.fit_column_to_header(0)

#------------------------------------------------------------------------------
class TargetINILineCtrl(INIListCtrl):

    def SetTweakLinesCtrl(self, control):
        self._contents = control

    def _get_selected_line(self, index):
        for i, line in enumerate(self._contents.tweakLines):
            if index == line[5]: return i
        return -1

    def refresh_ini_contents(self):
        # Make sure to freeze/thaw, all the InsertItem calls make the GUI lag
        target_ini = bosh.iniInfos.ini
        self.Freeze()
        try:
            # Clear the list, then populate it with the new lines
            self.DeleteAllItems()
            main_ini_selected = (bush.game.Ini.dropdown_inis[0] ==
                                 target_ini.abs_path.stail)
            try:
                sel_ini_lines = target_ini.read_ini_content()
                if main_ini_selected: # If we got here, reading the INI worked
                    Link.Frame.oblivionIniMissing = False
                for i, line in enumerate(sel_ini_lines):
                    self.InsertItem(i, line.rstrip())
            except OSError:
                if main_ini_selected:
                    Link.Frame.oblivionIniMissing = True
            self.fit_column_to_header(0)
        finally:
            self.Thaw()

#------------------------------------------------------------------------------
_common_sort_keys = {'File': None,  # just sort by name
    'Modified': _ask_info('ftime'), 'Size': _ask_info('fsize')}
_common_labels = {'File': lambda self, p: p,
    'Modified': _ask_info('ftime', wrap=format_date),
    'Size': _ask_info('fsize', wrap=round_size)}

class ModList(_ModsUIList):
    #--Class Data
    column_links = Links() #--Column menu
    context_links = Links() #--Single item menu
    global_links = defaultdict(lambda: Links()) # Global menu
    _sort_keys = {**_common_sort_keys,
        'Author'    : _ask_info('header.author', wrap=str.lower),
        'Rating'    : _ask_info('get_table_prop', ('rating', '')),
        'Group'     : _ask_info('get_table_prop', ('group', '')),
        'Installer' : _ask_info('get_table_prop', ('installer', '')),
        'Load Order': lambda self, a: load_order.cached_lo_index(a),
        'Indices'   : lambda self, a: self.data_store.real_indices[a][0],
        'Status'    : _ask_info('info_status', ()),
        'Mod Status': _ask_info('txt_status', ()),
        'CRC'       : _ask_info('cached_mod_crc', ()),
    }
    _dndList, _dndColumns = True, [u'Load Order']
    _sunkenBorder = False
    #--Labels
    labels = {**_common_labels, # File is overwritten below
        'File': lambda self, p: self.data_store.masterWithVersion(p),
        'Load Order': lambda self, p: load_order.cached_active_index_str(p),
        'Indices': lambda self, p: self.data_store.real_indices[p][1],
        'Rating': _ask_info('get_table_prop', ('rating', '')),
        'Group': _ask_info('get_table_prop', ('group', '')),
        'Installer': _ask_info('get_table_prop', ('installer', '')),
        'Author': _ask_info('header.author'),
        'CRC': _ask_info('crc_string', ()),
        'Mod Status': _ask_info('txt_status', ()),
    }
    _copy_paths = True

    #-- Drag and Drop-----------------------------------------------------
    @balt.conversation
    def _drop_dexes(self, chunks):
        """Drop contiguous indexes on newIndex and save if LO changed."""
        max_dex = self.item_count - 1
        for c in chunks:
            c[2] = min(c[2], max_dex)
        items = (map(self.GetItem, c) for c in chunks)
        #--Save and Refresh
        lordata = bosh.modInfos.lo_drop_items(items, save_wip_lo=True)
        self.propagate_refresh(lordata)

    def OnDropIndexes(self, indexes, newIndex):
        self._drop_dexes([[indexes[0], indexes[-1], newIndex]])

    def dndAllow(self):
        msg = u''
        continue_key = u'bash.mods.dnd.column.continue'
        if self.sort_column not in self._dndColumns:
            msg = _(u'Reordering mods is only allowed when they are sorted '
                    u'by Load Order.')
        else:
            pinned = load_order.filter_pinned(self.GetSelected())
            if pinned:
                msg = (_(u"You can't reorder the following mods:") + u'\n' +
                       ', '.join(pinned))
                continue_key = u'bash.mods.dnd.pinned.continue'
        if msg:
            balt.askContinue(self, msg, continue_key, show_cancel=False)
            return super(ModList, self).dndAllow() # disallow
        return True

    #--Populate Item
    def _set_icon_text(self, mod_info, item_format, mod_name, **kwargs):
        #--Default message
        mouseText = self.mouseTexts[mod_name]
        if mod_name in bosh.modInfos.activeBad:
            item_format.back_key = 'mods.bkgd.doubleTime.load'
            mouseText.append(_('Plugin name incompatible, will not load.'))
        elif mod_name in bosh.modInfos.bad_names:
            item_format.back_key = 'mods.bkgd.doubleTime.exists'
            mouseText.append(_('Plugin name incompatible, cannot be '
                               'activated.'))
        if miss_str := (mod_name in bosh.modInfos.missing_strings):
            mouseText.append(_('Plugin is missing string localization files.'))
        if bad_master_names := (mod_info.hasBadMasterNames()):
            mouseText.append(_('Has master names that will not load.'))
        if miss_str or bad_master_names:
            item_format.back_key = 'mods.bkgd.doubleTime.load' if \
                load_order.cached_is_active(
                mod_name) else 'mods.bkgd.doubleTime.exists'
        status, checkMark = super()._set_icon_text(mod_info, item_format,
            mod_name, _mouse_text=mouseText, **kwargs)
        # Mirror the checkbox color info in the status bar
        if status == 30:
            mouseText.append(_('One or more masters are missing.'))
        else:
            if status in {20, 21}:
                mouseText.append(_('Loads before its masters.'))
            if status in {10, 21}:
                mouseText.append(_('Masters have been re-ordered.'))
        if checkMark == 1:
            mouseText.append(_('Active in load order.'))
        elif checkMark == 3:
            mouseText.append(_('Imported into Bashed Patch.'))
        return status, checkMark

    # Events ------------------------------------------------------------------
    def OnDClick(self, lb_dex_and_flags):
        """Double click - open selected plugin in Doc Browser."""
        modInfo = self._get_info_clicked(lb_dex_and_flags)
        if not modInfo: return
        if not Link.Frame.docBrowser:
            DocBrowser(self.data_store).show_frame()
        Link.Frame.docBrowser.SetMod(modInfo.fn_key)
        Link.Frame.docBrowser.raise_frame()

    def _handle_key_down(self, wrapped_evt):
        kcode = wrapped_evt.key_code
        if wrapped_evt.is_space:
            selected = self.GetSelected()
            toActivate = [item for item in selected if
                          not load_order.cached_is_active(item)]
            # If none are checked or all are checked, then toggle the selection
            # Otherwise, check all that aren't
            toggle_target = (selected if len(toActivate) == 0 or
                                         len(toActivate) == len(selected)
                             else toActivate)
            self._toggle_active_state(*toggle_target)
        elif wrapped_evt.is_cmd_down and kcode in balt.wxArrows:
            # Ctrl+Up/Ctrl+Down - move plugin up/down load order
            if not self.dndAllow():
                # Finish the event (a key event has no veto) so Up/Down arrows
                # do not move the selection
                return EventResult.FINISH
            # Calculate continuous chunks of indexes
            chunk, chunks, indexes = 0, [[]], self._get_selected()
            previous = -1
            for dex in indexes:
                if previous != -1 and previous + 1 != dex:
                    chunk += 1
                    chunks.append([])
                previous = dex
                chunks[chunk].append(dex)
            moveMod = 1 if kcode in balt.wxArrowDown else -1
            # filter moving master esm down or moving last plugin past the list
            chunks = [[first, last, newIndex] for c in chunks if c and (
                newIndex := (first := c[0]) + moveMod) >= 0 and (
                    (last := c[-1]) + moveMod) < self.item_count]
            self._drop_dexes(chunks)
        elif wrapped_evt.is_cmd_down and kcode in (ord('Z'), ord('Y')):
            # Ctrl+Y/Ctrl+Shift+Z redo last load order or active plugins change
            # Ctrl+Z - undo last load order or active plugins change
            redo = wrapped_evt.is_shift_down if kcode == ord('Z') else True
            lordata = self.data_store.wip_lo_undo_redo_load_order(redo)
            self.propagate_refresh(lordata) # no additions or removals
        else: # the other Ctrl+keys too - Ctrl+Tab, the ones of the list
            return super()._handle_key_down(wrapped_evt)
        # Otherwise we'd jump to a random plugin that starts with the key code
        return EventResult.FINISH

    def _handle_key_up(self, wrapped_evt):
        """Char event: Activate selected items, select all items"""
        # Space - enable/disable selected plugins
        if wrapped_evt.is_cmd_down and wrapped_evt.key_code == ord('N'):
            if not bush.game.Esp.canBash: return # We can't write plugins
            if wrapped_evt.is_shift_down:
                # Ctrl+Shift+N - Create a new Bashed Patch
                self.new_bashed_patch()
            else:
                # Ctrl+N - Create a new plugin
                CreateNewPlugin.display_dialog(self, self.data_store)
        else:
            return super()._handle_key_up(wrapped_evt)
        return EventResult.FINISH

    def _handle_left_down(self, wrapped_evt, lb_dex_and_flags):
        mod_clicked_on_icon = self._getItemClicked(lb_dex_and_flags,
                                                   on_icon=True)
        if mod_clicked_on_icon:
            # Left click on icon - (de)activate plugin
            self._toggle_active_state(mod_clicked_on_icon)
            # _handle_select no longer seems to fire for the wrong index, but
            # deselecting the others is still the better behavior here
            self.SelectAndShowItem(mod_clicked_on_icon, deselectOthers=True,
                                   focus=True)
            return EventResult.FINISH
        else:
            mod_clicked = self._getItemClicked(lb_dex_and_flags)
            if wrapped_evt.is_alt_down and mod_clicked:
                # Alt+Left click - jump to source
                if self.jump_to_source(mod_clicked):
                    return EventResult.FINISH
            # Pass Event onward to _handle_select

    def _select(self, modName):
        super(ModList, self)._select(modName)
        if Link.Frame.docBrowser:
            Link.Frame.docBrowser.SetMod(modName)

    # Helpers -----------------------------------------------------------------
    @balt.conversation
    def _toggle_active_state(self, *mods):
        """Toggle active state of mods given - all mods must be either
        active or inactive."""
        if not mods: return # just in case
        active = [mod for mod in mods if load_order.cached_is_active(mod)]
        activate = not active
        assert activate or len(active) == len(mods) # empty or all
        (changes, illegal, act_error), lordata = \
            self.data_store.lo_toggle_active(mods, do_activate=activate,
                                             save_act=True)
        if act_error:
            showError(self, f'{act_error}')
        # Show warnings to the user if they attempted to deactivate mods that
        # can't be deactivated (e.g. vanilla masters) and/or attempted to
        # activate mods that can't be activated (e.g. .esu plugins).
        if illegal:
            if activate:
                warn_msg = _("You can't activate the following mods:")
                warn_cont_key = 'bash.mods.dnd.illegal_activation.continue'
            else:
                warn_msg = _("You can't deactivate the following mods:")
                warn_cont_key = 'bash.mods.dnd.illegal_deactivation.continue'
            warn_msg += '\n' + '\n'.join(illegal)
            balt.askContinue(self, warn_msg, warn_cont_key, show_cancel=False)
        if changes:
            (MastersAffectedDialog if activate else DependentsAffectedDialog)(
                self, changes).show_modeless()
        self.propagate_refresh(lordata)

    def new_bashed_patch(self):
        """Create a new Bashed Patch and refresh the GUI for it."""
        new_patch_name = bosh.modInfos.generateNextBashedPatch(
            self.GetSelected())
        if new_patch_name is not None:
            self.ClearSelected(clear_details=True)
            self.propagate_refresh(RefrData({new_patch_name}),
                                   detail_item=new_patch_name)
        else:
            showWarning(self, _('Unable to create new Bashed Patch: 10 Bashed '
                                'Patches already exist!'))

#------------------------------------------------------------------------------
class _DetailsMixin(object):
    """Mixin for panels that display detailed info on mods, saves etc."""
    def __init__(self, *args, **kwargs):
        self._resetDetails()
        super().__init__(*args, **kwargs)

    @property
    def file_info(self): return self.file_infos.get(self.detail_fn, None)

    @property
    def file_infos(self): raise NotImplementedError

    def _resetDetails(self):
        self.detail_fn = None

    # Details panel API
    def SetFile(self, fileName: FName | None = _same_file):
        """Set file to be viewed. Leave fileName empty to reset."""
        #--Reset?
        self.detail_fn = fn = self.detail_fn if fileName is _same_file \
            else fileName
        if not fn or (fn not in self.file_infos):
            self._resetDetails()
        return self.detail_fn

def _check_displayed(func):
    """Check there is an item displayed before proceeding."""
    @functools.wraps(func)
    def _check_item(self, *args, **kwargs):
        return func(self, *args, **kwargs) if self.file_info else None
    return _check_item

class _EditableMixin(_DetailsMixin):
    """Mixin for detail panels that allow editing the info they display.
    Bsa/Mods/Saves details."""
    _max_filename_chars = 256
    _min_controls_width = 128

    def __init__(self, buttonsParent, ui_list_panel):
        self.edited = False
        #--Save/Cancel
        self._save_btn = SaveButton(buttonsParent, on_click=self.DoSave)
        self._cancel_btn = CancelButton(buttonsParent, on_click=self.SetFile)
        self._save_btn.enabled = False
        self._cancel_btn.enabled = False
        #--File Name
        self._fname_ctrl = TextField(self.left,
                                     max_length=self._max_filename_chars)
        self._fname_ctrl.on_focus_lost.subscribe(self.OnFileEdited)
        self._fname_ctrl.on_text_changed.subscribe(self.OnFileEdit)
        self.panel_uilist = ui_list_panel.uiList

    # Details panel API
    def SetFile(self, fileName=_same_file):
        #--Edit State
        self.edited = False
        self._save_btn.enabled = False
        self._cancel_btn.enabled = False
        if fileName := super().SetFile(fileName):
            self.fileStr = str(fileName)
        return fileName

    def _resetDetails(self):
        super()._resetDetails()
        self.fileStr = ''

    @property
    def allowDetailsEdit(self): return True

    @_check_displayed
    def SetEdited(self):
        self.edited = True
        if self.allowDetailsEdit:
            self._save_btn.enabled = True
        self._cancel_btn.enabled = True

    @balt.conversation
    def DoSave(self):
        """Event: Clicked Save button."""
        #--Change Tests
        det_it = FName(self.fileStr.strip())
        if self.file_info.named_as(det_it):
            ren_data = RefrData()
        elif (ren_data := self._rename_detail_item(det_it)) is None:
            return
        else: # we renamed - set detail_fn so we can retrieve self.file_info
            self.detail_fn = det_it = next(iter(ren_data.renames.values()))
        ref_saves = bool(ren_data) # does not matter for save list
        if refr_kw := self._extra_changes():
            ref_saves |= refr_kw.get('unlock_lo', ref_saves)
            store = self.panel_uilist.data_store
            ren_data |= store.refresh(**refr_kw, force_update=True)
            if not store.get(det_it): ##:(701) rework saving logic - see RestoreInfo.Execute
                showError(self, _('File corrupted on save!') +
                          f'\n{store.corrupted[det_it].error_message}')
                det_it = None
                ref_saves = True
        self.panel_uilist.propagate_refresh(ren_data, refr_saves=ref_saves,
                                            detail_item=det_it)

    def _rename_detail_item(self, new_n):
        # OnFileEdited checked if filename existed in validate_name but this
        # happened before and since maybe modinfos are updated, we need to
        # check again - if rename failed return None todo: possibly cancel?
        return self.panel_uilist.try_rename([(self.file_info, new_n)],
            check_unique=True, with_backups=True, refresh_ui=False) or None

    def _extra_changes(self, *, has_ghosts=False):
        # Although we could avoid rereading the header I leave it here as an
        # extra error check - error handling is WIP
        return {'refresh_in': RefrIn.from_tabled_infos( # crc is recalculated
            self.panel_uilist.data_store, {self.detail_fn: {}},
            ghosts=has_ghosts)}

    @_check_displayed
    def OnFileEdited(self):
        """Event: Finished editing file name."""
        #--Changed?
        text_cnt = self._fname_ctrl.text_content
        if self.file_info.named_as(text_cnt):
            self._fname_ctrl.text_content = self.fileStr = text_cnt
            self.testChanges()
            return
        #--Validate the filename
        name_path, root = self.file_info.validate_name(text_cnt)
        if root is None:
            showError(self, name_path) # it's an error message in this case
            self._fname_ctrl.text_content = self.fileStr
        #--Okay?
        else:
            self.fileStr = text_cnt
            self.SetEdited()

    def testChanges(self): raise NotImplementedError

    @_check_displayed
    def OnFileEdit(self, new_text):
        """Event: Editing filename."""
        if not self.edited and self.fileStr != new_text:
            self.SetEdited()

class _SashDetailsPanel(_DetailsMixin, SashPanel):
    """Details panel with two splitters"""
    _ui_settings = {**SashPanel._ui_settings,
        '.subSplitterSashPos': _UIsetting(lambda self: 0,
        lambda self: self.subSplitter.get_sash_pos(),
        lambda self, sashPos: self.subSplitter.set_sash_pos(sashPos))
    }

    def __init__(self, parent):
        super().__init__(parent, isVertical=False)
        self.subSplitter = self._get_sub_splitter()

    def _get_sub_splitter(self):
        return Splitter(self.right)

class _ModsSavesDetails(_EditableMixin, _SashDetailsPanel):
    """Mod and Saves details panel, feature a master's list.

    I named the master list attribute 'uilist' to stand apart from the
    uiList of SashUIListPanel. ui_list_panel is mods or saves panel
    :type uilist: MasterList"""
    _master_list_type = MasterList

    def __init__(self, parent, ui_list_panel, split_vertically=False):
        _SashDetailsPanel.__init__(self, parent)
        # split the bottom panel into the master uilist and mod tags/save notes
        self.masterPanel, self._bottom_low_panel = \
            self.subSplitter.make_panes(vertically=split_vertically)
        _EditableMixin.__init__(self, self.masterPanel, ui_list_panel)
        #--Masters
        self.uilist = self._master_list_type(
            self.masterPanel, keyPrefix=self.keyPrefix, panel=ui_list_panel,
            par_details=self, ui_colors=colors, ui_settings=bass.settings)
        self._masters_label = Label(self.masterPanel, _(u'Masters:'))
        VLayout(spacing=4, items=[
            self._masters_label,
            (self.uilist, LayoutOptions(weight=1, expand=True)),
            HLayout(spacing=4, items=[self._save_btn, self._cancel_btn])
        ]).apply_to(self.masterPanel)
        VLayout(item_expand=True, item_weight=1,
                items=[self.subSplitter]).apply_to(self.right)

    def ShowPanel(self, **kwargs):
        super(_ModsSavesDetails, self).ShowPanel(**kwargs)
        self.uilist.autosizeColumns()

class ModDetails(_ModsSavesDetails):
    """Details panel for mod tab."""
    keyPrefix = u'bash.mods.details' # used in sash/scroll position, sorting
    _master_list_type = MasterList

    @property
    def file_infos(self): return bosh.modInfos
    @property
    def allowDetailsEdit(self): return bush.game.Esp.canEditHeader

    def __init__(self, parent, ui_list_panel):
        super().__init__(parent, ui_list_panel, split_vertically=True)
        top, bottom = self.left, self.right
        #--Version
        self._version = Label(top, 'v0.00')
        #--Author
        self._max_author_len = bush.game.Esp.max_author_length
        # Note: max_length here is not enough - unicode characters may take up
        # >1 byte, so we show a warning via label and truncate when writing
        self.gAuthor = TextField(top, max_length=self._max_author_len)
        self.gAuthor.on_text_changed.subscribe(self._on_author_typed)
        self.gAuthor.on_focus_lost.subscribe(self._on_author_finished)
        self._author_label = Label(top, '')
        self._set_author_label('')
        #--Modified
        self.modified_txt = TextField(top, max_length=32)
        self.modified_txt.on_text_changed.subscribe(self._on_modified_typed)
        self.modified_txt.on_focus_lost.subscribe(self._on_modified_finished)
        calendar_button = PureImageButton(top, get_image('calendar.16'),
            btn_tooltip=_('Change this value using an interactive dialog.'),
            on_click=self._on_calendar_clicked)
        #--Description
        self._max_desc_len = bush.game.Esp.max_desc_length
        # Same note about max_length applies here too
        self._desc_area = TextArea(top, max_length=self._max_desc_len)
        self._desc_area.on_text_changed.subscribe(self._on_desc_typed)
        self._desc_area.on_focus_lost.subscribe(self._on_desc_finished)
        self._desc_label = Label(top, '')
        self._set_desc_label('')
        #--Bash tags
        ##: Come up with a better solution for this
        class _ExPureImageButton(WithMouseEvents, PureImageButton):
            bind_lclick_down = True
        self._add_tag_btn = _ExPureImageButton(self._bottom_low_panel,
            get_image('plus.16'),
            btn_tooltip=_('Add bash tags to this plugin.'),
            # the mouse never clicks it, we finish its left down - the keyboard
            on_click=self._popup_add_tags)
        self._add_tag_btn.on_mouse_left_down.subscribe(self._popup_add_tags)
        self._rem_tag_btn = PureImageButton(self._bottom_low_panel,
            get_image('minus.16'),
            btn_tooltip=_('Remove the selected tags from this plugin.'),
            on_click=self._remove_selected_tags)
        self.gTags = ListBox(self._bottom_low_panel, isSort=True,
                             isSingle=False, isExtended=True)
        self.gTags.on_context.subscribe(self._popup_misc_tags)
        #--Layout
        VLayout(spacing=4, item_expand=True, items=[
            HLayout(items=[Label(top, _('File:')), Stretch(), self._version]),
            self._fname_ctrl,
            self._author_label,
            self.gAuthor,
            Label(top, _(u'Modified:')),
            HLayout(item_expand=True, items=[
                (self.modified_txt, LayoutOptions(weight=1)),
                calendar_button,
            ]),
            self._desc_label,
            (self._desc_area, LayoutOptions(weight=1))
        ]).apply_to(top)
        VLayout(spacing=4, item_expand=True, items=[
            HLayout(item_expand=True, items=[
                (Label(self._bottom_low_panel, _(u'Bash Tags:')),
                 LayoutOptions(expand=False, v_align=CENTER)),
                Stretch(), self._add_tag_btn, self._rem_tag_btn,
            ]),
            (self.gTags, LayoutOptions(expand=True, weight=1))
        ]).apply_to(self._bottom_low_panel)
        # If the game has no tags, then there is no point in enabling the Bash
        # Tags field
        self._bottom_low_panel.enabled = bool(bush.game.allTags)

    def _resetDetails(self):
        super()._resetDetails()
        self.authorStr = u''
        self.modifiedStr = u''
        self.descriptionStr = u''
        self.versionStr = u'v0.00'

    def SetFile(self, fileName=_same_file):
        if super().SetFile(fileName):
            #--Remember values for edit checks
            self.authorStr = (mod_inf := self.file_info).header.author
            self.modifiedStr = format_date(mod_inf.ftime)
            self.descriptionStr = mod_inf.header.description
            self.versionStr = f'v{mod_inf.header.version:0.2f}'
            minf_tags = list(mod_inf.getBashTags())
        else:
            minf_tags = []
        #--Set fields
        self._fname_ctrl.text_content = self.fileStr
        self.gAuthor.text_content = self.authorStr
        self.modified_txt.text_content = self.modifiedStr
        self._desc_area.text_content = self.descriptionStr
        self._version.label_text = self.versionStr
        self.uilist.SetFileInfo(inf := self.file_info)
        self.gTags.lb_set_items(minf_tags)
        if inf and not inf.mod_auto_bash_tags:
            self.gTags.set_background_color(
                self.gAuthor.get_background_color())
        else: # panels show the WindowFrame's color, not the one they report
            self.gTags.set_background_color(Color.from_system('MENU'))

    def _set_author_label(self, new_author_str):
        """Helper method for setting the right count etc. in the Author
        label."""
        curr_author_len = len(bolt.encode(new_author_str)) # auto-encoding
        self._author_label.label_text = _(
            'Author - [%(curr_bytes)d/%(max_bytes)d bytes]:') % {
            'curr_bytes': curr_author_len, 'max_bytes': self._max_author_len}
        if curr_author_len > self._max_author_len:
            self._author_label.set_foreground_color(colors['default.warn'])
        else:
            self._author_label.reset_foreground_color()

    def _set_desc_label(self, new_desc_str):
        """Helper method for setting the right count etc. in the Description
        label."""
        curr_desc_len = len(bolt.encode(new_desc_str)) # auto-encoding
        self._desc_label.label_text = _(
            'Description - [%(curr_bytes)d/%(max_bytes)d bytes]:') % {
            'curr_bytes': curr_desc_len, 'max_bytes': self._max_desc_len}
        if curr_desc_len > self._max_desc_len:
            self._desc_label.set_foreground_color(colors['default.warn'])
        else:
            self._desc_label.reset_foreground_color()

    @_check_displayed
    def _on_text_typed(self, old_text, new_text):
        if not self.edited and old_text != new_text: self.SetEdited()

    def _on_author_typed(self, new_text):
        self._on_text_typed(self.authorStr, new_text)
        self._set_author_label(new_text)

    def _on_modified_typed(self, new_text):
        self._on_text_typed(self.modifiedStr, new_text)

    def _on_desc_typed(self, new_text):
        self._on_text_typed(self.descriptionStr, to_unix_newlines(new_text))
        # Use Windows newlines here since those are what we'll actually be
        # writing out
        self._set_desc_label(to_win_newlines(new_text))

    @_check_displayed
    def _on_author_finished(self):
        authorStr = self.gAuthor.text_content
        if authorStr != self.authorStr:
            self.authorStr = authorStr
            self.SetEdited()

    def _apply_modified_timestamp(self, fmt_timestamp):
        """Shared code for _on_modified_finished and _on_calendar_clicked."""
        self.modifiedStr = fmt_timestamp
        self.modified_txt.text_content = fmt_timestamp
        self.SetEdited()

    @_check_displayed
    def _on_modified_finished(self):
        modifiedStr = self.modified_txt.text_content
        if modifiedStr == self.modifiedStr: return
        try:
            newTimeTup = time.strptime(modifiedStr)
            time.mktime(newTimeTup)
        except ValueError:
            showError(self, _(
                'Invalid date "%(unrecognized_date)s", formatting is likely '
                'incorrect.') % {'unrecognized_date': modifiedStr})
            self.modified_txt.text_content = self.modifiedStr
            return
        self._apply_modified_timestamp(time.strftime('%c', newTimeTup))

    @_check_displayed
    def _on_desc_finished(self):
        new_desc = to_unix_newlines(self._desc_area.text_content)
        if new_desc != self.descriptionStr:
            self.descriptionStr = new_desc
            self.SetEdited()

    def _on_calendar_clicked(self):
        """Internal callback that handles showing the date and time dialog and
        processing its result."""
        if user_datetime := DateAndTimeDialog.display_dialog(self,
                warning_color=balt.colors['default.warn'],
                icon_bundle=balt.Resources.bashBlue):
            self._apply_modified_timestamp(user_datetime.strftime('%c'))

    _bsa_and_blocking_msg = _(
        'This plugin has an associated BSA (%(assoc_bsa_name)s) and an '
        'associated plugin-name-specific directory (e.g. %(pnd_example)s), '
        'which will become detached when the plugin is renamed.') + '\n\n' + _(
        'Note that the BSA may also contain a plugin-name-specific directory, '
        'which would remain detached even if the archive name were adjusted.')
    _bsa_msg = _(
        'This plugin has an associated BSA (%(assoc_bsa_name)s), which will '
        'become detached when the plugin is renamed.') + '\n\n' + _(
        'Note that the BSA may contain a plugin-name-specific directory '
        '(e.g. %(pnd_example)s), which would remain detached even '
        'if the archive file name were adjusted.')
    _blocking_msg = _(
        'This plugin has an associated plugin-name-specific directory (e.g. '
        '%(pnd_example)s), which will become detached when the plugin is '
        'renamed.')

    def testChanges(self): # used by the master list when editing is disabled
        mod_inf = self.file_info
        if not mod_inf or (mod_inf.named_as(self.fileStr) and
                           self.modifiedStr == format_date(mod_inf.ftime) and
                           self.authorStr == mod_inf.header.author and
                           self.descriptionStr == mod_inf.header.description):
            self.SetFile()

    def _extra_changes(self, **kwargs):
        mod_inf = self.file_info
        #--Change hedr/masters?
        if change_hdr := self.uilist.edited or (
                self.authorStr != mod_inf.header.author or
                self.descriptionStr != mod_inf.header.description):
            #--Backup
            mod_inf.makeBackup()
            mod_inf.header.author = self.authorStr.strip()
            mod_inf.header.description = self.descriptionStr.strip()
            old_mi_masters = mod_inf.header.masters
            mod_inf.header.masters = self.uilist.GetNewMasters()
            mod_inf.header.setChanged()
            mod_inf.writeHeader(old_mi_masters)
        #--Change date?
        if unlock_lo := (self.modifiedStr != format_date(mod_inf.ftime)):
            unlock_lo = bush.game.mtime_lo
            mod_inf.setmtime(time.mktime(time.strptime(self.modifiedStr)),
                             mark_redated=True) # refresh will add it to redraw
            if not change_hdr: # trigger the refresh for mtime change
                return {'refresh_in': RefrData({self.detail_fn}),
                        'unlock_lo': unlock_lo}
        return {**super()._extra_changes(has_ghosts=True),
                'unlock_lo': unlock_lo} if change_hdr else {}

    __bad_name_msg = _('File name %(bad_file_name)s cannot be encoded to '
        'Windows-1252. %(game_name)s may not be able to activate this '
        'plugin because of this. Do you want to rename the plugin anyway?')
    def _rename_detail_item(self, new_n):
        #--Warn on rename if file has BSA and/or dialog
        msg = self.file_info.ask_resources_ok(
            bsa_and_blocking_msg=self._bsa_and_blocking_msg,
            bsa_msg=self._bsa_msg, blocking_msg=self._blocking_msg)
        if msg and not askWarning(self, msg, title=_('Rename %('
                'target_file_name)s') % {'target_file_name': self.file_info}):
            return None
        #--Bad name?
        if bosh.modInfos.isBadFileName(new_n):
            msg = self.__bad_name_msg % {'bad_file_name': new_n,
                                         'game_name': bush.game.display_name}
            if not balt.askContinue(self, msg,
                                    'bash.rename.isBadFileName.continue'):
                return None
        ren_data = super()._rename_detail_item(new_n)
        if ren_data: ##: bash.mods.renames needs a spec
            settings['bash.mods.renames'].update(ren_data.renames)
        return ren_data

    #--Bash Tags
    @_check_displayed
    def _popup_add_tags(self, wrapped_evt=None, _lb_dex_and_flags=None):
        """Show bash tag selection menu - at the mouse or, when the button is
        clicked from the keyboard, at the button."""
        _mod_details = self
        mod_info: bosh.ModInfo = self.file_info
        app_tags = mod_info.getBashTags()
        class BashTagsPopup(MultiChoicePopup):
            def _update_tags(self, changed_tags, addtags):
                """Adds or removes the specified set of tags."""
                kws = {'add_tags' if addtags else 'remove_tags': changed_tags}
                mod_info.set_auto_tagged(False, **kws)
                _mod_details._refresh_tags()
            def on_item_checked(self, choice_name, choice_checked):
                self._update_tags({choice_name}, choice_checked)
            def on_mass_select(self, curr_choices, choices_checked):
                self._update_tags(set(curr_choices), choices_checked)
        bt_popup = BashTagsPopup(
            self, all_choices={t: t in app_tags for t in bush.game.allTags},
            help_text=_('Check a tag to add it to the plugin.'),
            aa_btn_tooltip=_(u'Add all shown tags to the plugin.'),
            ra_btn_tooltip=_(u'Remove all shown tags from the plugin.'))
        bt_popup.show_popup(self._add_tag_btn.to_absolute_position(
            wrapped_evt.evt_pos if wrapped_evt else (0, 0)))
        # Returning FINISH is important here because the OS handler will
        # otherwise take focus away from the popup, which causes it to close
        # immediately (since it's transient)
        return EventResult.FINISH

    @_check_displayed
    def _remove_selected_tags(self):
        """Callback to remove the selected bash tags from the current
        plugin."""
        if not (sel_tags := set(self.gTags.lb_get_selected_strings())):
            return
        # Remember where the first selected tag was so we can reselect
        first_tag_index = next(iter(self.gTags.lb_get_selections()))
        self.file_info.set_auto_tagged(False, remove_tags=sel_tags)
        self._refresh_tags()
        if new_tag_count := self.gTags.lb_get_items_count():
            # If we removed the end of the tags list, select the new last tag
            # Otherwise we removed in the middle, so starting from our
            # selection, everything will have shifted down by one, meaning
            # we can reselect at the same index to get the next item
            self.gTags.lb_select_index(min(new_tag_count - 1, first_tag_index))

    def _refresh_tags(self):
        self.panel_uilist.RefreshUI(RefrData({self.detail_fn}))

    @_check_displayed
    def _popup_misc_tags(self, _lb_selection_dex):
        """Show a menu for miscellaneous tags menu functionality."""
        #--Links closure
        mod_info: bosh.ModInfo = self.file_info
        mod_tags = mod_info.getBashTags()
        _mod_details = self
        # Toggle auto Bash tags
        class Tags_Automatic(CheckLink):
            _text = _(u'Automatic')
            _help = _(u'Use the tags from the description and '
                      u'masterlist/userlist.')
            def _check(self): return mod_info.mod_auto_bash_tags
            def Execute(self):
                """Toggle automatic bash tags on/off."""
                if mod_info.set_auto_tagged(not mod_info.mod_auto_bash_tags):
                    _mod_details._refresh_tags()
                else: _mod_details.SetFile()
        # Copy tags to various places
        bashTagsDesc = mod_info.getBashTagsDesc()
        class Tags_CopyTagList(AppendableLink, ItemLink):
            _text = _('Copy Tag List')
            _help = _('Copies a list of all bash tags for this game to the '
                      'clipboard.')
            def _append(self, window):
                return bass.inisettings['ShowDevTools']
            def Execute(self):
                ci_sorted_tags = sorted(bush.game.allTags, key=str.lower)
                copy_text_to_clipboard('\n'.join(ci_sorted_tags))
        class Tags_CopyToBashTags(EnabledLink):
            """Copy manually assigned bash tags into the Data/BashTags
            folder."""
            _text = _('Copy to BashTags')
            _help = _('Copies a diff between currently applied tags and '
                      'description/LOOT tags to %(bashtags_path)s.') % {
                'bashtags_path': mod_info.tags_path()}
            def _enable(self):
                if mod_info.mod_auto_bash_tags: return False
                # We need to grab both the ones from the description and from
                # LOOT, to calculate the diff with automatic tags
                added_tags, deleted_tags = read_loot_tags(mod_info)
                # Emulate the effects of applying the LOOT tags
                auto_tags = (bashTagsDesc | added_tags) - deleted_tags
                self._add_rem = mod_tags - auto_tags, auto_tags - mod_tags
                return read_dir_tags(mod_info) != self._add_rem
            def Execute(self):
                save_tags_to_dir(mod_info, self._add_rem)
        class Tags_CopyToDescription(EnabledLink):
            """Copy manually assigned bash tags into the mod description"""
            _text = _('Copy to Description')
            _help = _('Copies currently applied tags to the plugin '
                      'description.')
            def _enable(self):
                return (not mod_info.mod_auto_bash_tags
                        and mod_tags != bashTagsDesc)
            def Execute(self):
                if mod_info.setBashTagsDesc(mod_tags):
                    _mod_details._refresh_tags()
                else:
                    showError(Link.Frame, _(
                        'Description field including the Bash Tags must be at '
                        'most 511 characters. Edit the description to leave '
                        'enough room.'))
        class Tags_SelectAll(ItemLink):
            _text = _('Select All')
            _help = _('Selects all currently applied tags.')
            def Execute(self):
                self.window.lb_select_all()
        class Tags_DeselectAll(ItemLink):
            _text = _('Deselect All')
            _help = _('Deselects all currently applied tags.')
            def Execute(self):
                self.window.lb_select_none()
        tag_links = Links()
        tag_links.append_link(Tags_CopyTagList())
        tag_links.append_link(Tags_Automatic())
        tag_links.append_link(SeparatorLink())
        tag_links.append_link(Tags_CopyToBashTags())
        tag_links.append_link(Tags_CopyToDescription())
        tag_links.append_link(SeparatorLink())
        tag_links.append_link(Tags_SelectAll())
        tag_links.append_link(Tags_DeselectAll())
        tag_links.popup_menu(self.gTags, None)

#------------------------------------------------------------------------------
class INIDetailsPanel(_DetailsMixin, SashPanel):
    keyPrefix = u'bash.ini.details'

    @property
    def file_infos(self): return bosh.iniInfos

    def __init__(self, parent, ui_list_panel):
        super(INIDetailsPanel, self).__init__(parent, isVertical=True)
        self._ini_panel = ui_list_panel
        left, right = self.left, self.right
        #--Remove from list button
        self.removeButton = Button(right, _('Remove'), on_click=self._OnRemove)
        #--Edit button
        self.editButton = Button(right, _('Edit…'),
            on_click=lambda: self.current_ini_path.start())
        #--Ini file
        self.iniContents = TargetINILineCtrl(right._native_widget)
        self.lastDir = settings.get(u'bash.ini.lastDir', bass.dirs[u'mods'].s)
        #--Tweak file
        self.tweakContents = INITweakLineCtrl(left._native_widget, self.iniContents)
        self.iniContents.SetTweakLinesCtrl(self.tweakContents)
        self.tweakName = TextField(left, editable=False, no_border=True)
        self._enable_buttons()
        self._inis_combo_box = DropDown(right, value=self.ini_name,
                                        choices=self._ini_keys)
        #--Events
        self._inis_combo_box.on_combo_select.subscribe(self._on_select_drop_down)
        #--Layout
        VLayout(item_expand=True, spacing=4, items=[
            HLayout(spacing=4, items=[
                (self._inis_combo_box, LayoutOptions(expand=True, weight=1)),
                self.removeButton, self.editButton]),
            (self.iniContents, LayoutOptions(weight=1))
        ]).apply_to(right)
        VLayout(item_expand=True, items=[
            self.tweakName,
            (self.tweakContents, LayoutOptions(weight=1))
        ]).apply_to(left)

    # Read only wrappers around bass.settings[u'bash.ini.choices']
    @property
    def current_ini_path(self):
        """Return path of currently chosen ini."""
        return list(self.target_inis.values())[settings['bash.ini.choice']]

    @property
    def target_inis(self) -> OrderedDict[str, bolt.Path]:
        """Return settings['bash.ini.choices'], set in IniInfos.__init__."""
        return settings[u'bash.ini.choices']

    @property
    def _ini_keys(self): return list(settings[u'bash.ini.choices'])

    @property
    def ini_name(self): return self._ini_keys[settings[u'bash.ini.choice']]

    def SetFile(self, fileName=_same_file):
        fileName = super().SetFile(fileName)
        self.tweakContents.refresh_tweak_contents(fileName)
        self.tweakName.text_content = fileName.fn_body if fileName else u''

    def _enable_buttons(self):
        isGameIni = bosh.iniInfos.ini in bosh.gameInis
        self.removeButton.enabled = not isGameIni
        self.editButton.enabled = not isGameIni or self.current_ini_path.is_file()

    def _OnRemove(self):
        """Called when the 'Remove' button is pressed."""
        self.__remove(self.ini_name)
        self._combo_reset()
        self.ShowPanel(target_changed=True)
        self._ini_panel.uiList.RefreshUI()

    def _combo_reset(self): self._inis_combo_box.set_choices(self._ini_keys)

    def _clean_targets(self):
        for ini_fname, ini_path in list(self.target_inis.items()):
            if ini_path is not None and not ini_path.is_file():
                if not bosh.get_game_ini(ini_path):
                    self.__remove(ini_fname)
        self._combo_reset()

    def __remove(self, ini_str_name): # does NOT change sorting
        del self.target_inis[ini_str_name]
        settings[u'bash.ini.choice'] -= 1

    def set_choice(self, ini_str_name, reset_choices=True):
        if reset_choices: self._combo_reset()
        settings[u'bash.ini.choice'] = self._ini_keys.index(ini_str_name)

    def _on_select_drop_down(self, selection):
        """Called when the user selects a new target INI from the drop down."""
        full_path = self.target_inis[selection]
        if full_path is None:
            # 'Browse…'
            wildcard =  '|'.join([
                _('Supported files') + ' (*.ini,*.cfg,*.toml)'
                                       '|*.ini;*.cfg;*.toml',
                _('INI files') + ' (*.ini)|*.ini',
                _('Config files') + ' (*.cfg)|*.cfg',
                _('TOML files') + ' (*.toml)|*.toml',
            ])
            full_path = FileOpen.display_dialog(self, defaultDir=self.lastDir,
                                                wildcard=wildcard)
            if full_path: self.lastDir = full_path.shead
            ini_choice_ = settings[u'bash.ini.choice']
            if not full_path or ( # reselected the current target ini
                    full_path.stail in self.target_inis and ini_choice_ ==
                    self._ini_keys.index(full_path.stail)):
                self._inis_combo_box.set_selection(ini_choice_)
                return
        # new file or selected an existing one different from current choice
        self.set_choice(full_path.stail, bool(bosh.INIInfos.update_targets(
            {full_path.stail: full_path}))) # reset choices if ini was added
        self.ShowPanel(target_changed=True)
        self._ini_panel.uiList.RefreshUI()

    def check_new_target(self):
        """Checks if the target INI has been changed and, if so, updates
        bosh.iniInfos.ini to match. Returns whether or not the target INI has
        changed."""
        new_target = bosh.iniInfos.ini.abs_path != self.current_ini_path
        if new_target:
            bosh.iniInfos.ini = self.current_ini_path
        return new_target

    def ShowPanel(self, *, target_changed, clean_targets=False, **kwargs):
        if self._firstShow:
            super(INIDetailsPanel, self).ShowPanel(**kwargs)
        target_changed |= self.check_new_target()
        self._enable_buttons() # if a game ini was deleted will disable edit
        if clean_targets: self._clean_targets()
        # first refresh_ini_contents as refresh_tweak_contents needs its lines
        if target_changed or bosh.iniInfos.redraw_target: # a msg from your store
            bosh.iniInfos.redraw_target = False
            self.iniContents.refresh_ini_contents()
            Link.Frame.warn_game_ini()
        self._inis_combo_box.set_selection(settings[u'bash.ini.choice'])

    def ClosePanel(self, destroy=False):
        super(INIDetailsPanel, self).ClosePanel(destroy)
        settings[u'bash.ini.lastDir'] = self.lastDir

class INIPanel(BashTab):
    keyPrefix = u'bash.ini'
    _ui_list_type = INIList
    _details_panel_type = INIDetailsPanel

    def __init__(self, parent):
        self.listData = bosh.iniInfos
        super(INIPanel, self).__init__(parent)

    def RefreshUIColors(self):
        self.uiList.RefreshUI(focus_list=False)
        self.detailsPanel.ShowPanel(target_changed=True)

    _ini_same_item = object()
    def ShowPanel(self, refresh_infos=False, focus_list=True,
                  detail_item=_ini_same_item, booting=False, **kwargs):
        # Have to do this first, since IniInfos.refresh will otherwise use the
        # old INI and report no change, so we won't refresh the INI in the
        # details panel
        target_ch = self.detailsPanel.check_new_target()
        rdata = not booting and bosh.iniInfos.refresh( # we refreshed on init
            refresh_infos) ##:(701) set target_ini_settings
        super().ShowPanel(target_changed=target_ch, clean_targets=not booting)
        if rdata or target_ch: ##:(701) we need this to be more granular
            if detail_item is not self._ini_same_item:
                self.uiList.RefreshUI(focus_list=focus_list,
                                      detail_item=detail_item)
            else:
                self.uiList.RefreshUI(focus_list=focus_list)

    def sb_count_str(self):
        # use info_status - we may be called in ShowPanel before RefreshUI
        counts = Counter(ist for ini_info in self.listData.values() if
            (ist := ini_info.info_status()) >= 0) # negative = not applicable
        return _('Tweaks: %(status_num)d/%(total_status_num)d') % {
            'status_num': counts[20], 'total_status_num': sum(counts.values())}

#------------------------------------------------------------------------------
class ModPanel(BashTab):
    keyPrefix = u'bash.mods'
    _ui_list_type = ModList
    _details_panel_type = ModDetails

    def __init__(self,parent):
        self.listData = bosh.modInfos
        super(ModPanel, self).__init__(parent)

    def sb_count_str(self):
        all_mods = [bosh.modInfos[m] for m in load_order.cached_active_tuple()]
        return bush.game.plugin_flags.plugin_counts(bosh.modInfos, all_mods)

    def ClosePanel(self, destroy=False):
        load_order.persist_orders()
        super(ModPanel, self).ClosePanel(destroy)

#------------------------------------------------------------------------------
def _format_playtime():
    def _fmt(self, p):
        play_minutes = self.data_store[p].header.gameTicks // 60000
        return f'{play_minutes // 60}:{play_minutes % 60:02d}'
    return _fmt

class SaveList(UIList):
    #--Class Data
    column_links = Links() #--Column menu
    context_links = Links() #--Single item menu
    global_links = defaultdict(lambda: Links()) # Global menu
    _editLabels = _copy_paths = True
    _sort_keys = {**_common_sort_keys,
        'PlayTime': _ask_info('header.gameTicks'),
        'Player'  : _ask_info('header.pcName'),
        'Cell'    : _ask_info('header.pcLocation'),
        'Status'  : _ask_info('info_status', ()),
    }
    #--Labels
    labels = {**_common_labels,
        'PlayTime': _format_playtime(),
        'Player': _ask_info('header.pcName'),
        'Cell': _ask_info('header.pcLocation'),
    }

    # Events ------------------------------------------------------------------
    @balt.conversation
    def _handle_left_down(self, wrapped_evt, lb_dex_and_flags):
        """Disable save by changing its extension so it's not loaded by the
        game."""
        #--Pass Event onward
        sinf = self._get_info_clicked(lb_dex_and_flags, on_icon=True)
        if not sinf: return
        # Don't allow enabling backups, the game won't read them either way
        if (fn_item := sinf.fn_key).fn_ext == u'.bak':
            showError(self, _('You cannot enable save backups.'))
            return
        exts = sinf.sexts
        msg = _(u'Clicking on a save icon will disable/enable the save '
                u'by changing its extension to %(save_ext_on)s (enabled) or '
                u'%(save_ext_off)s (disabled).') % exts
        if not balt.askContinue(self, msg, u'bash.saves.askDisable.continue'):
            return
        newfn = FName(fn_item.fn_body + exts[['save_ext_on', 'save_ext_off'][
            sinf.is_save_enabled()]])
        self.try_rename([[sinf, newfn]], check_unique=True, with_backups=True)

    # Save profiles
    def set_local_save(self, **kwargs):
        if not INIList.ask_create_target_ini(bosh.oblivionIni, _(
                'Setting the save profile is done by editing the game ini.')):
            return
        self.data_store.refresh(True, **kwargs)
        balt.Link.Frame.set_bash_frame_title()

#------------------------------------------------------------------------------
class _SaveMasterList(MasterList):
    """Override to handle updating ESL masters."""
    _do_size_checks = False
    banned_columns = ()

    def _update_real_indices(self, new_file_info):
        (rdex := self._save_lo_real_index).clear() # it's a defaultdict!
        try: # Check if we have to worry about scale masters
            rdex.update({m: (i, f'{i:02X}') for i, m in
                         enumerate(new_file_info.header.masters_regular)})
            num_regular = len(rdex)
            # For ESL masters, we have to add an offset to the real index
            for pf, li in new_file_info.header.scale_masters.items():
                i = num_regular
                for i, m in enumerate(li, num_regular):
                    rdex[m] = i, pf.index_str(i, num_regular)
                num_regular = i
        except AttributeError: # no masters_regular/scale_masters attributes
            # For regular masters, simply store the LO index
            rdex.update({m: (i, f'{i:02X}') for i, m in
                         enumerate(new_file_info.masterNames)})

class SaveDetails(_ModsSavesDetails):
    """Savefile details panel."""
    keyPrefix = u'bash.saves.details' # used in sash/scroll position, sorting
    _master_list_type = _SaveMasterList
    # We'll hide the picture if the game does not have screenshots in its
    # saves, so demand a smaller minimum size for that too
    minimumSize = (_ModsSavesDetails.minimumSize
                   if bush.game.Ess.has_screenshots else 88)

    @property
    def file_infos(self): return bosh.saveInfos
    @property
    def allowDetailsEdit(self): return self.file_info.header.can_edit_header

    def __init__(self, parent, ui_list_panel):
        super().__init__(parent, ui_list_panel)
        top, bottom = self.left, self.right
        textWidth = 200
        #--Player Info
        self.playerInfo = Label(top, u' \n \n ')
        self._set_player_info_label()
        self.gCoSaves = Label(top, u'--\n--')
        #--Picture
        self.picture = Picture(top, textWidth, 192 * textWidth // 256,
            background=colors[u'screens.bkgd.image']) #--Native: 256x192
        self.picture.visible = bush.game.Ess.has_screenshots
        #--Save Info
        self.gInfo = TextArea(self._bottom_low_panel, max_length=2048)
        self.gInfo.on_text_changed.subscribe(self.OnInfoEdit)
        #--Layouts
        VLayout(item_expand=True, items=[
            self._fname_ctrl,
            HLayout(item_expand=True, items=[
                (self.playerInfo, LayoutOptions(weight=1)), self.gCoSaves
            ]),
            (self.picture, LayoutOptions(weight=1)),
        ]).apply_to(top)
        VLayout(items=[
            Label(self._bottom_low_panel, _(u'Save Notes:')),
            (self.gInfo, LayoutOptions(expand=True, weight=1))
        ]).apply_to(self._bottom_low_panel)

    def _resetDetails(self):
        super()._resetDetails()
        self.playerNameStr = u''
        self.curCellStr = u''
        self.playerLevel = 0
        self.gameDays = 0
        self.playMinutes = 0
        self.coSaves = u'--\n--'

    def SetFile(self, fileName=_same_file):
        if super().SetFile(fileName):
            #--Remember values for edit checks
            self.playerNameStr = (sinf := self.file_info).header.pcName
            self.curCellStr = sinf.header.pcLocation
            self.gameDays = sinf.header.gameDays
            self.playMinutes = sinf.header.gameTicks//60000
            self.playerLevel = sinf.header.pcLevel
            self.coSaves = sinf.get_cosave_tags()
            note_text = sinf.get_table_prop(u'info', u'')
        else:
            note_text = u''
        #--Set Fields
        self._fname_ctrl.text_content = self.fileStr
        self._set_player_info_label()
        self.gCoSaves.label_text = self.coSaves
        self.uilist.SetFileInfo(sinf := self.file_info)
        # Picture - lazily loaded since it takes up so much memory
        if sinf and bush.game.Ess.has_screenshots:
            if not sinf.header.image_loaded:
                sinf.header.read_save_header(load_image=True)
            new_save_screen = BmpFromStream(
                *sinf.header.image_parameters)
        else:
            new_save_screen = None # reset to default
        self.picture.set_bitmap(new_save_screen)
        #--Info Box
        self.gInfo.modified = False
        self.gInfo.text_content = note_text
        self._update_masters_warning()

    def _set_player_info_label(self):
        localized_info = _('Level %(player_level)d, Day %(save_day)d, '
                           'Play %(play_time)s') % {
            'player_level': self.playerLevel, 'save_day': int(self.gameDays),
            'play_time': f'{self.playMinutes // 60}:'
                         f'{self.playMinutes % 60:02d}'}
        self.playerInfo.label_text = (f'{self.playerNameStr}\n{localized_info}'
                                      f'\n{self.curCellStr}')

    def _update_masters_warning(self):
        """Show or hide the 'inaccurate masters' warning."""
        show_warning = self.uilist.is_inaccurate
        self._masters_label.label_text = (
            _(u'Masters (likely inaccurate, hover for more info):')
            if show_warning else _(u'Masters:'))
        self._masters_label.tooltip = (
            _('This save has ESL masters and cannot be displayed accurately '
              'without an up-to-date cosave. Please install the latest '
              'version of %(se_name)s and create a new save to see the true '
              'master order.') % {'se_name': bush.game.Se.se_abbrev}
            if show_warning else '')
        if show_warning:
            self._masters_label.set_foreground_color(colors[u'default.warn'])
        else:
            self._masters_label.reset_foreground_color()

    @_check_displayed
    def OnInfoEdit(self, new_text):
        """Info field was edited."""
        if self.gInfo.modified:
            self.file_info.set_table_prop('info', new_text)

    def testChanges(self): # used by the master list when editing is disabled
        if not self.file_info or self.file_info.named_as(self.fileStr):
            self.SetFile()

    def _extra_changes(self, **kwargs):
        saveinf = self.file_info
        #--Change masters?
        if self.uilist.edited:
            prevMTime = saveinf.ftime
            saveinf.makeBackup()
            prev_masters = saveinf.masterNames
            curr_masters = self.uilist.GetNewMasters()
            master_remaps = {m1: m2 for m1, m2
                             in zip(prev_masters, curr_masters) if m1 != m2}
            saveinf.write_masters(master_remaps)
            saveinf.setmtime(prevMTime)
            return super()._extra_changes()
        return {}

    def RefreshUIColors(self):
        self._update_masters_warning()
        self.picture.SetBackground(colors[u'screens.bkgd.image'])

#------------------------------------------------------------------------------
class SavePanel(BashTab):
    """Savegames tab."""
    keyPrefix = u'bash.saves'
    _status_str = _('Saves: %(status_num)d')
    _ui_list_type = SaveList
    _details_panel_type = SaveDetails

    def __init__(self,parent):
        if not bush.game.Ess.canReadBasic:
            raise BoltError(f'Wrye Bash cannot read save games for '
                            f'{bush.game.display_name}.')
        self.listData = bosh.saveInfos
        super(SavePanel, self).__init__(parent)

    def ClosePanel(self, destroy=False):
        bosh.saveInfos.profiles.save()
        super(SavePanel, self).ClosePanel(destroy)

#------------------------------------------------------------------------------
_localized_last = f"=={_('Last')}=="

class InstallersList(UIList):
    column_links = Links()
    context_links = Links()
    global_links = defaultdict(lambda: Links()) # Global menu
    _sunkenBorder = False
    _editLabels = _copy_paths = True
    _sort_keys = {'Package': None,
        'Order'   : _ask_info('order'),
        'Modified': _ask_info('ftime'),
        'Size'    : _ask_info('fsize'),
        'Files'   : _ask_info('num_of_files'),
    }
    _back_key_priority = UIList._back_key_priority | {
        k: j for j, k in enumerate(['installers.bkgd.skipped',
            'installers.bkgd.outOfOrder', 'installers.bkgd.dirty'], 1)}
    _text_key_priority = UIList._text_key_priority | {
        k: j for j, k in enumerate(['installers.text.invalid',
            'installers.text.marker', 'installers.text.complex'], 1)}
    #--Special sorters
    def _sortStructure(self, items, *, __lm=_ask_info('bain_type')):
        if settings[u'bash.installers.sortStructure']:
            items.sort(key=lambda x: __lm(self, x))
    def _sortActive(self, items, *, __lm=_ask_info('is_active')):
        if settings[u'bash.installers.sortActive']:
            items.sort(key=lambda x: not __lm(self, x))
    def _sortProjects(self, items, *, __lm=_ask_info('is_project')):
        if settings[u'bash.installers.sortProjects']:
            items.sort(key=lambda x: not __lm(self, x))
    _extra_sortings = [_sortStructure, _sortActive, _sortProjects]
    #--Labels
    labels = {
        # Special handling to allow ==Last== to be shown translated to the user
        'Package': lambda self, p: _localized_last if p == '==Last==' else p,
        'Order':    _ask_info('order', wrap=str),
        'Modified': _ask_info('ftime', wrap=format_date),
        'Size':     _ask_info('size_string', ()),
        'Files':    lambda self, p: self.data_store[p].number_string(
            self.data_store[p].num_of_files),##:_ask_info('num_of_files')(self, p)
    }
    #--DnD
    _dndList, _dndFiles, _dndColumns = True, True, [u'Order']
    #--GUI
    status_color = {-20: 'grey', -10: 'red', 0: 'white', 10: 'orange',
                    20: 'yellow', 30: 'green'}

    @fast_cached_property
    def icons(self):
        return ColorChecks(get_installer_color_checks())

    #--Item Info
    def _set_icon_text(self, inst, item_format, item_key, **kwargs):
        inst.format_item(self, item_format)
        # the image keys are passed as a tuple
        return super()._set_icon_text(inst, item_format, item_key, idata=self),

    def _check_rename_requirements(self):
        rename_type, rename_err = super()._check_rename_requirements()
        if rename_type is None:
            return rename_type, rename_err
        # Only allow renaming multiple packages if they have the same type
        for item in self.GetSelectedInfos():
            if type(item) != rename_type:
                return None, _("Wrye Bash can't rename mixed package types.")
        return rename_type, rename_err

    def _rename_args(self, evt_label, selected):
        # all selected have common type! enforced in OnBeginEditLabel
        ren_args = super()._rename_args(evt_label, selected)
        return *ren_args[:2], {'store_refr': defaultdict(RefrData)}

    #--Drag and Drop-----------------------------------------------------------
    def OnDropIndexes(self, indexes, newPos):
        # See if the column is reverse sorted first
        column = self.sort_column
        reverse = self.colReverse.get(column,False)
        if reverse:
            newPos = self.item_count - newPos - 1 - (indexes[-1] - indexes[0])
            if newPos < 0: newPos = 0
        # Move the given indexes to the new position
        self.data_store.moveArchives(self.GetSelected(), newPos, ref_norm=True)
        self.RefreshUI()

    def _extractOmods(self, omodnames, progress):
        """Called from onDropFiles duplicating __extractOmods with a bunch of
        subtle differences. FIXME(ut) this must go - we should let caller's ShowPanel do it"""
        failed = []
        completed = []
        progress.setFull(len(omodnames))
        try:
            for i, omod in enumerate(omodnames):
                om_name = omod.stail
                progress(i, om_name)
                outDir = bass.dirs[u'installers'].join(omod.body)
                if outDir.exists():
                    if askYes(progress.dialog, _(
                        "The project '%(omod_project)s' already exists. Do "
                        "you want to overwrite it with '%(omod_name)s'?") % {
                            'omod_project': omod.sbody, 'omod_name': om_name}):
                        env.shellDelete([outDir], parent=self,
                                        recycle=True)  # recycle
                    else: continue
                try:
                    bosh.omods.OmodFile(omod).extractToProject(
                        outDir, SubProgress(progress, i), askYes)
                    completed.append(omod)
                except (CancelError, SkipError):
                    # Omod extraction was cancelled, or user denied admin
                    # rights if needed
                    raise
                except:
                    deprint(f"Failed to extract '{om_name}'.\n\n",
                            traceback=True)
                    failed.append(om_name)
        except CancelError:
            skipped = set(omodnames) - set(completed)
            msg = u''
            for filepaths, m in (
                    [completed, _(u'The following OMODs were unpacked:')],
                    [skipped, _(u'The following OMODs were skipped:')]):
                if filepaths:
                    filepaths = [f' * {x.stail}' for x in filepaths]
                    msg += m + u'\n%s\n\n' % u'\n'.join(filepaths)
            if failed:
                msg += _(u'The following OMODs failed to extract:') + \
                       u'\n%s' % u'\n'.join(failed)
            showOk(self, msg, _('OMOD Extraction Canceled'))
        else:
            if failed: showWarning(self, _(
                'The following OMODs failed to extract. This could be '
                'a file IO error, or an unsupported OMOD format:') + '\n\n'
                    + '\n'.join(failed), _('OMOD Extraction Complete'))
        finally:
            progress(len(omodnames), _('Refreshing…'))

    def _askCopyOrMove(self, packages, converters):
        action = settings[u'bash.installers.onDropFiles.action']
        if action not in (u'COPY', u'MOVE'):
            msg = _('You have dragged the following files into Wrye '
                    'Bash:') + '\n\n * ' + '\n * '.join(
                f.stail for f in sorted(chain(packages, converters))) + '\n'
            msg += '\n' + _('What would you like to do with them?')
            action, remember = CopyOrMovePopup.display_dialog(self, msg,
                sizes_dict=settings, icon_bundle=balt.Resources.bashBlue)
            if action and remember:
                settings[u'bash.installers.onDropFiles.action'] = action
        return action

    def _overwrite_disallowed(self, target_file, is_package):
        """Checks if a package or converter is being overwritten by a 'drop
        files' action. If so, asks the user for confirmation. Returns True if
        there is no overwrite or the user has allowed the overwrite, False
        otherwise."""
        if target_file.exists():
            if is_package:
                overwrite_msg = _(
                    "A package with the name '%(target_fname)s' already "
                    "exists. Do you want to overwrite it?")
                overwrite_key = 'bash.installers.onDropFiles.overwrite_pkg'
                overwrite_title = _('Overwrite Package?')
            else:
                overwrite_msg = _(
                    "A BCF with the name '%(target_fname)s' already exists. "
                    "Do you want to overwrite it?")
                overwrite_key = 'bash.installers.onDropFiles.overwrite_conv'
                overwrite_title = _('Overwrite BCF?')
            return not balt.askContinue(self, overwrite_msg % {
                'target_fname': target_file.stail},
                f'{overwrite_key}.continue', title=overwrite_title)
        return False

    @balt.conversation
    def OnDropFiles(self, x: int, y: int, filenames: Iterable[str]):
        file_paths = [GPath(f) for f in filenames]
        dirs = {f for f in file_paths if f.is_dir()}
        omod_paths = [f for f in file_paths if
                      f not in dirs and f.cext in archives.omod_exts]
        converters = {c for c in file_paths if
                      bosh.converters.ConvertersData.validConverterName(
                          FName(f'{c}'))}
        packages = {p for p in file_paths if p not in converters and
                    (p in dirs or p.cext in archives.readExts)}
        if not (omod_paths or converters or packages): return
        if omod_paths:
            with balt.Progress(_('Extracting OMODs…'), abort=True) as prog:
                self._extractOmods(omod_paths, prog)
        if packages or converters:
            action = self._askCopyOrMove(packages, converters)
            if action in ('COPY', 'MOVE'):
                sources_dests: dict[bolt.Path, bolt.Path] = {}
                pkgs_dir = bass.dirs['installers']
                # Ask the user to confirm any overwrites for projects, for
                # archives (converters, archive installers) we can let
                # shellMove/Copy prompt for us
                for candidate_pkg in packages:
                    candidate_to = pkgs_dir.join(candidate_pkg.tail)
                    if candidate_pkg.is_dir() and self._overwrite_disallowed(
                        candidate_to, is_package=True):
                        continue
                    sources_dests[candidate_pkg] = candidate_to
                convs_dir = bass.dirs['converters']
                sources_dests |= {
                    candidate_conv: convs_dir.join(candidate_conv.tail)
                    for candidate_conv in converters
                }
                if not sources_dests:
                    return # All overwrites disallowed by user, abort
                with BusyCursor():
                    try:
                        shell_action = (env.shellMove if action == 'MOVE' else
                                        env.shellCopy)
                        shell_action(sources_dests, parent=self,
                            ask_confirm=askYes, allow_undo=True)
                    except (CancelError, SkipError):
                        pass
        self.panel.frameActivated = True
        self.panel.ShowPanel(focus_list=True)

    def dndAllow(self):
        if not self.sort_column in self._dndColumns:
            msg = _(u"Drag and drop in the Installer's list is only allowed "
                    u'when the list is sorted by install order')
            balt.askContinue(self, msg, 'bash.installers.dnd.column.continue',
                show_cancel=False)
            return super(InstallersList, self).dndAllow() # disallow
        return True

    def _handle_key_down(self, wrapped_evt):
        """Char event: Reorder."""
        kcode = wrapped_evt.key_code
        if wrapped_evt.is_cmd_down and kcode in balt.wxArrows:
            # Ctrl+Up/Ctrl+Down - move installer up/down install order
            if not (selected := self.GetSelected()):
                return
            orderKey = partial(self._sort_keys[u'Order'], self)
            moveMod = 1 if kcode in balt.wxArrowDown else -1 # move down or up
            sorted_ = sorted(selected, key=orderKey, reverse=(moveMod == 1))
            # get the index two positions after the last or before the first
            visibleIndex = self._get_uil_index(sorted_[0]) + moveMod * 2
            maxPos = max(x.order for x in self.data_store.values())
            for thisFile in sorted_:
                newPos = self.data_store[thisFile].order + moveMod
                if newPos < 0 or maxPos < newPos: break
                self.data_store.moveArchives([thisFile], newPos)
            self.data_store.refresh_n()
            self.RefreshUI()
            visibleIndex = sorted((visibleIndex, 0, maxPos))[1]
            self.EnsureVisibleIndex(visibleIndex)
        elif wrapped_evt.is_cmd_down and kcode == ord(u'V'):
            # Ctrl+V - drop files onto the Installers tab via clipboard
            read_files_from_clipboard_cb(
                lambda clip_file_paths: self.OnDropFiles(
                    0, 0, clip_file_paths))
        elif kcode in balt.wxReturn:
            # Enter - open selected installers
            self.OpenSelected()
        else:
            return super()._handle_key_down(wrapped_evt)
        # Otherwise we'd jump to a random plugin that starts with the key code
        return EventResult.FINISH

    def OnDClick(self, lb_dex_and_flags):
        """Handle double clicks on the Installers tab."""
        inst = self._get_info_clicked(lb_dex_and_flags)
        if not inst: return
        if inst.is_marker:
            # Double click on a marker - select all items below it in install
            # order, up to the next marker
            sorted_ = self._SortItems(col=u'Order', sortSpecial=False)
            new = []
            for nextItem in sorted_[inst.order + 1:]:
                if self.data_store[nextItem].is_marker:
                    break
                new.append(nextItem)
            if new:
                self.SelectItemsNoCallback(new)
                self.SelectItem((new[-1])) # show details for the last one
        else:
            # Double click on a package - open the package
            self.OpenSelected(selected=[inst.fn_key])

    def _handle_key_up(self, wrapped_evt):
        """Char events: Action depends on keys pressed"""
        if wrapped_evt.is_cmd_down and wrapped_evt.key_code == ord('N'):
            if wrapped_evt.is_shift_down:
                # Ctrl+Shift+N - Add a marker
                self.addMarker()
            else:
                # Ctrl+N - Create a new project
                CreateNewProject.display_dialog(self)
            return EventResult.FINISH
        else:
            return super()._handle_key_up(wrapped_evt)

    # Installer specific ------------------------------------------------------
    def addMarker(self):
        selected_installers = self.GetSelected()
        if selected_installers:
            sorted_inst = self.data_store.sorted_values(selected_installers)
            max_order = sorted_inst[-1].order + 1 #place it after last selected
        else:
            max_order = None
        new_marker = FName('====')
        try:
            index = self._get_uil_index(new_marker)
        except KeyError: # '====' not found in the internal dictionary
            mark_inst = self.data_store.new_info(
                new_marker, install_order=max_order, is_mark=True)
            mark_inst.status = -20 ##:(701) status handling hack needed for RUI
            self.RefreshUI() # need to redraw all items cause order changed
            index = self._get_uil_index(new_marker)
        if index != -1:
            self.SelectAndShowItem(new_marker, deselectOthers=True,
                                   focus=True)
            self.Rename([new_marker])

    def rescanInstallers(self, toRefresh, abort, update_from_data=True,
                         calculate_projects_crc=False, shallow=False):
        """Refresh installers, ignoring skipRefresh flag.

        Will also update InstallersData for the paths this installer would
        install, in case a refresh is requested because those files were
        modified/deleted (BAIN only scans Data/ once or boot). If 'shallow' is
        True (only the configurations of the installers changed) it will run
        refreshDataSizeCrc of the installers, otherwise a full _reset_cache."""
        toRefresh = self.data_store.sorted_values(
            self.data_store.ipackages(toRefresh))
        if not toRefresh: return
        try:
            with balt.Progress(_('Refreshing Packages…'),
                               abort=abort) as progress:
                progress.setFull(len(toRefresh))
                dest = set() # installer's destination paths rel to Data/
                root_dest = set()  # same, but relative to the game folder
                for index, installer in enumerate(toRefresh):
                    progress(index,
                             _('Refreshing Packages…') + f'\n{installer}')
                    if shallow:
                        op = installer.refreshDataSizeCrc
                    else:
                        op = partial(installer._reset_cache,
                            progress=SubProgress(progress, index, index + 1),
                            recalculate_project_crc=calculate_projects_crc)
                    dest.update(op())
                    root_dest.update(installer.ci_root_sizeCrc)
                self.data_store.hasChanged = True  # is it really needed ?
                if update_from_data:
                    progress(0, _('Refreshing from %(data_folder)s…') % {
                        'data_folder': bush.game.mods_dir_name}
                                + f'\n{" " * 60}')
                    self.data_store.update_data_SizeCrcDate(dest, progress)
                    if root_dest:
                        self.data_store.update_data_SizeCrcDate(
                            root_dest, progress, game_root=True)
        except CancelError:  # User canceled the refresh
            if not abort: raise # I guess CancelError is raised on aborting
        self.data_store.refresh_ns()
        self.RefreshUI()

#------------------------------------------------------------------------------
class InstallersDetails(_SashDetailsPanel):
    keyPrefix = u'bash.installers.details'
    defaultSashPos = - 32 # negative so it sets bottom panel's (comments) size
    minimumSize = 32 # so comments don't take too much space
    _sash_gravity = 1.0 # so comments keep their size on resizing
    _ui_settings = {**_SashDetailsPanel._ui_settings,
        '.checkListSplitterSashPos' : _UIsetting(lambda self: 0,
        lambda self: self.checkListSplitter.get_sash_pos(),
        lambda self, sashPos: self.checkListSplitter.set_sash_pos(sashPos))
    }

    @property
    def file_infos(self): return self.installersPanel.listData

    def __init__(self, parent, ui_list_panel):
        """Initialize."""
        self.gPackage = self.gSubList = self.gEspmList = self.gComments = None
        self.infoPages = []
        super().__init__(parent)
        self.installersPanel = ui_list_panel
        top, bottom = self.left, self.right
        commentsPanel = PanelWin(bottom)
        #--Package
        self.gPackage = TextArea(top, editable=False, no_border=True,
                                 auto_tooltip=True) # the name, if too long
        #--Info Tabs
        self.gNotebook, self.checkListSplitter = self.subSplitter.make_panes(
            first_pane=TabbedPanel(self.subSplitter, multiline=True),
            second_pane=Splitter(self.subSplitter, sash_gravity=0.5))
        self.gNotebook.set_min_size(100, 100)
        infoTitles = (
            (u'gGeneral', _(u'General')),
            (u'gMatched', _(u'Matched')),
            (u'gMissing', _(u'Missing')),
            (u'gMismatched', _(u'Mismatched')),
            (u'gConflicts', _(u'Conflicts')),
            (u'gUnderrides', _(u'Underridden')),
            (u'gDirty', _(u'Dirty')),
            (u'gSkipped', _(u'Skipped')),
            )
        for cmp_name, page_title in infoTitles:
            gPage = TextArea(self.gNotebook, editable=False, do_wrap=False)
            gPage.set_component_name(cmp_name)
            self.gNotebook.add_page(gPage, page_title)
            self.infoPages.append([gPage,False])
        self.gNotebook.select_page_at_index(settings['bash.installers.page'])
        self.gNotebook.on_nb_page_change.subscribe(self.OnShowInfoPage)
        self.sp_panel, espmsPanel = self.checkListSplitter.make_panes(
            vertically=True)
        #--Sub-Installers
        self.gSubList = CheckListBox(self.sp_panel, isExtended=True)
        self.gSubList.on_box_checked.subscribe(self._check_subitem)
        self.gSubList.on_context.subscribe(self._sub_selection_menu)
        # FOMOD/Sub-Packages radio buttons
        self.fomod_btn = RadioButton(self.sp_panel, 'FOMOD')
        self.fomod_btn.tooltip = _(u'Disable the regular BAIN sub-packages '
                                   u'and use the results of the last FOMOD '
                                   u'installer run instead.')
        self.sp_btn = RadioButton(self.sp_panel, _(u'Sub-Packages'))
        self.sp_btn.tooltip = _(u'Use the regular BAIN sub-packages.')
        for rb in (self.fomod_btn, self.sp_btn):
            rb.on_checked.subscribe(self._on_fomod_checked)
        self.sp_label = Label(self.sp_panel, _(u'Sub-Packages'))
        self._update_fomod_state()
        #--Espms
        # sorted list of the displayed installer espm names - esms sorted first
        self.espm_checklist_fns: list[FName] = []
        self.gEspmList = CheckListBox(espmsPanel, isExtended=True)
        self.gEspmList.on_box_checked.subscribe(self._on_check_plugin)
        self.gEspmList.on_mouse_left_dclick.subscribe(
            self._on_plugin_filter_dclick)
        self.gEspmList.on_context.subscribe(self._selection_menu)
        #--Comments
        self.gComments = TextArea(commentsPanel)
        #--Layout
        VLayout(items=[
            self.fomod_btn, self.sp_btn, self.sp_label,
            (self.gSubList, LayoutOptions(expand=True, weight=1)),
        ]).apply_to(self.sp_panel)
        VLayout(items=[
            Label(espmsPanel, _(u'Plugin Filter')),
            (self.gEspmList, LayoutOptions(expand=True, weight=1)),
        ]).apply_to(espmsPanel)
        VLayout(item_expand=True, items=[
            self.gPackage, (self.subSplitter, LayoutOptions(weight=1)),
        ]).apply_to(top)
        VLayout(items=[
            Label(commentsPanel, _(u'Comments')),
            (self.gComments, LayoutOptions(expand=True, weight=1)),
        ]).apply_to(commentsPanel)
        VLayout(item_expand=True, item_weight=1, items=[
            commentsPanel,
        ]).apply_to(bottom)

    def _get_sub_splitter(self):
        return Splitter(self.left, sash_gravity=0.5)

    def OnShowInfoPage(self, selected_index):
        """A specific info page has been selected."""
        gPage, initialized = self.infoPages[selected_index]
        if self.detail_fn and not initialized:
            self.RefreshInfoPage(selected_index, self.file_info)

    def ClosePanel(self, destroy=False):
        """Saves details if they need saving."""
        if not self._firstShow and destroy: # save subsplitters
            super(InstallersDetails, self).ClosePanel(destroy)
            settings[u'bash.installers.page'] = \
                self.gNotebook.get_selected_page_index()
        self._save_comments()

    def _save_comments(self):
        inst = self.file_info
        if inst and self.gComments.modified:
            inst.comments = self.gComments.text_content
            self.file_infos.hasChanged = True

    def SetFile(self, fileName=_same_file):
        """Refreshes detail view associated with data from item."""
        if self.detail_fn is not None:
            self._save_comments()
        fileName = super(InstallersDetails, self).SetFile(fileName)
        del self.espm_checklist_fns[:]
        if fileName:
            installer = self.file_info
            #--Name
            self.gPackage.text_content = fileName
            #--Info Pages
            currentIndex = self.gNotebook.get_selected_page_index()
            for index,(gPage,state) in enumerate(self.infoPages):
                self.infoPages[index][1] = False
                if index == currentIndex: self.RefreshInfoPage(index,installer)
                else: gPage.text_content = u''
            #--Sub-Packages
            self.gSubList.lb_clear()
            if len(installer.subNames) <= 2:
                self.gSubList.lb_clear()
            else:
                ##: TODO(ut) subNames/subActives should be a dict really no?
                sub_isactive = zip(installer.subNames, installer.subActives)
                next(sub_isactive) # pop empty sub-package, duh
                sub_isactive = {k: v for k, v in sub_isactive}
                self.gSubList.set_all_items_keep_pos(sub_isactive)
            self._update_fomod_state()
            #--Espms
            if not installer.espms:
                self.gEspmList.lb_clear()
            else:
                fns = self.espm_checklist_fns = sorted(installer.espms, key=lambda x: (
                    x.fn_ext != u'.esm', x)) # esms first then alphabetically
                espm_acti = {f'*{x}' if installer.isEspmRenamed(x) else x:
                                 x not in installer.espmNots for x in fns}
                self.gEspmList.set_all_items_keep_pos(espm_acti)
            #--Comments
            self.gComments.text_content = installer.comments

    def _resetDetails(self):
        super()._resetDetails()
        if self.gPackage:
            self.gPackage.text_content = ''
            for index, (gPage, state) in enumerate(self.infoPages):
                self.infoPages[index][1] = True
                gPage.text_content = ''
            self.gSubList.lb_clear()
            self.gEspmList.lb_clear()
            self.gComments.text_content = ''

    def RefreshInfoPage(self,index,installer):
        """Refreshes notebook page."""
        gPage,initialized = self.infoPages[index]
        if initialized: return
        else: self.infoPages[index][1] = True
        pageName = gPage.get_component_name()
        act_bsas = bosh.modInfos.get_bsa_lo() if bass.settings[
            'bash.installers.conflictsReport.showBSAConflicts'] else None
        def _dumpFiles(files, header=u''):
            if files:
                buff = []
                files = bolt.sortFiles(files)
                if header: buff.append(header)
                for file in files:
                    fn_file_dump = FName(str(file))
                    # Avoid running through _remaps over and over for
                    # non-plugins (can't use 'in modInfos' since the plugins
                    # may not be installed)
                    if bosh.modInfos.check_filename(fn_file_dump):
                        oldName = installer.getEspmName(fn_file_dump)
                        if oldName != fn_file_dump:
                            buff.append(f'{oldName} -> {fn_file_dump}')
                            continue
                    buff.append(fn_file_dump)
                return buff.append('') or '\n'.join(buff) # add a newline
            elif header:
                return header+u'\n'
            return ''
        if pageName == u'gGeneral':
            inf_ = ['== ' + _('Overview'), _('Type: %(package_type)s') % {
                'package_type': installer.type_string},
                    installer.structure_string(), installer.size_info_str()]
            # relative to the folder the package installs to
            configured = installer.to_install_root(
                installer.ci_dest_sizeCrc, installer.ci_root_sizeCrc)
            nConfigured = len(configured)
            nMissing = len(installer.missingFiles) + len(
                installer.root_missing_files)
            nMismatched = len(installer.mismatchedFiles) + len(
                installer.root_mismatched_files)
            ismark = installer.is_marker
            numstr = partial(installer.number_string, marker_string='N/A')
            inf_.extend([
                _('Modified: %(modified_date)s') % {
                    'modified_date': 'N/A' if ismark else
                    format_date(installer.ftime)},
                _('Data CRC: %(data_crc)s') % {
                    'data_crc': 'N/A' if ismark else f'{installer.crc:08X}'},
                _('Files: %(num_files)s') % {
                    'num_files': f'{numstr(installer.num_of_files)}'},
                _('Configured: %(files_and_size)s') % {
                    'files_and_size': 'N/A' if ismark else
                    f'{nConfigured:d} ({round_size(installer.unSize)})'},
                '  ' + _('Matched: %(num_files)s') % {
                    'num_files': numstr(nConfigured - nMissing - nMismatched)},
                '  ' + _('Missing: %(num_files)s') % {
                    'num_files': numstr(nMissing)},
                '  ' + _('Conflicts: %(num_files)s') % {
                    'num_files': numstr(nMismatched)},
                '', # One newline in between the main info and the file list
                _dumpFiles(configured, '== ' + _('Configured Files'))])
            gPage.text_content = u'\n'.join(inf_)
        elif pageName == u'gMatched':
            gPage.text_content = _dumpFiles(installer.to_install_root(
                installer.ci_dest_sizeCrc.keys() - installer.missingFiles -
                installer.mismatchedFiles, installer.ci_root_sizeCrc.keys() -
                installer.root_missing_files -
                installer.root_mismatched_files))
        elif pageName == u'gMissing':
            gPage.text_content = _dumpFiles(installer.to_install_root(
                installer.missingFiles, installer.root_missing_files))
        elif pageName == u'gMismatched':
            gPage.text_content = _dumpFiles(installer.to_install_root(
                installer.mismatchedFiles, installer.root_mismatched_files))
        elif pageName == u'gConflicts':
            gPage.text_content = installer.get_conflict_report(True, act_bsas)
        elif pageName == u'gUnderrides':
            gPage.text_content = installer.get_conflict_report(False, act_bsas)
        elif pageName == u'gDirty':
            gPage.text_content = _dumpFiles(installer.to_install_root(
                installer.dirty_sizeCrc, installer.dirty_root_sizeCrc))
        elif pageName == u'gSkipped':
            gPage.text_content = u'\n'.join((_dumpFiles(
                installer.skipExtFiles, u'== ' + _(u'Skipped (Extension)')),
                                             _dumpFiles(
                installer.skipDirFiles, u'== ' + _(u'Skipped (Dir)'))))

    #--Config
    def refreshCurrent(self,installer):
        """Refreshes current item while retaining scroll positions."""
        installer.refreshDataSizeCrc()
        installer.refreshStatus(self.file_infos)
        # Save scroll bar positions, because gList.RefreshUI will
        subScrollPos  = self.gSubList.lb_get_vertical_scroll_pos()
        espmScrollPos = self.gEspmList.lb_get_vertical_scroll_pos()
        subIndices = self.gSubList.lb_get_selections()
        self.installersPanel.uiList.RefreshUI(RefrData({self.detail_fn}),
                                              detail_item=self.detail_fn)
        for subIndex in subIndices:
            self.gSubList.lb_select_index(subIndex)
        # Reset the scroll bars back to their original position
        subScroll = subScrollPos - self.gSubList.lb_get_vertical_scroll_pos()
        self.gSubList.lb_scroll_lines(subScroll)
        espmScroll = espmScrollPos - self.gEspmList.lb_get_vertical_scroll_pos()
        self.gEspmList.lb_scroll_lines(espmScroll)

    def _check_subitem(self, lb_selection_dex):
        """Handle check/uncheck of item."""
        installer = self.file_info
        self.gSubList.lb_select_index(lb_selection_dex)
        for lb_selection_dex in range(self.gSubList.lb_get_items_count()):
            installer.subActives[lb_selection_dex+1] = self.gSubList.lb_is_checked_at_index(lb_selection_dex)
        if not get_shift_down():
            self.refreshCurrent(installer)

    def _selection_menu(self, lb_selection_dex):
        """Handle right click in espm list."""
        # Clear if we right click something entirely outside the selection
        if lb_selection_dex not in self.gEspmList.lb_get_selections():
            self.gEspmList.lb_select_none()
        self.gEspmList.lb_select_index(lb_selection_dex)
        #--Show/Destroy Menu
        InstallersPanel.espmMenu.popup_menu(self, lb_selection_dex)

    def _sub_selection_menu(self, lb_selection_dex):
        """Handle right click in sub-packages list."""
        # Clear if we right click something entirely outside the selection
        if lb_selection_dex not in self.gSubList.lb_get_selections():
            self.gSubList.lb_select_none()
        self.gSubList.lb_select_index(lb_selection_dex)
        #--Show/Destroy Menu
        InstallersPanel.subsMenu.popup_menu(self, lb_selection_dex)

    def _on_check_plugin(self, lb_selection_dex):
        """Handle check/uncheck of item."""
        espmNots = self.file_info.espmNots
        plugin_name = self.get_espm(lb_selection_dex)
        if self.gEspmList.lb_is_checked_at_index(lb_selection_dex):
            espmNots.discard(plugin_name)
        else:
            espmNots.add(plugin_name)
        self.gEspmList.lb_select_index(lb_selection_dex)    # so that (un)checking also selects (moves the highlight)
        if not get_shift_down():
            self.refreshCurrent(self.file_info)

    def get_espm(self, lb_selection_dex):
        plugin_name = self.gEspmList.lb_get_str_item_at_index(lb_selection_dex)
        if plugin_name[0] == u'*':
            plugin_name = plugin_name[1:]
        return FName(plugin_name)

    def _on_plugin_filter_dclick(self, selected_index):
        """Handles double-clicking on a plugin in the plugin filter."""
        if selected_index < 0: return
        selected_name = self.get_espm(selected_index)
        if selected_name not in bosh.modInfos: return
        balt.Link.Frame.notebook.jump_to('Mods', selected_name)

    def set_subpackage_checkmarks(self, checked):
        """Checks or unchecks all sub-package checkmarks and propagates that
        information to BAIN."""
        self.gSubList.set_all_checkmarks(checked=checked)
        for index in range(self.gSubList.lb_get_items_count()):
            # + 1 due to empty string included in subActives by BAIN
            self.file_info.subActives[index + 1] = checked

    # FOMOD Handling Implementation & API -------------------------------------
    def _update_fomod_state(self):
        """Shows or hides and enables or disables the FOMOD/Sub-Packages radio
        buttons as well as the Sub-Packages list based on whether or not the
        current installer has an active FOMOD config."""
        inst_info = self.file_info
        # Needs to be a bool for wx, otherwise it will assert
        has_fomod = bool(inst_info and inst_info.has_fomod_conf)
        self.fomod_btn.visible = has_fomod
        self.sp_btn.visible = has_fomod
        self.sp_label.visible = not has_fomod
        # Same deal as above. Note that we need to do these always, otherwise
        # the Sub-Packages list would stay disabled when switching installers
        fomod_checked = bool(has_fomod and inst_info.extras_dict.get(
            u'fomod_active', False))
        self.fomod_btn.is_checked = fomod_checked
        self.sp_btn.is_checked = not fomod_checked
        self.gSubList.enabled = not fomod_checked
        self.sp_panel.update_layout()

    def set_fomod_mode(self, fomod_enabled):
        """Programatically enables or disables FOMOD mode and updates the GUI
        as needed. Does not refresh, callers are responsible for that."""
        self.file_info.extras_dict[u'fomod_active'] = fomod_enabled
        # Uncheck all sub-packages, otherwise the FOMOD files will get combined
        # with the ones from the checked sub-packages. Store the active
        # sub-packages and restore them if we go back to regular sub-packages
        # mode again. This is a big fat HACK: it shouldn't be necessary to do
        # this - fix BAIN so it isn't.
        if fomod_enabled:
            self.file_info.extras_dict[
                u'fomod_prev_sub_actives'] = self.file_info.subActives[:]
            self.set_subpackage_checkmarks(checked=False)
        else:
            prev_sub_actives = self.file_info.extras_dict.get(
                u'fomod_prev_sub_actives', [])
            # Make sure we can actually apply the stored subActives - package
            # could have changed since we saved these
            if prev_sub_actives and len(prev_sub_actives) == len(
                    self.file_info.subActives):
                self.file_info.subActives = prev_sub_actives[:]
                # See set_subpackage_checkmarks for the off-by-one explanation
                for i, sa_checked in enumerate(prev_sub_actives[1:]):
                    if i >= self.gSubList.lb_get_items_count():
                        break # Otherwise breaks for 'simple' packages w/ FOMOD
                    self.gSubList.lb_check_at_index(i, sa_checked)
        self._update_fomod_state()

    def _on_fomod_checked(self, _checked): # Ignore, could be either one
        """Internal callback, called when one of the FOMOD/Sub-Packages radio
        buttons has been checked."""
        self.set_fomod_mode(self.fomod_btn.is_checked)
        self.refreshCurrent(self.file_info)

class InstallersPanel(BashTab):
    """Panel for InstallersTank."""
    espmMenu = Links()
    subsMenu = Links()
    keyPrefix = u'bash.installers'
    _ui_list_type = InstallersList
    _details_panel_type = InstallersDetails

    def __init__(self,parent):
        """Initialize."""
        BashFrame.iPanel = self
        self.listData = bosh.bain.Installer.instData = bosh.bain.InstallersData()
        super(InstallersPanel, self).__init__(parent)
        #--Refreshing
        self._data_dir_scanned = False
        self.refreshing = False
        self.frameActivated = False

    @balt.conversation
    def _first_run_set_enabled(self):
        if settings[u'bash.installers.isFirstRun']:
            settings[u'bash.installers.isFirstRun'] = False
            msg = _('Do you want to enable Installers?') + '\n\n\t' + _(
                'If you do, Wrye Bash will first need to initialize some '
                'data. This can take on the order of five minutes if there '
                'are many mods installed.') + '\n\n\t' + _(
                "If not, you can enable it at any time by right-clicking "
                "the column header menu and selecting 'Enabled'.")
            settings['bash.installers.enabled'] = askYes(
                self, msg, title=_('Enable Installers?'))

    @balt.conversation
    def ShowPanel(self, canCancel=True, fullRefresh=False, scan_data_dir=False,
                  focus_list=False, **kwargs):
        """Panel is shown. Update self.data."""
        self._first_run_set_enabled() # must run _before_ if below
        if not settings['bash.installers.enabled']:
            # nothing to refresh, but the status bar and menus are ours now
            Link.Frame.set_status_info(self.sb_count_str(), 2, show_panel=True)
            self.uiList.setup_global_menu()
            return
        if self.refreshing: return
        try:
            self.refreshing = True
            if settings.get('bash.installers.updatedCRCs', True): # only checked here
                settings['bash.installers.updatedCRCs'] = False
                self._data_dir_scanned = False
            what = {*(
                'DISC' if scan_data_dir or not self._data_dir_scanned else '')}
            if extract_omods := (self.frameActivated and self.__extractOmods):
                what.update('IC') # otherwise we are called directly
            if self.listData.refreshTracked(): # on first load this is no op
                what.update('ISC')
            fresh_load = not self.listData.dat_loaded
            if what:
                with balt.Progress(_('Refreshing Installers…'),
                                   abort=canCancel) as prog:
                    try:
                        refreshui = self.listData.irefresh('I' in what,
                           what=what, fullRefresh=fullRefresh,
                           extract_omods=extract_omods, progress=prog)
                        self.frameActivated = False
                    except CancelError: # the user canceled the refresh
                        refreshui = False
                    finally:
                        self._data_dir_scanned = True
                if refreshui or fresh_load:
                    self.uiList.RefreshUI(refreshui or None,
                                          focus_list=focus_list)
            super(InstallersPanel, self).ShowPanel()
        finally:
            self.refreshing = False

    def __extractOmods(self, omds):
        omod_projects = []
        with balt.Progress(_('Extracting OMODs…')) as progress:
            dirInstallersJoin = bass.dirs[u'installers'].join
            progress.setFull(max(len(omds), 1))
            omodMoves, omodRemoves = set(), set()
            for i, fn_omod in enumerate(omds):
                if fn_omod in omods.failedOmods: continue
                progress(i, fn_omod)
                pr_name = bosh.InstallerProject.unique_name(fn_omod.fn_body,
                                                            check_exists=True)
                outDir = dirInstallersJoin(pr_name)
                try:
                    omod_path = dirInstallersJoin(fn_omod)
                    bosh.omods.OmodFile(omod_path).extractToProject(
                        outDir, SubProgress(progress, i), askYes)
                    omodRemoves.add(omod_path)
                    omod_projects.append(pr_name)
                except (CancelError, SkipError):
                    omodMoves.add(omod_path)
                except:
                    deprint(f"Error extracting OMOD '{fn_omod}':", traceback=True)
                    # Ensure we don't infinitely refresh if moving the omod
                    # fails
                    bosh.omods.failedOmods.add(fn_omod)
                    omodMoves.add(omod_path)
            # Cleanup
            dialog_title = _(u'OMOD Extraction - Cleanup Error')
            # Delete extracted omods
            def _del(files): env.shellDelete(files, parent=self)
            try:
                _del(omodRemoves)
            except (CancelError, SkipError):
                while askYes(self, _(
                        'Wrye Bash needs Administrator Privileges to delete '
                        'OMODs that have already been extracted.') +
                        '\n\n' + _('Try again?'), dialog_title):
                    try:
                        omodRemoves = [x for x in omodRemoves if x.exists()]
                        _del(omodRemoves)
                    except (CancelError, SkipError):
                        continue
                    break
                else:
                    # User decided not to give permission.  Add omod to
                    # 'failedOmods' so we know not to try to extract them again
                    for omod_path in omodRemoves:
                        if omod_path.exists():
                            bosh.omods.failedOmods.add(FName(omod_path.stail))
            # Move bad omods
            def _move_omods(failed: Iterable[bolt.Path]):
                env.shellMove({omod: dirInstallersJoin(
                    'Bash', 'Failed OMODs', omod.tail) for omod in failed},
                    parent=self)
            try:
                env.shellMakeDirs([dirInstallersJoin('Bash', 'Failed OMODs')])
                _move_omods(omodMoves)
            except (CancelError, SkipError):
                while askYes(self, _(
                        'Wrye Bash needs Administrator Privileges to move '
                        'failed OMODs out of the Bash Installers directory.') +
                        '\n\n' + _('Try again?'), dialog_title):
                    try:
                        omodMoves = [x for x in omodMoves if x.exists()]
                        _move_omods(omodMoves)
                    except (CancelError, SkipError):
                        continue
        if omod_projects:
            deprint(f'Extending projects: {omod_projects}')
        return RefrIn.from_added(
                {k: {'is_proj': True} for k in omod_projects})

    def sb_count_str(self):
        active = sum(x.is_active for x in self.listData.values())
        return _('Packages: %(status_num)d/%(total_status_num)d') % {
            'status_num': active, 'total_status_num': len(self.listData)}

#------------------------------------------------------------------------------
class ScreensList(UIList):
    column_links = Links() #--Column menu
    context_links = Links() #--Single item menu
    global_links = defaultdict(lambda: Links()) # Global menu
    _editLabels = _copy_paths = True

    _sort_keys = _common_sort_keys
    #--Labels
    labels = _common_labels

    # Events ------------------------------------------------------------------
    def OnDClick(self, lb_dex_and_flags):
        """Double click - open selected screenshot."""
        hitItem = self._getItemClicked(lb_dex_and_flags)
        if hitItem:
            self.OpenSelected(selected=[hitItem])

    def _info_to_name(self, selected, *args):
        root, numStr, num, digits = args
        ren_args = []
        for sel_inf in selected:
            ren_args.append(
                (sel_inf, FName(root + numStr + sel_inf.fn_key.fn_ext)))
            numStr = numStr and str(num := num + 1).zfill(digits)
        return ren_args

    def _rename_args(self, evt_label, selected):
        root, numStr, st_ref = super()._rename_args(evt_label, selected)
        #--Rename each screenshot, keeping the old extension
        num = int(numStr or 0)
        digits = len(f'{(num + len(selected) - 1)}')
        numStr = numStr and numStr.zfill(digits)
        return root, numStr, num, digits, st_ref

    def _handle_key_down(self, wrapped_evt):
        # Enter: Open selected screens
        if wrapped_evt.key_code in balt.wxReturn:
            self.OpenSelected()
        else:
            return super()._handle_key_down(wrapped_evt)
        # Otherwise we'd jump to a random screenshot that starts with the key
        # code
        return EventResult.FINISH

#------------------------------------------------------------------------------
class ScreensDetails(_DetailsMixin, NotebookPanel):

    def __init__(self, parent, ui_list_panel):
        self.screenshot_control = None # For _resetDetails
        super().__init__(parent)
        self.screenshot_control = Picture(self, 256, 192,
            background=colors['screens.bkgd.image'])
        HLayout(item_expand=True, item_weight=1,
                items=[self.screenshot_control]).apply_to(self)

    @property
    def file_infos(self): return bosh.screen_infos

    def _resetDetails(self):
        super()._resetDetails()
        if self.screenshot_control:
            self.screenshot_control.set_bitmap(None)

    def SetFile(self, fileName=_same_file):
        """Set file to be viewed."""
        #--Reset?
        if not super().SetFile(fileName): return
        if self.file_info.cached_bitmap is None:
            self.file_info.cached_bitmap = self.screenshot_control.set_bitmap(
                self.file_info.abs_path)
        else:
            self.screenshot_control.set_bitmap(self.file_info.cached_bitmap)

    def RefreshUIColors(self):
        self.screenshot_control.SetBackground(colors[u'screens.bkgd.image'])

#------------------------------------------------------------------------------
class ScreensPanel(BashTab):
    """Screenshots tab."""
    keyPrefix = u'bash.screens'
    _status_str = _('Screenshots: %(status_num)d')
    _ui_list_type = ScreensList
    _details_panel_type = ScreensDetails

    def __init__(self,parent):
        """Initialize."""
        self.listData = bosh.screen_infos = bosh.ScreenInfos()
        super(ScreensPanel, self).__init__(parent)

    def ShowPanel(self, **kwargs):
        """Panel is shown. Update self.data."""
        if rdata := bosh.screen_infos.refresh(True):
            self.uiList.RefreshUI(rdata, focus_list=False)
        super(ScreensPanel, self).ShowPanel()

#------------------------------------------------------------------------------
class BSAList(UIList):
    column_links = Links() #--Column menu
    context_links = Links() #--Single item menu
    global_links = defaultdict(lambda: Links()) # Global menu
    _sort_keys = _common_sort_keys
    #--Labels
    labels = _common_labels

#------------------------------------------------------------------------------
class BSADetails(_EditableMixin, SashPanel):
    """BSAfile details panel."""

    @property
    def file_infos(self): return bosh.bsaInfos

    def __init__(self, parent, ui_list_panel):
        SashPanel.__init__(self, parent, isVertical=False)
        top, bottom = self.left, self.right
        _EditableMixin.__init__(self, bottom, ui_list_panel)
        #--BSA Info
        self.gInfo = TextArea(bottom)
        self.gInfo.on_text_changed.subscribe(self.OnInfoEdit)
        #--Layout
        VLayout(item_expand=True, items=[
            Label(top, _(u'File:')), self._fname_ctrl]).apply_to(top)
        VLayout(spacing=4, items=[
            (self.gInfo, LayoutOptions(expand=True)),
            HLayout(spacing=4, items=[self._save_btn, self._cancel_btn])
        ]).apply_to(bottom)

    def SetFile(self, fileName=_same_file):
        """Set file to be viewed."""
        if super().SetFile(fileName):
            self.gInfo.text_content = self.file_info.get_table_prop('info',
                _('Notes:') + ' ')
        else:
            self.gInfo.text_content = _('Notes:') + ' '
        #--Set Fields
        self._fname_ctrl.text_content = self.fileStr
        #--Info Box
        self.gInfo.modified = False

    def OnInfoEdit(self, new_text):
        """Info field was edited."""
        if self.file_info and self.gInfo.modified:
            self.file_info.set_table_prop('info', new_text)

#------------------------------------------------------------------------------
class BSAPanel(BashTab):
    """BSA info tab."""
    keyPrefix = u'bash.BSAs'
    _status_str = _('BSAs: %(status_num)d')
    _ui_list_type = BSAList
    _details_panel_type = BSADetails

    def __init__(self,parent):
        self.listData = bosh.bsaInfos
        super(BSAPanel, self).__init__(parent)

#--Information about the various Tabs -----------------------------------------
class TabInfo(Enum):
    """Define Bash Tabs order and default enabled state - member values are the
    tab key (in 'bash.tabs.order' bass.setting), the default enabled state and
    localized title, members order is the default tabs order."""
    INSTALLERS = 'Installers', True, _('Installers')
    MODS = 'Mods', True, _('Mods')
    SAVES = 'Saves', True, _('Saves')
    BSAS = 'BSAs', False, None
    INIS = 'INI Edits', True, _('INI Edits')
    SCREENSHOTS = 'Screenshots', True, _('Screenshots')

    def __init__(self, *args):
        self.order_key, self.default_enabled, self.tab_title = args
        self._panel = None
        match self.order_key:
            case 'Installers': cls = InstallersPanel
            case 'Mods': cls = ModPanel
            case 'Saves': cls = SavePanel
            case 'BSAs': cls = None # BSAPanel to enable the tab
            case 'INI Edits': cls = INIPanel
            case 'Screenshots': cls = ScreensPanel
            case _: cls = None
        self.panel_class = cls

    @property
    def tab_panel(self):
        return self._panel

    @tab_panel.setter
    def tab_panel(self, val):
        if self._panel is not None:
            raise BoltError('Tab panel already set')
        self._panel = val

    def __repr__(self):
        return self.name

_keyed_tabs = {e.order_key: e for e in TabInfo} # keys as in settings for order

#--Tabs menu ------------------------------------------------------------------
class _Tab_Link(AppendableLink, CheckLink, EnabledLink):
    """Handle hiding/unhiding tabs."""

    def __init__(self, _text, tabKey, *, canDisable=True):
        super().__init__(_text)
        self.tabKey = tabKey
        self.enabled = canDisable
        self._help = _('Show/Hide the %(tabtitle)s Tab.') % {
            'tabtitle': self._text}

    def _append(self, window): return bool(self._text)

    def _enable(self): return self.enabled

    def _check(self): return bass.settings[u'bash.tabs.order'][self.tabKey]

    def Execute(self):
        Link.Frame.notebook.show_hide(self.tabKey)
        bass.settings[u'bash.tabs.order'][self.tabKey] ^= True

# Bash Notebook ---------------------------------------------------------------
class BashNotebook(DnDNotebook):

    def __init__(self, parent):
        super().__init__(parent)
        #--Pages
        iInstallers = iMods = -1
        # default tabs order and default enabled state, keys as in tabInfo
        tabs_enabled_ordered = {e.order_key:e.default_enabled for e in TabInfo}
        newOrder = settings.get('bash.tabs.order', tabs_enabled_ordered)
        if not isinstance(newOrder, dict): # convert, on updating to 306 ##: still needed
            enabled = settings.get('bash.tabs',  # deprecated - never use
                                   tabs_enabled_ordered)
            newOrder = {x: enabled[x] for x in newOrder
            # needed if user updates to 306+ that drops 'bash.tabs', the latter
            # is unchanged from default and the new version also removes a tab
            if x in enabled}
        # append any new tabs - appends last
        newTabs = _keyed_tabs.keys() - newOrder.keys()
        for n in newTabs: newOrder[n] = tabs_enabled_ordered[n]
        # delete any removed tabs
        removed_tabs = newOrder.keys() - _keyed_tabs.keys()
        for d in removed_tabs: del newOrder[d]
        # Ensure the 'Mods' tab is always shown
        newOrder['Mods'] = True # would insert last
        settings[u'bash.tabs.order'] = newOrder
        dex = 0
        for page, enabled in newOrder.items():
            btab = _keyed_tabs[page]
            self._tab_menu.append_link(_Tab_Link(
                title := btab.tab_title, page, canDisable=page != 'Mods'))
            if not enabled or btab.panel_class is None:
                continue
            deprint(f"Constructing panel '{title}'")
            # Some page specific stuff
            if page == 'Installers': iInstallers = dex
            elif page == 'Mods': iMods = dex
            # Add the page
            try:
                item = btab.panel_class(self)
                self.add_page(item, title)
                btab.tab_panel = item
                deprint(f"Panel '{title}' constructed successfully")
                dex += 1
            except:
                if page == 'Mods':
                    deprint(f"Fatal error constructing panel '{title}'.")
                    raise
                deprint(f"Error constructing '{title}' panel.",
                        traceback=True)
                settings['bash.tabs.order'][page] = False
                # The panel that raised is left at our top left - destroy it
                nb = self._native_widget
                for w in [w for w in nb.GetChildren() if nb.FindPage(w) < 0]:
                    w.Destroy()
        #--Selection
        pageIndex = max(min(settings['bash.page'], dex - 1), 0)
        if settings[u'bash.installers.fastStart'] and pageIndex == iInstallers:
            pageIndex = iMods
        self.select_page_at_index(pageIndex)

    def show_hide(self, tab_key):
        widg = self._native_widget
        btab = _keyed_tabs[tab_key]
        page_count = widg.GetPageCount()
        if bass.settings['bash.tabs.order'][tab_key]:
            # It was enabled, disable it.
            pageTitle = {widg.GetPageText(i): i for i in range(page_count)}
            iDelete = pageTitle[btab.tab_title]
            btab.tab_panel.ClosePanel()  ##: note the panel remains in memory
            page = widg.GetPage(iDelete)
            was_selected = iDelete == widg.GetSelection()
            # Removing the selected page selects another one - wxGTK posts the
            # page change while the removed page is still in wx's list, so
            # currentPage would be the removed one (unless it was the last),
            # wxMSW posts it once the page is gone, wxOSX does not post it
            with self.on_nb_page_change.pause_subscription(self.OnShowPage):
                widg.RemovePage(iDelete)
                # wxMSW and wxGTK select the next page (the previous one if
                # the removed was the last), wxOSX the previous one (the next
                # one if it was the first) - if it's the 'Installers' tab,
                # change to the 'Mods' tab instead, not to refresh Installers
                if was_selected and (self.currentPage is
                                     TabInfo.INSTALLERS.tab_panel):
                    widg.SetSelection(widg.FindPage(
                        self._resolve(TabInfo.MODS.tab_panel)))
            page.Show(False)
            if was_selected: # show the page wx selected instead
                self.currentPage.ShowPanel()
        else:
            # It was disabled, enable it
            insertAt = 0
            for k, k_enabled in bass.settings['bash.tabs.order'].items():
                if k == tab_key: break
                insertAt += k_enabled
            if not (pan := btab.tab_panel):
                btab.tab_panel = pan = btab.panel_class(self)
            # we hid it above - wxGTK leaves out the tab of a hidden page and
            # won't select it, wxMSW and wxOSX hide the pages they insert
            pan.visible = True
            if insertAt > page_count:
                self.add_page(pan, btab.tab_title)
            else:
                widg.InsertPage(insertAt, self._resolve(pan), btab.tab_title)

    @property
    def currentPage(self):
        """Return the current tab panel."""
        tab_title = self._native_widget.GetPageText( # a simpler way?
            self.get_selected_page_index())
        return [t for t in TabInfo if t.tab_title == tab_title][0].tab_panel

    def jump_to(self, page_title, item):
        """Jumps to the specified item on the specified tab.

        Note: If you call this from inside an event handler, be sure to return
        EventResult.FINISH, otherwise a later OS handler may steal focus onto
        the now-invisible tab."""
        ind = 0
        for tab_key, is_enabled in settings['bash.tabs.order'].items():
            if tab_key == page_title:
                if not is_enabled: return
                break
            ind += is_enabled
        else: raise BoltError(f'Invalid tab key: {page_title}')
        self._native_widget.SetSelection(ind)
        _keyed_tabs[page_title].tab_panel.SelectUIListItem(item,
                                                           deselectOthers=True)

    def drag_tab(self, newPos):
        # Find the key
        removeTitle = self._native_widget.GetPageText(newPos)
        oldOrder = list(settings[u'bash.tabs.order'])
        for removeKey in oldOrder:
            if _keyed_tabs[removeKey].tab_title == removeTitle:
                break
        oldOrder.remove(removeKey)
        if newPos == 0: # Moved to the front
            newOrder = [removeKey, *oldOrder]
        elif newPos == self._native_widget.GetPageCount() - 1: # Moved to the end
            newOrder = [*oldOrder, removeKey]
        else: # Moved somewhere in the middle
            nextTabTitle = self._native_widget.GetPageText(newPos + 1)
            for nextTabKey in oldOrder:
                if _keyed_tabs[nextTabKey].tab_title == nextTabTitle:
                    break
            nextTabIndex = oldOrder.index(nextTabKey)
            newOrder = oldOrder[:nextTabIndex]+[removeKey]+oldOrder[nextTabIndex:]
        settings[u'bash.tabs.order'] = OrderedDict(
            (k, settings[u'bash.tabs.order'][k]) for k in newOrder)

    def OnShowPage(self, selected_index):
        """Call panel's ShowPanel() on the current panel."""
        self.currentPage.ShowPanel()

    def next_tab(self, forward):
        """Advance to next/previous tab."""
        self._native_widget.AdvanceSelection(forward)

#------------------------------------------------------------------------------
class BashFrame(WindowFrame):
    """Main application frame."""
    ##:ex basher globals - hunt their use down - replace with methods - see #63
    docBrowser = None
    plugin_checker = None
    # UILists - use sparingly for inter Panel communication - may be None if
    # the tab is not enabled
    all_uilists: dict[DataStore, UIList | None] = defaultdict(lambda: None)
    # Panels - use sparingly
    iPanel = None # BAIN panel
    # initial size/position
    _key_prefix = 'bash.frame'
    _def_size = (1024, 512)
    _size_hints = (512, 512)

    def __init__(self, parent=None):
        #--Singleton
        balt.Link.Frame = self
        #--Window
        super(BashFrame, self).__init__(parent, title=u'Wrye Bash',
                                        icon_bundle=Resources.bashRed,
                                        sizes_dict=bass.settings)
        #--Data - before any conversation ends, see balt.conversation
        self._data_stale = False # user was in another app since RefreshData
        # posted, as a Progress shown while handling an activation leaves no
        # window active in MSW - and run only once back in our frame, outside
        # our dialogs and Progress
        self.post_refresh = self._make_custom_event(lambda: self._data_stale
            and not balt.conversation_depth and self._native_widget.IsActive()
            and self.RefreshData())
        self.on_activate.subscribe(self._on_activation)
        self.on_app_activate.subscribe(self._on_app_activation)
        self.set_bash_frame_title()
        # Status Bar & Global Menu
        status_bar = self.statusBar = BashStatusBar(self)
        self._native_widget.SetStatusBar(self._resolve(status_bar))
        self.global_menu = None
        self.set_global_menu(GlobalMenu(self))
        #--Notebook panel
        # attributes used when ini panel is created (warn for missing game ini)
        self.oblivionIniCorrupted = u''
        self.oblivionIniMissing = self._oblivionIniMissing = False
        self.notebook = BashNotebook(self)

    @balt.conversation
    def warnTooManyModsBsas(self):
        limit_fixers = bush.game.Se.limit_fixer_plugins
        if not limit_fixers: return # Problem does not apply to this game
        if not bass.inisettings['WarnTooManyFiles']: return
        for lf in limit_fixers:
            lf_path = env.to_os_path(bass.dirs['mods'].join(
                bush.game.Se.plugin_dir, 'plugins', lf))
            if lf_path and lf_path.is_file():
                return # Limit-fixing xSE plugin installed
        infos_num = len(bosh.bsaInfos) + len(bosh.modInfos)
        if infos_num >= 325 and not settings['bash.mods.autoGhost']:
            message = _(
                'It appears that you have more than 325 plugins and BSAs '
                'in your %(data_folder)s folder and auto-ghosting is '
                'disabled. This may cause problems in %(game_name)s; see the '
                'auto-ghost section of the readme for more details and '
                'consider enabling auto-ghosting.') % {
                'data_folder': bush.game.mods_dir_name,
                'game_name': bush.game.display_name}
            if infos_num >= 400:
                message = _(
                    'It appears that you have more than 400 plugins and BSAs '
                    'in your %(data_folder)s folder and auto-ghosting is '
                    'disabled. This will cause problems in %(game_name)s; see '
                    'the auto-ghost section of the readme for more '
                    'details.') % {'data_folder': bush.game.mods_dir_name,
                                   'game_name': bush.game.display_name}
            showWarning(self, message, title=_('Too Many Plugins.'))

    def Restart(self, *args):
        """Restart Bash - edit bass.sys_argv with specified args then let
        bash.exit_cleanup() handle restart.

        :param args: tuple of lists of command line args - use the *long*
                     options, for instance --Language and not -L
        """
        for arg in args:
            bass.update_sys_argv(arg)
        #--Restarting, assume users don't want to be prompted again about UAC
        bass.update_sys_argv([u'--no-uac'])
        # restart
        bass.is_restarting = True
        self.exit_wb()

    def exit_wb(self):
        """Closes Wrye Bash as if the X in the upper right corner had been
        pressed. That means it includes saving settings etc."""
        ##: This breaks on py3 + wx4.2, use sys.exit + manual save for now
        #self.close_win(True)
        super().on_closing(destroy=False)
        self.SaveSettings(destroy=True)
        sys.exit(0)

    def set_bash_frame_title(self):
        """Set title. Set to default if no title supplied."""
        if bush.game.altName and settings[u'bash.useAltName']:
            if bass.is_standalone:
                title = _('%(wb_alt_name)s %(wb_version)s (Standalone)')
            else:
                title = '%(wb_alt_name)s %(wb_version)s'
        else:
            if bass.is_standalone:
                title = _('Wrye Bash %(wb_version)s (Standalone) for '
                          '%(game_name)s')
            else:
                title = _('Wrye Bash %(wb_version)s for %(game_name)s')
        title %= {'wb_alt_name': bush.game.altName,
                  'wb_version': bass.AppVersion,
                  'game_name': bush.game.display_name}
        title += ': '
        # chop off save prefix - +1 for the path separator
        maProfile = bosh.saveInfos.localSave[len(
            bush.game.Ini.save_prefix) + 1:]
        if maProfile:
            title += maProfile
        else:
            title += _('Default')
        if curr_ver := bosh.modInfos.voCurrent: title += f' [{curr_ver}]'
        self._native_widget.SetTitle(title)

    def set_status_info(self, infoTxt, field=1, show_panel=False):
        """Sets status bar info field."""
        self.statusBar.set_sb_text(infoTxt, field, show_panel=show_panel)

    # Events ------------------------------------------------------------------
    def _on_app_activation(self, app_active):
        """The user came back from another app - our own dialogs and Progress
        never activate the app, so they never refresh."""
        if app_active:
            self._data_stale = True
            self.post_refresh()

    def _on_activation(self, evt_active):
        """The user may come back to another window of ours first, a dialog
        say. Let the event skip, so wx restores the focus, which IsActive
        checks in MSW."""
        if evt_active: self.post_refresh()

    @balt.conversation
    def RefreshData(self, booting=False):
        """Refresh all data - posted on activation, called on boot."""
        self._data_stale = False
        #--UPDATES-----------------------------------------
        #--Config helpers
        bosh.lootDb.refreshBashTags()
        #--Check bsas, needed to detect string files in modInfos refresh...
        bosh.oblivionIni.get_ini_language(bush.game,
                                          cached=False)  # Reread INI language
        # refresh the backend - order matters, bsas must come first for strings
        # inis and screens call refresh in ShowPanel
        ##: maybe we need to refresh inis and *not* refresh saves but on ShowPanel?
        modinfs = bosh.modInfos
        ui_refresh = {store: rdata for store in (
            bosh.bsaInfos, modinfs, bosh.saveInfos) if (
                rdata := not booting and store.refresh(True))}
        #--Repopulate, focus will be set in ShowPanel
        self.all_uilists[modinfs].propagate_refresh(ui_refresh.get(modinfs),
            ui_refreshes=ui_refresh, focus_list=False, booting=booting)
        #--Show current notebook panel
        if self.iPanel: self.iPanel.frameActivated = True
        self.notebook.currentPage.ShowPanel(refresh_infos=not booting,
                                            booting=booting)
        #--WARNINGS----------------------------------------
        if booting:
            self.warnTooManyModsBsas()
            self._warn_imported_launchers() ##:(734:570)
        self._warn_reset_load_order()
        self.warn_game_ini()

    @balt.conversation
    def _warn_imported_launchers(self): ##:(734:570)
        """Tell the user about the tool paths and Apps folder shortcuts that
        InitStatusBar imported into the launcher settings."""
        from .links_init import imported_launchers
        if not imported_launchers: return
        msg = _('Wrye Bash no longer reads the tool options in %(bash_ini)s, '
                'nor the shortcuts in %(apps_dir)s. The ones below have been '
                'imported into its settings - from now on, manage them in the '
                'Status Bar page of the settings dialog. Absolute tool paths '
                'that do not exist were skipped, and shortcuts whose target '
                'is missing are hidden.') % {
            'bash_ini': 'bash.ini', 'apps_dir': bass.dirs['mopy'].join('Apps')}
        showWarning(self, '\n\n'.join([msg, '\n'.join(imported_launchers)]),
                    title=_('Launchers Imported'))
        imported_launchers.clear()

    def _warn_reset_load_order(self):
        if load_order.warn_locked and not bass.inisettings[
                'SkipResetTimeNotifications']:
            showWarning(self, _(
                'Load order has changed outside of Wrye Bash and has been '
                'reverted to the one saved in Wrye Bash. You can hit Ctrl + Z '
                'while the mods list has focus to undo this.'),
                title=_('Lock Load Order'))
            load_order.warn_locked = False

    def refresh_and_warn(self, ui_refreshes, booting, refr_saves):
        # ONLY use in propagate_refresh - RUI will be triggered for each key
        # if a RefreshUI is requested for ModList we should also refresh Saves
        if refr_saves and ui_refreshes.get(bosh.modInfos):
            to_redraw = set()
            for fn, save in bosh.saveInfos.items():
                old, new = save.master_st, save.info_status(recalc_st=True)[0]
                if old != new: # save master status changed, redraw
                    to_redraw.add(fn)
            if rdict := ui_refreshes.get(bosh.saveInfos):
                if rd_saves := rdict.get('rdata'):
                    rd_saves |= RefrData(to_redraw) # else leave it to None
            else:
                ui_refreshes[bosh.saveInfos] = {'rdata': RefrData(to_redraw),
                                                'focus_list': False}
        for ds, ref_args in ui_refreshes.items():
            if (uil := self.all_uilists[ds]) is not None:
                uil.RefreshUI(**ref_args)
        stores = [bosh.bsaInfos, bosh.modInfos, bosh.saveInfos]
        if booting: # trigger warnings on boot, ui_refresh is empty then
            ui_refreshes = stores
        else:
            ui_refreshes = [k for k in ui_refreshes if k in stores]
        multi_warns, lo_warns = [], []
        for ds in ui_refreshes:
            ds.warning_args(multi_warns, lo_warns)
        if multi_warns:
            mk = (mwd := MultiWarningDialog).make_highlight_entry
            mwd(self, highlight_items=starmap(mk, multi_warns)).show_modeless()
        if lo_warns:
            mk = (losd := LoadOrderSanitizedDialog).make_highlight_entry
            losd(self, highlight_items=starmap(mk, lo_warns)).show_modeless()

    _ini_missing = _('%(game_ini_file)s does not exist yet. %(game_name)s '
                     'will create this file on first run. INI tweaks will not '
                     'be usable until then.')
    @balt.conversation
    def warn_game_ini(self):
        #--Corrupt Oblivion.ini
        if self.oblivionIniCorrupted != bosh.oblivionIni.isCorrupted:
            self.oblivionIniCorrupted = isc = bosh.oblivionIni.isCorrupted
            if isc:
                if 'tweak_ini' in isc:
                    msg = _("Your %(tweak_ini)s should begin with a section "
                        "header (e.g. '[General]'), but it does not.")
                else:
                    msg = (_('The INI file %(ini_full_path)s seems to have '
                        'unencodable characters:') + '\n\n%(exc)s')
                msg = '\n'.join([msg, '', _('Please replace the INI with a '
                    'default copy and restart Wrye Bash.')]) % isc
                showWarning(self, msg, title=_('Corrupted Game INI'))
        elif self.oblivionIniMissing != self._oblivionIniMissing:
            self._oblivionIniMissing = self.oblivionIniMissing
            if self._oblivionIniMissing:
                showWarning(self, self._ini_missing % {
                    'game_ini_file': bosh.oblivionIni.abs_path,
                    'game_name': bush.game.display_name},
                    title=_('Missing Game INI'))

    def on_closing(self, destroy=True):
        """Handle Close event. Save application data."""
        try:
            # Save sizes here, in the finally clause position is not saved
            super(BashFrame, self).on_closing(destroy=False)
            self.on_app_activate.unsubscribe(self._on_app_activation)
            self.SaveSettings(destroy=True)
        except:
                deprint(u'An error occurred while trying to save settings:',
                        traceback=True)
        finally:
            self.native_destroy()

    def SaveSettings(self, destroy=False):
        """Save application data."""
        # Purge some memory
        bolt.GPathPurge()
        # Clean out unneeded settings
        self.CleanSettings()
        if Link.Frame.docBrowser: Link.Frame.docBrowser.DoSave()
        settings[u'bash.frameMax'] = self.is_maximized
        settings['bash.page'] = self.notebook.get_selected_page_index()
        # use TabInfo below, so we save settings of panels that the user closed
        for btab in TabInfo:
            if (pan := btab.tab_panel) is None: continue
            try:
                pan.ClosePanel(destroy)
            except:
                deprint(f'An error occurred while saving settings of '
                        f'the {btab.tab_title} panel:', traceback=True)
        settings.save()

    @staticmethod
    def CleanSettings():
        """Cleans junk from settings before closing."""
        #--Clean rename dictionary.
        modNames = {*bosh.modInfos.corrupted}
        modNames.update(bosh.modInfos)
        bash_mod_renames = bass.settings['bash.mods.renames']
        # Make a copy, we may alter it in the loop
        for old_mname, new_mname in list(bash_mod_renames.items()):
            if new_mname not in modNames:
                del bash_mod_renames[old_mname]
        # Clean backup directories of old .es*/.es*f files
        for tc_store in (bosh.modInfos, bosh.saveInfos):
            existing_roots = {p.fn_body for p in tc_store}
            to_clean_dir = tc_store.bash_dir.join('Backups')
            for bk_fn in top_level_files(to_clean_dir):
                filenames = {bk_fn, bk_fn.removesuffix('f')}
                if not any(map(tc_store.check_filename, filenames)):
                    # This file was almost certainly not created by us, better
                    # leave it untouched
                    continue
                if bk_fn.fn_body not in existing_roots:##:(292) removes cosaves?
                    to_clean_dir.join(bk_fn).remove()

    # Global Menu API
    def set_global_menu(self, new_global_menu):
        """Changes the global menu to the specified one."""
        self.global_menu = new_global_menu
        self.refresh_global_menu_visibility()

    def refresh_global_menu_visibility(self):
        """Hides or shows the global menu, depending on the setting the user
        chose."""
        # bash.global_menu == 2 -> Column Menu Only
        show_gm = bass.settings['bash.global_menu'] != 2
        self._native_widget.SetMenuBar(self._resolve(self.global_menu)
                                       if show_gm else None)

    def start_update_check(self):
        """Starts the background update check by creating a new thread and
        passing along a custom event sender that will call
        _on_update_check_done once it's done."""
        version_sender = self._make_custom_event(self._on_update_check_done)
        UCThread(version_sender).start()

    def _on_update_check_done(self, *, newer_version: LatestVersion | None):
        """Internal callback, called from the update checking thread via custom
        event once it has completed its work."""
        if (newer_version is not None and
                newer_version.wb_version > bass.get_version_tuple()):
            UpdateNotification.display_dialog(self, newer_version)

# Initialization --------------------------------------------------------------
def Init(bash_app):
    """Initialize the application data and create the BashFrame."""
    #--OnStartup SplashScreen and/or Progress
    # Progress gets hidden behind splash by default
    splash = get_image_dir().join('wryesplash.png')
    show_splash = bass.inisettings['EnableSplashScreen'] and splash.is_file()
    with CenteredSplash(splash.s, show_splash), balt.Progress(
            'Wrye Bash', _('Initializing') + ' ' * 10, elapsed=False) as prog:
        #--Init Data
        mod_infs = bosh.init_stores(prog)
        #--Patch check
        if bush.game.Esp.canBash and not mod_infs.bashed_patches and \
                bass.inisettings['EnsurePatchExists']:
            prog(0.68, _('Generating Blank Bashed Patch'))
            try: # this may blow and has blown on random coding errors ...
                mod_infs.generateNextBashedPatch(selected_mods=())
            except: # ... crashing Bash on boot, hence the catch-all here
                 deprint('Failed to create new bashed patch', traceback=True)
        prog(0.7, _('Initializing Version'))
        if settings['bash.version'] != bass.AppVersion:
            settings['bash.version'] = bass.AppVersion
            # rescan mergeability on version upgrade to detect new mergeable
            deprint('Version changed, rescanning mergeability')
            mod_infs.rescanMergeable(mod_infs)
            deprint('Done rescanning mergeability')
        #--MWFrame
        prog(0.8, _('Initializing Windows'))
        frame = BashFrame() # Link.Frame global set here
        prog(1.0, _('Done'))
    bash_app.SetTopWindow(frame._native_widget)
    frame.show_frame()
    frame.RefreshData(booting=True)
    frame.is_maximized = settings['bash.frameMax']
    # Bind the callback here as ShowPanel() is explicitly called in RefreshData
    frame.notebook.on_nb_page_change.subscribe(frame.notebook.OnShowPage)
    return frame

def InitSettings(): # this must run first !
    """Initializes settings dictionary for bosh and basher."""
    bosh.initSettings(askYes)
    global settings
    balt._settings = bass.settings
    settings = bass.settings
    settings.loadDefaults(settingDefaults)
    bass.settings['bash.mods.renames'] = forward_compat_path_to_fn(
        bass.settings['bash.mods.renames'], fn_value=True)
    # The colors dictionary only gets copied into settings if it is missing
    # entirely, copy new entries if needed
    for color_key, color_val in settingDefaults[u'bash.colors'].items():
        if color_key not in settings[u'bash.colors']:
            settings[u'bash.colors'][color_key] = color_val
    # Import/Export DLL permissions was broken and stored DLLs with a ':'
    # appended, simply drop those here (worst case some people will have to
    # re-confirm that they want to install a DLL). Note we have to do this here
    # because init_global_skips below bakes them into Installer._{bad,good}Dlls
    for key_suffix in (u'goodDlls', u'badDlls'):
        dict_key = u'bash.installers.' + key_suffix
        bass.settings[dict_key] = {k: v for k, v
                                   in bass.settings[dict_key].items()
                                   if not k.endswith(u':')}
    bosh.bain.Installer.init_global_skips(askYes) # must be after loadDefaults - grr #178
    bosh.bain.Installer.init_attributes_process()
    # Plugin encoding used to decode mod string fields
    bolt.pluginEncoding = bass.settings[u'bash.pluginEncoding']
    init_gui_patchers()

def dark_color(key, rgb):
    """The colour shown for key when rgb is saved - in dark mode a stock
    colour shows as its dark version, the saved settings keep it stock."""
    if key in dark_colors and is_dark_mode() and rgb == settingDefaults[
            'bash.colors'][key]:
        dark = dark_colors[key]
        return Color.from_system(dark).to_rgb_tuple() if isinstance(
            dark, str) else dark
    return rgb

def InitImages():
    """Initialize color and image collections."""
    ##:(734) backwards compat - remove on settings update
    _conv_dict = {
        b'BLACK': (0,   0,   0),
        b'BLUE':  (0,   0,   255),
        b'NAVY':  (35,  35,  142),
        b'GREY':  (128, 128, 128),
        b'WHITE': (255, 255, 255),
    }
    # Setup the colors dictionary
    for color_key, color_val in settings[u'bash.colors'].items():
        # Convert any colors that were stored as bytestrings into tuples
        if isinstance(color_val, str):
            color_val = str_to_sig(color_val)
        if isinstance(color_val, bytes):
            color_val = _conv_dict[color_val]
            settings[u'bash.colors'][color_key] = color_val
        colors[color_key] = Color(*dark_color(color_key, color_val))
    #--Images
    init_image_resources(bass.dirs['images'])

##: This hides a circular dependency (__init__ -> links_init -> __init__)
from .links_init import InitLinks
