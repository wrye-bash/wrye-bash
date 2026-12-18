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
"""Top level windows in wx is Frame and Dialog. I added some more like Panels
and the wx.adv (wizards) stuff."""
from __future__ import annotations

__author__ = 'Utumno, Infernio'

import wx as _wx
import wx.adv as _adv

from .base_components import Color, _AComponent, scaled, WithDragEvents
from .buttons import OkButton
from .doc_viewer import DocumentViewer
from .events import EventResult
from .layouts import HLayout, LayoutOptions, Stretch, VLayout, RIGHT
from .menus import Links
from .text_components import TextArea
from ..bolt import deprint

# Special constant defining a window as having whatever position the underlying
# GUI implementation picks for it by default.
DEFAULT_POSITION = (-1, -1)

class _TopLevelWin(_AComponent):
    """Methods mixin for top level windows

    Events:
     - _on_close_evt(): request to close the window."""
    _def_pos = _wx.DefaultPosition
    _def_size = _wx.DefaultSize
    _min_size = _size_key = _pos_key = None
    _native_widget: _wx.TopLevelWindow
    _key_prefix = None

    def __init__(self, parent, sizes_dict, icon_bundle, *args, **kwargs):
        # dict holding size/pos info stored in bass.settings
        self._sizes_dict = sizes_dict.get('bash.window.sizes', {})
        super().__init__(parent, *args, **kwargs)
        self._set_pos_size(kwargs)
        self._on_close_evt = self._evt_handler(_wx.EVT_CLOSE)
        self._on_close_evt.subscribe(self.on_closing)
        if icon_bundle is not None: self.set_icons(icon_bundle)

    def _set_pos_size(self, kwargs):
        wanted_pos = kwargs.get('pos', None) or \
            self._sizes_dict.get(self._pos_key, self._def_pos)
        # Resolve the special DEFAULT_POSITION constant to a real value
        self.component_position = (
            self._def_pos if wanted_pos == DEFAULT_POSITION else wanted_pos)
        wanted_width, wanted_height = kwargs.get('size', None) or \
            self._sizes_dict.get(self._size_key, self._def_size)
        if self._min_size: # bump up a wanted width or height that's too small
            self.set_min_size(*self._min_size)
            wanted_width = max(wanted_width, self._min_size[0])
            wanted_height = max(wanted_height, self._min_size[1])
        self.component_size = (wanted_width, wanted_height)
        # the screen we were on when the position was saved may be gone - not
        # detected on wxGTK, that finds a display for a window wherever it is
        if _wx.Display.GetFromWindow(self._native_widget) == _wx.NOT_FOUND:
            self._native_widget.Move(
                _wx.Display(0).GetGeometry().GetTopLeft() + (100, 100))

    @property
    def is_maximized(self):
        """Returns True if this window has been maximized."""
        return self._native_widget.IsMaximized()

    @is_maximized.setter
    def is_maximized(self, new_maximized):
        """Maximizes or restores this window."""
        self._native_widget.Maximize(new_maximized)

    @property
    def is_iconized(self):
        """IsIconized(self) -> bool"""
        return self._native_widget.IsIconized()

    # TODO(inf) de-wx! Image API - these use wx.IconBundle
    def set_icon(self, gui_icon):
        """SetIcon(self, Icon icon)"""
        return self._native_widget.SetIcon(self._resolve(gui_icon))

    def set_icons(self, wx_icon_bundle):
        """SetIcons(self, wxIconBundle icons)"""
        return self._native_widget.SetIcons(wx_icon_bundle)

    def close_win(self, force_close=False):
        """This function simply generates a EVT_CLOSE event whose handler usually
        tries to close the window. It doesn't close the window itself,
        however.  If force is False (the default) then the window's close
        handler will be allowed to veto the destruction of the window."""
        self._native_widget.Close(force_close)

    def _save_pos_size(self):
        """Save our position and size, for the next window of our kind."""
        if not self.is_iconized and not self.is_maximized:
            if self._pos_key:
                self._sizes_dict[self._pos_key] = self.component_position
            if self._size_key:
                self._sizes_dict[self._size_key] = self.component_size

    def on_closing(self, destroy=True):
        """Invoked right before this window is destroyed."""
        self._save_pos_size()
        if destroy: self.native_destroy()

