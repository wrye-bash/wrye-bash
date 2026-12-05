"""The document viewers in the app: the Doc Browser with html, text, wtxt and pdf docs (and editing them), the Plugin
Checker and the Wrye log window - which viewer shows and what the text view holds. Then the same without a web viewer."""
import os, sys, traceback
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sclib import pump
def run(frame, shot, log, auto):
    import wx
    from bash import balt, bass, bosh, bolt
    from bash.basher import frames
    from bash.gui import doc_viewer as dv
    def shown(viewer):
        kids = [(type(c).__name__, c.IsShown(), c.IsEnabled()) for c in viewer._native_widget.GetChildren()]
        return [k for k, s, e in kids if s], [k for k, s, e in kids if s != e]
    def view(viewer):
        buttons = [b.enabled for b in viewer.get_buttons()]
        if 'WebView' in shown(viewer)[0]:
            # back and forward follow the history of the web view, that changes as pages load - on their own time
            buttons[:2] = ['history'] * 2
        return f'shows {shown(viewer)[0]} (shown but disabled or the reverse: {shown(viewer)[1]}) | text {viewer.fallback_text[:26]!r} | ' \
               f'modified {viewer.is_text_modified()} | buttons {buttons}'
    docs = bosh.modInfos.store_dir.join('Docs'); docs.makedirs()
    files = {'Alpha Mod.esp': ('alpha.html', b'<html><body><p>alpha html</p></body></html>'),
             'Beta & Gamma.esp': ('beta.txt', b'beta plain text'),
             'Delta Patch.esp': ('delta.pdf', b'this is no pdf'),
             'Epsilon.esp': ('epsilon.txt', b'= Epsilon ==================#\nwtxt body\n')}
    for mod, (name, data) in files.items():
        with open(docs.join(name).s, 'wb') as out: out.write(data)
        bosh.modInfos[bolt.FName(mod)].set_table_prop('doc', docs.join(name))
    def round_(tag):
        frames.DocBrowser(bosh.modInfos).show_frame(); pump(8)
        db = frame.docBrowser
        for mod in files:
            try:
                db.SetMod(mod); pump(8)
                log(f'[{tag}] doc of {mod}: {view(db._doc_ctrl)}')
            except Exception:
                log(f'[{tag}] doc of {mod} FAILED', traceback.format_exc().replace('\n', ' | ')[-400:])
        try:
            db.SetMod('Alpha Mod.esp'); pump(6)
            db._edit_box.is_checked = True; db._do_edit(True); pump(6)
            log(f'[{tag}] editing the html doc: {view(db._doc_ctrl)}')
            db._edit_box.is_checked = False; db._do_edit(False); pump(8)
            log(f'[{tag}] no longer editing it: {view(db._doc_ctrl)}')
            db.SetMod('Zeta Overhaul.esp'); pump(6)
            log(f'[{tag}] a plugin without doc: {view(db._doc_ctrl)}')
        except Exception:
            log(f'[{tag}] editing FAILED', traceback.format_exc().replace('\n', ' | ')[-400:])
        db.on_closing(); pump(4)
        try:
            # no record scan: the fake plugins have no records, its progress raises for an empty total
            bass.settings['bash.modChecker.showPlugins'] = False
            frames.PluginChecker().show_frame(); pump(10)
            pc = frame.plugin_checker; pc.CheckMods(); pump(10)
            log(f'[{tag}] plugin checker: {view(pc._html_ctrl)}')
            pc.on_closing(); pump(4)
        except Exception:
            log(f'[{tag}] plugin checker FAILED', traceback.format_exc().replace('\n', ' | ')[-400:])
        try:
            before = set(wx.GetTopLevelWindows())
            balt.show_log(frame, '= A Wrye log\n* an item\n', 'Log title', wrye_log=True); pump(10)
            new = [w for w in wx.GetTopLevelWindows() if w not in before]
            views = [c for w in new for c in w.GetChildren() if any(type(g).__name__ in ('WebView', 'TextCtrl') for g in c.GetChildren())]
            for v in views:
                kids = [(type(c).__name__, c.IsShown()) for c in v.GetChildren()]
                txt = next((c.GetValue() for c in v.GetChildren() if type(c).__name__ == 'TextCtrl'), '')
                log(f'[{tag}] wrye log window: shows {[k for k, s in kids if s]} | text {txt[:26]!r}')
            if not views: log(f'[{tag}] wrye log window: no document viewer found in {[type(w).__name__ for w in new]}')
            for w in new: w.Destroy()
            pump(4)
        except Exception:
            log(f'[{tag}] wrye log FAILED', traceback.format_exc().replace('\n', ' | ')[-400:])
    log('web viewer available:', dv.web_viewer_available(), '| pdf viewer available:', dv.pdf_viewer_available())
    round_('all viewers')
    dv.web_viewer_available = lambda: False
    if hasattr(frames, 'web_viewer_available'): frames.web_viewer_available = dv.web_viewer_available
    balt.web_viewer_available = dv.web_viewer_available
    round_('no web viewer')
