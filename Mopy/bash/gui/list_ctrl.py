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
"""List control wrapper - this is the main control that Bash uses to display
mods, saves, inis, installers etc"""
from __future__ import annotations

__author__ = 'Lojack, Utumno'

import os
from dataclasses import dataclass

import wx as _wx
from wx.lib.mixins.listctrl import ListCtrlAutoWidthMixin

from .base_components import Color, WithCharEvents, WithMouseEvents, \
    _AComponent, _auto_size_to_wx, _style_font, scaled
from .events import EventHandler
from .. import bolt, env
from ..paths import FName

class ListCtrl(_wx.ListCtrl):
    """wx double buffers report list controls, leaving their background to
    the native list view - Wine's fills it only if its own BeginPaint found
    it needing erasing. wx 3.3 calls BeginPaint itself, then passes the DC:
    Wine's list view copies what is on screen and draws the rows over it.
    So on Wine we erase - wx sends erase events for wxBG_STYLE_ERASE only."""
    def __init__(self, parent, style=0):
        super().__init__(parent, style=style)
        if env.on_wine():
            self.SetBackgroundStyle(_wx.BG_STYLE_ERASE)
            self.Bind(_wx.EVT_ERASE_BACKGROUND, self._erase_on_wine)

    def _erase_on_wine(self, evt: _wx.EraseEvent):
        """Fill what is to be repainted, rows included, as the native list
        view does when it erases."""
        dc = evt.GetDC()
        dc.SetPen(_wx.TRANSPARENT_PEN)
        dc.SetBrush(_wx.Brush(self.GetBackgroundColour()))
        dc.DrawRectangle(0, 0, *self.GetClientSize())

class _AutoWidthListCtrl(ListCtrl, ListCtrlAutoWidthMixin):
    """A list control whose last column fills the available width."""
    def __init__(self, parent, style=0):
        ListCtrl.__init__(self, parent, style=style)
        ListCtrlAutoWidthMixin.__init__(self)

    def _doResize(self):
        # The mixin guards against its endless update bug by a height in px,
        # which a scaled scrollbar exceeds - it's the empty lists that spin
        if self and self.GetSize().height >= scaled(32): super()._doResize()

