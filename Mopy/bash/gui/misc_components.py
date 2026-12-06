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
"""This module houses GUI classes that did not fit anywhere else. Once similar
classes accumulate in here, feel free to break them out into a module."""
from __future__ import annotations

__author__ = u'nycz, Infernio, Utumno'

import datetime
import os
import re
from collections import defaultdict
from enum import Enum, auto
from itertools import chain

import wx as _wx
import wx.adv as _adv
from wx.grid import Grid

from .base_components import Color, WithCharEvents, WithMouseEvents, \
    _AComponent, _AEvtHandler
from .buttons import ImageButton
from .events import EventResult
from .functions import copy_text_to_clipboard, read_from_clipboard
from .images import GuiImage
from .menus import Links
from .text_components import TextField
from ..bolt import dict_sort
from ..paths import Path

# Pictures --------------------------------------------------------------------
class Picture(_AComponent):
    """Picture panel."""

    def __init__(self, parent, width, height, style=_wx.BORDER_SUNKEN,
                 background=_wx.MEDIUM_GREY_BRUSH):
        super().__init__(parent, style=style)
        # wx makes a size passed on creation the minimum size of the window
        self._native_widget.SetSize((width, height))
        self._native_widget.SetBackgroundStyle(_wx.BG_STYLE_CUSTOM)
        self._gui_bitmap = None
        self.background = self._get_brush(
            background or self._native_widget.GetBackgroundColour())
        #--Events
        self._on_paint = self._evt_handler(_wx.EVT_PAINT, skip=False)
        self._on_paint.subscribe(self._handle_paint)
        self._on_size = self._evt_handler(_wx.EVT_SIZE)
        self._on_size.subscribe(self._handle_resize)
        self._handle_resize()

    def SetBackground(self, background):
        self.background = self._get_brush(background)
        self._handle_resize()

    @staticmethod
    def _get_brush(background):
        if isinstance(background, Color):
            background = background.to_rgba_tuple()
        if isinstance(background, tuple):
            background = _wx.Colour(*background)
        if isinstance(background, _wx.Colour):
            background = _wx.Brush(background)
        return background

    def set_bitmap(self, bmp):
        """Set the bitmap on the native_widget and return the wx object for
        caching"""
        if isinstance(bmp, Path):
            bmp = (bmp.is_file() and GuiImage.from_path(bmp)) or None
        if bmp is not None:
            bmp = self._resolve(bmp)
            # If bmp comes from a BmpFromStream, this will be a bitmap; if it
            # comes from a _BmpFromPath, it will be a bitmap bundle (with only
            # one bitmap in it)
            if isinstance(bmp, _wx.BitmapBundle):
                bmp = bmp.GetBitmap(bmp.GetDefaultSize())
        self._gui_bitmap = bmp
        self._handle_resize()
        return self._gui_bitmap

    def _handle_resize(self):
        """Redraw the buffer we paint, which keeps resizing free of flicker:
        our bitmap scaled to fit, on our background. Scaling goes through a
        wx.Image, the one that can be resampled - as in wx.Bitmap.Rescale,
        that picks the nearest pixel though."""
        # the buffer is painted on our client area, inside our border
        x, y = (max(1, s) for s in self._native_widget.GetClientSize())
        self.buffer = _wx.Bitmap(x,y)
        dc = _wx.MemoryDC(self.buffer)
        # Draw
        dc.SetBackground(self.background)
        dc.Clear()
        if self._gui_bitmap is not None:
            old_x,old_y = self._gui_bitmap.GetSize()
            scale = min(x / old_x, y / old_y)
            new_x = max(1, int(old_x * scale)) # wx asserts on rescaling to 0
            new_y = max(1, int(old_y * scale))
            pos_x = max(0,x-new_x)/2
            pos_y = max(0,y-new_y)/2
            image = self._gui_bitmap.ConvertToImage()
            image.Rescale(new_x, new_y, _wx.IMAGE_QUALITY_HIGH)
            dc.DrawBitmap(_wx.Bitmap(image), int(pos_x), int(pos_y))
        del dc
        self._native_widget.Refresh()
        self._native_widget.Update()

    def _handle_paint(self):
        _wx.BufferedPaintDC(self._native_widget, self.buffer) # paints it

