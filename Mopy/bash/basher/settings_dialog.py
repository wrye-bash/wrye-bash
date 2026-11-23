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
import json
import os
import pathlib
import webbrowser
from collections import defaultdict

from . import TabInfo, dark_color, saved_color
from .constants import colorInfo, settingDefaults
from .dialogs import UpdateNotification
from .. import balt, barb, bass, bolt, bosh, bush, exception
from ..balt import BashStatusBar, Link, Resources, colors
from ..bolt import deprint, dict_sort, readme_url, reverse_dict
from ..env import is_uac, join_launcher_args, shellDelete, shellMove, \
    split_launcher_args
from ..gui import ApplyButton, ATreeMixin, BusyCursor, Button, CancelButton, \
    CheckBox, CheckListBox, ClickableImage, Color, ColorPicker, DialogWindow, \
    DirOpen, DoubleListBox, DropDown, FileOpen, FileSave, HBoxedLayout, \
    HLayout, HorizontalLine, Label, LayoutOptions, ListBox, OkButton, \
    OpenButton, PanelWin, RevertButton, SaveAsButton, SaveButton, \
    ScrollableWindow, Spacer, Stretch, TextArea, TextField, TreePanel, \
    VBoxedLayout, VLayout, WrappingLabel, CENTER, VerticalLine, Spinner, \
    showOk, askYes, askText, showError, askWarning, showInfo, ImageButton, \
    get_image, HyperlinkLabel, FilePicker, ImageListBox, DirPicker, GridLayout
from ..update_checker import UpdateChecker, can_check_updates
from ..wbtemp import default_global_temp_dir

class SettingsDialog(DialogWindow):
    """A dialog for configuring settings, split into multiple pages."""
    title = _(u'Settings')
    _def_size = (700, 450)
    _min_size = (500, 300)

    def __init__(self, initial_page=u''):
        """Creates a new settings dialog with the specified initial page.

        :param initial_page: If set to a truthy string, will switch to that
                             page before showing the dialog to the user."""
        super(SettingsDialog, self).__init__(Link.Frame,
            icon_bundle=Resources.bashBlue, sizes_dict=bass.settings)
        # Used to keep track of the pages that have changed settings
        self._changed_state = {}
        # Used to keep track of a potential scheduled restart of Wrye Bash in
        # order to apply certain settings
        self._requesting_restart = set()
        self._restart_params = []
        # GUI/Layout Definition
        self._tab_tree = TreePanel(self, _settings_pages, _page_descriptions)
        for leaf_page in self._tab_tree.get_leaf_pages():
            self._changed_state[leaf_page] = False
            leaf_page._mark_changed = self._exec_mark_changed
            leaf_page._request_restart = self._exec_request_restart
        ##: Unused right now, will come in handy once we move all tab-specific
        # settings into this dialog as well
        if initial_page:
            self._tab_tree.select_page(initial_page)
##: Not yet ready, will need much more refactoring (#178). We'd need a way to
# have each page and each setting as an object, so that we can pass the search
# term along to each page. Plus TreeCtrl refactoring is needed to easily hide
# non-matching items, etc. Making this work is a very long-term goal.
#        self._search_bar = SearchBar(self)
#        self._search_bar.on_text_changed.subscribe(self._handle_search)
        help_btn = ClickableImage(self, get_image('help.24'), btn_tooltip=_(
            'View the readme section for the currently active settings page.'),
            on_click=self._open_readme)
        ok_btn = OkButton(self, on_click=self._send_apply)
        self._apply_btn = ApplyButton(self, on_click=self._send_apply)
        self._apply_btn.enabled = False
        VLayout(border=4, spacing=4, item_expand=True, items=[
#            self._search_bar,
            (self._tab_tree, LayoutOptions(weight=1)),
            HorizontalLine(self),
            HLayout(spacing=5, items=[
                help_btn, Stretch(), ok_btn, CancelButton(self),
                self._apply_btn,
            ]),
        ]).apply_to(self)

    def _exec_mark_changed(self, requesting_page, is_changed):
        """Marks or unmarks the requesting page as changed, and enables or
        disables the Apply button accordingly."""
        self._changed_state[requesting_page] = is_changed
        self._apply_btn.enabled = any(self._changed_state.values())

    def _exec_request_restart(self, requesting_setting, restart_params=()):
        """Schedules a restart request from the specified setting."""
        self._requesting_restart.add(requesting_setting)
        self._restart_params.extend(restart_params)

    def _open_readme(self):
        """Handles a click on the help button by opening the readme."""
        ##: skip_local because webbrowser.open eats anchors on Windows
        advanced_radme = readme_url(mopy=bass.dirs[u'mopy'], advanced=True,
                                    skip_local=True)
        help_anchor = _page_anchors[self._tab_tree.get_selected_page_path()]
        webbrowser.open(f'{advanced_radme}#{help_anchor}')

    def _send_apply(self):
        """Propagates an Apply button click to all child pages."""
        for leaf_page in self._tab_tree.get_leaf_pages():
            leaf_page.on_apply()
        if self._requesting_restart:
            # A restart has been requested, ask the user whether to do it now
            m = [_('The following settings require Wrye Bash to be restarted '
                   'before they take effect:'), '\n'.join(f' - {r}' for r in
                        sorted(self._requesting_restart)),
                 _('Do you want to restart now?')]
            if askYes(self, '\n\n'.join(m), title=_('Restart Wrye Bash')):
                Link.Frame.Restart(*self._restart_params)
            else:
                # User denied the restart, don't bother them again
                self._requesting_restart.clear()
                del self._restart_params[:]

class _ASettingsPage(ATreeMixin):
    """Abstract class for all settings pages."""
    # A set of all setting IDs in this page. This is optional, see
    # _mark_setting_changed below
    # PY3: Consider an enum here for stricter typing + no chance of typos
    _setting_ids = set()

    def __init__(self, parent, page_desc):
        super().__init__(parent)
        self._page_desc_label = WrappingLabel(self, page_desc)
        # Callback to a method that takes the settings page and a boolean,
        # marking the settings in the specified page as changed or not. Used
        # to automatically enable or disable the Apply button.
        self._mark_changed = None
        # Callback to a method that will ask the user to restart Wrye Bash
        # after the settings from all tabs have been applied. It takes two
        # parameters, a user-readable name for the setting that requires the
        # restart and a list of options to pass to the newly started process.
        # Note that the user can deny the restart, so you can't rely on the
        # next start definitely having these parameters passed to it
        ##: The restart parameters here are a smell, see usage in LanguagePage
        self._request_restart = None
        # Used to keep track of each setting's 'changed' state
        self._setting_states = dict.fromkeys(self._setting_ids, False)

    def _is_changed(self, setting_id):
        """Checks if the setting with the specified ID has been changed. See
        _mark_setting_changed below."""
        if setting_id not in self._setting_ids:
            raise SyntaxError(f"Setting ID ({setting_id}) missing from "
                              f"_setting_ids for page '{self!r}'")
        return self._setting_states[setting_id]

    def _mark_setting_changed(self, setting_id, is_changed):
        """Marks the setting with the specified ID as changed or unchanged.

        This method is intended to provide a convenient way to manage a page
        with several independent settings. It's just a wrapper around
        _mark_changed, you do not have to use it.

        If you do want to use it, _setting_ids needs to be populated with all
        setting IDs that you're going to pass to this method, or else a
        SyntaxError will be raised."""
        if setting_id not in self._setting_ids:
            raise SyntaxError(u'Setting ID (%s) missing from _setting_ids for '
                              u"page '%r'" % (setting_id, self))
        self._setting_states[setting_id] = is_changed
        self._mark_changed(self, any(self._setting_states.values()))

    def on_apply(self):
        """Called when the OK or Apply button on the settings dialog is
        clicked. Should apply whatever changes have been made on this page."""
        for setting_key in self._setting_states:
            self._setting_states[setting_key] = False
        self._mark_changed(self, False)

    def _rename_op(self, chosen_file, parent_dir, msg_title, msg):
        new_fstr = askText(self, msg, title=msg_title, default_txt=chosen_file)
        if not new_fstr or new_fstr == chosen_file:
            return False # user canceled or entered identical name
        new_fpath = parent_dir.join(new_fstr)
        old_fpath = parent_dir.join(chosen_file)
        if new_fpath.is_file():
            fstr = _('The chosen filename (%(chosen_filename)s) already '
                     'exists. Do you want to replace the file?') % {
                'chosen_filename': new_fstr}
            if not askYes(self, fstr, title=_('Name Conflict')):
                return False # don't want to replace it, so cancel
        try:
            shellMove({old_fpath: new_fpath}, parent=self)
            return True
        except (exception.CancelError, exception.SkipError):
            return False # user canceled

class _AScrollablePage(_ASettingsPage, ScrollableWindow): pass
class _AFixedPage(_ASettingsPage, PanelWin): pass

# Colors ----------------------------------------------------------------------
def _default_color(col_key):
    """The default colour of col_key - in dark mode, its dark version."""
    return Color(*dark_color(col_key, settingDefaults['bash.colors'][col_key]))