class _DragListCtrl(_AutoWidthListCtrl):
    """List control extended with the wxPython auto-width mixin class.

    Also extended to support drag-and-drop.  To define custom drag-and-drop
    functionality, you can provide callbacks for, or override the following functions:
    OnDropFiles(self, x, y, filenames) - called when files are dropped in the list control
    OnDropIndexes(self,indexes,newPos) - called to move the specified indexes to new starting position 'newPos'
    You must provide a callback for fnDndAllow() - return true to allow dnd,
    false otherwise

    OnDropFiles callback:   fnDropFiles
    OnDropIndexes callback: fnDropIndexes
    """
    class DropFileOrList(_wx.DropTarget):

        def __init__(self, window, dndFiles, dndList):
            super().__init__()
            self.window = window
            self.data_object = _wx.DataObjectComposite()
            self.dataFile = _wx.FileDataObject()                 # Accept files
            self.dataList = _wx.CustomDataObject(u'ListIndexes')  # Accept indexes from a list
            if dndFiles: self.data_object.Add(self.dataFile)
            if dndList : self.data_object.Add(self.dataList)
            self.SetDataObject(self.data_object)

        def OnData(self, x, y, _data):
            if self.GetData():
                dtype = self.data_object.GetReceivedFormat().GetType()
                if dtype == _wx.DF_FILENAME:
                    # File(s) were dropped
                    self.window.OnDropFiles(x, y, self.dataFile.GetFilenames())
                    return _wx.DragCopy
                elif (dtype == self.dataList.GetFormat().GetType() and
                      self.dataList.GetData().tobytes().startswith(
                          self.window.drag_id)): # Windows may pad the data
                    # ListCtrl indexes, dragged from our list
                    self.window._OnDropList(x, y, self.window.dragged)
                    return _wx.DragCopy
            return _wx.DragNone

        def OnDragOver(self, x, y, dragResult):
            self.window.OnDragging(x,y,dragResult)
            return _wx.DropTarget.OnDragOver(self,x,y,dragResult)

    def __init__(self, parent, fnDndAllow, style=0, dndFiles=False,
                 dndList=False, fnDropFiles=None, fnDropIndexes=None,
                 dndOnlyMoveContinuousGroup=True):
        super().__init__(parent, style=style)
        if dndFiles or dndList:
            self.SetDropTarget(_DragListCtrl.DropFileOrList(self, dndFiles, dndList))
            if dndList:
                self.Bind(_wx.EVT_LIST_BEGIN_DRAG, self.OnBeginDrag)
        self.dndOnlyCont = dndOnlyMoveContinuousGroup
        self.fnDropFiles = fnDropFiles
        self.fnDropIndexes = fnDropIndexes
        self.fnDndAllow = fnDndAllow
        # The indexes being dragged stay here - the data we drag just tells
        # the target the drag is ours, not the one of another list or Bash
        self.dragged, self.drag_id = [], b'%d %d;' % (os.getpid(), id(self))
        self._header_offset: int | None = None # see GetItemRect

    def GetItemRect(self, index, code=_wx.LIST_RECT_BOUNDS):
        """Unlike HitTest and mouse events, wxGTK counts the header in the y of
        the item rects - detect it by hit testing the first rect we get that
        is in view, and take the header out."""
        rect = super().GetItemRect(index, code)
        if self._header_offset is None:
            hit_index = self.HitTest((rect.x + 5, rect.y + 5))[0]
            if hit_index == _wx.NOT_FOUND: return rect # out of view, retry
            self._header_offset = _wx.RendererNative.Get(
                ).GetHeaderButtonHeight(self) if hit_index > index else 0
        rect.y -= self._header_offset
        return rect

    def _scroll_rows(self, rows):
        """ScrollLines - so LineUp and LineDown - only works on Windows."""
        if self.GetItemCount():
            self.ScrollList(0, rows * self.GetItemRect(0).height)

    def OnDragging(self,x,y,dragResult):
        # We're dragging, see if we need to scroll the list
        index, _hit_flags = self.HitTest((x, y))
        if index == _wx.NOT_FOUND:   # Didn't drop it on an item
            if self.GetItemCount() > 0:
                if y <= self.GetItemRect(0).y:
                    # Mouse is above the first item
                    self._scroll_rows(-1)
                elif y >= self.GetItemRect(self.GetItemCount() - 1).y:
                    # Mouse is after the last item
                    self._scroll_rows(1)
        else:
            # Screen position if item hovering over
            pos = index - self.GetScrollPos(_wx.VERTICAL)
            if pos == 0:
                # Over the first item, see if it's over the top half
                rect = self.GetItemRect(index)
                if y < rect.y + rect.height/2:
                    self._scroll_rows(-1)
            elif pos == self.GetCountPerPage():
                # On last item/one that's not fully visible
                self._scroll_rows(1)

    def OnBeginDrag(self, event):
        if not self.fnDndAllow(): return # wx starts no drag by itself
        self.dragged, index = [], self.GetFirstSelected()
        while index != -1:
            self.dragged.append(index)
            index = self.GetNextSelected(index)
        if not self.dragged or (self.dndOnlyCont and self.dragged[-1] -
                                self.dragged[0] >= len(self.dragged)):
            # Only allow moving selections if they are in a continuous block
            return
        ldata = _wx.CustomDataObject('ListIndexes')
        ldata.SetData(self.drag_id)
        data_object = _wx.DataObjectComposite()
        data_object.Add(ldata)
        source = _wx.DropSource(self)
        source.SetData(data_object)
        source.DoDragDrop(flags=_wx.Drag_DefaultMove)

    def OnDropFiles(self, x, y, filenames):
        if self.fnDropFiles:
            _wx.CallLater(10,self.fnDropFiles,x,y,filenames)

    def _OnDropList(self, x, y, indexes):
        start = indexes[0]
        stop = indexes[-1]
        index, _hit_flags = self.HitTest((x, y))
        if index == _wx.NOT_FOUND:   # Didn't drop it on an item
            if self.GetItemCount() > 0:
                if y <= self.GetItemRect(0).y:
                    # Dropped it before the first item
                    index = 0
                elif y >= self.GetItemRect(self.GetItemCount() - 1).y:
                    # Dropped it after the last item
                    index = self.GetItemCount()
                else:
                    # Dropped it on the edge of the list, but not above or below
                    return
            else:
                # Empty list
                index = 0
        else:
            # Dropped on top of an item
            target = index
            if start <= target <= stop:
                # Trying to drop it back on itself
                return
            elif target < start:
                # Trying to drop it furthur up in the list
                pass
            elif target > stop:
                # Trying to drop it further down the list
                index -= 1 + (stop-start)
            # If dropping on the top half of the item, insert above it,
            # otherwise insert below it
            rect = self.GetItemRect(target)
            if y > rect.y + rect.height/2:
                index += 1
        # Do the moving
        self.OnDropIndexes(indexes, index)

    def OnDropIndexes(self, indexes, newPos):
        if self.fnDropIndexes:
            _wx.CallLater(10,self.fnDropIndexes,indexes,newPos)