class PictureWithCursor(Picture, WithMouseEvents):
    bind_lclick_double = bind_middle_up = True

    def set_bitmap(self, bmp):
        # Don't want the bitmap to resize until we call self.Layout()
        with self.pause_drawing():
            img = super(PictureWithCursor, self).set_bitmap(bmp)
            self._native_widget.SetCursor(
                _wx.Cursor(_wx.CURSOR_MAGNIFIER if img else _wx.CURSOR_ARROW))
        return img

# Lines -----------------------------------------------------------------------
class _ALine(_AComponent):
    """Abstract base class for simple graphical lines."""
    _line_style = None # override in subclasses
    _native_widget: _wx.StaticLine

    def __init__(self, parent):
        super(_ALine, self).__init__(parent, style=self._line_style)

class HorizontalLine(_ALine):
    """A simple horizontal line."""
    _line_style = _wx.LI_HORIZONTAL

class VerticalLine(_ALine):
    """A simple vertical line."""
    _line_style = _wx.LI_VERTICAL

# Tables ----------------------------------------------------------------------
class Table(WithCharEvents):
    """A component that displays data in a tabular manner, with useful
    extensions like Ctrl+C/Ctrl+V support built in. Note that it was not built
    to allow customizing the row labels, one of its central assumptions is that
    they are always ints."""
    _native_widget: Grid

    def __init__(self, parent, table_data, editable=True):
        """Creates a new Table with the specified parent and table data.

        :param parent: The object that this table belongs to. May be a wx
            object or a component.
        :param table_data: The data to show in the table. Maps column names to
            the data displayed in the column.
        :type table_data: dict[str, list[str]]
        :param editable: True if the user may edit the contents of the
            table."""
        super(Table, self).__init__(parent)
        # Verify that all columns are identically sized
        column_len = len(next(iter(table_data.values())))
        if any(len(column_data) != column_len for column_data
               in table_data.values()):
            raise SyntaxError(u'Table columns must all have the same size')
        if not all(table_data):
            raise SyntaxError('Table column labels must be nonempty strings')
        # Create the Grid, then populate it from table_data
        # Note order here and below - row, col is correct for wx
        self._native_widget.CreateGrid(column_len, len(table_data))
        # wx 3.3 grids start with no current cell - get_focused_cell needs one
        self._native_widget.SetGridCursor(0, 0)
        self._native_widget.EnableEditing(editable)
        self._label_to_col_index = {}
        for c, column_label in enumerate(table_data):
            self._label_to_col_index[column_label] = c
            self._native_widget.SetColLabelValue(c, column_label)
            for r, cell_label in enumerate(table_data[column_label]):
                self._native_widget.SetCellValue(r, c, cell_label)
        self._native_widget.AutoSize()
        self.on_key_up.subscribe(self._on_table_key_up)

    def _on_table_key_up(self, wrapped_evt):
        """Internal handler, implements copy and paste, select all, etc."""
        if wrapped_evt.is_cmd_down:
            kcode = wrapped_evt.key_code
            if kcode == ord(u'A'):
                if wrapped_evt.is_shift_down:
                    # Ctrl+Shift+A - unselect all cells
                    self._native_widget.ClearSelection()
                else:
                    # Ctrl+A - select all cells
                    self._native_widget.SelectAll()
            elif kcode == ord(u'C'):
                # Ctrl+C - copy contents of selected cells
                copy_text_to_clipboard(self._format_selected_cells(
                    self.get_selected_cells()))
            elif kcode == ord(u'V'):
                # Ctrl+V - paste contents of selected cells
                if not self._native_widget.IsEditable(): return
                parsed_clipboard = self._parse_clipboard_contents(
                    read_from_clipboard())
                if not parsed_clipboard:
                    from .popups import showWarning ##: circular import
                    showWarning(self, _('Could not parse the pasted contents '
                                        'as a valid table.'))
                    return
                self.edit_cells(parsed_clipboard)
                self._native_widget.AutoSize()

    def _format_selected_cells(self, sel_cells):
        """Formats the output of get_selected_cells into a human-readable
        format."""
        if not sel_cells:
            # None selected, just return the currently focused cell's value
            return self.get_focused_cell()
        elif len(sel_cells) == 1:
            # Selection is limited to a single column, format as a
            # newline-separated list
            sorted_cells = dict_sort(next(iter(sel_cells.values())),
                                     key_f=int)
            return u'\n'.join(t[1] for t in sorted_cells)
        else:
            # Here is where it gets ugly - we need to format a full table with
            # row/column separators, proper spacing and labels
            clip_text = []
            row_labels = set(chain.from_iterable(sel_cells.values()))
            # First calculate the maximum lengths we'll have to pad to - of
            # the cells and of the label of each column
            max_row_length = max(map(len, row_labels))
            max_col_lengths = {
                col_label: max(len(col_label), *map(len, col_cells.values()))
                for col_label, col_cells in sel_cells.items()}
            # We now have enough info to format the header, so do that
            first_header_line = u' ' * max_row_length + u' | '
            first_header_line += u' | '.join(l.ljust(max_col_lengths[l])
                                             for l in sel_cells)
            second_header_line = u'-' * (max_row_length + 1) + u'+'
            second_header_line += u'+'.join(u'-' * (max_col_lengths[l] + 2)
                                            for l in sel_cells)
            # Bit hacky - the last one doesn't have a trailing space
            second_header_line = second_header_line[:-1]
            clip_text.append(first_header_line)
            clip_text.append(second_header_line)
            # Finish off by formatting each row
            for row_label in sorted(row_labels, key=int):
                curr_line = row_label.ljust(max_row_length) + u' | '
                cell_vals = []
                for col_label, col_cells in sel_cells.items():
                    cell_vals.append(col_cells.get(row_label, u'').ljust(
                        max_col_lengths[col_label]))
                curr_line += u' | '.join(cell_vals)
                clip_text.append(curr_line)
            return u'\n'.join(l.rstrip() for l in clip_text)

    _complex_start = re.compile(r' +\|')
    def _parse_clipboard_contents(self, clipboard_contents):
        """Parses the specified clipboard contents into a dictionary
        containing instructions for how to edit the table."""
        # Note that we'll return {} whenever we detect a format error
        if not clipboard_contents: return {}
        ret_dict = defaultdict(dict)
        all_lines = clipboard_contents.splitlines()
        if self._complex_start.match(all_lines[0]):
            if len(all_lines) < 3: return {}
            # Still the most complex case, but much simpler than copying. We
            # need to parse the ASCII table, which will give us absolute
            # instructions on how to edit the real table
            col_labels = [x.strip() for x in all_lines[0].split(u'|')][1:]
            # Iterate over all rows, but skip the second line - only there for
            # human readability
            for row_line in all_lines[2:]:
                line_contents = [x.strip() for x in row_line.split(u'|')]
                if len(line_contents) < len(col_labels) + 1: return {}
                row_label = line_contents[0]
                # Iterate over each cell in the current row, but check if
                # there's a value in the cell before storing it (we don't want
                # to override cells the user didn't originally select)
                for i, cell_value in enumerate(line_contents[1:]):
                    if cell_value:
                        ret_dict[col_labels[i]][row_label] = cell_value
        else:
            # Pasting a list is always relative to the focused cell
            ##: As a 'fun' project: take the current selection into account
            focused_col = self.get_focused_column()
            focused_row = self._native_widget.GetGridCursorRow() + 1
            for r, cell_value in enumerate(all_lines):
                ret_dict[focused_col][str(focused_row + r)] = cell_value
        return ret_dict

    def get_cell_value(self, col_label, row_label):
        """Returns the value of the cell at the specified row and column."""
        return self._native_widget.GetCellValue(
            int(row_label) - 1, self._label_to_col_index[col_label])

    def set_cell_value(self, col_label, row_label, cell_value):
        """Sets the value of the cell at the specified row and column to the
        specified value."""
        self._native_widget.SetCellValue(
            int(row_label) - 1, self._label_to_col_index[col_label],
            cell_value)

    def get_focused_cell(self):
        """Returns the value of the focused cell."""
        return self._native_widget.GetCellValue(
            self._native_widget.GetGridCursorRow(),
            self._native_widget.GetGridCursorCol())

    def get_focused_column(self):
        """Returns the label of the focused column."""
        return self._native_widget.GetColLabelValue(
            self._native_widget.GetGridCursorCol())

    def get_selected_cells(self):
        """Returns a dict of dicts, mapping column labels to row labels to cell
        values for all cells that have been selected by the user."""
        # May seem inefficient, but the alternative is incredibly complex; plus
        # this takes < 1/2s for a table with several thousand entries
        sel_dict = defaultdict(dict)
        for c in range(self._native_widget.GetNumberCols()):
            col_label = self._native_widget.GetColLabelValue(c)
            for r in range(self._native_widget.GetNumberRows()):
                if self._native_widget.IsInSelection(r, c):
                    sel_dict[col_label][str(r + 1)] = (
                        self._native_widget.GetCellValue(r, c))
        return sel_dict

    def edit_cells(self, cell_edits):
        """Applies a series of as described by the specified dict mapping
        column labels to row labels to cell values."""
        for col_label, target_cells in cell_edits.items():
            for row_label, target_val in target_cells.items():
                # Skip any that would go out of bounds
                if int(row_label) - 1 < self._native_widget.GetNumberRows():
                    self.set_cell_value(col_label, row_label, target_val)