class ColorsPage(_AFixedPage): ##: _AScrollablePage breaks the color picker??
    """Color configuration page."""
    _keys_to_tabs = {
        'mods': _('[Mods] %(color_description)s'),
        'screens': _('[Saves, Screenshots] %(color_description)s'),
        'installers': _('[Installers] %(color_description)s'),
        'ini': _('[INI Edits] %(color_description)s'),
        'tweak': _('[INI Edits] %(color_description)s'),
        'default': _('[All] %(color_description)s'),
    }

    def __init__(self, parent, page_desc):
        super(ColorsPage, self).__init__(parent, page_desc)
        self.changes = {}
        #--DropDown
        def _display_text(k):
            return self._keys_to_tabs[k.split('.')[0]] % {
                'color_description': colorInfo[k][0]}
        # Note the 'in colorInfo' to filter out colors that this game doesn't
        # actually use
        self._txt_key = {_display_text(x): x for x in colors if x in colorInfo}
        colored = sorted(self._txt_key, key=str.lower)
        combo_text = colored[0]
        choiceKey = self._txt_key[combo_text]
        self.comboBox = DropDown(self, value=combo_text, choices=colored)
        self.comboBox.on_combo_select.subscribe(lambda _sel: self.OnComboBox())
        #--Color Picker
        self.picker = ColorPicker(self, colors[choiceKey])
        #--Description
        help_ = colorInfo[choiceKey][1]
        self.textCtrl = TextArea(self, init_text=help_, editable=False)
        #--Buttons
        self.default = Button(self, _('Reset Color'), on_click=self.OnDefault)
        self.defaultAll = RevertButton(self, _('Reset All Colors'),
                                       on_click=self.OnDefaultAll)
        self.export_config = SaveAsButton(self, _('Export Colors…'),
                                          on_click=self.OnExport)
        self.importConfig = OpenButton(self, _('Import Colors…'),
                                       on_click=self.OnImport)
        #--Events
        self.picker.on_color_picker_evt.subscribe(self.OnColorPicker)
        #--Layout
        VLayout(border=6, spacing=4, item_expand=True, items=[
            self._page_desc_label,
            HorizontalLine(self),
            HLayout(items=[
                (self.comboBox, LayoutOptions(expand=True, weight=1)),
                self.picker]),
            (self.textCtrl, LayoutOptions(weight=1)),
            HLayout(spacing=5, item_expand=True, items=[
                Stretch(), self.default, self.defaultAll, self.export_config,
                self.importConfig,
            ]),
        ]).apply_to(self)
        self.comboBox.set_focus()
        self.UpdateUIButtons()

    def GetColorKey(self):
        """Return balt.colors dict key for current combobox selection."""
        return self._txt_key[self.comboBox.get_value()]

    @staticmethod
    def UpdateUIColors():
        """Update the Bash Frame with the new colors"""
        with BusyCursor():
            for btab in TabInfo:
                if (pan := btab.tab_panel) is not None:
                    pan.RefreshUIColors()

    def UpdateUIButtons(self):
        # Apply All and Default All
        for col_key, changed_color in list(self.changes.items()):
            if changed_color == colors[col_key]:
                del self.changes[col_key]
        anyChanged = bool(self.changes)
        allDefault = True
        for col_key, col_value in colors.items():
            if col_key in self.changes:
                color = self.changes[col_key]
            else:
                color = col_value
            default = color == _default_color(col_key)
            if not default:
                allDefault = False
                break
        # Apply and Default
        col_key = self.GetColorKey()
        if col_key in self.changes:
            color = self.changes[col_key]
        else:
            color = colors[col_key]
        default = color == _default_color(col_key)
        # Update the Buttons, DropDown, and ColorPicker
        if self._mark_changed:
            # If _mark_changed is None, then we're still in the construction
            # phase. The apply button is never going to be on without user
            # input, so this is fine
            self._mark_changed(self, is_changed=anyChanged)
        self.default.enabled = not default
        self.defaultAll.enabled = not allDefault
        self.picker.set_color(color)
        self.comboBox.set_focus_from_kb()

    def OnDefault(self):
        color_key = self.GetColorKey()
        newColor = _default_color(color_key)
        self.changes[color_key] = newColor
        self.UpdateUIButtons()

    def OnDefaultAll(self):
        for col_key, col_value in colors.items():
            default = _default_color(col_key)
            if col_value != default:
                self.changes[col_key] = default
        self.UpdateUIButtons()

    def on_apply(self):
        if self.changes:
            for key,newColor in self.changes.items():
                bass.settings['bash.colors'][key] = saved_color(
                    key, newColor.to_rgb_tuple())
                colors[key] = newColor
            self.UpdateUIButtons()
            self.UpdateUIColors()

    def OnExport(self):
        outDir = bass.dirs[u'patches']
        outDir.makedirs()
        #--File dialog
        outPath = FileSave.display_dialog(
            self, _(u'Export color configuration to:'), outDir,
            _(u'Colors.txt'), u'*.txt')
        if not outPath: return
        try:
            with outPath.open(u'w', encoding=u'utf-8') as out:
                for col_key, col_value in dict_sort(colors):
                    if col_key in self.changes:
                        color = self.changes[col_key]
                    else:
                        color = col_value
                    rgb = saved_color(col_key, color.to_rgb_tuple())
                    out.write(f'{col_key}: {rgb}\n')
        except Exception as e:
            msg = _('An error occurred writing to %(color_export_file)s:') % {
                'color_export_file': outPath.stail}
            showError(self, f'{msg}\n\n{e}')

    def OnImport(self):
        inDir = bass.dirs[u'patches']
        inDir.makedirs()
        #--File dialog
        inPath = FileOpen.display_dialog(self,
            _(u'Import color configuration from:'), inDir, _(u'Colors.txt'),
            u'*.txt')
        if not inPath: return
        try:
            with inPath.open(u'r', encoding=u'utf-8') as ins:
                for line in ins:
                    # Format validation
                    if u':' not in line:
                        continue
                    split = line.split(u':')
                    if len(split) != 2:
                        continue
                    color_key = split[0]
                    # Verify color exists
                    if color_key not in colors:
                        continue
                    # Parse the color, verify that it's actually valid
                    color_tup = tuple([int(c.strip()) for c
                                       in split[1].strip()[1:-1].split(u',')])
                    if len(color_tup) not in (3, 4):
                        continue
                    for value in color_tup:
                        if value < 0 or value > 255:
                            break
                    else:
                        # All checks passed, save it
                        self.changes[color_key] = Color(*dark_color(
                            color_key, color_tup))
        except Exception as e:
            msg = _('An error occurred reading from '
                    '%(color_import_file)s:') % {
                'color_import_file': inPath.stail}
            showError(self, f'{msg}\n\n{e}')
        self.UpdateUIButtons()

    def OnComboBox(self):
        self.UpdateUIButtons()
        color_key = self.GetColorKey()
        self.textCtrl.text_content = colorInfo[color_key][1]

    def OnColorPicker(self):
        color_key = self.GetColorKey()
        newColor = self.picker.get_color()
        self.changes[color_key] = newColor
        self.UpdateUIButtons()

# Languages -------------------------------------------------------------------
_WEBLATE_URL = 'https://hosted.weblate.org/engage/wrye-bash/'

class _LangDict(dict):
    __slots__ = ()
    def __missing__(self, key):
        return self.setdefault(key, key)

##: Quite a bit of duplicate code with the Backups page here
class LanguagePage(_AScrollablePage):
    """Change the language that the GUI is displayed in."""
    _internal_to_localized = _LangDict({
        'de_DE': f"{_('German')} (Deutsch)",
        'en_US': f"{_('American English')} (American English)",
        'es_ES': f"{_('Spanish')} (español)",
        'it_IT': f"{_('Italian')} (italiano)",
        'ja_JP': f"{_('Japanese')} (日本語)",
        'pt_BR': f"{_('Brazilian Portuguese')} (português brasileiro)",
        'pt_PT': f"{_('Portuguese')} (português)",
        'ru_RU': f"{_('Russian')} (Русский язык)",
        'sv_SE': f"{_('Swedish')} (svenska)",
        'ta':    f"{_('Tamil')} (தமிழ்)",
        'tr_TR': f"{_('Turkish')} (Türkçe)",
        'uk_UA': f"{_('Ukrainian')} (українська мова)",
        'zh_CN': f"{_('Chinese (Simplified)')} (简体中文)",
        'zh_TW': f"{_('Chinese (Traditional)')} (繁体中文)",
    })
    _localized_to_internal = _LangDict(reverse_dict(_internal_to_localized))

    def __init__(self, parent, page_desc):
        super(LanguagePage, self).__init__(parent, page_desc)
        # Gather all localizations in the l10n directory. Note that we don't
        # use the 'de_DENEW' thing anymore, but people may still have those
        # files sitting around in their l10n dirs, so keep filtering them
        all_langs = {f'{b}' for f in bass.dirs['l10n'].ilist()
                     if f.fn_ext in ('.mo', '.po')
                     and (b := f.fn_body)[-3:].lower() != 'new'}
        # Insert English since there's no localization file for that
        if 'en_US' not in all_langs:
            all_langs.add('en_US')
        localized_langs = [self._internal_to_localized[l] for l in all_langs]
        # If the user has an unknown language active
        active_lang = self._internal_to_localized['en_US']
        for internal_name, localized_name in sorted(zip(
                all_langs, localized_langs), key=lambda x: x[1]):
            if self._is_active_lang(internal_name):
                active_lang = localized_name
                break
        # We can't compare the internal names to mark us as (un)changed since
        # we may be using a fallback language, so just store this for later
        # comparisons
        self._initial_lang = active_lang
        self._lang_dropdown = DropDown(self, value=active_lang,
            choices=sorted(localized_langs), dd_tooltip=_(
                'Changes the language that Wrye Bash will be displayed in.'))
        self._lang_dropdown.on_combo_select.subscribe(self._handle_lang_select)
        VLayout(border=6, spacing=4, item_expand=True, items=[
            self._page_desc_label,
            HorizontalLine(self),
            VBoxedLayout(self, title=_('Change Language'), items=[
                self._lang_dropdown,
                Spacer(6),
                Label(self, _('Want to help translate Wrye Bash into your '
                              'language?')),
                HyperlinkLabel(self, _('Visit our Weblate page!'),
                    url=_WEBLATE_URL)
            ]),
        ]).apply_to(self)

    def _handle_lang_select(self, selected_lang):
        """Internal callback, called when a new language has been selected.
        Marks this page as changed or not."""
        self._mark_changed(self, selected_lang != self._initial_lang)

    @staticmethod
    def _is_active_lang(internal_name):
        """Returns True if the specified language is currently active."""
        return bass.active_locale == internal_name

    @property
    def _l10n_dir(self):
        """Returns the directory in which localizations are stored."""
        return bass.dirs[u'l10n']

    def on_apply(self):
        super().on_apply()
        selected_lang = self._lang_dropdown.get_value()
        if selected_lang != self._initial_lang:
            internal_name = self._localized_to_internal[selected_lang]
            bass.boot_settings['Boot']['locale'] = internal_name
            self._request_restart(_('Language: %(selected_language)s') % {
                'selected_language': selected_lang})

