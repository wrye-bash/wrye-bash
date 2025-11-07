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
"""Houses DocumentViewer, a class for viewing various types of documents (e.g.
webpages, text and PDFs)."""
from __future__ import annotations

__author__ = u'Infernio'

import webbrowser
from enum import Enum
from urllib.parse import urljoin
from urllib.request import pathname2url

import wx as _wx

from .base_components import _AComponent
from .buttons import PureImageButton
from .images import GuiImage
from .layouts import VLayout
from .text_components import TextArea
from .. import env
from ..bolt import deprint, redirect_stdout_to_deprint
from ..exception import StateError
from ..paths import decoder

# Try to import html2 webview, may not be available everywhere
try:
    import wx.html2 as _wx_html2
    if _wx_html2.WebView.IsBackendAvailable(_wx_html2.WebViewBackendEdge):
        _browser_backend = _wx_html2.WebViewBackendEdge
    else:
        _browser_backend = _wx_html2.WebViewBackendDefault
except ImportError:
    _wx_html2 = _browser_backend = None
# Try to import the PDF viewer, may not be available everywhere
try:
    # wx.lib.pdfviewer uses a raw print statment, UGH!
    with redirect_stdout_to_deprint():
        from wx.lib.pdfviewer import pdfViewer as _PdfViewer
except ImportError:
    _PdfViewer = None

def web_viewer_available():
    """Checks if WebViewer and its wx backing are available, meaning that we
    can render HTML.

    :return: True if we can render HTML."""
    return bool(_wx_html2) and not env.in_mo2_vfs()

def pdf_viewer_available():
    """Checks if pdfViewer is available, meaning that we can display PDFs.

    :return: True if we can render PDFs."""
    return bool(_PdfViewer) and _wx.VERSION >= (4, 1)

class ViewerMode(Enum):
    """The different types of viewers that DocumentViewer can display."""
    HTML = 'html'
    PDF =  'pdf'
    TEXT = 'txt'

class WebViewer(_AComponent):
    """Implements an HTML & CSS renderer with JavaScript support. May not be
    available on all platforms (see web_viewer_available()). Also
    creates three navigation buttons for going back and forwards in the
    browsing history and reloading the current page.

    Basic control from the Python side is offered through methods for
    navigating the history, clearing the history, navigating to a URL and
    reloading the current page."""
    _native_widget: _wx_html2.WebView

    def __init__(self, parent, icon_list, buttons_parent=None):
        """Creates a new WebViewer with the specified parent.

        :param parent: The object that this web viewer belongs to. May be a wx
            object or a component.
        :param icon_list: A tuple of GuiImages to use for the image buttons.
            Order is back, forward, reload.
        :param buttons_parent: The object that the navigation buttons belong
            to. If None, the same parent will be used."""
        if buttons_parent is None: buttons_parent = parent
        # Can't use _AComponent.__init__ because we can't instantiate WebView
        # directly
        self._native_widget = _wx_html2.WebView.New(
            self._resolve(parent), backend=_browser_backend)
        self._back_button = PureImageButton(buttons_parent, icon_list[0],
            btn_tooltip=_('Go Back'), on_click=self.go_back)
        self._forward_button = PureImageButton(buttons_parent, icon_list[1],
            btn_tooltip=_('Go Forwards'), on_click=self.go_forward)
        self._reload_button = PureImageButton(buttons_parent, icon_list[2],
            btn_tooltip=_('Reload'), on_click=self.reload)
        # Events - internal use only for now, expose if needed
        self._on_new_window = self._evt_handler(
            _wx_html2.EVT_WEBVIEW_NEWWINDOW, lambda event: [event.GetURL()])
        self._on_new_window.subscribe(self._handle_new_window_opened)
        self._on_loading = self._evt_handler(_wx_html2.EVT_WEBVIEW_NAVIGATED)
        self._on_loading.subscribe(self.update_buttons)

    @staticmethod
    def _handle_new_window_opened(new_url: str):
        """Internal method used as a callback when attempting to open a link
        in a new tab or window. We don't support that, so we just open it in
        the user's browser instead.

        :param new_url: The URL of the visited page."""
        webbrowser.open(new_url, new=2)

    def clear_history(self):
        """Clears the browsing history. Navigation buttons will be updated."""
        self._native_widget.ClearHistory()
        self.update_buttons()

    def get_navigation_buttons(self):
        """Returns a tuple containing references to the three navigation
        buttons for this WebViewer. The first is a 'back' button that will go
        to the last page in the browsing history when clicked, the second is a
        'forward' button that will go to the next page in the browsing history
        when clicked and the third is a 'reload' button which will reload the
        current page. They will be disabled when there are no pages for them to
        go to or when the entire WebViewer is disabled.

        :return: A tuple containing the navigation buttons for this
                 WebViewer."""
        return self._back_button, self._forward_button, self._reload_button

    def go_back(self):
        """Goes one step back in the browsing history, if that is possible.
        Navigation buttons will be updated accordingly."""
        if self._native_widget.CanGoBack():
            self._native_widget.GoBack()
        # do this just in case CanGoBack() is false and we're out of sync
        self.update_buttons()

    def go_forward(self):
        """Goes one step forward in the browsing history, if that is possible.
        Navigation buttons will be updated accordingly."""
        if self._native_widget.CanGoForward():
            self._native_widget.GoForward()
        # do this just in case CanGoForward() is false and we're out of sync
        self.update_buttons()

    def open_file(self, file_path: str):
        """Opens the specified file by turning it into a 'file:' URL.

        :param file_path: The path to the file to open."""
        file_url = urljoin(u'file:', pathname2url(file_path))
        self.open_url(file_url)

    def open_url(self, url: str):
        """Opens the specified URL.

        :param url: The URL to open."""
        self._native_widget.LoadURL(url)

    def reload(self, bypass_cache=False):
        """Reloads the current website.

        :param bypass_cache: If set to True, disregard any entries in the
                             cache and reload them from the website instead."""
        if bypass_cache:
            reload_flags = _wx_html2.WEBVIEW_RELOAD_NO_CACHE
        else:
            reload_flags = _wx_html2.WEBVIEW_RELOAD_DEFAULT
        self._native_widget.Reload(reload_flags)

    def update_buttons(self):
        """Enables or disables the navigation buttons depending on the status
        of the browsing history (is there anything to go back / forward to?)
        and whether or not the WebViewer itself is enabled (if the WebViewer
        is disabled, the navigation buttons will be disabled as well)."""
        can_enable = self.enabled
        self._back_button.enabled = can_enable and \
                                    self._native_widget.CanGoBack()
        self._forward_button.enabled = can_enable and \
                                       self._native_widget.CanGoForward()
        self._reload_button.enabled = can_enable