# Date and Time ---------------------------------------------------------------
class DatePicker(_AComponent):
    """Component that lets users pick a date.

    Events:
     - on_picker_changed(): Posted when the date in this picker is changed."""
    _native_widget: _adv.CalendarCtrl

    def __init__(self, parent):
        super().__init__(parent)
        self.on_picker_changed = self._evt_handler(
            _adv.EVT_CALENDAR_SEL_CHANGED)

    def get_date(self) -> datetime.date:
        """Returns the chosen date as a datetime.date object."""
        wx_date = self._native_widget.GetDate() # its months start at 0
        return datetime.date(wx_date.GetYear(), wx_date.GetMonth() + 1,
                             wx_date.GetDay())

    def set_date(self, new_date: datetime.date):
        """Sets the currently selected date in this date picker to the
        specified datetime.date object."""
        self._native_widget.SetDate(self._py_date_to_wx(new_date))

    def set_date_range(self, *, lower_limit: datetime.date | None = None,
            upper_limit: datetime.date | None = None):
        """Sets the range of dates from which dates may be selected in this
        date picker. If one of the limits is None, indicates that no limit in
        that direction should exist."""
        self._native_widget.SetDateRange(self._py_date_to_wx(lower_limit),
            self._py_date_to_wx(upper_limit))

    def set_posix_range(self):
        """Sets a lower limit on valid dates of 1/1/1970. That way a POSIX
        timestamp can always be calculated for dates selected from this date
        picker."""
        self.set_date_range(lower_limit=datetime.date(1970, 1, 1))

    def _py_date_to_wx(self, py_date):
        """Helper for converting a Python datetime.date to a wx.DateTime."""
        if py_date is None:
            return _wx.DefaultDateTime
        # https://github.com/wxWidgets/Phoenix/issues/2300
        return _wx.DateTime.FromDMY(
            py_date.day, py_date.month - 1, py_date.year)