# Misc Appearance -------------------------------------------------------------
class MiscAppearancePage(_AFixedPage):
    """Appearance settings that don't fix anywhere else yet."""
    _setting_ids = {'alt_name_on', 'rev_icons_on', 'dark_mode'}

    def __init__(self, parent, page_desc):
        super().__init__(parent, page_desc)
        self._alt_name_checkbox = CheckBox(self,
            _('Use Alternate Wrye Bash Name'),
            chkbx_tooltip=_('Use an alternate display name for Wrye Bash '
                            'based on the game it is managing.'),
            checked=bass.settings['bash.useAltName'],
            on_check=self._on_alt_name)
        tt = _('Replace black icons used by Wrye Bash with white ones. '
               'Useful if you are using an OS theme that makes those '
               'icons hard to see.')
        self._reverse_icons_checkbox = CheckBox(self, _('Reverse Icon Colors'),
            chkbx_tooltip=tt, checked=bass.settings['bash.use_reverse_icons'],
            on_check=self._on_rev_icons)
        # 'off', not None - exit_cleanup skips defaults, keeping an old 'on'
        self._dark_modes = {_('Off'): 'off', _('On'): 'on',
                            _('Follow Windows'): 'auto'}
        self._dark_dropdown = DropDown(self, value=reverse_dict(
            self._dark_modes).get(bass.boot_settings['Boot']['dark_mode'],
                                  _('Off')), choices=[*self._dark_modes],
            dd_tooltip=_('Use a dark color scheme for Wrye Bash. Requires a '
                         'restart. Windows only.'))
        self._dark_dropdown.on_combo_select.subscribe(lambda dark_label:
            self._mark_setting_changed('dark_mode', self._dark_modes[
                dark_label] != (bass.boot_settings['Boot']['dark_mode'] or
                                'off')))
        self._dark_dropdown.enabled = bolt.os_name == 'nt'
        VLayout(border=6, spacing=4, item_expand=True, items=[
            self._page_desc_label,
            HorizontalLine(self),
            self._alt_name_checkbox,
            self._reverse_icons_checkbox,
            HLayout(spacing=6, items=[
                Label(self, _('Dark Mode:')), self._dark_dropdown]),
        ]).apply_to(self)

    def _on_alt_name(self, checked):
        self._mark_setting_changed('alt_name_on',
            checked != bass.settings['bash.useAltName'])

    def _on_rev_icons(self, checked):
        self._mark_setting_changed('rev_icons_on',
            checked != bass.settings['bash.use_reverse_icons'])

    def on_apply(self):
        # Dark Mode
        if self._is_changed('dark_mode'):
            dark_label = self._dark_dropdown.get_value()
            bass.boot_settings['Boot']['dark_mode'] = self._dark_modes[
                dark_label]
            self._request_restart(_('Dark Mode: %(dark_mode)s') % {
                'dark_mode': dark_label})
        # Use Alternate Wrye Bash Name
        if self._is_changed('alt_name_on'):
            new_alt_name = self._alt_name_checkbox.is_checked
            bass.settings['bash.useAltName'] = new_alt_name
            Link.Frame.set_bash_frame_title()
        # Reverse Icon Colors
        if self._is_changed('rev_icons_on'):
            new_rev_icons = self._reverse_icons_checkbox.is_checked
            bass.settings['bash.use_reverse_icons'] = new_rev_icons
            self._request_restart(_('Reverse Icon Colors'))
        super().on_apply()

# Backups ---------------------------------------------------------------------
class BackupsPage(_AFixedPage):
    """Create, manage and restore backups."""
    def __init__(self, parent, page_desc):
        super(BackupsPage, self).__init__(parent, page_desc)
        self._backup_list = ListBox(self, isSort=True, isHScroll=True,
            onSelect=self._handle_backup_selected)
        save_settings_btn = SaveButton(self, _(u'Save Data'),
            btn_tooltip=_("Save all of Wrye Bash's settings/data now."),
            on_click=self._save_settings)
        new_backup_btn = Button(self, _('New Backup…'),
            btn_tooltip=_(u"Backup all of Wrye Bash's settings/data to an "
                          'archive file.'), on_click=self._new_backup)
        set_backups_dir_btn = Button(self, _('Set Backups Directory…'),
            btn_tooltip=_('Select the directory containing your backups.'),
            on_click=self._set_backup_dir)
        self.restore_backup_btn = Button(self, _('Restore…'),
            btn_tooltip=_(u"Restore all of Wrye Bash's settings/data from the "
                          'selected backup.'), on_click=self._restore_backup)
        self.rename_backup_btn = Button(self, _('Rename…'),
            btn_tooltip=_('Rename the selected backup archive.'),
            on_click=self._rename_backup)
        self.delete_backup_btn = Button(self, _('Delete…'),
            btn_tooltip=_('Delete the selected backup archive.'),
            on_click=self._delete_backup)
        # These start out disabled, because nothing is selected by default
        self._set_context_buttons(btns_enabled=False)
        self._populate_backup_list()
        VLayout(border=6, spacing=4, item_expand=True, items=[
            self._page_desc_label,
            HorizontalLine(self),
            (HLayout(spacing=4, item_expand=True, items=[
                (self._backup_list, LayoutOptions(weight=1)),
                VLayout(item_expand=True, spacing=4, items=[save_settings_btn,
                    new_backup_btn, set_backups_dir_btn, HorizontalLine(self),
                    self.restore_backup_btn, self.rename_backup_btn,
                    self.delete_backup_btn,
                ]),
            ]), LayoutOptions(weight=1)),
        ]).apply_to(self)

    @property
    def _backup_dir(self):
        """Returns the directory into which backups will be saved."""
        return bass.settings[u'bash.backupPath'] or bass.dirs[u'modsBash']

    @property
    def _chosen_backup(self):
        """Returns the name of the backup that is currently selected by the
        user. Note that this will raise an error if no backup has been selected
        yet, so it is only safe to call if that has already been checked."""
        return self._backup_list.lb_get_selected_strings()[0]

    def _delete_backup(self):
        """Deletes the currently selected backup."""
        settings_file = self._backup_dir.join(self._chosen_backup)
        try:
            shellDelete([settings_file], parent=self, ask_confirm=askYes,
                recycle=True)
        except (exception.CancelError, exception.SkipError): pass
        finally:
            self._populate_backup_list()
            self._set_context_buttons(btns_enabled=False)

    def _handle_backup_selected(self, _lb_dex, _item_text):
        """Internal callback, enables the backup-specific buttons as soon as a
        backup has been selected. There is no way to unselect besides removing
        the selected entry, which is handled in _delete_backup and
        _populate_backup_list."""
        self._set_context_buttons(btns_enabled=True)

    @balt.conversation
    def _set_backup_dir(self):
        backups_dir = DirOpen.display_dialog(self,
            title=_('Set Backups Directory'), defaultPath=self._backup_dir)
        if not backups_dir: return
        bass.settings[u'bash.backupPath'] = backups_dir
        self._populate_backup_list()

    @balt.conversation
    def _new_backup(self):
        """Saves the current settings and data to create a new backup."""
        with BusyCursor(): Link.Frame.SaveSettings()
        settings_file = FileSave.display_dialog(self,
            title=_('Backup Wrye Bash Settings'), defaultDir=self._backup_dir,
            wildcard='*.7z', defaultFile=barb.BackupSettings.backup_filename(
                bush.game.bak_game_name))
        if not settings_file: return
        with BusyCursor():
            bkp_setts = barb.BackupSettings(
                settings_file, bush.game.bak_game_name,
                bush.game.my_games_name, bush.game.bash_root_prefix,
                bush.game.mods_dir_name, bush.game.Ess.saves_dir)
        try:
            with BusyCursor(): bkp_setts.backup_settings(balt)
        except exception.StateError:
            deprint(u'Backup settings failed', traceback=True)
            bkp_setts.warn_message(balt)
        finally:
            self._populate_backup_list()

    def _populate_backup_list(self):
        """Clears and repopulates the backups list."""
        all_backups = [x for x in self._backup_dir.ilist() if barb.is_backup(x)]
        self._backup_list.lb_set_items(all_backups)
        if not all_backups:
            # If there are no more backups left, we need to disable all
            # backup-specific buttons again
            self._set_context_buttons(btns_enabled=False)

    def _rename_backup(self):
        """Renames the currently selected backup."""
        if not self._rename_op(
            self._chosen_backup, self._backup_dir, _(u'Rename Backup'),
            _(u'Please enter the new name for this backup.')):
            return
        self._populate_backup_list()
        # This is equivalent to removing the selected entry and adding a new
        # one, so we need to disable backup-specific buttons
        self._set_context_buttons(btns_enabled=False)

    @balt.conversation
    def _restore_backup(self):
        """Restores the currently selected backup."""
        if not askYes(self, '\n\n'.join([
            _("Are you sure you want to restore your Wrye Bash settings from "
              "'%(chosen_backup)s'?") % {'chosen_backup': self._chosen_backup},
            _('This will force a restart of Wrye Bash once your settings are '
              'restored.')]), title=_('Restore Wrye Bash Settings?')):
            return
        # former may be None
        settings_file = self._backup_dir.join(self._chosen_backup)
        with BusyCursor():
            restore_ = barb.RestoreSettings(settings_file)
        backup_dir = None
        restarting = False
        try:
            with BusyCursor():
                backup_dir = restore_.extract_backup()
            error_msg, error_title = restore_.incompatible_backup_error(
                bush.game.bak_game_name)
            if error_msg:
                showError(self, error_msg, error_title)
                return
            error_msg, error_title = restore_.incompatible_backup_warn()
            if error_msg and not askWarning(self, error_msg, error_title):
                return
            restarting = True
            m = [_('Your Wrye Bash settings have been successfully '
                   'extracted.'),
                 _('Backup Path: %(backup_file)s') % {
                     'backup_file': settings_file.s},
                 '',
                 _('Before the settings can take effect, Wrye Bash must '
                   'restart.'),
                _('Click OK to restart now.')]
            showInfo(self, '\n'.join(m), _('Wrye Bash Settings Extracted'))
            try: # we currently disallow backup and restore on the same boot
                bass.sys_argv.remove('--backup')
            except ValueError:
                pass
            Link.Frame.Restart([u'--restore'], [u'--filename', backup_dir.s])
        except (exception.BoltError, NotImplementedError) as e:
            deprint(u'Restore settings failed:', traceback=True)
            restore_.warn_message(balt, e.message)
        finally:
            if not restarting and backup_dir is not None:
                barb.RestoreSettings.remove_extract_dir(backup_dir)

    @staticmethod
    def _save_settings():
        """Saves all settings and data right now."""
        with BusyCursor():
            Link.Frame.SaveSettings()
        showOk(Link.Frame,
               _('Wrye Bash settings files were successfully saved.'),
               _('Save Settings'))

    def _set_context_buttons(self, btns_enabled):
        """Enables or disables all backup-specific buttons."""
        for ctx_btn in (self.restore_backup_btn, self.rename_backup_btn,
                        self.delete_backup_btn):
            ctx_btn.enabled = btns_enabled