class WindowFrame(_TopLevelWin):
    """Wraps a wx.Frame - saves size/position on closing.

    Events:
     - on_activate(is_active: bool): Posted when the frame is activated or
       deactivated - by the app's own windows too, a dialog closing say.
     - _on_app_activate(is_active: bool): Posted when the user switches to
       the app from another one, or away from it - not by its own windows.
       wxMSW gets it from Windows when the active window changes thread
       (ours all run on the main one), before the window's on_activate.
       wxGTK sets it at idle time from the last focus change of the app's
       windows, so after the on_activate - and misses a switch away and back
       while we are busy, in a Progress too: its yields reach no idle time.
     """
    _min_size = _def_size = (250, 250)
    _native_widget: _wx.Frame

    def __init__(self, parent, title, *, sizes_dict={}, icon_bundle=None,
                 caption=False, style=_wx.DEFAULT_FRAME_STYLE, **kwargs):
        if self._key_prefix:
            self._pos_key = f'{self._key_prefix}.pos'
            self._size_key = f'{self._key_prefix}.size'
        if caption: style |= _wx.CAPTION
        if sizes_dict: style |= _wx.RESIZE_BORDER
        if kwargs.pop('clip_children', False): style |= _wx.CLIP_CHILDREN
        if kwargs.pop('tab_traversal', False): style |= _wx.TAB_TRAVERSAL
        super(WindowFrame, self).__init__(parent, sizes_dict, icon_bundle,
                                          title=title, style=style, **kwargs)
        is_act = lambda event: [event.GetActive()] # activated or deactivated ?
        self.on_activate = self._evt_handler(_wx.EVT_ACTIVATE, is_act)
        self._on_app_activate = self._evt_handler(_wx.EVT_ACTIVATE_APP, is_act,
            widget=_wx.GetApp()) # sent to the app - only BashFrame subscribes
        self.set_background_color(
            Color.from_wx(_wx.SystemSettings.GetColour(_wx.SYS_COLOUR_MENU)))

    def show_frame(self, center=False):
        self._native_widget.Show()
        if center: self._native_widget.Center()

    def raise_frame(self): self._native_widget.Raise()

class _AModal(_AComponent):
    """A window to show modally: through display_dialog, or by calling its
    show_modal in a with block, which destroys it on exit."""
    def __enter__(self): return self
    def __exit__(self, exc_type, exc_val, exc_tb):
        self.native_destroy()

    @classmethod
    def display_dialog(cls, *args, **kwargs):
        """Instantiate a dialog, display it and return the ShowModal result."""
        with cls(*args, **kwargs) as dialog:
            return dialog.show_modal()

    def show_modal(self) -> bool:
        """Begins a new modal dialog and returns a boolean indicating if the
        exit code was fine. Note that some subclasses override this to return
        more than just that boolean.

        :return: True if the dialog was closed with a good exit code (e.g. by
            clicking an 'OK' or 'Yes' button), False otherwise."""
        return self._native_widget.ShowModal() in (_wx.ID_OK, _wx.ID_YES)