class PDFViewer(_AComponent):
    """Implements a simple PDF viewer. Only available if PyMuPDF or PyPDF2 is
    installed. PyPDF2 is pure Python, but PyMuPDF is *vastly* more complete and
    hence preferred."""
    _native_widget: _PdfViewer

    def __init__(self, parent):
        super(PDFViewer, self).__init__(parent, nid=-1, pos=(-1, -1),
            size=(-1, -1), style=0) # has no defaults, so need to specify them

    def open_file(self, file_path: str) -> None:
        """Opens the specified PDF file.

        :param file_path: The path to the file to open."""
        self._native_widget.LoadFile(file_path)

class DocumentViewer(_AComponent):
    """A viewer for a variety of document types. Can display webpages, text and
    PDFs."""

    def __init__(self, parent, button_icons: list[GuiImage]):
        """Creates a new DocumentViewer with the specified parent.

        :param parent: The object that this HTML display belongs to. May be a
            wx object or a component.
        :param button_icons: A tuple of GuiImages to use for the image buttons.
            Order is back, forward, reload."""
        super().__init__(parent)
        # the viewers we have - the fallback/plaintext widget always
        self._text_ctrl = TextArea(self, editable=False)
        self._viewers = {ViewerMode.TEXT: self._text_ctrl}
        if web_viewer_available():
            # We can render HTML, create the WebViewer and use its buttons
            self._viewers[ViewerMode.HTML] = web_viewer = WebViewer(
                self, button_icons, parent)
            self._nav_buttons = web_viewer.get_navigation_buttons()
        else:
            # Emulate the buttons WebViewer would normally provide
            self._nav_buttons = tuple(
                PureImageButton(parent, btn_icon, btn_tooltip='')
                for btn_icon in button_icons)
        if pdf_viewer_available():
            self._viewers[ViewerMode.PDF] = PDFViewer(self)
        VLayout(item_weight=4, item_expand=True,
                items=[*self._viewers.values()]).apply_to(self)
        self._switch_to(ViewerMode.TEXT) # default to text

    def _switch_to(self, viewer_mode: ViewerMode):
        """Show the viewer of viewer_mode, hide and disable the others - the
        buttons of the WebViewer follow it."""
        for mode, viewer in self._viewers.items():
            viewer.enabled = viewer.visible = mode is viewer_mode
        if web_viewer := self._viewers.get(ViewerMode.HTML):
            web_viewer.update_buttons()
        self.update_layout()

    @property
    def fallback_text(self):
        """Returns the fallback text displayed by the text display."""
        return self._text_ctrl.text_content

    def load_text(self, target_text):
        """Switches to text mode and sets the specified text as the unmodified
        contents of the text display."""
        if not isinstance(target_text, str): # needs to be unicode by now
            raise StateError('DocumentViewer can only load unicode text.')
        self._text_ctrl.text_content = target_text
        self._text_ctrl.modified = False
        self._switch_to(ViewerMode.TEXT)

    def is_text_modified(self):
        """Returns True if the text display has been marked as modified,
        either by the user editing it or by calling set_text_modified(True)."""
        return self._text_ctrl.modified

    def set_text_modified(self, text_modified):
        """Changes whether the text display is marked as modified or not."""
        self._text_ctrl.modified = text_modified

    def set_text_editable(self, text_editable: bool):
        """Changes whether or not the text display is editable."""
        self._text_ctrl.editable = text_editable

    def get_buttons(self):
        """Returns the three navigation buttons as a tuple. Order is prev,
        next, reload."""
        return self._nav_buttons

    def load_file(self, file_path, viewer_mode=ViewerMode.HTML, *,
                  text_fallback=None):
        """Load a file in the viewer of viewer_mode. If we do not have that
        viewer - or, for a PDF, the file is not one - load text_fallback,
        else the file as text.

        :param file_path: A paths.Path instance or a unicode string."""
        viewer = self._viewers.get(viewer_mode)
        if viewer_mode is ViewerMode.PDF:
            with open(file_path, 'rb') as ins:
                if ins.read(4) != b'%PDF':
                    deprint(f'{file_path} is not a valid PDF')
                    viewer = None
        if viewer is None and text_fallback is not None:
            self.load_text(text_fallback)
        elif viewer is None or viewer_mode is ViewerMode.TEXT:
            # We can't assume that this is UTF-8 - e.g. some official Beth
            # docs in Morrowind are cp1252. However, it most likely is UTF-8
            # or UTF-8-compatible (ASCII), so try that first.
            with open(file_path, 'rb') as ins:
                self.load_text(decoder(ins.read(), 'utf-8'))
        else:
            if viewer_mode is ViewerMode.HTML:
                viewer.clear_history()
            viewer.open_file(f'{file_path}')
            self._switch_to(viewer_mode)