class TimePicker(_AComponent):
    """Component that lets users pick a time.

    Events:
     - on_picker_changed(): Posted when the time in this picker is changed."""
    _native_widget: _adv.TimePickerCtrl

    def __init__(self, parent):
        super().__init__(parent)
        self.on_picker_changed = self._evt_handler(_adv.EVT_TIME_CHANGED)

    def get_time(self) -> datetime.time:
        """Returns the chosen time as a datetime.time object."""
        return datetime.time(*self._native_widget.GetTime())

    def set_sel_time(self, new_time: datetime.time):
        """Sets the currently selected time in this time picker to the
        specified datetime.time object."""
        self._native_widget.SetTime(new_time.hour, new_time.minute,
            new_time.second)

class _PathPicker(_AComponent):
    """A component that allows picking a file or directory. Uses a text field
    and a button for browsing, both configurable."""
    _native_widget: _wx.FilePickerCtrl | _wx.DirPickerCtrl

    def __init__(self, parent, event_type, use_icon=True, *args, hint='',
                 on_enter=None, **kwargs):
        super().__init__(parent, *args, **kwargs)
        self.on_path_changed = self._evt_handler(event_type,
                                                 lambda e: [e.GetPath()])
        if use_icon:
            ##: Check this looks OK on GTK/OSX, based on the wxPython docs
            # the GTK widget might already have an icon and look odd
            bmp = _wx.ArtProvider.GetBitmap(_wx.ART_FOLDER_OPEN,_wx.ART_BUTTON)
            self.button._set_button_image(bmp)
        if hint: # needs use_text_ctrl
            self.text_field._set_hint(hint)
        if on_enter: # needs use_text_ctrl, made without TE_PROCESS_ENTER, so
            # the dialog would click its default button before we see Enter
            txt = self.text_field
            txt_native = txt._native_widget
            txt_native.SetWindowStyleFlag(txt_native.GetWindowStyleFlag() |
                                          _wx.TE_PROCESS_ENTER)
            # The key down, not EVT_TEXT_ENTER: on wxMSW the file name
            # completion of the field eats the Enter char, wx never sends it
            def _enter_down(key_code):
                if key_code in (_wx.WXK_RETURN, _wx.WXK_NUMPAD_ENTER):
                    on_enter()
                    return EventResult.FINISH # else wx clicks the default
            txt._evt_handler(_wx.EVT_KEY_DOWN, lambda e: [e.GetKeyCode()]
                             ).subscribe(_enter_down)

    def set_initial_directory(self, initial_dir: os.PathLike[str]) -> None:
        self._native_widget.SetInitialDirectory(os.fspath(initial_dir))

    @property
    def button(self) -> ImageButton:
        return ImageButton._wrap_object(self._native_widget.GetPickerCtrl())

    @property
    def text_field(self) -> TextField:
        return TextField._wrap_object(self._native_widget.GetTextCtrl())