class DialogWindow(_AModal, _TopLevelWin):
    """Wrap a dialog control."""
    title: str
    _native_widget: _wx.Dialog

    def __init__(self, parent=None, title=None, *, sizes_dict=None,
                 icon_bundle=None, caption=False, style=0,
                 stay_over_parent=False, **kwargs):
        sk = self._key_prefix if self._key_prefix else self.__class__.__name__
        self._size_key = f'{sk}.size'
        self._pos_key = self._key_prefix and f'{self._key_prefix}.pos'
        self.title = title or self.__class__.title
        style |= _wx.DEFAULT_DIALOG_STYLE
        if stay_over_parent: style |= _wx.FRAME_FLOAT_ON_PARENT
        if sizes_dict is not None: style |= _wx.RESIZE_BORDER
        else: sizes_dict = {}
        if caption: style |= _wx.CAPTION
        super().__init__(parent, sizes_dict, icon_bundle, title=self.title,
                         style=style, **kwargs)

    def show_modal(self):
        result = super().show_modal()
        self._save_pos_size() # on_closing only runs for the close button
        return result

    def on_closing(self, destroy=False): # flip destroy to False
        # dialogs are shown via the context manager above, if we destroy
        # them here they won't be destroyed on __exit__ on mac at least
        super().on_closing(destroy)

    def accept_modal(self):
        """Closes the modal dialog with a 'normal' exit code. Equivalent to
        clicking the OK button."""
        self._native_widget.EndModal(_wx.ID_OK)

    def cancel_modal(self):
        """Closes the modal dialog with an 'abnormal' exit code. Equivalent to
        clicking the Cancel button."""
        self._native_widget.EndModal(_wx.ID_CANCEL)

class MaybeModalDialogWindow(DialogWindow):
    """Dialog that may be modal or modeless."""
    def show_modeless(self):
        """Open this dialog in a modeless fashion. It will behave similarly to
        a WindowFrame."""
        # wx just hides a modeless dialog on OK, Cancel or the close button -
        # which clicks one of those, if present - and no with block destroys us
        if not any(map(self._native_widget.FindWindow,
                       (_wx.ID_OK, _wx.ID_CANCEL))):
            raise SyntaxError('A modeless dialog needs an OK or Cancel button')
        self._on_dismiss = self._evt_handler(_wx.EVT_BUTTON,
                                             lambda event: [event.GetId()])
        self._on_dismiss.subscribe(self._dismiss)
        self._native_widget.Show()
        self._native_widget.Raise()

    def _dismiss(self, button_id):
        if button_id in (_wx.ID_OK, _wx.ID_CANCEL):
            self.on_closing(destroy=True)
            return EventResult.FINISH

class _LogWin(_TopLevelWin):
    """Mixin for common log-like windows options. Must come *right* before a
    DialogWindow or a WindowFrame in the mro."""

    def __init__(self, parent, title, icon_bundle, sizes_dict, logText=None,
                 dv_bitmaps=None, **kwargs):
        wrye_log = dv_bitmaps is not None
        self._key_prefix = 'balt.WryeLog' if wrye_log else 'balt.LogMessage'
        super().__init__(parent, title, icon_bundle=icon_bundle,
                         sizes_dict=sizes_dict, **kwargs)
        self.set_min_size(200, 200)
        layout_kw = {'border': 2}
        # Buttons - wx ends a modal dialog on OK itself
        ok_butt = OkButton(self, on_click=None if isinstance(
            self, DialogWindow) else self.close_win)
        if wrye_log:
            #--Text
            self._html_ctrl = DocumentViewer(self, dv_bitmaps)
            self._html_ctrl.load_file(logText) # it's a paths.Path
            if not isinstance(self, DialogWindow): ##: could we drop this?
                self.set_background_color(ok_butt.get_background_color())
            #--Layout
            layout_kw.update({'item_expand': True, 'items': [
                (self._html_ctrl, LayoutOptions(weight=1)), (HLayout(items=(
                    *self._html_ctrl.get_buttons(), Stretch(), ok_butt)),
                    LayoutOptions(border=2))]})
        else:
            #--Bug workaround to ensure that default colour is being used - if not
            # called we get white borders instead of grey todo PY3: test if needed
            self.reset_background_color()
            #--Text
            txtCtrl = TextArea(self, init_text=logText)
                              # special=True) SUNKEN_BORDER and TE_RICH2
            layout_kw['items'] = [
                (txtCtrl, LayoutOptions(expand=True, weight=1, border=2)),
                (ok_butt, LayoutOptions(h_align=RIGHT, border=2))]
        VLayout(**layout_kw).apply_to(self)