# Confirmations ---------------------------------------------------------------
class ConfirmationsPage(_AFixedPage):
    """Manage the consent you gave to 'Don't show this again' checkboxes."""
    # Actions to take when dropping files onto the Installers tab
    _action_to_label = {
        None:    _(u'Ask every time'),
        u'COPY': _(u'Copy'),
        u'MOVE': _(u'Move'),
    }
    _label_to_action = reverse_dict(_action_to_label)
    ##: Maybe hide some of these per game? E.g. Add/Remove ESL Flag makes no
    # sense for non-SSE/FO4/SF games
    ##: We should also enforce that a key is in here before allowing
    # askContinue to proceed, so that we won't ever forget to add one here (or
    # come up with a better way to store these)
    _confirmations = {
        _('[INI Edits] Applying an INI tweak'):
            'bash.iniTweaks.continue',
        _('[Installers, Screenshots] Opening a lot of items'):
            'bash.maxItemsOpen.continue',
        _('[Installers] Exporting package order'):
            'bash.installers.export_order.continue',
        _('[Installers] Installing unconfigured complex packages'):
            'bash.installers.nothing_installed.continue',
        _("[Installers] Opening a mod's page at the %(target_nexus_name)s") % {
            'target_nexus_name': bush.game.nexusName}:
            bush.game.nexusKey,
        _("[Installers] Opening a mod's page at TES Alliance"):
            'bash.installers.openTESA.continue',
        _('[Installers] Overwriting a package via drag and drop'):
            'bash.installers.onDropFiles.overwrite_pkg.continue',
        _('[Installers] Overwriting a BCF via drag and drop'):
            'bash.installers.onDropFiles.overwrite_conv.continue',
        _('[Installers] Searching for a mod on Google'):
            'bash.installers.opensearch.continue',
        _('[Installers] Trying to reorder installers, but Install Order '
          'column not selected'):
            'bash.installers.dnd.column.continue',
        _('[Masters] Editing or updating a master list'):
            'bash.masters.update.continue',
        _('[Mods] Adding or removing the ESL flag from a plugin'):
            'bash.flipToEslp.continue',
        _('[Mods] Adding or removing the ESM flag from a plugin'):
            'bash.flipToEsmp.continue',
        _("[Mods] Adding or removing the ESM flag from a plugin's masters"):
            'bash.flipMasters.continue',
        _("[Mods] Changing a plugin's version to 0.8"):
            'bash.setModVersion.continue',
        _('[Mods] Exporting load order to a text file: OBMM warning'):
            'bash.load_order.no_obmm_export.continue',
        _('[Mods] Exporting NPC levels to a text file'):
            'bash.actorLevels.export.continue',
        _('[Mods] Importing groups from a text file'):
            'bash.groups.import.continue',
        _('[Mods] Importing editor IDs from a text file'):
            'bash.editorIds.import.continue',
        _('[Mods] Importing ingredients from a text file'):
            'bash.Ingredient.import.continue',
        _('[Mods] Importing load order from a text file: OBMM warning'):
        'bash.load_order.use_obmm_import.continue',
        _('[Mods] Importing names from a text file'):
            'bash.fullNames.import.continue',
        _('[Mods] Importing NPC levels from a text file'):
            'bash.actorLevels.import.continue',
        _('[Mods] Importing prices from a text file'):
            'bash.prices.import.continue',
        _('[Mods] Importing relations from a text file'):
            'bash.factionRelations.import.continue',
        _('[Mods] Importing scripts from a text file'):
            'bash.scripts.import.continue',
        _('[Mods] Importing sigil stones from a text file'):
            'bash.SigilStone.import.continue',
        _('[Mods] Importing spells from a text file'):
            'bash.SpellRecords.import.continue',
        _('[Mods] Importing stats from a text file'):
            'bash.stats.import.continue',
        _('[Mods] Locking or unlocking the load order'):
            'bash.load_order.lock.continue',
        _('[Mods] Removing world orphans'):
            'bash.removeWorldOrphans.continue',
        _("[Mods] Renaming a plugin to something that %(game_name)s can't "
          'load') % {'game_name': bush.game.display_name}:
            'bash.rename.isBadFileName.continue',
        _('[Mods] Reordering plugins by name'):
            'bash.sortMods.continue',
        _("[Mods] Replacing a plugin's FormIDs based on a text file"):
            'bash.formIds.replace.continue',
        _('[Mods] Resetting groups to default ones'):
            'bash.groups.reset.continue',
        _('[Mods] Synchronizing groups to currently active ones'):
            'bash.groups.sync.continue',
        _("[Mods] Trying to activate plugins that can't be activated"):
            'bash.mods.dnd.illegal_activation.continue',
        _("[Mods] Trying to deactivate plugins that can't be deactivated"):
            'bash.mods.dnd.illegal_deactivation.continue',
        _('[Mods] Trying to reorder plugins, but Load Order column not '
          'selected'):
            'bash.mods.dnd.column.continue',
        _("[Mods] Trying to reorder plugins that can't be reordered"):
            'bash.mods.dnd.pinned.continue',
        _("[Mods] Using Decompile All to undo a 'Recompile All'"):
            'bash.decompileAll.continue',
        _('[Saves] Disabling a save'):
            'bash.saves.askDisable.continue',
        _('[Saves] Updating NPC levels in a save based on current plugins'):
            'bash.updateNpcLevels.continue',
        _('[Settings] Switching the currently managed game'):
            'bash.switch_games_warning.continue',
    }
    # Detect parentheses in the confirmation names, which will cause problems
    # when we go to strip out the internal keys
    for conf_key in _confirmations:
        if '(' in conf_key or ')' in conf_key:
            raise SyntaxError(f'_confirmations keys may not contain '
                              f'parentheses (offending key: {conf_key!r}')
    _setting_ids = {u'confirmed_prompts', u'drop_action', u'internal_keys'}

    def __init__(self, parent, page_desc):
        super(ConfirmationsPage, self).__init__(parent, page_desc)
        self._show_keys_checkbox = CheckBox(self, _(u'Show Internal Keys'),
            chkbx_tooltip=_(u'If checked, show the internal key Wrye Bash '
                            u'uses to store these settings as well.'),
            checked=bass.settings['bash.show_internal_keys'],
            on_check=self._on_show_keys)
        self._confirmation_list = CheckListBox(self, isHScroll=True)
        self._confirmation_list.on_box_checked.subscribe(self._on_check_conf)
        self._file_drop_dropdown = DropDown(self, value=self._saved_action,
            choices=sorted(self._label_to_action), dd_tooltip=_(
                'Choose what to do with files that are dropped onto the '
                'Installers tab.'))
        self._file_drop_dropdown.on_combo_select.subscribe(self._on_file_drop)
        self._populate_confirmations()
        VLayout(border=6, spacing=4, item_expand=True, items=[
            self._page_desc_label,
            HorizontalLine(self),
            HLayout(spacing=6, items=[
                Label(self, _(u'Drop Action:')), self._file_drop_dropdown,
            ]),
            HLayout(items=[
                Label(self, _(u'Unchecking an entry below will reenable that '
                              u'prompt and vice versa.')),
                Stretch(), self._show_keys_checkbox,
            ]),
            (self._confirmation_list, LayoutOptions(weight=1)),
        ]).apply_to(self)

    def _on_check_conf(self, _lb_selection_dex):
        self._mark_setting_changed(u'confirmed_prompts',
            self._selected_confirmations != self._saved_confirmations)

    def _on_file_drop(self, selected_action):
        self._mark_setting_changed(u'drop_action',
            selected_action != self._saved_action)

    def _on_show_keys(self, checked):
        def mark_internal_keys(ik_checked):
            self._mark_setting_changed(u'internal_keys',
                ik_checked != bass.settings[u'bash.show_internal_keys'])
        # Make sure we don't throw away changes the user made
        msg = _('Activating this setting will discard all changes you have '
                'made below. Are you sure you want to proceed?')
        if self._is_changed('confirmed_prompts') and not askYes(
                self, msg, title=_('Warning: Unapplied Changes')):
            # User chose to cancel, reset the checkbox for visual consistency
            self._show_keys_checkbox.is_checked = not checked
            mark_internal_keys(not checked)
            return
        mark_internal_keys(checked)
        # Repopulating the list obviously means we'll have no user changes left
        # anymore, so mark this False
        self._mark_setting_changed(u'confirmed_prompts', False)
        self._populate_confirmations()

    def _populate_confirmations(self):
        """Repopulates the list of confirmations and ticks them according to
        bass.settings."""
        sorted_confs = sorted(self._confirmations.items(),
                              key=lambda x: x[0])
        if self._show_keys_checkbox.is_checked:
            conf_names = [f'{m} ({k})' for m, k in sorted_confs]
        else:
            conf_names = [c[0] for c in sorted_confs]
        self._confirmation_list.lb_set_items(conf_names)
        for i, conf_key in enumerate([c[1] for c in sorted_confs]):
            self._confirmation_list.lb_check_at_index(i, bass.settings.get(
                conf_key, False))

    @property
    def _saved_action(self):
        """Returns the label for the drop action saved in bass.settings."""
        return self._action_to_label[bass.settings[
            u'bash.installers.onDropFiles.action']]

    @property
    def _saved_confirmations(self):
        """Returns a dict mapping confirmation descriptions to booleans
        indicating whether or not that entry is active in bass.settings."""
        return {conf_name: bass.settings.get(conf_key, False)
                for conf_name, conf_key in self._confirmations.items()}

    @property
    def _selected_confirmations(self):
        """Returns a dict mapping confirmation descriptions to booleans
        indicating whether or not the user checked that entry."""
        # Cut off the internal key extension that may be present
        clist = self._confirmation_list
        return {clist.lb_get_str_item_at_index(i).split('(')[0].strip():
                    clist.lb_is_checked_at_index(i)
                for i in range(clist.lb_get_items_count())}

    def on_apply(self):
        if self._is_changed(u'confirmed_prompts'):
            conf_states = {self._confirmations[conf_name]: conf_checked
                           for conf_name, conf_checked
                           in self._selected_confirmations.items()}
            for conf_key in self._confirmations.values():
                if bass.settings.get(conf_key, False) != conf_states[conf_key]:
                    bass.settings[conf_key] = conf_states[conf_key]
        if self._is_changed(u'drop_action'):
            new_drop_act = self._label_to_action[
                self._file_drop_dropdown.get_value()]
            bass.settings[u'bash.installers.onDropFiles.action'] = new_drop_act
        if self._is_changed(u'internal_keys'):
            new_internal_keys = self._show_keys_checkbox.is_checked
            bass.settings[u'bash.show_internal_keys'] = new_internal_keys
        super(ConfirmationsPage, self).on_apply()