class FilePicker(_PathPicker):
    _native_widget: _wx.FilePickerCtrl

    class FilePickerAction(Enum):
        OPEN = auto()
        SAVE = auto()

    def __init__(self, parent, dialog_title='', wildcard='', # all files
                 file_action=FilePickerAction.OPEN, use_text_ctrl=True,
                 overwrite_prompt=False, must_exist=True, change_cwd=False,
                 small_button=False, use_icon=True, hint='', on_enter=None):
        if file_action is self.FilePickerAction.OPEN:
            if not dialog_title:
                dialog_title = _('Open File')
            style = _wx.FLP_OPEN
        else:
            if not dialog_title:
                dialog_title = _('Save File')
            style = _wx.FLP_SAVE
        style |= _wx.FLP_USE_TEXTCTRL if use_text_ctrl else 0
        style |= _wx.FLP_OVERWRITE_PROMPT if overwrite_prompt else 0
        style |= _wx.FLP_FILE_MUST_EXIST if must_exist else 0
        style |= _wx.FLP_CHANGE_DIR if change_cwd else 0
        style |= _wx.FLP_SMALL if small_button else 0
        super().__init__(parent, _wx.EVT_FILEPICKER_CHANGED, use_icon,
            hint=hint, on_enter=on_enter, message=dialog_title,
            wildcard=wildcard, style=style)

class DirPicker(_PathPicker):
    _native_widget: _wx.DirPickerCtrl

    def __init__(self, parent, dialog_title=_('Select Directory'),
                 use_text_ctrl=True, must_exist=True, change_cwd=False,
                 small=False, use_icon=True, hint='', on_enter=None):
        style = _wx.DIRP_DIR_MUST_EXIST if must_exist else 0
        style |= _wx.DIRP_CHANGE_DIR if change_cwd else 0
        style |= _wx.DIRP_SMALL if small else 0
        style |= _wx.DIRP_USE_TEXTCTRL if use_text_ctrl else 0
        super().__init__(parent, _wx.EVT_DIRPICKER_CHANGED, use_icon,
            hint=hint, on_enter=on_enter, message=dialog_title, style=style)

