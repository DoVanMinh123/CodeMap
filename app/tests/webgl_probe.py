"""Can a plain web window on this machine use WebGL at all? Nothing of CodeMap in it: smoke_mac.py uses the answer to
tell "this (virtual) machine has no graphics" from "CodeMap does not draw its map". Prints yes / no and why."""
import json
import threading
import time

import webview

JS = """(() => { const c = document.createElement('canvas'), g = c.getContext('webgl2') || c.getContext('webgl');
  if (!g) return JSON.stringify([false, 'no context']);
  const i = g.getExtension('WEBGL_debug_renderer_info');
  return JSON.stringify([!g.isContextLost() && !!g.createFramebuffer(),
    'lost: ' + g.isContextLost() + ', renderer: ' + (i && g.getParameter(i.UNMASKED_RENDERER_WEBGL))]); })()"""


def ask(window):
    ok, why = False, "no answer"
    try:
        for _ in range(4):              # the graphics process may still be starting
            time.sleep(2)
            ok, why = json.loads(window.evaluate_js(JS))
            if ok:
                break
    finally:
        print("yes" if ok else "no", why, flush=True)
        window.destroy()


w = webview.create_window("WebGL?", html="<p>WebGL?</p>", width=400, height=300)
threading.Timer(60, lambda: __import__("os")._exit(3)).start()
webview.start(ask, w)
__import__("os")._exit(0)