# General ---------------------------------------------------------------------
class GeneralPage(_AScrollablePage):
    """Houses settings that didn't fit anywhere else."""
    _all_encodings = {
        _(u'Automatic'): None,
        _(u'Chinese (Simplified)'): u'gbk',
        _(u'Chinese (Traditional)'): u'big5',
        _(u'Russian'): u'cp1251',
        _(u'Japanese (Shift_JIS)'): u'cp932',
        'UTF-8': 'utf-8',
        _(u'Western European (English, French, German, etc)'): u'cp1252',
    }
    _encodings_reverse = reverse_dict(_all_encodings)
    _global_menu_options = {
        _('Both'): 0,
        _('Global Menu Only'): 1,
        _('Column Menu Only'): 2,
    }
    _gm_reverse = reverse_dict(_global_menu_options)
    _setting_ids = {'global_menu_state', 'res_scroll_on', 'managed_game',
                    'plugin_encoding', 'update_check_enabled',
                    'update_check_cooldown', 'uac_restart', 'wb_temp_dir'}

    def __init__(self, parent, page_desc):
        super(GeneralPage, self).__init__(parent, page_desc)
        self._managed_game = DropDown(self,
            value=bush.game.unique_display_name,
            choices=sorted(bush.foundGames), dd_tooltip=_(
                'Changes which game Wrye Bash is managing.'))
        self._managed_game.on_combo_select.subscribe(self._on_managed_game)
        self._plugin_encoding = DropDown(self, value=self._current_encoding,
            choices=sorted(self._all_encodings), dd_tooltip=_(
                'Changes the encoding Wrye Bash will use to read and write '
                'plugins.'))
        self._plugin_encoding.on_combo_select.subscribe(self._on_plugin_enc)
        # Update checking-related things begin here, in a box made first, as
        # the spinner must be made in it
        updates_box = VBoxedLayout(self, title=_('Updates'), spacing=6)
        ##: Change to WrappingLabel after inf-190-bye-listboxes?
        uc_error_label = Label(self, _("'requests' not installed, update "
                                       "checking disabled."))
        uc_error_label.set_foreground_color(balt.colors['default.warn'])
        uc_error_label.visible = not can_check_updates
        update_check_on = bass.settings['bash.update_check.enabled']
        self._update_check_enable = CheckBox(self, _('Check on Startup'),
            chkbx_tooltip=_('Whether or not Wrye Bash should check to see if '
                            'a newer version is available when it is '
                            'launched.'), checked=update_check_on,
            on_check=self._on_update_checked)
        self._update_check_enable.enabled = can_check_updates
        self._update_check_cooldown = Spinner(updates_box,
            spin_tip=_('Do not check for updates again until this many hours '
                       'have elapsed since the last check. Set to 0 to '
                       'check on every startup.'),
            max_num=24 * 7 * 4, # Four weeks as maximum, high values break wx
            initial_num=bass.settings['bash.update_check.cooldown'])
        self._update_check_cooldown.on_spun.subscribe(self._on_update_cooldown)
        self._uc_cooldown_label = Label(self, _('Cooldown (hours):'))
        # Disable both of these immediately if update checking is disabled
        uc_cooldown_enable = can_check_updates and update_check_on
        self._update_check_cooldown.enabled = uc_cooldown_enable
        self._uc_cooldown_label.enabled = uc_cooldown_enable
        check_now_btn = Button(self, _('Check for Updates'),
            btn_tooltip=_('Check for Wrye Bash updates right now.'),
            on_click=self._on_check_now)
        check_now_btn.enabled = can_check_updates
        self._global_menu_dropdown = DropDown(self,
            value=self._gm_reverse[bass.settings['bash.global_menu']],
            choices=sorted(self._global_menu_options),
            dd_tooltip=_('Choose whether only the global menu, only the '
                         'column header menus, or both should be enabled.'))
        self._global_menu_dropdown.on_combo_select.subscribe(
            self._on_global_menu)
        global_menu_label = Label(self, _('Global or Column Menu:'))
        self._restore_scroll_checkbox = CheckBox(
            self, _(u'Restore Scroll Positions on Start'),
            chkbx_tooltip=_("Remember where you left off last time and "
                            "scroll back down to that plugin/save/etc. on "
                            "startup. May cause a moderate slowdown in "
                            "Wrye Bash's boot process if you have a very "
                            "large number of plugins/saves/etc."),
            checked=bass.settings['bash.restore_scroll_positions'],
            on_check=self._on_res_scroll)
        ##: Doesn't really belong here, but couldn't think of a better place
        self._uac_restart_checkbox = CheckBox(self, _(u'Administrator Mode'),
            chkbx_tooltip=_(u'Restart Wrye Bash with administrator '
                            'privileges.'), on_check=self._on_uac_restart)
        self._uac_restart_checkbox.visible = is_uac()
        ##: This should be on its own page for configuring all kinds of paths,
        # see #572
        self._temp_folder_path = TextField(self,
            init_text=bass.settings['bash.temp_dir'])
        self._temp_folder_path.on_text_changed.subscribe(
            self._on_temp_folder_change)
        browse_temp_folder_btn = ImageButton(self, get_image('folder.16'),
            btn_tooltip=_('Open a file dialog to interactively choose the '
                          'path at which Wrye Bash will store temporary '
                          'files.'), on_click=self._on_temp_folder_browse)
        reset_temp_folder_btn = ImageButton(self, get_image('reset.16'),
            btn_tooltip=_('Reset the path at which Wrye Bash will store '
                          'temporary files back to its default value.'),
            on_click=self._on_temp_folder_reset)
        updates_box.add(uc_error_label)
        updates_box.add(HLayout(spacing=6, item_v_align=CENTER, items=[
            self._update_check_enable,
            (VerticalLine(self), LayoutOptions(expand=True)),
            self._uc_cooldown_label, self._update_check_cooldown,
        ]))
        updates_box.add(check_now_btn)
        VLayout(border=6, spacing=4, item_expand=True, items=[
            self._page_desc_label,
            HorizontalLine(self),
            VBoxedLayout(self, title=_(u'Game'), spacing=6, items=[
                HLayout(spacing=6, items=[
                    Label(self, _(u'Managed Game:')), self._managed_game,
                ]),
                HLayout(spacing=6, items=[
                    Label(self, _(u'Plugin Encoding:')), self._plugin_encoding,
                ]),
            ]),
            updates_box,
            HBoxedLayout(self, _('Temporary Folder'), spacing=4,
                item_expand=True, items=[
                    (self._temp_folder_path, LayoutOptions(weight=1)),
                    browse_temp_folder_btn,
                    reset_temp_folder_btn,
            ]),
            VBoxedLayout(self, title=_(u'Miscellaneous'), spacing=6, items=[
                HLayout(spacing=6, items=[
                    global_menu_label,
                    self._global_menu_dropdown,
                ]),
                self._restore_scroll_checkbox,
                self._uac_restart_checkbox,
            ]),
        ]).apply_to(self)

    @property
    def _current_encoding(self):
        return self._encodings_reverse[bass.settings[u'bash.pluginEncoding']]

    def _on_global_menu(self, menu_label: str):
        new_gm_state = self._global_menu_options[menu_label]
        self._mark_setting_changed('global_menu_state',
            new_gm_state != bass.settings['bash.global_menu'])

    def _on_res_scroll(self, checked: bool):
        self._mark_setting_changed('res_scroll_on',
            checked != bass.settings['bash.restore_scroll_positions'])

    def _on_managed_game(self, new_game: str):
        self._mark_setting_changed(u'managed_game',
            new_game != bush.game.unique_display_name)

    def _on_plugin_enc(self, new_enc: str):
        self._mark_setting_changed(u'plugin_encoding',
            new_enc != self._current_encoding)

    def _on_update_checked(self, checked: bool):
        self._mark_setting_changed('update_check_enabled',
            checked != bass.settings['bash.update_check.enabled'])
        # Also disable the cooldown info if the update check is disabled
        self._update_check_cooldown.enabled = checked
        self._uc_cooldown_label.enabled = checked

    def _on_update_cooldown(self, new_cooldown: int):
        self._mark_setting_changed('update_check_cooldown',
            new_cooldown != bass.settings['bash.update_check.cooldown'])

    def _on_check_now(self):
        with BusyCursor():
            newer_version = UpdateChecker().check_for_updates(force_check=True)
        if newer_version is not None:
            if newer_version.wb_version > bass.get_version_tuple():
                UpdateNotification.display_dialog(self, newer_version)
            else:
                showInfo(self, _('You are already using the newest version of '
                                 'Wrye Bash, version %(wb_version)s.') % {
                    'wb_version': bass.AppVersion},
                    title=_('No Newer Version Available'))
        else:
            showError(self, _('Failed to contact GitHub for update checking. '
                              'Check your Internet connection.'),
                title=_('Failed To Check for Updates'))

    def _on_temp_folder_change(self, new_temp_dir: str):
        self._mark_setting_changed('wb_temp_dir',
            new_temp_dir != bass.settings['bash.temp_dir'])

    def _on_temp_folder_browse(self):
        chosen_temp_dir = DirOpen.display_dialog(self,
            title=_('Choose Temporary Folder'),
            defaultPath=bass.settings['bash.temp_dir'],
            create_dir=True)
        if chosen_temp_dir:
            self._temp_folder_path.text_content = chosen_temp_dir.s

    def _on_temp_folder_reset(self):
        self._temp_folder_path.text_content = default_global_temp_dir()

    def _on_uac_restart(self, checked: bool):
        self._mark_setting_changed(u'uac_restart', checked)

    def on_apply(self):
        # Managed Game
        if self._is_changed('managed_game') and balt.askContinue(self,
                    _('Switching games this way will simply relaunch this '
                      'Wrye Bash installation with the %(cli_game_detect)s '
                      'command line switch.') % {'cli_game_detect': '-o'}
                    + '\n\n' +
                    _('That means manually added application launchers in the '
                      'status bar will not change after switching.'),
                    'bash.switch_games_warning.continue'):
            chosen_game = self._managed_game.get_value()
            ##: The [0] here is ugly, doesn't allow changing WS variations
            self._request_restart(_('Managed Game: %(chosen_game)s') % {
                'chosen_game': chosen_game},
                [('--oblivionPath', bush.game_path(chosen_game)[0].s)])
        # Plugin Encoding
        if self._is_changed(u'plugin_encoding'):
            chosen_encoding = self._plugin_encoding.get_value()
            internal_encoding = self._all_encodings[chosen_encoding]
            bass.settings[u'bash.pluginEncoding'] = internal_encoding
            bolt.pluginEncoding = internal_encoding
            # Request a restart so that alrady loaded plugins can be reparsed
            self._request_restart(_('Plugin Encoding: %(chosen_encoding)s') % {
                'chosen_encoding': chosen_encoding})
        # Check on Startup
        if self._is_changed('update_check_enabled'):
            new_uc_on = self._update_check_enable.is_checked
            bass.settings['bash.update_check.enabled'] = new_uc_on
        # Cooldown (hours)
        if self._is_changed('update_check_cooldown'):
            new_cooldown = self._update_check_cooldown.spinner_value
            bass.settings['bash.update_check.cooldown'] = new_cooldown
        # Temporary Folder
        if self._is_changed('wb_temp_dir'):
            new_temp_dir = self._temp_folder_path.text_content
            bass.settings['bash.temp_dir'] = new_temp_dir
            self._request_restart(_('Temporary Folder'))
        # Show Global Menu
        if self._is_changed('global_menu_state'):
            new_gm_state = self._global_menu_options[
                self._global_menu_dropdown.get_value()]
            bass.settings['bash.global_menu'] = new_gm_state
            Link.Frame.refresh_global_menu_visibility()
        # Restore Scroll Positions on Start
        if self._is_changed(u'res_scroll_on'):
            new_res_scroll = self._restore_scroll_checkbox.is_checked
            bass.settings[u'bash.restore_scroll_positions'] = new_res_scroll
        # Administrator Mode
        if self._is_changed(u'uac_restart'):
            self._request_restart(_(u'Administrator Mode'), [u'--uac'])
        super(GeneralPage, self).on_apply()

