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
"""This module defines layout components that define how components will fit
together to create a GUI. In doing so, it is also responsible for making the
rest of the gui modules work by chaining the _AComponent-based high-level
components into actual wx calls."""
from __future__ import annotations

__author__ = u'nycz'

from copy import copy
from dataclasses import dataclass

import wx as _wx

from .base_components import AObject, scaled

CENTER, LEFT, RIGHT, TOP, BOTTOM = (u'center', u'left', u'right', u'top',
                                    u'bottom')
_H_ALIGNS = {None: _wx.ALIGN_LEFT,
             CENTER: _wx.ALIGN_CENTER_HORIZONTAL,
             LEFT: _wx.ALIGN_LEFT,
             RIGHT: _wx.ALIGN_RIGHT}
_V_ALIGNS = {None: _wx.ALIGN_CENTER_VERTICAL,
             CENTER: _wx.ALIGN_CENTER_VERTICAL,
             TOP: _wx.ALIGN_TOP,
             BOTTOM: _wx.ALIGN_BOTTOM}

class Spacer(object):
    """A fixed-size space in a layout."""
    def __init__(self, spacer_size=0):
        self.spacer_size = spacer_size

class Stretch(object):
    """A space that will take up as much space as possible in a layout."""
    def __init__(self, weight=1):
        self.weight = weight

@dataclass(slots=True, eq=False)
class LayoutOptions:
    """Container for all layouts' options. Note that some options may only
    work with certain kinds of layouts (e.g. col_span and row_span).

    border (int)
        The width (in pixels) of the empty space around an item.
    expand (bool)
        Whether the items should fill the entire space the layout has
        allocated for it or not.
    weight (int)
        The relative amount an item will grow beyond the space the
        layout has allocated for it. If in one layout there is only one item
        with weight > 0, it will take up all remaining space. If multiple
        items all have equal weight > 0, they will share the space equally.
        If one item has twice the weight of another, it will take up twice
        the space, etc.
    h_align (LEFT/CENTER/RIGHT), v_align (TOP/CENTER/BOTTOM)
        The horizontal and vertical alignment for an item
        within the space the layout has allocated for it, specified with the
        enums LEFT/CENTER/RIGHT for h_align and TOP/CENTER/BOTTOM for v_align.
        Note that these options will raise an error if expand is true, since
        the item then takes up all of the space and has no room to move - they
        do override the expand a layout gives its items by default. They will
        also raise an error for layouts that expand in the same direction
        (e.g. v_align errors if used in a VLayout).
    col_span, row_span (int)
        The number of columns or rows this items should take up.
    """
    border: int | None = None
    expand: bool | None = None
    weight: int | None = None
    h_align: str | None = None
    v_align: str | None = None
    col_span: int | None = None
    row_span: int | None = None

    def __post_init__(self):
        if self.expand and (self.h_align or self.v_align):
            raise SyntaxError('May not specify both expand and an alignment')

    def layout_flags(self, use_horizontal=False, use_vertical=False):
        l_flags = _wx.ALL
        if self.expand: l_flags |= _wx.EXPAND
        else:
            # If EXPAND is set, no other alignment flags make sense
            if use_horizontal: l_flags |= _H_ALIGNS[self.h_align]
            if use_vertical: l_flags |= _V_ALIGNS[self.v_align]
        return l_flags

    def from_other(self, other):
        """Use only in this module - return a copy of self, updated from the
        options other sets. Aligning an item there overrides our expand."""
        instance = copy(self)
        for attr in self.__slots__: # update from other if not default (None)
            if (val := getattr(other, attr)) is not None:
                setattr(instance, attr, val)
        if other.expand is None and (other.h_align or other.v_align):
            instance.expand = False
        return instance

class _ALayout(object):
    """Abstract base class for all layouts."""

    def __init__(self, sizer, *, border=0, item_border=0, item_expand=False,
                 item_h_align=None, item_v_align=None):
        """Initiate the layout.
        The item_* arguments are for when those options are not provided
        when adding an item. See LayoutOptions for more information.
        :param sizer: The sizer this layout will wrap around.
        :param border: Size in pixels of an empty border around the layout.
                       NOTE: this is around the layout, not individual items.
        """
        self._sizer = sizer
        if border > 0:
            self._border_wrapper = _wx.BoxSizer(_wx.VERTICAL)
            self._border_wrapper.Add(self._sizer, proportion=1,
                                     flag=_wx.ALL | _wx.EXPAND,
                                     border=scaled(border))
        else:
            self._border_wrapper = None
        self._default_item_loptions = LayoutOptions(item_border, item_expand,
                                                    h_align=item_h_align,
                                                    v_align=item_v_align)

    def apply_to(self, parent, fit=False):
        """Apply this layout to the parent."""
        parent = AObject._resolve(parent)
        sizer = self._border_wrapper or self._sizer
        if fit:
            parent.SetSizerAndFit(sizer)
        else:
            parent.SetSizer(sizer)

    def _get_item_options(self, item):
        """Internal helper function to get possible options from the item."""
        options = None
        if isinstance(item, tuple):
            item, options = item
        if item is None: return None, None
        elif isinstance(item, _ALayout):
            item = item._sizer
        else:
            item = AObject._resolve(item)
        loptions = self._default_item_loptions.from_other(options) if options \
            else self._default_item_loptions
        return item, loptions