class UIListCtrl(WithMouseEvents, WithCharEvents):
    """Backing list control for UILists. Wraps a wx list control, which needs
    a peculiar system with internal ids to support sorting PY3: something simpler?
    ALWAYS add new items via insert_update_item() and delete them via
    RemoveItemAt().
    Events:
      - on_item_selected(uilist_item_key): on clicking on an item on the list -
      type of uilist_item_key varies, usually a Path
    """
    bind_motion = True
    bind_mouse_leaving = bind_lclick_double = bind_lclick_down = True
    _native_widget: _DragListCtrl

    def __init__(self, parent, allow_edit, is_border_sunken, is_single_cell,
                 colors, backkey_priority, textkey_priority, *args, **kwargs):
        kwargs['style'] = _wx.LC_REPORT | (allow_edit and _wx.LC_EDIT_LABELS
            ) | (is_border_sunken and _wx.BORDER_SUNKEN) | (
                is_single_cell and _wx.LC_SINGLE_SEL)
        super().__init__(parent, *args, **kwargs)
        self._uil_parent = parent
        evt_col = lambda event: [event.GetColumn()]
        self.on_lst_col_rclick = self._evt_handler(
            _wx.EVT_LIST_COL_RIGHT_CLICK, evt_col)
        self.on_context_menu = self._evt_handler(_wx.EVT_CONTEXT_MENU)
        self.on_lst_col_click = self._evt_handler(_wx.EVT_LIST_COL_CLICK,
                                                   evt_col)
        self.on_lst_col_end_drag = self._evt_handler(_wx.EVT_LIST_COL_END_DRAG,
                                                     evt_col)
        self.on_item_selected = self._evt_handler(_wx.EVT_LIST_ITEM_SELECTED,
            lambda event: [self.FindItemAt(event.GetIndex())])
        if allow_edit:
            self.on_edit_label_begin = self._evt_handler(
                _wx.EVT_LIST_BEGIN_LABEL_EDIT,
                lambda event: [event.GetLabel(), self])
            self.on_edit_label_end = self._evt_handler(
                _wx.EVT_LIST_END_LABEL_EDIT,
                lambda event: [event.IsEditCancelled(), event.GetLabel(),
                    event.GetIndex(), self.FindItemAt(event.GetIndex())])
        #--Item/Id mapping
        self._item_itemId: dict[FName | str | int, int] = {}
        self._itemId_item: dict[int, FName | str | int] = {}
        # decorate items
        self._colors_dict = colors
        self._defaultTextBackground = Color.from_wx(
            _wx.SystemSettings.GetColour(_wx.SYS_COLOUR_WINDOW))
        self.back_key_priority = backkey_priority
        self.text_key_priority = textkey_priority

    # API (beta) -------------------------------------------------------------
    # Internal id <-> item mappings used in wx._controls.ListCtrl.SortItems
    __item_id = 0
    def __id(self, item):
        self.__class__.__item_id += 1
        self._item_itemId[item] = self.__item_id
        self._itemId_item[self.__item_id] = item
        return self.__item_id

    def RemoveItemAt(self, index):
        """Remove item at specified list index."""
        itemId = self._native_widget.GetItemData(index)
        item = self._itemId_item[itemId]
        del self._item_itemId[item]
        del self._itemId_item[itemId]
        self._native_widget.DeleteItem(index)

    def DeleteAll(self):
        self._item_itemId.clear()
        self._itemId_item.clear()
        self._native_widget.DeleteAllItems()

    def FindIndexOf(self, item):
        """Return index of specified item."""
        return self._native_widget.FindItem(-1, self._item_itemId[item])

    def FindItemAt(self, index):
        """Return item for specified list index."""
        return self._itemId_item[self._native_widget.GetItemData(index)]

    def ReorderDisplayed(self, inorder):
        """Reorder the list control displayed items to match inorder."""
        sortDict = {self._item_itemId[y]: x for x, y in enumerate(inorder)}
        self._native_widget.SortItems(lambda x, y: bolt.cmp_(sortDict[x], sortDict[y]))

    # native edit control wrappers
    def __ec(self): # may return None on mac
        return self._native_widget.GetEditControl()

    def ec_set_selection(self, start, stop):
        (ec := self.__ec()) and ec.SetSelection(start, stop)

    def ec_get_selection(self):
        return (ec := self.__ec()) and ec.GetSelection()

    def ec_set_f2_handler(self, on_char_handler):
        """Sets a handler for when the F2 key is pressed. Return
        EventResult.FINISH if you handled the key."""
        ec = self.__ec()
        if ec is None: return
        on_char = EventHandler(ec, _wx.EVT_KEY_DOWN,
                               lambda event: [event.GetKeyCode() == _wx.WXK_F2,
                                              ec.GetValue(), self])
        on_char.subscribe(on_char_handler)

    def ec_rename_prompt_opened(self):
        """Returns True if the rename prompt is currently open."""
        return self.__ec() is not None

    ##: column wrappers - belong to a superclass that wraps ListCtrl
    def lc_get_columns_count(self) -> int:
        return self._native_widget.GetColumnCount()

    def lc_get_column_width(self, evt_col: int) -> int:
        return self._native_widget.GetColumnWidth(evt_col)

    def lc_set_column_width(self, evt_col: int, column_width: int):
        self._native_widget.SetColumnWidth(evt_col, column_width)

    def lc_set_auto_column_width(self, evt_col: int, auto_col: int):
        self._native_widget.SetColumnWidth(evt_col, _auto_size_to_wx[auto_col])

    def lc_item_count(self) -> int:
        return self._native_widget.GetItemCount()

    def lc_get_column(self, colDex: int):
        return self._native_widget.GetColumn(colDex)

    def lc_insert_column(self, colDex: int, colName: str):
        self._native_widget.InsertColumn(colDex, colName)

    def lc_delete_column(self, colDex: int):
        self._native_widget.DeleteColumn(colDex)

    def lc_select_item_at_index(self, index: int, select=True,
                                __select=_wx.LIST_STATE_SELECTED):
        self._native_widget.SetItemState(index, select * __select, __select)

    # wrappers for UIList used methods ----------------------------------------
    def get_selected_index(self, after=-1, *, __next_all=_wx.LIST_NEXT_ALL,
                           __state_selected=_wx.LIST_STATE_SELECTED):
        """Get selected indexes after the specified index - if not specified
        get first selected index."""
        return self._native_widget.GetNextItem(after, __next_all,
                                               __state_selected)

    def resize_last_col(self):
        self._native_widget.resizeLastColumn(0)

    def focus_index(self, dex):
        self._native_widget.Focus(dex)

    def ensure_visible_index(self, dex):
        self._native_widget.EnsureVisible(dex)

    def edit_label(self, dex):
        self._native_widget.EditLabel(dex)

    # Images
    def set_image_list(self, image_list, *, __which=_wx.IMAGE_LIST_SMALL):
        self._native_widget.SetImageList(self._resolve(image_list), __which)

    def clear_col_image(self, col_dex):
        self._native_widget.ClearColumnImage(col_dex)

    def set_col_image(self, col_dex, image):
        self._native_widget.SetColumnImage(col_dex, image)

    # Scroll
    def get_scroll_pos(self, is_vertical):
        return self._native_widget.GetScrollPos(
            _wx.VERTICAL if is_vertical else _wx.HORIZONTAL)

    def set_scroll_pos(self, pos):
        return self._native_widget.ScrollLines(pos)

    # Decorate items
    def lookup_text_key(self, target_text_color: str):
        """Helper method to look up a text color from a list item format."""
        if target_text_color:
            return self._colors_dict[target_text_color]
        else:
            return Color.from_wx(self._native_widget.GetTextColour()) ##:cache?

    def lookup_back_key(self, target_back_color: str):
        """Helper method to look up a background color from a list item
        format."""
        if target_back_color:
            return self._colors_dict[target_back_color]
        else:
            return self._defaultTextBackground

    def insert_update_item(self, df, item_dex: int | None, item, allow_cols):
        """Insert an item last to the list control giving it an internal id."""
        labs = (ul := self._uil_parent).labels
        str_label = labs[allow_cols[0]](ul, item)
        if insert := item_dex is None:
            item_dex = self._native_widget.InsertItem(self.lc_item_count(),
                                                      str_label)
            if item_dex == -1:
                raise RuntimeError(f'Failed to insert UIList item {str_label}')
            # The item/row is inserted now, but all ancillary data has to be
            # added to the actual wx object, then committed (see below)
        g_item = self._native_widget.GetItem(item_dex)
        # Set font, status icon, background text etc
        if (icon_index := df.icon_dex) is not None:
            g_item.SetImage(icon_index)
        g_item.SetTextColour(df.text_key.to_rgba_tuple())
        g_item.SetBackgroundColour(df.back_key.to_rgba_tuple())
        g_item.SetFont(_style_font(g_item.GetFont(), strong=df.bold,
                                   slant=df.italics, underline=df.underline))
        if insert: # associate our internal id with this item/row
            i = self.__id(item)
            g_item.SetData(i)
        else: # set the first column's text
            g_item.SetText(str_label)
        # This commits the actual changed data in the ListCtrl
        self._native_widget.SetItem(g_item)
        for col_dex, col in enumerate(allow_cols[1:], start=1):
            self._native_widget.SetItem(item_dex, col_dex, labs[col](ul, item))