# Trusted Binaries ------------------------------------------------------------
class TrustedBinariesPage(_AFixedPage):
    """Change which binaries are trusted and which aren't."""
    def __init__(self, parent, page_desc):
        super(TrustedBinariesPage, self).__init__(parent, page_desc)
        self._binaries_list = DoubleListBox(self,
            left_label=_(u'Trusted Binaries'),
            right_label=_(u'Untrusted Binaries'),
            left_btn_tooltip=_(u'Mark the selected binary as trusted.'),
            right_btn_tooltip=_(u'Mark the selected binary as untrusted.'))
        self._binaries_list.move_btn_callback = self._check_changed
        import_btn = OpenButton(self, _('Import…'), btn_tooltip=_(
            'Import list of allowed/disallowed binaries from a .txt file. '
            'This also allows more fine-grained control over trusted binary '
            'versions.'), on_click=self._import_lists)
        export_btn = SaveAsButton(self, _('Export…'), btn_tooltip=_(
            'Export list of allowed/disallowed binaries to a .txt file. This '
            'also allows more fine-grained control over trusted binary '
            'versions.'), on_click=self._export_lists)
        self._populate_binaries()
        VLayout(border=6, spacing=4, item_expand=True, items=[
            self._page_desc_label,
            HorizontalLine(self),
            (self._binaries_list, LayoutOptions(weight=1)),
            HLayout(spacing=4, items=[Stretch(), import_btn, export_btn]),
        ]).apply_to(self)

    def _check_changed(self):
        good_changed = self._binaries_list.left_items != list(bass.settings[
            u'bash.installers.goodDlls'])
        bad_changed = self._binaries_list.right_items != list(bass.settings[
            u'bash.installers.badDlls'])
        self._mark_changed(self, good_changed or bad_changed)
        self.update_layout()

    def _export_lists(self):
        textDir = bass.dirs[u'patches']
        textDir.makedirs()
        #--File dialog
        title = _(u'Export list of allowed/disallowed plugin DLLs to:')
        file_ = bush.game.Se.se_abbrev + u' ' + _(u'DLL permissions') + u'.txt'
        textPath = FileSave.display_dialog(self, title=title,
            defaultDir=textDir, defaultFile=file_, wildcard=u'*.txt')
        if not textPath: return
        with textPath.open(u'w', encoding=u'utf-8') as out:
            # Stick a header in there and include the version. Should always be
            # a comment anyways, but to be sure, put a '#' in front of it
            out.write(f"# {_('Exported by Wrye Bash v%(wb_version)s')}\n" % {
                'wb_version': bass.AppVersion})
            sect_head = [_('Binaries whose installation you have allowed'),
                         _('Binaries whose installation you have forbidden')]
            for sect_key, sec_head in zip(['goodDlls', 'badDlls'], sect_head):
                out.write(f'{sect_key} # {sect_head}\n')
                dll_dict = bass.settings[f'bash.installers.{sect_key}']
                if not dll_dict:
                    out.write(f'# {_("None")}\n')
                else:
                    for dll, versions in dll_dict.items():
                        out.write(f'dll: {dll}:\n')
                        for i, (v_name, v_size, v_crc) in enumerate(versions):
                            out.write(f"version {i:02d}: ['{v_name}', "
                                      f"{v_size:d}, {v_crc:d}]\n")

    def _import_lists(self):
        textDir = bass.dirs[u'patches']
        textDir.makedirs()
        #--File dialog
        defFile = f'{bush.game.Se.se_abbrev} {_("dll permissions")}.txt'
        title = _(u'Import list of allowed/disallowed plugin DLLs from:')
        textPath = FileOpen.display_dialog(self,title=title,
            defaultDir=textDir, defaultFile=defFile, wildcard=u'*.txt')
        if not textPath: return
        msg = _('Merge permissions from file with current dll permissions?')
        msg += '\n' + _("('No' Replaces current permissions instead.)")
        replace = not askYes(Link.Frame, msg, _('Merge permissions?'))
        def parse_path(s):
            """s was generated by a repr - so get rid of the u-prefix if it's
            there, drop the quotes and deal with path separators."""
            if s.startswith(u'u'):
                s = s[1:]
            return s[1:-1].replace(u'/', os.sep).replace(u'\\', os.sep)
        def parse_int(i):
            """i was generated by a repr - so get rid of the L-suffix if it's
            there and convert to int."""
            if i.endswith(u'L'):
                i = i[:-1]
            return int(i)
        try:
            with textPath.open_bom() as ins:
                good, bad = {}, {}
                current, dll = None, None
                for line in ins:
                    line = line.strip()
                    if line.startswith(u'goodDlls'):
                        current = good
                    elif line.startswith(u'badDlls'):
                        current = bad
                    elif line.startswith(u'dll:'):
                        if current is None:
                            raise SyntaxError(u'Missing "goodDlls" or '
                                              u'"badDlls" statement before '
                                              u'"dll" statement')
                        dll = line.split(u':',1)[1].strip().rstrip(u':')
                        if dll not in current: current[dll] = []
                    elif line.startswith(u'version'):
                        if dll is None:
                            raise SyntaxError(u'Missing "dll" statement '
                                              u'before "version" statement')
                        ver = line.split(u':',1)[1]
                        try:
                            # strip leading '[' and trailing ']' and any
                            # whitespace before split - see _export_lists
                            inst_name, inst_size, inst_crc = map(str.strip,
                                ver.rstrip()[1:-1].split(','))
                        except ValueError:
                            raise SyntaxError(u'Invalid format: expected '
                                              u'"version: [name, size, crc]"')
                        current[dll].append((
                            parse_path(inst_name), parse_int(inst_size),
                            parse_int(inst_crc)))
            if not replace:
                good = good.keys() | set(self._binaries_list.left_items)
                bad = bad.keys() | set(self._binaries_list.right_items)
            self._binaries_list.left_items = sorted(good)
            self._binaries_list.right_items = sorted(bad)
        except UnicodeError:
            msg = _('Wrye Bash could not load %(import_file)s, because it '
                    'is not saved in UTF-8 format. Please resave it in UTF-8 '
                    'format and try again.') % {'import_file': textPath}
            showError(self, msg)
        except SyntaxError:
            deprint(f'Error reading {textPath}', traceback=True)
            msg = _('Wrye Bash could not load %(import_file)s, because '
                    'there was an error in the format of the file.') % {
                'import_file': textPath}
            showError(self, msg)
        finally:
            self._check_changed()

    def on_apply(self):
        def merge_versions(dll_source, target_dict, source_dict):
            """Helper function to merge versions for each DLL in dll_source
            from source_dict into target_dict. Can't just use sets for this
            since lists aren't hashable."""
            for d in dll_source:
                # Merge the new good versions with the old ones, if any
                prev_vers = target_dict.get(d, [])
                new_vers = [x for x in source_dict[d] if x not in prev_vers]
                target_dict[d] = prev_vers + new_vers
                # Finally, remove the entry from the dict it was previously in
                del source_dict[d]
        bad_dlls_dict = bass.settings[u'bash.installers.badDlls']
        good_dlls_dict = bass.settings[u'bash.installers.goodDlls']
        # Determine which have been moved to/from the bad DLLs list
        new_bad = set(self._binaries_list.right_items)
        bad_added = new_bad - bad_dlls_dict.keys()
        bad_removed = bad_dlls_dict.keys() - new_bad
        merge_versions(dll_source=bad_added, target_dict=bad_dlls_dict,
            source_dict=good_dlls_dict)
        merge_versions(dll_source=bad_removed, target_dict=good_dlls_dict,
            source_dict=bad_dlls_dict)
        # Force BAIN to update its good/bad caches
        bosh.bain.Installer.badDlls(force_recalc=True)
        bosh.bain.Installer.goodDlls(force_recalc=True)
        self._mark_changed(self, False)

    def _populate_binaries(self):
        self._binaries_list.left_items = list(bass.settings[
            u'bash.installers.goodDlls'])
        self._binaries_list.right_items = list(bass.settings[
            u'bash.installers.badDlls'])

    @staticmethod
    def should_appear():
        # Currently we only allow a few special types of binaries
        return bool(bush.game.Sd.sd_abbrev or
                    bush.game.Se.se_abbrev or
                    bush.game.Sp.sp_abbrev)

