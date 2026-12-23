import os
import base64
import re
import json

WEB_DIR = 'web'
OUTPUT_FILE = 'cimbar_portable.html'

def read_file(filename):
    filepath = os.path.join(WEB_DIR, filename)
    with open(filepath, 'r', encoding='utf-8') as f:
        return f.read()

def read_binary(filename):
    filepath = os.path.join(WEB_DIR, filename)
    with open(filepath, 'rb') as f:
        return f.read()

def main():
    print("Starting standalone single-file HTML packaging...")

    # 1. Read and base64-encode WebAssembly (embedded ONCE in the output)
    wasm_bytes = read_binary('cimbar_js.2026-11-18T0531.wasm')
    wasm_base64 = base64.b64encode(wasm_bytes).decode('utf-8')
    print(f"Loaded WASM binary, encoded size: {len(wasm_base64) / 1024 / 1024:.2f} MB")

    # 2. Read Core JS libraries
    qrcode_js = read_file('qrcode.min.js')
    jsqr_js = read_file('jsqr.js')
    zstd_js = read_file('zstd.2026-11-18T0531.js')
    cimbar_wrapper_js = read_file('cimbar_js.2026-11-18T0531.js')
    i18n_js = read_file('i18n.js')
    send_js = read_file('send.2026-11-18T0531.js')
    send_js = send_js.replace('"current-file"', '"send-current-file"')

    # 3. Compile Web Worker code (WITHOUT embedded WASM)
    worker_js_raw = read_file('recv-worker.2026-11-18T0531.js')
    # Strip the importScripts line
    worker_js_raw = re.sub(r"importScripts\(['\"].*?['\"]\);", "", worker_js_raw)
    
    # Strip the header block from worker_js_raw to declare them properly at top of compiled worker
    header_pattern = r"let _wasmInitialized\s*=\s*false;.*?var Module\s*=\s*\{.*?onRuntimeInitialized:.*?\}\s*;"
    worker_js_raw = re.sub(header_pattern, "", worker_js_raw, flags=re.DOTALL)
    
    cimbar_wrapper_json = json.dumps(cimbar_wrapper_js)
    
    # Worker receives pre-compiled WASM module or binary + Emscripten code via postMessage
    worker_js_compiled = f"""
    var _wasmInitialized = false;
    var _buffs = {{}};
    var _offscreen = undefined;
    var _offscreenCtx = undefined;
    var Module;
    
    // Save the real frame-processing onmessage handler (set later by worker_js_raw)
    var _frameHandler = null;
    
    {worker_js_raw}
    
    // Capture the onmessage handler that worker_js_raw just set
    _frameHandler = self.onmessage;
    
    // Override with our init handler that waits for WASM binary/module + wrapper code
    self.onmessage = function(e) {{
      if (e.data && e.data.type === 'initWasm') {{
        // Set up Module with received WASM module or binary
        Module = {{
          preRun: [],
          onRuntimeInitialized: function() {{
            console.info("Worker WASM initialized via shared binary/module");
            _wasmInitialized = true;
            self.postMessage({{ type: 'startWasm', ready: "ready!" }});
            // Now install the real frame handler
            self.onmessage = _frameHandler;
          }}
        }};
        if (e.data.wasmModule) {{
          Module.instantiateWasm = function(imports, successCallback) {{
            WebAssembly.instantiate(e.data.wasmModule, imports).then(function(instance) {{
              successCallback(instance, e.data.wasmModule);
            }}).catch(function(err) {{
              console.error("Worker instantiateWasm error:", err);
            }});
            return {{}};
          }};
        }} else if (e.data.buffer) {{
          Module.wasmBinary = new Uint8Array(e.data.buffer);
        }}
        // Execute the Emscripten wrapper code received from main thread
        (0, eval)(e.data.wrapperCode);
        return;
      }}
      // Reply if any frame message arrives before WASM finishes initializing
      self.postMessage({{ error: "wasm not ready" }});
    }};
    """
    
    # Escape backticks inside the worker code for safe template literal inclusion
    worker_code_escaped = worker_js_compiled.replace('\\', '\\\\').replace('`', '\\`').replace('$', '\\$')

    # 4. Read main/recv JS files and rename conflicting drawer IDs
    main_js = read_file('main.2026-11-18T0531.js')
    main_js = main_js.replace('"nav-container"', '"send-nav-container"')
    main_js = main_js.replace('"nav-button"', '"send-nav-button"')
    main_js = main_js.replace('"nav-content"', '"send-nav-content"')
    main_js = main_js.replace("'nav-button'", "'send-nav-button'")
    main_js = main_js.replace("'nav-content'", "'send-nav-content'")
    main_js = main_js.replace('"current-file"', '"send-current-file"')
    main_js = main_js.replace('"nav-find-file-link"', '"send-nav-find-file-link"')
    main_js = main_js.replace(
        'document.getElementById(id).innerHTML = msg;',
        'var elem = document.getElementById(id) || document.getElementById("send-" + id) || document.getElementById("recv-" + id); if (elem) elem.innerHTML = msg;'
    )
    main_js = main_js.replace(
        'dragdrop.classList.add("active");',
        'var invisi = document.getElementById("dragdrop"); if (invisi) invisi.classList.add("active");'
    )
    main_js = main_js.replace(
        'Main.dragDrop(e);',
        'if (typeof showView === "function") showView("send"); Main.dragDrop(e);'
    )

    recv_js = read_file('recv.2026-11-18T0531.js')
    recv_js = recv_js.replace('"nav-container"', '"recv-nav-container"')
    recv_js = recv_js.replace('"nav-button"', '"recv-nav-button"')
    recv_js = recv_js.replace('"nav-content"', '"recv-nav-content"')
    # Redirect worker creation to a Blob URL
    recv_js = recv_js.replace("new Worker('recv-worker.2026-11-18T0531.js')", "new Worker(window.CIMBAR_WORKER_URL)")
    recv_js = recv_js.replace("new Worker('recv-worker.js')", "new Worker(window.CIMBAR_WORKER_URL)")

    # Inject postMessage to send precompiled WASM module (or binary fallback) to each worker
    recv_js = recv_js.replace(
        "_workers.push(new Worker(window.CIMBAR_WORKER_URL));",
        """var w = new Worker(window.CIMBAR_WORKER_URL);
        var sendInitToWorker = function() {
          if (window.CIMBAR_WASM_MODULE) {
            try {
              w.postMessage({ type: 'initWasm', wasmModule: window.CIMBAR_WASM_MODULE, wrapperCode: window.CIMBAR_WRAPPER_CODE });
              return;
            } catch (e) {
              console.warn("postMessage(WebAssembly.Module) unsupported, falling back to ArrayBuffer:", e);
            }
          }
          if (window.CIMBAR_WASM_BINARY) {
            var copyBuf = window.CIMBAR_WASM_BINARY.buffer.slice(0);
            w.postMessage({ type: 'initWasm', buffer: copyBuf, wrapperCode: window.CIMBAR_WRAPPER_CODE }, [copyBuf]);
          }
        };
        if (window.CIMBAR_WASM_MODULE || window.CIMBAR_WASM_BINARY) {
          sendInitToWorker();
        } else if (window.CIMBAR_WASM_READY) {
          window.CIMBAR_WASM_READY.then(sendInitToWorker);
        }
        _workers.push(w);"""
    )

    # Add continuous scanning and reset logic to Sink inside recv_js
    reset_js = """    resetDecoder: function () {
      _isReassembling = false;
      _lastReassembledId = null;
      _mode = _userMode;
      const currentMode = _mode || 68;
      const tempMode = currentMode === 4 ? 68 : 4;
      Module._cimbard_configure_decode(tempMode);
      Module._cimbard_configure_decode(currentMode);
      Sink.allocate();
      Recv.render_progress([]);
      
      // Reset Mode UI label to Auto / user selection
      var navContainer = document.getElementById("nav-container");
      var recvNavContainer = document.getElementById("recv-nav-container");
      var container = recvNavContainer || navContainer;
      if (container) {
        if (_userMode == 0) {
          container.classList.add("mode-auto");
          container.classList.remove("mode-b");
          var modeValEl = document.getElementById("mode-val");
          if (modeValEl) modeValEl.innerHTML = "Auto";
        }
      }
    },
    reassemble_file: function (id) {"""
    recv_js = recv_js.replace("reassemble_file: function (id) {", reset_js)

    decompress_reset_js = """Zstd.decompress(name, id);
        setTimeout(() => {
          Sink.resetDecoder();
          console.log("Decoder reset for continuous scanning.");
        }, 1500);"""
    recv_js = recv_js.replace("Zstd.decompress(name, id);", decompress_reset_js)

    # 5. Extract HTML templates and styles from index.html, send.html, recv.html
    index_html = read_file('index.html')
    send_html = read_file('send.html')
    recv_html = read_file('recv.html')

    # Extract CSS from style tags
    def extract_style(html_content):
        match = re.search(r'<style>(.*?)</style>', html_content, re.DOTALL)
        return match.group(1) if match else ""

    index_css = extract_style(index_html)
    send_css = extract_style(send_html)
    send_css = send_css.replace('#nav-container', '#send-nav-container')
    send_css = send_css.replace('#nav-button', '#send-nav-button')
    send_css = send_css.replace('#nav-content', '#send-nav-content')
    send_css = send_css.replace('#current-file', '#send-current-file')
    send_css = send_css.replace('#nav-find-file-link', '#send-nav-find-file-link')
    
    recv_css = extract_style(recv_html)
    recv_css = recv_css.replace('#nav-container', '#recv-nav-container')
    recv_css = recv_css.replace('#nav-button', '#recv-nav-button')
    recv_css = recv_css.replace('#nav-content', '#recv-nav-content')

    # Extract body content (excluding scripts)
    def extract_body_elements(html_content):
        match = re.search(r'<body>(.*?)</body>', html_content, re.DOTALL)
        if match:
            content = match.group(1).strip()
            # Strip out any script blocks
            content = re.sub(r'<script.*?>.*?</script>', '', content, flags=re.DOTALL)
            return content
        return ""

    index_body = extract_body_elements(index_html)
    index_body = index_body.replace('href="send.html"', 'href="javascript:void(0)" onclick="if(event)event.stopPropagation(); showView(\'send\')"')
    index_body = index_body.replace('href="recv.html"', 'href="javascript:void(0)" onclick="if(event)event.stopPropagation(); showView(\'recv\')"')
    index_body = index_body.replace('class="card card-send"', 'class="card card-send" onclick="showView(\'send\')" style="cursor: pointer;"')
    index_body = index_body.replace('class="card card-recv"', 'class="card card-recv" onclick="showView(\'recv\')" style="cursor: pointer;"')
    
    send_body = extract_body_elements(send_html)
    send_body = send_body.replace('href="index.html"', 'href="javascript:void(0)" onclick="showView(\'hub\')"')
    send_body = send_body.replace('id="nav-container"', 'id="send-nav-container"')
    send_body = send_body.replace('id="nav-button"', 'id="send-nav-button"')
    send_body = send_body.replace('id="nav-content"', 'id="send-nav-content"')
    send_body = send_body.replace('id="current-file"', 'id="send-current-file"')
    send_body = send_body.replace('id="nav-find-file-link"', 'id="send-nav-find-file-link"')
    send_body = send_body.replace('Main.blurNav()', 'Main.blurNav()')
    send_body = send_body.replace('Main.clickNav()', 'Main.clickNav()')
    send_body = send_body.replace('Main.clickFileInput()', 'Main.clickFileInput()')
    send_body = send_body.replace('Main.fileInput(this)', 'Main.fileInput(this)')
    
    recv_body = extract_body_elements(recv_html)
    recv_body = recv_body.replace('href="index.html"', 'href="javascript:void(0)" onclick="showView(\'hub\')"')
    recv_body = recv_body.replace('id="nav-container"', 'id="recv-nav-container"')
    recv_body = recv_body.replace('id="nav-button"', 'id="recv-nav-button"')
    recv_body = recv_body.replace('id="nav-content"', 'id="recv-nav-content"')
    recv_body = recv_body.replace('id="cam-switch-item"', 'id="recv-cam-switch-item"')
    recv_body = recv_body.replace('Recv.blurNav()', 'Recv.blurNav()')
    recv_body = recv_body.replace('Recv.clickNav()', 'Recv.clickNav()')
    recv_body = recv_body.replace("Recv.setMode('Auto')", "Recv.setMode('Auto', true)")
    recv_body = recv_body.replace("Recv.setMode(this.textContent)", "Recv.setMode(this.textContent, true)")


    # 6. Generate the unified template HTML
    standalone_html = f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <title>二维码传输中心 (单文件版)</title>
  <meta name="viewport" content="width=device-width, initial-scale=1, user-scalable=no">
  
  <script type="text/javascript">
    // Protect text inputs and textareas from global keyboard capture (e.g. GLFW, Emscripten)
    (function() {{
      function isTextInput(el) {{
        if (!el) return false;
        var tag = (el.tagName || '').toUpperCase();
        return tag === 'TEXTAREA' || tag === 'INPUT' || el.isContentEditable;
      }}

      var origAdd = EventTarget.prototype.addEventListener;
      var origRemove = EventTarget.prototype.removeEventListener;
      var wrappedMap = new WeakMap();

      EventTarget.prototype.addEventListener = function(type, listener, options) {{
        if (typeof listener === 'function' && (type === 'keydown' || type === 'keypress' || type === 'keyup')) {{
          if (this instanceof HTMLTextAreaElement || this instanceof HTMLInputElement) {{
            return origAdd.call(this, type, listener, options);
          }}
          var wrapped = function(e) {{
            if (e && isTextInput(e.target)) {{
              if (e.key === 'Escape') {{
                return listener.apply(this, arguments);
              }}
              return;
            }}
            return listener.apply(this, arguments);
          }};
          wrappedMap.set(listener, wrapped);
          return origAdd.call(this, type, wrapped, options);
        }}
        return origAdd.apply(this, arguments);
      }};

      EventTarget.prototype.removeEventListener = function(type, listener, options) {{
        var wrapped = (typeof listener === 'function' && wrappedMap.get(listener)) || listener;
        return origRemove.call(this, type, wrapped, options);
      }};
    }})();
  </script>

  <style>
    /* Strict view switcher styling */
    .view-container {{
      display: none !important;
      width: 100%;
      min-height: 100vh;
      min-height: 100dvh;
      box-sizing: border-box;
    }}
    .view-container.active {{
      display: flex !important;
    }}
    #view-hub:not(.active),
    #view-send:not(.active),
    #view-recv:not(.active) {{
      display: none !important;
    }}
    #view-send.active {{
      flex-direction: column;
      align-items: center;
      justify-content: flex-start !important;
      box-sizing: border-box;
      position: relative;
    }}
    #view-hub.active {{
      flex-direction: column;
      align-items: center;
      justify-content: flex-start !important;
      box-sizing: border-box;
    }}

    @media (min-width: 769px) and (min-height: 580px) {{
      html, body {{
        height: 100vh !important;
        height: 100dvh !important;
        overflow: hidden !important;
      }}
      body {{
        padding: 0 !important;
      }}
      #view-send.active {{
        height: 100vh !important;
        height: 100dvh !important;
        overflow: hidden !important;
        padding: 20px 1rem 1rem 1rem !important;
      }}
      #view-hub.active {{
        height: 100vh !important;
        height: 100dvh !important;
        overflow: hidden !important;
        justify-content: center !important;
        padding: 0 1.5rem !important;
      }}
    }}

    @media (max-width: 768px), (max-height: 579px) {{
      html, body {{
        min-height: 100vh;
        min-height: 100dvh;
        height: auto;
        overflow-y: auto;
      }}
      body {{
        padding: 0 !important;
      }}
      #view-send.active {{
        min-height: 100vh;
        min-height: 100dvh;
        height: auto;
        overflow-y: auto;
        padding: max(1rem, env(safe-area-inset-top)) 1rem 2.5rem 1rem !important;
      }}
      #view-hub.active {{
        min-height: 100vh;
        min-height: 100dvh;
        height: auto;
        overflow-y: auto;
        padding: max(1rem, env(safe-area-inset-top)) 1.5rem 2.5rem 1.5rem !important;
      }}
    }}
    
    /* Unified index/send/recv CSS sheets */
    {index_css}
    {send_css}
    {recv_css}
  </style>