@dataclass(slots=True)
class ListItemFormat:
    _parent_lc: UIListCtrl
    icon_dex: int | None = None
    bold: bool = False
    italics: bool = False
    underline: bool = False
    _text_key: str = 'default.text'
    _back_key: str = 'default.bkgd'

    def to_tree_node_format(self, tree_node_type):
        """Convert this list item format to an equivalent tree node format,
        relative to the specified parent UIListCtrl."""
        return tree_node_type(icon_idx=self.icon_dex, back_color=self.back_key,
            text_color=self.text_key, bold=self.bold, italics=self.italics,
            underline=self.underline)

    @property
    def back_key(self) -> str:
        return self._parent_lc.lookup_back_key(self._back_key)

    @back_key.setter
    def back_key(self, val: str):
        self._back_key = max(val, self._back_key,
                             key=self._parent_lc.back_key_priority.__getitem__)

    @property
    def text_key(self) -> str:
        return self._parent_lc.lookup_text_key(self._text_key)

    @text_key.setter
    def text_key(self, val: str):
        self._text_key = max(val, self._text_key,
                             key=self._parent_lc.text_key_priority.__getitem__)

#------------------------------------------------------------------------------
class ImageListBox(_AComponent):
    """A single selection list of labels with a small image on their left -
    a header-less report list control with a single column. The items are
    identified by keys, so their labels need not be unique.

    Events:
      - on_item_selected(item_key: str): Posted when the user selects an
        item.
    on_select_none is called once no item is selected after one was
    deselected - by the user clicking below the items, for instance."""
    _native_widget: _AutoWidthListCtrl

    def __init__(self, parent, *, image_size=16, on_select=None,
                 on_select_none=None):
        super().__init__(parent, style=_wx.LC_REPORT | _wx.LC_NO_HEADER |
                                       _wx.LC_SINGLE_SEL)
        self._image_size = image_size
        self._native_widget.InsertColumn(0, '')
        self._item_keys: list[str] = []
        self._image_list = None # see set_items
        self.on_item_selected = self._evt_handler(_wx.EVT_LIST_ITEM_SELECTED,
            lambda event: [self._item_keys[event.GetIndex()]])
        if on_select:
            self.on_item_selected.subscribe(on_select)
        if on_select_none: # selecting an item deselects the old one first,
            def _check(native=self._native_widget): # so check once wx is done
                if native and native.GetFirstSelected() == -1:
                    on_select_none()
            self._evt_handler(_wx.EVT_LIST_ITEM_DESELECTED).subscribe(
                lambda: _wx.CallAfter(_check))

    def set_items(self, items):
        """Replace the items with the specified (key, label, image, greyed,
        italics) ones - image is a GuiImage of a wx.BitmapBundle, greyed items
        use the system's color for disabled text. This clears the
        selection."""
        native = self._native_widget
        native.DeleteAllItems()
        img_size = scaled(self._image_size)
        # SetImageList does not take ownership of the image list (unlike
        # AssignImageList), so keep a reference to it
        self._image_list = _wx.ImageList(img_size, img_size)
        native.SetImageList(self._image_list, _wx.IMAGE_LIST_SMALL)
        grey = _wx.SystemSettings.GetColour(_wx.SYS_COLOUR_GRAYTEXT)
        self._item_keys = []
        for item_dex, (item_key, item_label, item_image, greyed,
                       italics) in enumerate(items):
            # all the images of a wx.ImageList must have its size
            native.InsertItem(item_dex, item_label, self._image_list.Add(
                self._resolve(item_image).GetBitmap((img_size, img_size))))
            if greyed:
                native.SetItemTextColour(item_dex, grey)
            if italics: # _style_font modifies the font GetFont returns, a copy
                native.SetItemFont(item_dex,
                                   _style_font(native.GetFont(), slant=True))
            self._item_keys.append(item_key)

    def select_key(self, item_key) -> bool:
        """Select the item with the specified key and scroll to it, if it is
        listed - return whether it was. Selecting an item programmatically
        may post an on_item_selected event, depending on the platform."""
        try:
            item_dex = self._item_keys.index(item_key)
        except ValueError:
            return False
        self._native_widget.Select(item_dex)
        self._native_widget.EnsureVisible(item_dex)
        return True

    def select_none(self):
        """Clear the selection - posts no on_item_selected event."""
        native = self._native_widget
        if (sel_dex := native.GetFirstSelected()) != -1:
            native.Select(sel_dex, on=False)