# Other -----------------------------------------------------------------------
class GlobalMenu(_AEvtHandler):
    """A global menu bar that populates JIT by repopulating its contents right
    before the menu is opened by the user. The menus are called 'categories' to
    differentiate them from regular context menus."""
    _native_widget: _wx.MenuBar
    _categories: dict[str, _GMCategory]

    class _GMCategory(_wx.Menu):
        """wx-derived class used to differentiate between events on regular
        menus and categories and to provide the category label at runtime."""
        def __init__(self, cat_lbl: str):
            super().__init__()
            self.category_label = cat_lbl

    def __init__(self, frame):
        """:param frame: The frame to be the menu bar of - wx sends it the
            events of our menus and of the context menus popped in it. Its
            set_status_info shows the help of the menu items."""
        super().__init__() # no parent
        self._frame = frame
        self._category_handlers = {}
        menu_processor = lambda event: [event.GetMenu()]
        self._on_menu_opened = frame._evt_handler(_wx.EVT_MENU_OPEN,
            menu_processor)
        self._on_menu_closed = frame._evt_handler(_wx.EVT_MENU_CLOSE,
            menu_processor)
        # never skipped - wx would show the help in the first field too
        self._on_menu_highlight = frame._evt_handler(
            _wx.EVT_MENU_HIGHLIGHT_ALL, lambda event: [event.GetId()],
            skip=False)
        self._on_menu_opened.subscribe(self._handle_menu_opened)
        self._on_menu_closed.subscribe(self._handle_menu_closed)
        self._on_menu_highlight.subscribe(self._handle_menu_highlight)
        self._categories = {}

    def categories_equal(self, new_categories: list[str]):
        """Checks if the categories currently shown in the GUI match the
        specified ones."""
        return new_categories == [*self._categories]

    def register_category_handler(self, cat_label: str, cat_handler):
        """Registers the specified handler for the specified category. The
        handler should be a callback that will be given a _GMCategory instance,
        which it should populate with links."""
        self._category_handlers[cat_label] = cat_handler

    def release_bindings(self):
        """Releases the 'on menu' bindings used by this class and destroys its
        menu bar. You *must* call this if you want to replace the global menu
        at runtime."""
        self._on_menu_opened.unsubscribe(self._handle_menu_opened)
        self._on_menu_closed.unsubscribe(self._handle_menu_closed)
        self._on_menu_highlight.unsubscribe(self._handle_menu_highlight)
        # the frame only detaches the menu bar it replaces - later, as one of
        # our links may be what is replacing us
        native = self._native_widget
        _wx.CallAfter(lambda: native.IsAttached() or native.Destroy())

    def set_categories(self, all_categories: list[str]):
        """Creates dropdowns for all specified categories, discarding existing
        ones in the process. It has to be done like this to avoid changing the
        GUI's layout while categories are added to/removed from it."""
        self._categories = {c: self._GMCategory(c) for c in all_categories}
        self._native_widget.SetMenus([(m, self._escape(c))
                                      for c, m in self._categories.items()])

    def populate_immediately(self, menu_category: str, populate_cb):
        """Immediately populate the menu of the given category using the given
        callback."""
        self._populate_menu(self._categories[menu_category], populate_cb)

    def _handle_menu_opened(self, wx_menu):
        """Internal callback, does the heavy lifting. Also resets the status
        bar text, for the context menus too."""
        self._frame.set_status_info('')
        if not isinstance(wx_menu, self._GMCategory):
            return # skip all regular context menus that were opened
        # Need to set this, otherwise help text won't be shown
        Links.Popup = wx_menu
        try:
            populate_cb = self._category_handlers[wx_menu.category_label]
        except KeyError:
            raise RuntimeError(f"A GlobalMenu handler is missing for "
                               f"category '{wx_menu.category_label}'.")
        self._populate_menu(wx_menu, populate_cb)

    def _populate_menu(self, wx_menu: _wx.Menu, populate_cb):
        """Internal helper to populate a single menu."""
        # If we don't pause here, the GUI will flicker like crazy
        with self.pause_drawing():
            # Clear the menu and repopulate it. Have to do this JIT, since the
            # checked/enabled/appended state of links will depend on the
            # current state of WB itself.
            for old_menu_item in wx_menu.GetMenuItems():
                wx_menu.Unbind(_wx.EVT_MENU, old_menu_item) # see ItemLink
                wx_menu.DestroyItem(old_menu_item)
            populate_cb(wx_menu)

    def _handle_menu_closed(self, wx_menu):
        """Internal callback, needed to correctly handle help text. A menu
        that closes takes the help of its items along, a context menu too -
        wxMSW sends no highlight event for that. Not a submenu, the item
        hovered next in its parent may be showing its help already."""
        if wx_menu is None or not wx_menu.GetParent():
            self._frame.set_status_info('')
        if isinstance(wx_menu, self._GMCategory):
            Links.Popup = None

    def _handle_menu_highlight(self, item_id):
        """Internal callback, shows the help of the item hovered in a menu."""
        if Links.Popup:
            item = Links.Popup.FindItemById(item_id)
            self._frame.set_status_info(item.GetHelp() if item else '')

class Dragger(_AComponent):
    """Class that supports a drag and drop operation on one of its elements."""
    def _on_drag_start(self, mouse_evnt, _lb_dex_and_flags):
        raise NotImplementedError
    def _on_drag(self, mouse_evnt, _hittest0):
        raise NotImplementedError
    def _on_drag_end(self, mouse_evnt):
        raise NotImplementedError
    def _on_drag_end_forced(self):
        raise NotImplementedError
    def _reset_drag(self, set_cursor=True):
        raise NotImplementedError

class DnDStatusBar(Dragger):
    """A status bar wrapper. Supports Drag and drop of its buttons."""
    _native_widget: _wx.StatusBar

    def set_sb_text(self, status_text, field_dex):
        self._native_widget.SetStatusText(status_text, field_dex)