class _ALineLayout(_ALayout):
    """Abstract base class for one-dimensional layouts."""
    _is_vertical: bool

    def __init__(self, sizer, spacing=0, item_weight=0, items=(), **kwargs):
        """Initiate the layout - in addition to _ALayout arguments, that you
        must pass as part of the kwargs, _ALineLayout accepts the following:
        :param spacing: Size in pixels of spacing between each item.
        :param item_weight: the default relative weight (proportion) of each
                            item
        :param items: Items or (item, options) pairs to add directly.
        """
        self.spacing = spacing
        super().__init__(sizer, **kwargs)
        self._default_item_loptions.weight = item_weight
        for item in items:
            self.add(item)

    def add(self, item):
        """Add one item to the layout. The item may be an (item, options) pair,
        a Stretch, or a Spacer instance."""
        if isinstance(item, Stretch):
            self._add_stretch(item.weight)
        elif isinstance(item, Spacer):
            self._add_spacer(item.spacer_size)
        else:
            item, options = self._get_item_options(item)
            if options and self._is_vertical and options.v_align:
                raise SyntaxError(u'May not specify v_align in a vertical '
                                  u'layout')
            elif options and not self._is_vertical and options.h_align:
                raise SyntaxError(u'May not specify h_align in a horizontal '
                                  u'layout')
            if item is None: return
            if self.spacing > 0 and not self._sizer.IsEmpty():
                self._add_spacer(self.spacing)
            lt_flags = options.layout_flags(use_horizontal=self._is_vertical,
                                            use_vertical=not self._is_vertical)
            self._sizer.Add(item, proportion=options.weight, flag=lt_flags,
                            border=scaled(options.border))

    def _add_spacer(self, length=4):
        """Add a fixed space to the layout."""
        self._sizer.AddSpacer(scaled(length))

    def _add_stretch(self, weight=1):
        """Add a growing space to the layout."""
        self._sizer.AddStretchSpacer(prop=weight)

    def replace_component(self, old_component, new_component):
        """Replaces one component with another."""
        self._sizer.Replace(AObject._resolve(old_component),
                            AObject._resolve(new_component))

class _ASimpleLayout(_ALineLayout):
    def __init__(self, **kwargs):
        sl_orientation = _wx.VERTICAL if self._is_vertical else _wx.HORIZONTAL
        super().__init__(_wx.BoxSizer(sl_orientation), **kwargs)

class HLayout(_ASimpleLayout):
    """A simple horizontal layout."""
    _is_vertical = False

class VLayout(_ASimpleLayout):
    """A simple vertical layout."""
    _is_vertical = True

class _ABoxedLayout(_ALineLayout, AObject):
    """Base class for layouts with a border and an optional title - the
    parent of what must be made in their static box, see _move_into_box."""
    _native_widget: _wx.StaticBox

    def __init__(self, parent, title: str = '', **kwargs):
        AObject.__init__(self, parent, label=self._escape(title))
        bl_orientation = _wx.VERTICAL if self._is_vertical else _wx.HORIZONTAL
        super().__init__(_wx.StaticBoxSizer(self._native_widget,
            bl_orientation), **kwargs)

    def _get_item_options(self, item):
        item, loptions = super()._get_item_options(item)
        self._move_into_box(item) # before our sizer gets it
        return item, loptions

    def _move_into_box(self, item):
        """Move the windows of item, a window or a sizer, made on the parent
        of our static box into it - wx 3.3 logs each item of a box that is not
        its child, and asserts on a box that mixes both. In the tab order the
        box takes the place of its earliest made item, its items follow the
        layout."""
        box = self._native_widget
        if isinstance(item, _wx.Window):
            if (parent := item.GetParent()) is box.GetParent():
                if isinstance(item, _wx.SpinCtrl): # wxMSW leaves it 0x0
                    raise SyntaxError('Make spin controls with the boxed '
                                      'layout as their parent')
                siblings = list(parent.GetChildren())
                if siblings.index(item) < siblings.index(box):
                    box.MoveBeforeInTabOrder(item)
                item.Reparent(box)
            elif parent is box and (last := box.GetChildren()[-1]) is not item:
                item.MoveAfterInTabOrder(last) # made in the box beforehand
        elif isinstance(item, _wx.Sizer):
            if isinstance(item, _wx.StaticBoxSizer): # a box in our box
                self._move_into_box(item.GetStaticBox())
            for sizer_item in item.GetChildren():
                self._move_into_box(sizer_item.GetWindow() or
                                    sizer_item.GetSizer())

    def set_title(self, new_title_text: str):
        """Changes this layout's title to the specified string."""
        esc_new_tt = AObject._escape(new_title_text)
        if self._native_widget.GetLabel() != esc_new_tt:
            self._native_widget.SetLabel(esc_new_tt)

    def set_title_color(self, new_color):
        """Changes the foreground color of this layout's title to the specified
        color. See gui.Color."""
        self._native_widget.SetForegroundColour(new_color.to_rgba_tuple())
        self._native_widget.Refresh()

    def reset_title_color(self):
        """Resets the foreground color of this layout's title to the default
        one."""
        self._native_widget.SetForegroundColour(_wx.NullColour)
        self._native_widget.Refresh()