</head>
<body>

  <!-- VIEW 1: Portal Hub Landing Page -->
  <div id="view-hub" class="view-container active">
    {index_body}
  </div>

  <!-- VIEW 2: File Transmitter (Sender) -->
  <div id="view-send" class="view-container" style="display: none !important;">
    {send_body}
  </div>

  <!-- VIEW 3: File Receiver (Camera) -->
  <div id="view-recv" class="view-container" style="display: none !important;">
    {recv_body}
  </div>

  <!-- Inlined qrcode.min.js -->
  <script type="text/javascript">
    {qrcode_js}
  </script>

  <!-- Inlined jsqr.js -->
  <script type="text/javascript">
    {jsqr_js}
  </script>

  <!-- Inlined zstd.js -->
  <script type="text/javascript">
    {zstd_js}
  </script>

  <!-- WASM binary decoded ONCE and shared (main thread + workers) -->
  <script type="text/javascript">
    // Store the Emscripten wrapper code for sharing with workers
    window.CIMBAR_WRAPPER_CODE = {cimbar_wrapper_json};

    // Robust base64 decode (fetch with atob fallback for iOS WebKit / local file contexts)
    window.CIMBAR_WASM_READY = (async function() {{
      var wasmBytes = null;
      try {{
        var response = await fetch('data:application/octet-stream;base64,{wasm_base64}');
        var buffer = await response.arrayBuffer();
        wasmBytes = new Uint8Array(buffer);
      }} catch (err) {{
        console.warn("fetch data URL failed (iOS WebKit context), using synchronous atob fallback:", err);
      }}
      if (!wasmBytes) {{
        var bin = atob('{wasm_base64}');
        var len = bin.length;
        wasmBytes = new Uint8Array(len);
        for (var i = 0; i < len; i++) {{
          wasmBytes[i] = bin.charCodeAt(i);
        }}
      }}
      window.CIMBAR_WASM_BINARY = wasmBytes;
      console.log("WASM binary decoded: " + (wasmBytes.byteLength / 1024 / 1024).toFixed(2) + " MB");
      try {{
        window.CIMBAR_WASM_MODULE = await WebAssembly.compile(wasmBytes.buffer);
        console.log("WebAssembly.Module compiled once for all threads.");
      }} catch (err) {{
        console.warn("WebAssembly.compile error, fallback to raw buffer:", err);
        window.CIMBAR_WASM_MODULE = null;
      }}
      return wasmBytes;
    }})();

    // Web Worker Blob URL (worker code does NOT contain WASM binary or Emscripten wrapper)
    const workerCode = `{worker_code_escaped}`;
    const workerBlob = new Blob([workerCode], {{ type: 'application/javascript' }});
    window.CIMBAR_WORKER_URL = URL.createObjectURL(workerBlob);
    console.log("Web Worker Blob URL initialized (lightweight, no embedded WASM).");
  </script>

  <!-- Main thread WASM initialization (async, non-blocking) -->
  <script type="text/javascript">
    var canvas = document.getElementById('canvas');
    var Module;
    
    // Wait for WASM binary to be decoded, then initialize main thread Module
    window.CIMBAR_WASM_READY.then(function(wasmBinary) {{
      Module = {{
        canvas: canvas,
        onRuntimeInitialized: () => {{
          console.log("Main thread WASM loaded.");
          Main.init(canvas);
          Main.setMode('Bu');
          Main.setFPS(20);
          Main.togglePause(true); // Start paused until entered
        }}
      }};
      if (window.CIMBAR_WASM_MODULE) {{
        Module.instantiateWasm = function(imports, successCallback) {{
          WebAssembly.instantiate(window.CIMBAR_WASM_MODULE, imports).then(function(instance) {{
            successCallback(instance, window.CIMBAR_WASM_MODULE);
          }}).catch(function(err) {{
            console.error("Main thread instantiateWasm error:", err);
          }});
          return {{}};
        }};
      }} else {{
        Module.wasmBinary = wasmBinary.buffer;
      }}
      
      // Dynamically execute the Emscripten wrapper (triggers WASM instantiation)
      (0, eval)(window.CIMBAR_WRAPPER_CODE);
    }});
  </script>

  <!-- Inlined i18n Dictionary and Logic JS -->
  <script type="text/javascript">
    {i18n_js}
  </script>

  <!-- Inlined Send JS -->
  <script type="text/javascript">
    {send_js}
  </script>

  <!-- Inlined Main (Send UI) JS -->
  <script type="text/javascript">
    {main_js}
  </script>

  <!-- Inlined Recv JS -->
  <script type="text/javascript">
    {recv_js}
  </script>

  <!-- Router logic and event overrides -->
  <script type="text/javascript">
    // View routing controller
    var currentView = 'hub';

    function updateScrollState(viewId) {{
      if (!viewId) viewId = currentView;
      var isDesktop = window.innerWidth > 768 && window.innerHeight >= 580;
      var isTransmitting = document.body.classList.contains('transmitting');
      
      if (viewId === 'recv' || isTransmitting) {{
        document.body.style.overflow = 'hidden';
        document.documentElement.style.overflow = 'hidden';
        document.body.style.height = '100vh';
        document.documentElement.style.height = '100vh';
        try {{ document.body.style.height = '100dvh'; document.documentElement.style.height = '100dvh'; }} catch(e){{}}
      }} else if (viewId === 'send' || viewId === 'hub') {{
        if (isDesktop) {{
          document.body.style.overflow = 'hidden';
          document.documentElement.style.overflow = 'hidden';
          document.body.style.height = '100vh';
          document.documentElement.style.height = '100vh';
          try {{ document.body.style.height = '100dvh'; document.documentElement.style.height = '100dvh'; }} catch(e){{}}
        }} else {{
          document.body.style.overflow = 'auto';
          document.documentElement.style.overflow = 'auto';
          document.body.style.height = 'auto';
          document.documentElement.style.height = 'auto';
        }}
      }}
    }}
    window.updateScrollState = updateScrollState;
    window.addEventListener('resize', function() {{
      updateScrollState(currentView);
    }});

    function showView(viewId) {{
      if (currentView === viewId) {{
        return;
      }}
      console.log("Routing to view: " + viewId);
      currentView = viewId;
      updateScrollState(viewId);

      // Strictly isolate views: only target view gets active and display:flex; all others hidden
      var viewIds = ['hub', 'send', 'recv'];
      viewIds.forEach(function(v) {{
        var el = document.getElementById('view-' + v);
        if (el) {{
          if (v === viewId) {{
            el.classList.add('active');
            el.style.setProperty('display', 'flex', 'important');
          }} else {{
            el.classList.remove('active');
            el.style.setProperty('display', 'none', 'important');
          }}
        }}
      }});

      // Pause or resume transmitter logic to save CPU
      if (viewId === 'send') {{
        if (typeof Main !== 'undefined') {{
          Main.resize();
          const cv = document.getElementById('canvas');
          if (cv && cv.classList.contains('active')) {{
            Main.togglePause(false);
          }} else {{
            Main.togglePause(true);
          }}
        }}
      }} else {{
        if (typeof Main !== 'undefined') Main.togglePause(true);
      }}

      // If switching to Hub, reset sender state so previous barcodes don't linger
      if (viewId === 'hub') {{
        document.body.classList.remove('transmitting');
        document.documentElement.classList.remove('transmitting');
        if (typeof Main !== 'undefined' && typeof Main.reset === 'function') {{
          Main.reset();
        }}
      }}

      // Start/stop camera stream to free resources
      if (viewId === 'recv') {{
        var video = document.getElementById('video');
        if (typeof Recv !== 'undefined') {{
          if (!window.CIMBAR_WORKERS_INITIALIZED) {{
            Recv.init_ww(4);
            window.CIMBAR_WORKERS_INITIALIZED = true;
          }}
          Recv.init_video(video);
        }}
      }} else {{
        stopCamera();
      }}
    }}

    // Safe camera teardown helper
    function stopCamera() {{
      var video = document.getElementById('video');
      if (video && video.srcObject) {{
        const stream = video.srcObject;
        const tracks = stream.getTracks();
        tracks.forEach(track => track.stop());
        video.srcObject = null;
        console.log("Camera stream stopped.");
      }}
      if (typeof Recv !== 'undefined') {{
        Recv.stop_video();
      }}
    }}


    // Override the buttons/links in Hub Portal to perform SPA routing
    function initSPA() {{
      const startSendBtn = document.querySelector('.card-send .btn');
      if (startSendBtn) {{
        startSendBtn.href = "javascript:void(0)";
        startSendBtn.onclick = (e) => {{
          if (e) {{
            e.preventDefault();
            e.stopPropagation();
          }}
          showView('send');
        }};
      }}

      const startRecvBtn = document.querySelector('.card-recv .btn');
      if (startRecvBtn) {{
        startRecvBtn.href = "javascript:void(0)";
        startRecvBtn.onclick = (e) => {{
          if (e) {{
            e.preventDefault();
            e.stopPropagation();
          }}
          showView('recv');
        }};
      }}

      // Home/Hub buttons on sub-views
      const sendHomeBtn = document.querySelector('#view-send .btn-home');
      if (sendHomeBtn) {{
        sendHomeBtn.href = "javascript:void(0)";
        sendHomeBtn.onclick = (e) => {{
          if (e) e.preventDefault();
          document.body.classList.remove('transmitting');
          document.documentElement.classList.remove('transmitting');
          updateScrollState('hub');
          if (typeof Main !== 'undefined' && typeof Main.reset === 'function') {{
            Main.reset();
          }}
          showView('hub');
        }};
      }}

      const recvHomeBtn = document.querySelector('#view-recv .btn-home');
      if (recvHomeBtn) {{
        recvHomeBtn.href = "javascript:void(0)";
        recvHomeBtn.onclick = (e) => {{
          if (e) e.preventDefault();
          showView('hub');
        }};
      }}

      // Overwrite checkNavButtonOverlap to a no-op
      if (typeof Main !== 'undefined') {{
        Main.checkNavButtonOverlap = function() {{}};
      }}

      // Configure drag-drop overlays to work in SPA view
      const sendDragDrop = document.getElementById('dragdrop');
      const sendCurrentFile = document.getElementById('send-current-file') || document.getElementById('current-file');

      // Hook Main.setHTML to ensure transition is immediate and guaranteed
      const origSetHTML = Main.setHTML;
      Main.setHTML = function(id, msg) {{
        var elem = document.getElementById(id) || document.getElementById('send-' + id) || document.getElementById('recv-' + id);
        if (elem) elem.innerHTML = msg;
        if (id === 'current-file' || id === 'send-current-file') {{
          const textCard = document.getElementById('text-card');
          const qrDisplayCard = document.getElementById('qr-display-card');
          if (textCard) textCard.classList.add('hidden');
          if (qrDisplayCard) qrDisplayCard.classList.add('hidden');
          if (sendDragDrop) sendDragDrop.classList.add('hidden');
          if (canvas) {{
            canvas.classList.add('active');
            canvas.classList.add('has-file');
          }}
          document.body.classList.add('transmitting');
          document.documentElement.classList.add('transmitting');
          updateScrollState();
          window.scrollTo(0, 0);
          if (typeof Main !== 'undefined') {{
            Main.switchTab('file');
            Main.togglePause(false);
            Main.resize();
          }}
        }}
      }};

      // Observer to detect when file is loaded and transition views smoothly
      const observer = new MutationObserver(() => {{
        const fileName = sendCurrentFile ? sendCurrentFile.textContent : '';
        if (fileName && fileName !== 'No file selected' && fileName !== '未选择任何文件') {{
          const textCard = document.getElementById('text-card');
          const qrDisplayCard = document.getElementById('qr-display-card');
          if (textCard) textCard.classList.add('hidden');
          if (qrDisplayCard) qrDisplayCard.classList.add('hidden');
          if (sendDragDrop) sendDragDrop.classList.add('hidden');
          if (canvas) {{
            canvas.classList.add('active');
            canvas.classList.add('has-file');
          }}
          document.body.classList.add('transmitting');
          document.documentElement.classList.add('transmitting');
          updateScrollState();
          window.scrollTo(0, 0);
          if (typeof Main !== 'undefined') {{
            Main.togglePause(false);
            Main.resize();
          }}
        }}
      }});
      if (sendCurrentFile) {{
        observer.observe(sendCurrentFile, {{ childList: true, characterData: true, subtree: true }});
      }}

      // Override Main/Recv clickNav and blurNav to use .open class toggle
      if (typeof Main !== 'undefined') {{
        Main.blurNav = function(pause) {{
          const nav = document.getElementById("send-nav-container");
          if (nav) nav.classList.remove("open");
          const btn = document.getElementById("send-nav-button");
          if (btn) btn.classList.remove("open");
        }};
        Main.clickNav = function() {{
          const nav = document.getElementById("send-nav-container");
          if (nav) nav.classList.toggle("open");
          const btn = document.getElementById("send-nav-button");
          if (btn) btn.classList.toggle("open");
        }};
      }}
      if (typeof Recv !== 'undefined') {{
        Recv.blurNav = function(pause) {{
          const nav = document.getElementById("recv-nav-container");
          if (nav) nav.classList.remove("open");
        }};
        Recv.clickNav = function() {{
          const nav = document.getElementById("recv-nav-container");
          if (nav) nav.classList.toggle("open");
        }};
        Recv.toggleDebugPanel = function() {{
          const debugPanel = document.getElementById('debug_menu');
          if (debugPanel) {{
            debugPanel.classList.toggle('visible');
          }}
          Recv.blurNav();
        }};
      }}

      // Auto-close drawer when setting option is clicked
      const sendNavContent = document.getElementById('send-nav-content');
      const sendLinks = sendNavContent ? sendNavContent.getElementsByTagName('a') : [];
      for (let link of sendLinks) {{
        if (link.id !== 'send-nav-find-file-link') {{
          link.addEventListener('click', () => {{
            setTimeout(() => Main.blurNav(), 100);
          }});
        }}
      }}
      const recvNavContent = document.getElementById('recv-nav-content');
      const recvLinks = recvNavContent ? recvNavContent.getElementsByTagName('a') : [];
      for (let link of recvLinks) {{
        link.addEventListener('click', () => {{
          setTimeout(() => Recv.blurNav(), 100);
        }});
      }}

      // Initialize view and overflow states on load
      showView('hub');
    }}

    if (document.readyState === 'loading') {{
      document.addEventListener("DOMContentLoaded", initSPA);
    }} else {{
      initSPA();
    }}
  </script>

</body>
</html>
"""

    with open(OUTPUT_FILE, 'w', encoding='utf-8') as f:
        f.write(standalone_html)
    print(f"Stand-alone file successfully compiled to: {OUTPUT_FILE}")

    web_portable = os.path.join(WEB_DIR, 'portable.html')
    with open(web_portable, 'w', encoding='utf-8') as f:
        f.write(standalone_html)
    print(f"Synced portable file to: {web_portable}")

    zh_portable = '二维码传输中心.html'
    with open(zh_portable, 'w', encoding='utf-8') as f:
        f.write(standalone_html)
    print(f"Synced portable file to: {zh_portable}")

if __name__ == '__main__':
    main()