# Status Bar ------------------------------------------------------------------
_user_launchers = {}
def user_launchers() -> dict:
    """Return the per-user launcher settings, from launchers.json beside
    boot-settings.toml, which every game and install reads: {'predefined'|
    'custom': {uid: {key: value}}, 'hidden': {uid}} - the values the user
    changed for the predefined launchers, the custom launchers of every game
    and the global launchers hidden in every game. The keys this version
    does not know are kept."""
    if not _user_launchers:
        _user_launchers.update(predefined={}, custom={}, hidden=())
        json_path = bass.dirs['user_config'].join('launchers.json')
        try: # utf-8-sig: text editors may add a BOM
            with open(json_path.s, encoding='utf-8-sig') as ins:
                _user_launchers.update(json.load(ins))
        except FileNotFoundError: pass
        except ValueError: # moved aside, not overwritten - as BashSettings
            cor_path = json_path + f' ({bolt.timestamp()}).corrupted'
            deprint(f'Unable to load {json_path} (moved to '
                    f'"{cor_path.tail}")', traceback=True)
            json_path.moveTo(cor_path)
        _user_launchers['hidden'] = {*_user_launchers['hidden']}
    return _user_launchers

def save_user_launchers():
    """Write the per-user launcher settings out - on every change, so that a
    crash does not lose them."""
    (conf_dir := bass.dirs['user_config']).makedirs()
    with open(tmp_json := conf_dir.join('launchers.json.tmp').s, 'w',
              encoding='utf-8') as out:
        json.dump(user_launchers() | {'hidden': sorted(
            user_launchers()['hidden'])}, out, indent=1)
    os.replace(tmp_json, conf_dir.join('launchers.json').s)

def launcher_settings(uid, custom=True) -> dict[str, dict[str, str]]:
    """Return where the settings of the launcher uid are kept, as {uid: {key:
    value}} - per user, but for the custom launchers of this game only, which
    BashSettings keeps per platform: the paths picked on Windows make no
    sense on Linux and vice versa, should the two share My Games. A new
    custom launcher is one of every game."""
    # mutating them is enough for bolt.Settings.save or save_user_launchers
    game_set = bass.settings['bash.launchers.custom'].setdefault(
        bolt.os_name, {})
    return game_set if custom and uid in game_set else user_launchers()[
        'custom' if custom else 'predefined']

class StatusBarPage(_AScrollablePage):
    """Add, edit and remove the status bar launchers, hide the status bar
    buttons and set their icon size and tooltips."""
    _setting_ids = {'app_ver', 'icon_size'}
    # the order of the types of buttons in the list
    _type_order = {'predefined': 0, 'custom': 1, 'other': 2}

    def __init__(self, parent, page_desc):
        super().__init__(parent, page_desc)
        # the uid of the launcher displayed in the text fields, if any
        self._selected_launcher: str | None = None
        # create the widgets in layout order, which the Tab key follows
        shown = bass.settings['bash.launchers.shown']
        self._filter_checks = {f_key: CheckBox(self, f_label,
            chkbx_tooltip=f_tooltip, checked=shown[f_key],
            on_check=lambda checked, k=f_key: self._on_filter(k, checked))
            for f_key, f_label, f_tooltip in (
                ('predefined', _('Predefined'),
                 _('Show the launchers that come with Wrye Bash.')),
                ('custom', _('Custom'), _('Show the launchers you added.')),
                ('other', _('Other Buttons'), _('Show the status bar buttons '
                                                'that are not launchers.')),
                ('hidden', _('Hidden'),
                 _('Show the buttons that are hidden on the status bar.')),
                ('not_found', _('Not Found'), _(
                    'Show the launchers whose application was not found.')))}
        # the launchers, with their icons - the items are keyed by uid
        self._launcher_listbox = ImageListBox(self,
            on_select_none=self._cleanup,
            on_select=self._handle_launcher_selected)
        # Name, path and args - Enter in them saves the launcher, if it can be
        # saved: OK would drop the edit
        def _save_on_enter():
            if self._save_launcher_btn.enabled: self._save_launcher()
        self._launcher_name_txt = TextField(self, hint=_('Launcher name'),
                                            on_enter=_save_on_enter)
        self._launcher_name_txt.tooltip = _('Launcher name')
        self._launcher_path = FilePicker(self, hint=_('Path to application'),
                                         on_enter=_save_on_enter)
        self._launcher_path.button.tooltip = _('Select a file to launch.')
        self._launcher_path.text_field.tooltip = _('Path to file')
        self._launcher_args_txt = TextField(self, on_enter=_save_on_enter,
                                            hint=_('Command line arguments'))
        self._launcher_args_txt.tooltip = _('Command line arguments')
        self._launcher_start_in = DirPicker(self, on_enter=_save_on_enter,
            hint=_('The folder of the application if empty'))
        self._launcher_start_in.button.tooltip = _(
            'Select the folder to start the application in.')
        self._launcher_icon = FilePicker(self, wildcard=_('Icons') + ' (*.ico;'
            '*.png;*.svg;*.exe;*.dll;*.icl;*.cpl;*.ocx)|*.ico;*.png;*.svg;'
            '*.exe;*.dll;*.icl;*.cpl;*.ocx', hint=_(
            'The usual icon if empty - add ",index" for an exe or dll'),
            on_enter=_save_on_enter)
        self._launcher_icon.button.tooltip = _(
            'Select an icon, or an exe or dll whose icon to use.')
        self._hide_chk = CheckBox(self, _('Hide on the status bar'),
            chkbx_tooltip=_('Hide the selected button.'),
            on_check=self._on_hide)
        self._save_launcher_btn = SaveButton(self, btn_label=_('Save'),
            btn_tooltip=_('Save currently selected launcher.'),
            on_click=self._save_launcher)
        self._remove_launcher_btn = Button(self, btn_label=_('Remove'),
            btn_tooltip=_('Remove currently selected launcher.'),
            on_click=self._remove_or_reset)
        self._new_launcher_btn = Button(self, btn_label=_('New'),
            btn_tooltip=_('Clear the fields, to add a new launcher.'),
            on_click=self._cleanup)
        # applied with the OK and Apply buttons, unlike the ones above
        self._icon_size_dropdown = DropDown(self,
            value=str(bass.settings['bash.statusbar.iconSize']),
            choices=['16', '24', '32'], dd_tooltip=_(
                'Sets the status bar icons to the selected size in pixels.'))
        self._icon_size_dropdown.on_combo_select.subscribe(
            lambda new_size: self._mark_setting_changed('icon_size',
                int(new_size) != bass.settings['bash.statusbar.iconSize']))
        self._show_app_ver_chk = CheckBox(self, _('Show App Version'),
            chkbx_tooltip=_('Show/hide version numbers for buttons on the '
                            'status bar.'),
            checked=bass.settings['bash.statusbar.showversion'],
            on_check=lambda checked: self._mark_setting_changed('app_ver',
                checked != bass.settings['bash.statusbar.showversion']))
        # that's it, time to build the list
        self._cleanup()
        self._populate_launcher_listbox()
        # finish drawing page
        VLayout(border=6, spacing=4, item_expand=True, items=[
            self._page_desc_label,
            HorizontalLine(self),
            HLayout(spacing=6, items=[Label(self, _('Show:')),
                                      *self._filter_checks.values()]),
            (self._launcher_listbox, LayoutOptions(weight=1)),
            HorizontalLine(self),
            GridLayout(h_spacing=4, v_spacing=4, stretch_cols=[1],
                item_expand=True, items=[
                    ((Label(self, label), LayoutOptions(expand=False)), field)
                    for label, field in ((_('Name:'), self._launcher_name_txt),
                        (_('Application path:'), self._launcher_path),
                        (_('Command line arguments:'),
                         self._launcher_args_txt),
                        (_('Start in:'), self._launcher_start_in),
                        (_('Icon path:'), self._launcher_icon))]),
            self._hide_chk,
            HLayout(spacing=4, item_expand=True, items=[
                self._save_launcher_btn,
                self._remove_launcher_btn,
                self._new_launcher_btn]),
            HorizontalLine(self),
            HLayout(spacing=6, items=[Label(self, _('Icon Size:')),
                self._icon_size_dropdown, self._show_app_ver_chk]),
        ]).apply_to(self)
        # the page scrolls below this - set after the layout, which resets it
        self._launcher_listbox.set_min_size(-1, 80)

    def _cleanup(self):
        """Select no launcher - the text fields are then for a new one."""
        self._selected_launcher = None
        self._launcher_listbox.select_none()
        self._set_remove_button(False)
        self._set_textfields(edit_name=True, edit_path=True, edit_rest=True)
        self._hide_chk.is_checked = False
        self._hide_chk.enabled = False

    def _set_remove_button(self, enabled, btn_label=_('Remove'),
            btn_tooltip=_('Remove currently selected launcher.')):
        """Turn the Remove button into a Remove or a Reset button."""
        self._remove_launcher_btn.button_label = btn_label
        self._remove_launcher_btn.tooltip = btn_tooltip
        self._remove_launcher_btn.enabled = enabled

    def _set_textfields(self, name='', path='', args='', start_in='', icon='',
                        *, edit_name=False, edit_path=False, edit_rest=False):
        """Display the specified launcher details - a launcher can be saved if
        any of them is editable."""
        for txt_field, txt, editable in (
                (self._launcher_name_txt, name, edit_name),
                (self._launcher_path.text_field, path, edit_path),
                (self._launcher_args_txt, args, edit_rest),
                (self._launcher_start_in.text_field, start_in, edit_rest),
                (self._launcher_icon.text_field, icon, edit_rest)):
            txt_field.text_content = txt
            txt_field.editable = editable
        self._launcher_path.button.enabled = edit_path
        self._launcher_start_in.button.enabled = edit_rest
        self._launcher_icon.button.enabled = edit_rest
        self._save_launcher_btn.enabled = edit_path or edit_rest

    @staticmethod
    def _launcher_fields(launcher, launcher_set) -> dict[str, str]:
        """Return the path, arguments, start in folder and icon of launcher as
        displayed - the ones in its launcher_set, else its defaults."""
        return {'path': launcher.app_path.s, 'start_in': '', 'icon': '',
                'args': join_launcher_args(launcher.exe_args)} | launcher_set

    def _on_hide(self, checked):
        Link.Frame.statusBar.toggle_buttons_visible(**{'hide_ids' if checked
            else 'unhide_ids': [self._selected_launcher]})
        save_user_launchers()
        self._populate_launcher_listbox(keep_selection=True)

    def _on_filter(self, filter_key, checked):
        bass.settings['bash.launchers.shown'][filter_key] = checked
        self._populate_launcher_listbox(keep_selection=True)

    def on_apply(self):
        if self._is_changed('app_ver'):
            bass.settings['bash.statusbar.showversion'] ^= True
            BashStatusBar.set_tooltips()
        if self._is_changed('icon_size'):
            new_icon_size = int(self._icon_size_dropdown.get_value())
            bass.settings['bash.statusbar.iconSize'] = new_icon_size
            # hot switch icon sizes crashes for some reason, ask for a restart
            self._request_restart(_('Icon Size: %(new_icon_size)d') % {
                'new_icon_size': new_icon_size})
        super().on_apply()

    def _populate_launcher_listbox(self, keep_selection=False):
        """List the predefined launchers, then the custom ones, then the other
        status bar buttons that can be hidden, by name - the types of buttons
        the filters exclude are skipped. The hidden ones are in italics, the
        not found ones greyed out. If keep_selection is True, select the
        displayed launcher again, if still listed, else return to the normal
        view."""
        shown = bass.settings['bash.launchers.shown']
        launchers = []
        for launcher_uid, launcher in BashStatusBar.all_sb_links.items():
            if not hasattr(launcher, 'app_cli'): # not an AppButton
                if not (launcher.canHide and launcher.allow_create()):
                    continue
                button_type, label = 'other', launcher.sb_button_tip
            elif launcher.is_custom:
                button_type, label = 'custom', _(
                    '[Custom] %(launcher_name)s') % {
                    'launcher_name': launcher_uid}
            # skip the launchers that do not apply - see searched
            elif launcher.allow_create() or launcher.searched:
                button_type, label = 'predefined', launcher.app_name
            else:
                continue
            if not shown[button_type]: continue
            if (hidden := launcher_uid in launcher.hide_set()) and not shown[
                    'hidden']: continue
            if (not_found := not launcher.allow_create()) and not shown[
                    'not_found']: continue
            launchers.append(((self._type_order[button_type], label.lower()),
                (launcher_uid, label, launcher.list_image(), not_found,
                 hidden)))
        launchers.sort(key=lambda x: x[0])
        self._launcher_listbox.set_items(item for _key, item in launchers)
        if keep_selection and (selected := self._selected_launcher):
            # quietly - so we keep any edits in the text fields
            with self._launcher_listbox.on_item_selected.pause_subscription(
                    self._handle_launcher_selected):
                if self._launcher_listbox.select_key(selected):
                    return
            self._cleanup()

    def _handle_launcher_selected(self, selected_str):
        self._selected_launcher = selected_str
        launcher = BashStatusBar.all_sb_links[selected_str]
        self._hide_chk.enabled = launcher.canHide
        self._hide_chk.is_checked = selected_str in launcher.hide_set()
        if not hasattr(launcher, 'app_cli'): # not a launcher, can be hidden
            self._set_textfields(launcher.sb_button_tip)
            self._set_remove_button(False)
            return
        # the predefined launchers keep their name, and their path unless we
        # search for it - the ones not created by app_button_factory (the
        # game's and the CK) can't be edited at all, nor have a record
        fields = self._launcher_fields(launcher, launcher_set := (
            launcher_settings(selected_str, launcher.is_custom).get(
                selected_str, {}) if launcher.recreate else {}))
        self._set_textfields(selected_str if launcher.is_custom else
            launcher.app_name, fields['path'], fields['args'],
            fields['start_in'], fields['icon'], edit_name=launcher.is_custom,
            edit_path=launcher.is_custom or launcher.searched,
            edit_rest=launcher.recreate is not None)
        if launcher.is_custom:
            self._set_remove_button(True)
        else: # predefined - can be reset once changed
            self._set_remove_button(bool(launcher_set), _('Reset'),
                                    _('Use the defaults of this launcher.'))

    def _save_launcher(self):
        from .app_buttons import AppButton, split_icon_location
        launcher_name = self._launcher_name_txt.text_content.strip()
        entered = {k: txt.text_content.strip() for k, txt in (
            ('path', self._launcher_path.text_field),
            ('args', self._launcher_args_txt),
            ('start_in', self._launcher_start_in.text_field),
            ('icon', self._launcher_icon.text_field))}
        for k in ('path', 'start_in', 'icon'): # Copy as path quotes them
            entered[k] = entered[k].replace('"', '') # before ,index too
        # naming a new launcher after a predefined one (the filters may hide
        # it) edits that one - its fields left empty, but the path, are kept
        homonym = BashStatusBar.all_sb_links.get(launcher_name)
        if (selected := self._selected_launcher) is None and getattr(homonym,
                'searched', False):
            selected = launcher_name
            entered = self._launcher_fields(homonym, launcher_settings(
                selected, False).get(selected, {})) | {k: v for k, v in
                entered.items() if v or k == 'path'}
        if selected is None: # a new one
            launcher, shown = None, {}
            launchers = launcher_settings(launcher_name)
        else:
            launcher = BashStatusBar.all_sb_links[selected]
            launchers = launcher_settings(selected, launcher.is_custom)
            shown = self._launcher_fields(launcher,
                                          launchers.get(selected, {}))
        path, start_in, icon = map(entered.get, ('path', 'start_in', 'icon'))
        def _relative(k): # the checks below resolve it against our working
            # dir - set_cwd and GuiImage (for icons) would not
            if not (v := entered[k]) or v == shown.get(k): return False
            return not os.path.isabs(
                split_icon_location(v)[0] if k == 'icon' else v)
        for invalid, error_msg in (
                (not (launcher_name and path),
                 _('Launcher name and path cannot be empty.')),
                (any(map(_relative, ('path', 'start_in', 'icon'))),
                 _('Please use absolute paths.')),
                # an unchanged path may be missing (a not found predefined one)
                (path != shown.get('path') and not pathlib.Path(path).exists(),
                 _('The provided path is invalid.')),
                (start_in and not pathlib.Path(start_in).is_dir(),
                 _('The Start in folder does not exist.')),
                (icon and not pathlib.Path(
                    split_icon_location(icon)[0]).is_file(),
                 _('The icon file does not exist.'))):
            if invalid:
                showError(self, error_msg)
                return
        try:
            split_launcher_args(entered['args'])
        except ValueError as e: # e.g. No closing quotation
            showError(self, _('Invalid command line arguments: '
                              '%(args_error)s') % {'args_error': e})
            return
        if launcher and not launcher.is_custom: # store what is not default
            launchers.pop(selected, None)
            new_launcher = launcher.recreate() # with its defaults
            defaults = self._launcher_fields(new_launcher, {})
            if new_set := {k: v for k, v in entered.items() if
                           v != defaults[k]}:
                launchers[selected] = new_set
                new_launcher = launcher.recreate()
        else:
            if launcher_name != selected and homonym is not None:
                showError(self, (_('A launcher named %(launcher_name)s '
                    'already exists.') if getattr(homonym, 'is_custom',
                    False) else _('Wrye Bash uses the name %(launcher_name)s '
                    'for one of its buttons - please pick another.')) % {
                    'launcher_name': launcher_name})
                return
            launchers.pop(selected, None) # it may have been renamed
            launchers[launcher_name] = {k: v for k, v in entered.items() if v}
            new_launcher = AppButton.app_button_factory(uid=launcher_name)
        if launcher:
            Link.Frame.statusBar.replace_button(selected, new_launcher)
        else:
            Link.Frame.statusBar.add_buttons(new_launcher)
        save_user_launchers()
        self._cleanup()
        self._handle_launcher_selected(new_launcher.uid)
        self._populate_launcher_listbox(keep_selection=True)

    def _remove_or_reset(self):
        selected = self._selected_launcher
        if not (launcher := BashStatusBar.all_sb_links[selected]).is_custom:
            del launcher_settings(selected, False)[selected] # reset
            Link.Frame.statusBar.replace_button(selected, launcher.recreate())
            save_user_launchers()
            self._handle_launcher_selected(selected)
            self._populate_launcher_listbox(keep_selection=True)
            return
        # remove
        if not askYes(self, _('Are you sure?'), title=_('Remove Launcher'),
                      default_is_yes=False):
            # user canceled in confirm dialog
            return
        del launcher_settings(selected)[selected]
        Link.Frame.statusBar.remove_buttons(selected)
        save_user_launchers()
        self._cleanup()
        self._populate_launcher_listbox()