class HBoxedLayout(_ABoxedLayout):
    """A horizontal layout with a border around it and an optional title."""
    _is_vertical = False

class VBoxedLayout(_ABoxedLayout):
    """A vertical layout with a border around it and an optional title."""
    _is_vertical = True

class GridLayout(_ALayout):
    """A flexible grid layout.
    It has no fixed or set number of rows or columns, but will instead grow to
    fit its content. The weight of items are handled on a per-row and -col
    basis, specified with stretch_cols/stretch_rows or set_stretch()."""

    def __init__(self, h_spacing=0, v_spacing=0, stretch_cols=(),
                 stretch_rows=(), items=(), **kwargs):
        """
        Initiate the grid layout.

        :param h_spacing: the width (in pixels) of space between columns
        :param v_spacing: the height (in pixels) of space between rows
        :param stretch_cols: the columns (as a list of ints) that should
            grow and fill available space
        :param stretch_rows: the rows (as a list of ints) that should
            grow and fill available space
        :param items: Items or (item, options) pairs to add directly.
        """
        super(GridLayout, self).__init__(_wx.GridBagSizer(
            hgap=scaled(h_spacing), vgap=scaled(v_spacing)), **kwargs)
        self._default_item_loptions.row_span = 1
        self._default_item_loptions.col_span = 1
        if items:
            self.append_rows(items)
        for col in stretch_cols:
            self.set_stretch(col=col)
        for row in stretch_rows:
            self.set_stretch(row=row)

    def add(self, col, row, item):
        """Add an item to the specified place in the layout, which must be
        free. If item is None, nothing will be added."""
        item, options = self._get_item_options(item)
        if item is None: return
        self._sizer.Add(item, (row, col), span=(options.row_span,
                                                options.col_span),
                        flag=options.layout_flags(True, True),
                        border=scaled(options.border))

    def append_row(self, items):
        """Add a row of items to the bottom of the layout."""
        self.append_rows([items])

    def append_rows(self, item_rows):
        """Add multiple rows of items to the bottom of the layout."""
        row_num = self._sizer.GetRows()
        for row, items in enumerate(item_rows, row_num):
            for col, item in enumerate(items):
                self.add(col, row, item)

    def col_count(self):
        """Return the number of columns in the layout."""
        return self._sizer.GetCols()

    def row_count(self):
        """Return the number of rows in the layout."""
        return self._sizer.GetRows()

    def set_stretch(self, col=None, row=None, weight=0):
        """Set the relative weight of a column or a row."""
        # The sizer blows up if you try to set a column or row to grow if
        # there isn't something in it, so we add a space if that happens
        if row is not None:
            if self._sizer.IsRowGrowable(row): # can't set growable...
                self._sizer.RemoveGrowableRow(row) # ...if it's already set
            try:
                self._sizer.AddGrowableRow(row, proportion=weight)
            except _wx.wxAssertionError: # the sizer blows up
                self._sizer.Add((0, 0), (row, 0)) # add space to the first col
                self._sizer.AddGrowableRow(row, proportion=weight)
        if col is not None:
            if self._sizer.IsColGrowable(col):
                self._sizer.RemoveGrowableCol(col)
            try:
                self._sizer.AddGrowableCol(col, proportion=weight)
            except _wx.wxAssertionError:
                self._sizer.Add((0, 0), (0, col))
                self._sizer.AddGrowableCol(col, proportion=weight)