class LogDialog(_LogWin, DialogWindow):
    """A log dialog, the user needs to dismiss it to get back to Bash."""

class LogFrame(_LogWin, WindowFrame):
    """A log frame, stays around."""

    def __init__(self, parent, title, icon_bundle, sizes_dict, **kwargs):
        kwargs['style'] = (_wx.RESIZE_BORDER | _wx.CAPTION | _wx.SYSTEM_MENU |
                           _wx.CLOSE_BOX | _wx.CLIP_CHILDREN)
        super().__init__(parent, title, icon_bundle, sizes_dict, **kwargs)

# Panels ----------------------------------------------------------------------
class PanelWin(_AComponent):
    _native_widget: _wx.Panel

    def __init__(self, parent, no_border=True, wants_chars=False):
        super().__init__(parent,
            style=_wx.TAB_TRAVERSAL | (no_border and _wx.NO_BORDER) | (
                        wants_chars and _wx.WANTS_CHARS))

class _SplitterWindow(_wx.SplitterWindow):
    """Remembers the minimum pane size Splitter asked for, as it keeps wx's at
    1, and the panes' own min sizes, as it raises them."""
    min_pane = 0
    own_mins = None

    def panes_room(self, vert):
        """The room each pane needs along the width if vert else the height,
        for its contents and the splitters nested in it."""
        panes = self.GetWindow1(), self.GetWindow2()
        if self.own_mins is None:
            self.own_mins = [p.GetMinSize() for p in panes]
        along = (self.GetSplitMode() == _wx.SPLIT_VERTICAL) == vert
        return [max(self.min_pane * along, own[not vert], _room(p, vert))
                for p, own in zip(panes, self.own_mins)]

def _room(win, vert):
    """The room win needs along the width if vert else the height - for the
    splitters in it and the items of its sizer."""
    if isinstance(win, _SplitterWindow) and win.IsSplit():
        room1, room2 = win.panes_room(vert)
        if (win.GetSplitMode() == _wx.SPLIT_VERTICAL) == vert:
            return room1 + win.GetSashSize() + room2
        return max(room1, room2)
    if sizer := win.GetSizer():
        return _sizer_room(sizer, vert)
    return max((_room(c, vert) for c in win.GetChildren() # not its dialogs
                if not c.IsTopLevel()), default=0)

def _sizer_room(sizer, vert):
    """The room the items of sizer need - the windows that stretch (lists,
    text areas) need a few rows, unless they hold splitters."""
    along = isinstance(sizer, _wx.BoxSizer) and (
        sizer.GetOrientation() == _wx.HORIZONTAL) == vert
    rooms = [_sizer_room(i.GetSizer(), vert) if i.IsSizer()
             else i.GetMinSize()[not vert] if i.IsSpacer()
             else max(scaled(64), _room(i.GetWindow(), vert))
             if i.GetProportion()
             else i.GetWindow().GetEffectiveMinSize()[not vert]
             for i in sizer.GetChildren() if i.IsShown()]
    return sum(rooms) if along else max(rooms, default=0)