# Page Definitions ------------------------------------------------------------
_settings_pages = {
    _(u'Appearance'): {
        _(u'Colors'): ColorsPage,
        _(u'Language'): LanguagePage,
        _('Miscellaneous'): MiscAppearancePage,
    },
    _(u'Backups'): BackupsPage,
    _(u'Confirmations'): ConfirmationsPage,
    _(u'General'): GeneralPage,
    _('Status Bar'): StatusBarPage,
    _(u'Trusted Binaries'): TrustedBinariesPage,
}

_page_descriptions = {
    _(u'Appearance'):
        _(u'Personalize various aspects of how Wrye Bash looks, including '
          u'colors and some GUI options.'),
    _(u'Appearance') + u'/' + _(u'Colors'):
        _(u'Change colors of various GUI components.'),
    _('Appearance') + '/' + _('Language'):
        _('Change the language that Wrye Bash is displayed in.'),
    _('Appearance') + '/' + _('Miscellaneous'):
        _('Change various miscellaneous appearance settings.'),
    _(u'Backups'):
        _(u'Create, manage and restore backups of Wrye Bash settings and '
          u'other data. Click on a backup to manage it.'),
    _(u'Confirmations'):
        _(u"Enable or disable popups with a 'Don't show this in the future' "
          u'option.'),
    _(u'General'):
        _(u'Change various general settings.'),
    _('Status Bar'):
        _('Manage the status bar launchers, hide its buttons and change '
          'how they look.'),
    _(u'Trusted Binaries'):
        _(u'Change which binaries (DLLs, EXEs, etc.) you trust. Untrusted '
          u'binaries will be skipped by BAIN when installing packages.')
}

# Anchor refs into the WB Advanced Readme
_page_anchors = defaultdict(lambda: u'settings', {
    _(u'Appearance') + u'/' + _(u'Colors'): u'settings-appearance-colors',
    _(u'Appearance') + u'/' + _(u'Language'): u'settings-appearance-language',
    _('Appearance') + '/' + _('Miscellaneous'): 'settings-appearance-misc',
    _('Status Bar'): 'settings-appearance-status-bar',
    _(u'Backups'): u'settings-backups',
    _(u'Confirmations'): u'settings-confirmations',
    _(u'General'): u'settings-general',
    _(u'Trusted Binaries'): u'settings-trusted-binaries',
})
