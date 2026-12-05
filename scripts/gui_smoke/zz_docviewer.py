"""DocumentViewer: which viewer shows for html, pdf, a fake pdf and text files, with and without the web/pdf viewers.
Runs on the old API (try_load_*) and the new one (load_file)."""
import sys, os, tempfile; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from harness import *
from bash.gui import doc_viewer as dv
from bash.gui import DocumentViewer, ViewerMode
from bash import balt
d = tempfile.mkdtemp()
def mk(name, data):
    p = os.path.join(d, name); open(p, 'wb').write(data); return p
html = mk('a.html', b'<html><body><h1>Title</h1><p>hello html</p></body></html>')
txt = mk('a.txt', 'plain text é'.encode('utf-8'))
cp1252 = mk('b.txt', 'café'.encode('cp1252'))
fake_pdf = mk('fake.pdf', b'not a pdf at all')
try:
    import fitz
    doc = fitz.open(); doc.new_page(); real_pdf = os.path.join(d, 'real.pdf'); doc.save(real_pdf)
except Exception as e:
    real_pdf = None; print('no real pdf:', type(e).__name__)
print('web viewer available:', dv.web_viewer_available(), '| pdf viewer available:', dv.pdf_viewer_available())
new_api = hasattr(DocumentViewer, 'load_file')
def load(v, path, mode, fallback=None):
    if new_api:
        return v.load_file(path, mode, text_fallback=fallback) if fallback is not None else v.load_file(path, mode)
    if mode is ViewerMode.HTML:
        if fallback is not None and not dv.web_viewer_available(): return v.load_text(fallback) # what PluginChecker did
        return v.try_load_html(path)
    return v.try_load_pdf(path) if mode is ViewerMode.PDF else v.try_load_text(path)
def state(v):
    kids = {type(c).__name__: (c.IsShown(), c.IsEnabled()) for c in v._native_widget.GetChildren()}
    shown = sorted(k for k, (s, e) in kids.items() if s)
    assert all(s == e for s, e in kids.values()), kids
    return shown, v.fallback_text[:22], v.is_text_modified(), [b.enabled for b in v.get_buttons()]
def run(tag):
    host = wx.Frame(None, size=(500, 400)); host.Show()
    v = DocumentViewer(host, balt.get_dv_bitmaps() if hasattr(balt, 'get_dv_bitmaps') else None); pump(5)
    print(f'[{tag}] new: shown {state(v)}')
    for name, path, mode, fb in (('html', html, ViewerMode.HTML, None), ('html + fallback', html, ViewerMode.HTML, 'the fallback'),
            ('txt', txt, ViewerMode.TEXT, None), ('cp1252 txt', cp1252, ViewerMode.TEXT, None), ('fake pdf', fake_pdf, ViewerMode.PDF, None),
            ('real pdf', real_pdf, ViewerMode.PDF, None), ('html again', html, ViewerMode.HTML, None)):
        if path is None: continue
        try: load(v, path, mode, fb); pump(8); res = state(v)
        except Exception as e: res = f'{type(e).__name__}: {e}'
        print(f'[{tag}] {name:16} -> {res}')
    v.load_text('typed'); v.set_text_editable(True); v.set_text_modified(True); pump(3)
    print(f'[{tag}] load_text + modified -> {state(v)}')
    try: v.load_text(b'bytes')
    except Exception as e: print(f'[{tag}] load_text(bytes) -> {type(e).__name__}')
    host.Destroy(); pump(3)
from bash.gui import images
try: balt.get_dv_bitmaps()
except Exception: balt.get_dv_bitmaps = lambda: [images.get_image(k) if hasattr(images, 'get_image') else None for k in ('back.16', 'forward.16', 'reload.16')]
run('all viewers')
dv.web_viewer_available = lambda: False
run('no web viewer')
dv.pdf_viewer_available = lambda: False
run('no web, no pdf viewer')
print('done')