class Splitter(_AComponent):
    """Two panes and a sash to resize them - we draw a grip on the sash, as
    users can't find the native one, and keep the panes from being squeezed
    out of view."""
    _native_widget: _SplitterWindow

    def __init__(self, parent, *, min_pane_size=0, sash_gravity=0):
        # The unthemed sash is wider (7px instead of 4px) and beveled
        super().__init__(parent, style=_wx.SP_LIVE_UPDATE |
            _wx.SP_NO_XP_THEME | _wx.SP_3DSASH)
        nw = self._native_widget
        nw.min_pane = scaled(min_pane_size)
        # wx unsplits us on dragging the sash to an edge or double clicking it
        # if its minimum is 0 - _fit_panes sets the panes' min sizes instead
        nw.SetMinimumPaneSize(1)
        nw.SetSashGravity(sash_gravity)
        # The position to go back to - gravity moves the sash on its own
        self._keep_pos, self._wanted_pos = not sash_gravity, None
        self._on_paint = self._evt_handler(_wx.EVT_PAINT, skip=False)
        self._on_paint.subscribe(self._paint_sash)
        self._on_size = self._evt_handler(_wx.EVT_SIZE)
        self._on_size.subscribe(self._fit_panes)

    def make_panes(self, sash_position=0, first_pane=None, second_pane=None,
                   vertically=False):
        panes = first_pane or PanelWin(self), second_pane or PanelWin(self)
        nw = self._native_widget
        split = nw.SplitVertically if vertically else nw.SplitHorizontally
        split(*map(self._resolve, panes), sash_position)
        # wx redraws the native sash over our grip when resizing the panes and
        # on releasing the dragged sash, where the panes keep their size
        for pane in panes:
            pane._evt_handler(_wx.EVT_SIZE).subscribe(self._refresh_sash)
        # Only our own sash - the events of nested splitters bubble up to us
        nw.Bind(_wx.EVT_SPLITTER_SASH_POS_CHANGED, self._sash_moved, nw)
        return panes

    def _fit_panes(self):
        """Runs before wx moves the sash to fit the panes' min sizes - give
        each the room it needs, sharing what there is if they don't fit, as
        wx would squeeze the second pane to nothing."""
        nw = self._native_widget
        if not nw.IsSplit(): return
        vert = nw.GetSplitMode() == _wx.SPLIT_VERTICAL
        rooms = nw.panes_room(vert)
        avail = max(nw.GetClientSize()[not vert] - nw.GetSashSize(), 0)
        if (needed := sum(rooms)) > avail:
            rooms = [r * avail // needed for r in rooms]
        for pane, own, room in zip((nw.GetWindow1(), nw.GetWindow2()),
                                   nw.own_mins, rooms):
            pane.SetMinSize((room, own.height) if vert else (own.width, room))
        # wx forgets a position that doesn't fit, unless it's a requested one
        if self._wanted_pos: nw.SetSashPosition(self._wanted_pos, False)

    def _sash_rect(self):
        nw = self._native_widget
        pos, sash, (w, h) = nw.GetSashPosition(), nw.GetSashSize(), \
            nw.GetClientSize()
        if nw.GetSplitMode() == _wx.SPLIT_VERTICAL:
            return pos, 0, sash, h
        return 0, pos, w, sash

    def _refresh_sash(self):
        self._native_widget.RefreshRect(_wx.Rect(*self._sash_rect()))

    def _sash_moved(self, event):
        self._wanted_pos = self._keep_pos and event.GetSashPosition()
        self._refresh_sash()
        event.Skip()

    def _paint_sash(self):
        """Replaces wx's OnPaint - draw the native sash and a grip in its
        middle, a short bar like Tk's."""
        nw = self._native_widget
        dc = _wx.PaintDC(nw)
        dc.Clear()
        if nw.IsSplit():
            vert = nw.GetSplitMode() == _wx.SPLIT_VERTICAL
            _wx.RendererNative.Get().DrawSplitterSash(nw, dc,
                nw.GetClientSize(), nw.GetSashPosition(),
                _wx.VERTICAL if vert else _wx.HORIZONTAL)
            x, y, w, h = self._sash_rect()
            grip = scaled(16), scaled(2) # along and across the sash
            gw, gh = grip[::-1] if vert else grip
            dc.SetPen(_wx.TRANSPARENT_PEN)
            dc.SetBrush(_wx.Brush(_wx.SystemSettings.GetColour(
                _wx.SYS_COLOUR_BTNSHADOW)))
            dc.DrawRoundedRectangle(x + (w - gw) // 2, y + (h - gh) // 2, gw,
                                    gh, scaled(1))

    def get_sash_pos(self):
        return self._wanted_pos or self._native_widget.GetSashPosition()

    def set_sash_pos(self, sash_position):
        self._wanted_pos = self._keep_pos and sash_position
        self._native_widget.SetSashPosition(sash_position)

class _APageComponent(_AComponent):
    """Abstract base class for 'page' compoenents, i.e. notebooks and
    listbooks."""
    _native_widget: _wx.BookCtrlBase

    def add_page(self, page_component, page_title):
        self._native_widget.AddPage(self._resolve(page_component), page_title)

    def get_selected_page_index(self):
        return self._native_widget.GetSelection()

    def select_page_at_index(self, page_index: int) -> None:
        corrected_index = max(0, min(self.page_count - 1, page_index))
        if corrected_index != page_index:
            deprint(
                f'warning: attempted to set selected page to {page_index}, '
                f'out of range of available pages (0-{self.page_count - 1}). '
                f'Using {corrected_index} instead.'
            )
        self._native_widget.SetSelection(corrected_index)

    @property
    def page_count(self) -> int:
        return self._native_widget.PageCount

class TabbedPanel(_APageComponent):
    """A panel with tabs, each of which contains a different panel."""
    _native_widget: _wx.Notebook

    def __init__(self, parent, multiline=False):
        super().__init__(parent, style=_wx.NB_MULTILINE if multiline else 0)
        # never skipped - else it would go on to the notebook we may be in
        self.on_nb_page_change = self._evt_handler(
            _wx.EVT_NOTEBOOK_PAGE_CHANGED,
            lambda event: [event.GetSelection()], skip=False)

class ListPanel(_APageComponent):
    """A panel with a list of options that each correspond to a different
    panel."""
    _native_widget: _wx.Listbook

    def __init__(self, parent):
        super(ListPanel, self).__init__(parent)
        left_list = self._native_widget.GetChildren()[0]
        left_list.SetSingleStyle(_wx.LC_LIST | _wx.LC_ALIGN_LEFT)

class ScrollableWindow(_AComponent):
    """A window with a scrollbar."""
    _native_widget: _wx.ScrolledWindow

    def __init__(self, parent, scroll_horizontal=True, scroll_vertical=True):
        super(ScrollableWindow, self).__init__(parent)
        scroll_h = scaled(20 if scroll_horizontal else 0)
        scroll_v = scaled(20 if scroll_vertical else 0)
        units_h = scaled(50 if scroll_horizontal else 0)
        units_v = scaled(50 if scroll_vertical else 0)
        self._native_widget.SetScrollbars(scroll_h, scroll_v, units_h, units_v)

class CenteredSplash(_AComponent):
    """A centered splash screen without a timeout. Only disappears when either
    the entire application terminates or _stop_splash is called."""
    _native_widget: _adv.SplashScreen

    def __init__(self, splash_path, show_splash=True):
        """Creates a new CenteredSplash with an image read from the specified
        path."""
        if not show_splash:
            self._native_widget = None
            return # ha!
        splash_bitmap = _wx.Image(splash_path).ConvertToBitmap()
        # Center image on the screen and image will stay until clicked by
        # user or is explicitly destroyed when the main window is ready
        splash_style = _adv.SPLASH_CENTER_ON_SCREEN | _adv.SPLASH_NO_TIMEOUT
        # Can't use _AComponent.__init__ here, because for some ungodly reason
        # parent is the *fourth* parameter in SplashScreen
        self._native_widget = _adv.SplashScreen(
            splash_bitmap, splash_style, 1, None) # Timeout - ignored
        self._on_close_evt = self._evt_handler(_wx.EVT_CLOSE)
        self._on_close_evt.subscribe(self._stop_splash)
        _wx.Yield() # paint it, there is no event loop running while we boot

    def __enter__(self): return self

    def _stop_splash(self):
        """Hides and terminates the splash screen."""
        if self._native_widget is None: return
        self.visible = False # it's only destroyed once the event loop idles
        self.native_destroy()
        self._native_widget = None # a click closes us, then we exit the with

    def __exit__(self, exc_type, exc_val, exc_tb):
        self._stop_splash()

class DnDNotebook(WithDragEvents, TabbedPanel): # Dragger?
    """A wx.Notebook wrapper that enables draggable Tabs."""

    def __init__(self, *args, **kwargs):
        # CaptureMouse works badly in wxGTK/OSX - TODO(inf) Test in wx3
        kws = {} if _wx.Platform != '__WXMSW__' else {
            'on_drag_start': self._on_drag_start, 'on_drag': self._on_drag,
            'on_drag_end': self._on_drag_end,
            'on_drag_end_forced': self._on_drag_end_forced}
        super().__init__(*args, **kws, **kwargs)
        self.__dragX = 0
        self.__dragging = _wx.NOT_FOUND
        self.__justSwapped = _wx.NOT_FOUND
        self._tab_menu = Links()
        #--Setup Popup menu for Right Click on a Tab
        self._on_ctxt_menu = self._evt_handler(_wx.EVT_CONTEXT_MENU,
            lambda event: [self._native_widget.HitTest(
                self._native_widget.ScreenToClient(event.GetPosition()))[0]])
        self._on_ctxt_menu.subscribe(self._do_tab_menu)

    def _do_tab_menu(self, tab_index):
        if tab_index != _wx.NOT_FOUND:
            self._tab_menu.popup_menu(self, None)
            return EventResult.FINISH

    def _on_drag_start(self, mouse_evnt, lb_dex_and_flags):
        if not self._native_widget.HasCapture(): # or blow up on CaptureMouse()
            self.__dragging = lb_dex_and_flags[0] # NOT_FOUND if on no tab
            if self.__dragging != _wx.NOT_FOUND:
                self.__dragX = mouse_evnt.evt_pos[0]
                self.__justSwapped = _wx.NOT_FOUND
                self._native_widget.CaptureMouse()

    def _on_drag_end_forced(self):
        self.__dragging = _wx.NOT_FOUND
        self.set_cursor()

    def _on_drag_end(self, mouse_evnt):
        if self.__dragging != _wx.NOT_FOUND:
            self.set_cursor()
            self.__dragging = _wx.NOT_FOUND
            try:
                self._native_widget.ReleaseMouse()
            except AssertionError:
                # PyAssertionError: C++ assertion "GetCapture() == this"
                # failed at ..\..\src\common\wincmn.cpp(2536) in
                # wxWindowBase::ReleaseMouse(): attempt to release mouse,
                # but this window hasn't captured it
                pass

    def _on_drag(self, mouse_evnt, _lb_dex_and_flags):
        if self.__dragging != _wx.NOT_FOUND:
            pos = mouse_evnt.evt_pos
            if abs(pos[0] - self.__dragX) > 5:
                self.set_cursor(hand=True)
            newPos = self._native_widget.HitTest(pos)[0]
            if newPos in (_wx.NOT_FOUND, self.__dragging):
                self.__justSwapped = _wx.NOT_FOUND
            else:
                if self.__justSwapped == newPos:
                    return
                # We'll do the swapping by removing all pages in the way,
                # then readding them in the right place.  Do this because
                # it makes the tab we're dragging not have to refresh, whereas
                # if we just removed the current page and reinserted it in the
                # correct position, there would be refresh artifacts
                oldPos = self.__justSwapped = self.__dragging
                self.__dragging = newPos
                if newPos < oldPos:
                    left,right,step = newPos,oldPos,1
                else:
                    left,right,step = oldPos+1,newPos+1,-1
                insert = left+step
                addPages = [(self._native_widget.GetPage(x),self._native_widget.GetPageText(x)) for x in range(left,right)]
                addPages.reverse()
                num = right - left
                for i in range(num):
                    self._native_widget.RemovePage(left)
                for page,title in addPages:
                    self._native_widget.InsertPage(insert,page,title)
                self.drag_tab(newPos)
