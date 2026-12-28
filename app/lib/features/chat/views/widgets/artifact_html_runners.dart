part of 'artifact_html_documents.dart';

String buildReactArtifactDocument(
  String source, {
  Map<String, String> siblingFiles = const {},
}) {
  final prepared = prepareReactArtifact(source, siblingFiles: siblingFiles);
  final cssBlocks = prepared.inlinedCss
      .map((css) =>
          '  <style data-veraxi-sibling-css>\n${css.replaceAll('</style', r'<\/style')}\n  </style>')
      .join('\n');
  final siblingBlocks = prepared.siblingModules.entries
      .map((entry) =>
          '  <script type="text/plain" class="veraxi-sibling-source" '
          'data-spec="${entry.key}" '
          'data-name="${prepared.siblingFileNames[entry.key] ?? entry.key}">\n'
          '${entry.value.replaceAll(RegExp(r"""import\s+(?:[\s\S]*?\s+from\s+)?['"][^'"]*\.css['"];?"""), '').replaceAll('</script', r'<\/script')}\n  </script>')
      .join('\n');
  final siblingErrorsJson = jsonEncode(prepared.siblingErrors);
  final bootstrap =
      prepared.siblingModules.isEmpty && prepared.siblingErrors.isEmpty
          ? _reactBootstrapScript
          : _siblingBootstrapScript(siblingErrorsJson);
  return '''
<!DOCTYPE html>
<html>
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <script src="https://cdn.tailwindcss.com"></script>
  <script src="https://unpkg.com/@babel/standalone/babel.min.js"></script>
$veraxiStorageShimScript$veraxiAiShimScript  <script type="importmap">
$_reactImportMap  </script>
  <style>
    body {
      margin: 0;
      padding: 16px;
      background: #141416;
      color: #E2E8F0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    }
  </style>
$cssBlocks
</head>
<body>
  <div id="root"></div>
  <script type="text/plain" id="veraxi-react-source">
${prepared.code}
  </script>
$siblingBlocks
$bootstrap
</body>
</html>
''';
}

/// The single-file React bootstrap: transpile the entry source with
/// Babel and inject it as an ES module.
const String _reactBootstrapScript = '''
  <script>
    (function () {
      function showError(err) {
        document.getElementById('root').innerHTML =
          '<pre style="color:#FCA5A5;white-space:pre-wrap"></pre>';
        document.querySelector('#root pre').textContent =
          'Preview error: ' + (err && err.message ? err.message : err);
      }
      try {
        var src = document.getElementById('veraxi-react-source').textContent;
        var out = Babel.transform(src, {
          sourceType: 'module',
          presets: [
            'react',
            ['typescript', { isTSX: true, allExtensions: true }]
          ]
        }).code;
        var script = document.createElement('script');
        script.type = 'module';
        script.textContent = out;
        script.onerror = function () {
          showError('Failed to load a module — an import could not be ' +
            'resolved (unknown package or no network).');
        };
        document.body.appendChild(script);
      } catch (err) {
        showError(err);
      }
    })();
  </script>
''';

/// The multi-file React bootstrap: transpile each sibling source,
/// publish it as a Blob module URL (`URL.createObjectURL`), rewrite
/// relative specifiers in transpiled code to those Blob URLs, then
/// inject the entry the same way. Sibling sources whose relative
/// dependencies are not ready yet are deferred until they are; a
/// set that never resolves (missing/circular, also pre-reported in
/// [errorsJson]) surfaces a clear Preview error. Blob module loads
/// require `blob:` in script-src — see PUBLIC_PAGE_CSP on the
/// backend for published pages.
String _siblingBootstrapScript(String errorsJson) {
  return '''
  <script>
    (function () {
      var siblingErrors = $errorsJson;
      function showError(err) {
        document.getElementById('root').innerHTML =
          '<pre style="color:#FCA5A5;white-space:pre-wrap"></pre>';
        document.querySelector('#root pre').textContent =
          'Preview error: ' + (err && err.message ? err.message : err);
      }
      function transpile(src) {
        return Babel.transform(src, {
          sourceType: 'module',
          presets: [
            'react',
            ['typescript', { isTSX: true, allExtensions: true }]
          ]
        }).code;
      }
      function rewriteSpecs(code, blobUrls) {
        Object.keys(blobUrls).forEach(function (spec) {
          code = code.split("'" + spec + "'").join("'" + blobUrls[spec] + "'");
          code = code.split('"' + spec + '"').join('"' + blobUrls[spec] + '"');
        });
        return code;
      }
      function specsIn(code) {
        var specs = [];
        var re = /(?:from\\s+|import\\s+)['"](\\.[^'"]+)['"]/g;
        var m;
        while ((m = re.exec(code)) !== null) specs.push(m[1]);
        return specs;
      }
      try {
        if (siblingErrors.length) {
          showError(siblingErrors.join('; '));
          return;
        }
        var blocks = document.querySelectorAll('.veraxi-sibling-source');
        var pending = {};
        blocks.forEach(function (b) {
          pending[b.getAttribute('data-spec')] = b.textContent;
        });
        var blobUrls = {};
        var progress = true;
        while (progress && Object.keys(pending).length) {
          progress = false;
          Object.keys(pending).forEach(function (spec) {
            var deps = specsIn(pending[spec]).filter(function (d) {
              return d.indexOf('.css') !== d.length - 4;
            });
            var ready = deps.every(function (d) {
              return blobUrls[d] || !pending[d];
            });
            if (!ready) return;
            var out = rewriteSpecs(transpile(pending[spec]), blobUrls);
            var blob = new Blob([out], { type: 'text/javascript' });
            blobUrls[spec] = URL.createObjectURL(blob);
            delete pending[spec];
            progress = true;
          });
        }
        if (Object.keys(pending).length) {
          showError('Circular or missing sibling imports: ' +
            Object.keys(pending).join(', '));
          return;
        }
        var src = document.getElementById('veraxi-react-source').textContent;
        var out = rewriteSpecs(transpile(src), blobUrls);
        var script = document.createElement('script');
        script.type = 'module';
        script.textContent = out;
        script.onerror = function () {
          showError('Failed to load a module — an import could not be ' +
            'resolved (unknown package or no network).');
        };
        document.body.appendChild(script);
      } catch (err) {
        showError(err);
      }
    })();
  </script>
''';
}

/// The two statements a runner document uses to hand its result back to
/// the host. Web iframes post to their parent window; the native WebView
/// posts to its JavaScript channel. Only these two literals are ever
/// passed — [postResultBody] is host code, never user input.
const String postResultToParentWindow =
    'window.parent.postMessage(JSON.stringify(payload), "*");';
const String postResultToWebViewChannel =
    'VeraxiRunner.postMessage(JSON.stringify(payload));';

/// Builds the document that runs [code] as JavaScript entirely on the
/// user's device (browser-only Run): the code executes inside the
/// sandboxed frame, `console.*` output is captured, and the completion
/// value (when not `undefined`) is appended to stdout the way a REPL
/// would print it. The result is posted to the host as JSON:
/// `{runId, stdout, stderr, exitCode}`.
///
/// The code travels base64-encoded so a literal `</script>` inside it
/// cannot break out of the document.
String buildJavaScriptRunnerDocument(
  String code, {
  required String runId,
  required String postResultBody,
}) {
  final encodedCode = base64Encode(utf8.encode(code));
  return '''
<!DOCTYPE html>
<html>
<head><meta charset="utf-8"></head>
<body>
<script>
(function() {
  var stdoutLines = [];
  var stderrLines = [];
  function format(value) {
    if (typeof value === 'string') return value;
    try {
      var json = JSON.stringify(value);
      return json === undefined ? String(value) : json;
    } catch (e) {
      return String(value);
    }
  }
  function formatArgs(args) {
    return Array.prototype.map.call(args, format).join(' ');
  }
  console.log = function() { stdoutLines.push(formatArgs(arguments)); };
  console.info = console.log;
  console.debug = console.log;
  console.warn = function() { stderrLines.push(formatArgs(arguments)); };
  console.error = function() { stderrLines.push(formatArgs(arguments)); };
  function post(payload) {
    $postResultBody
  }
  try {
    var src = decodeURIComponent(escape(atob("$encodedCode")));
    var result = (0, eval)(src);
    if (result !== undefined) stdoutLines.push(format(result));
    post({
      runId: "$runId",
      stdout: stdoutLines.join("\\n"),
      stderr: stderrLines.join("\\n"),
      exitCode: 0
    });
  } catch (err) {
    if (stderrLines.length) stderrLines.push("");
    stderrLines.push(err && err.stack ? String(err.stack) : String(err));
    post({
      runId: "$runId",
      stdout: stdoutLines.join("\\n"),
      stderr: stderrLines.join("\\n"),
      exitCode: 1
    });
  }
})();
</script>
</body>
</html>
''';
}

/// Builds the document that runs [code] as Python entirely on the
/// user's device via Pyodide (WebAssembly CPython loaded from CDN):
/// stdout/stderr are captured inside the Python session, exceptions
/// print their traceback to stderr, and the result is posted to the
/// host as JSON: `{runId, stdout, stderr, exitCode}`.
///
/// The first run downloads Pyodide (~10 MB) into the frame's cache;
/// later runs reuse it. Packages the code imports (numpy, pandas,
/// matplotlib, …) are auto-loaded from Pyodide's distribution the
/// same way — downloaded on first use, cached afterwards, so plain
/// stdlib code pays nothing for them. The code travels
/// base64-encoded so a literal `</script>` inside it cannot break
/// out of the document.
String buildPythonRunnerDocument(
  String code, {
  required String runId,
  required String postResultBody,
}) {
  final encodedCode = base64Encode(utf8.encode(code));
  return '''
<!DOCTYPE html>
<html>
<head>
  <meta charset="utf-8">
  <script>
  (function() {
    // Pyodide reads window.sessionStorage during top-level init, which
    // throws SecurityError in an opaque-origin sandbox="allow-scripts"
    // srcdoc iframe. Provide an ephemeral in-memory Storage shim so
    // Pyodide loads without weakening the sandbox with allow-same-origin.
    function makeMemoryStorage() {
      var store = Object.create(null);
      return {
        get length() { return Object.keys(store).length; },
        key: function(i) { return Object.keys(store)[i] || null; },
        getItem: function(k) {
          return Object.prototype.hasOwnProperty.call(store, k) ? store[k] : null;
        },
        setItem: function(k, v) { store[String(k)] = String(v); },
        removeItem: function(k) { delete store[String(k)]; },
        clear: function() { store = Object.create(null); }
      };
    }
    ["sessionStorage", "localStorage"].forEach(function(name) {
      try {
        var _ = window[name];
      } catch (e) {
        try {
          Object.defineProperty(window, name, {
            value: makeMemoryStorage(),
            configurable: true
          });
        } catch (_) {}
      }
    });
  })();
  </script>
  <script src="https://cdn.jsdelivr.net/pyodide/v0.26.2/full/pyodide.js"></script>
</head>
<body>
<script>
(async function() {
  function post(payload) {
    $postResultBody
  }
  try {
    var pyodide = await loadPyodide();
    var rawCode = decodeURIComponent(escape(atob("$encodedCode")));
    // Auto-load the packages the code imports (numpy, pandas, ...)
    // from Pyodide's distribution. A package Pyodide does not ship
    // is not fatal here: execution proceeds and Python's own
    // ModuleNotFoundError names the missing module in the traceback.
    try {
      await pyodide.loadPackagesFromImports(rawCode);
    } catch (pkgErr) {
      console.warn("Package auto-load failed:", pkgErr);
    }
    pyodide.globals.set("__veraxi_user_code", rawCode);
    var result = await pyodide.runPythonAsync(`
import sys
import io
import traceback

sys.stdout = io.StringIO()
sys.stderr = io.StringIO()
__veraxi_exit = 0
try:
    exec(compile(__veraxi_user_code, "<sandbox>", "exec"),
         {"__name__": "__main__"})
except SystemExit as __veraxi_e:
    if isinstance(__veraxi_e.code, int):
        __veraxi_exit = __veraxi_e.code
    elif __veraxi_e.code is not None:
        print(__veraxi_e.code, file=sys.stderr)
        __veraxi_exit = 1
except BaseException:
    traceback.print_exc()
    __veraxi_exit = 1
(sys.stdout.getvalue(), sys.stderr.getvalue(), __veraxi_exit)
`);
    var parts = result.toJs();
    post({
      runId: "$runId",
      stdout: parts[0],
      stderr: parts[1],
      exitCode: parts[2]
    });
  } catch (setupErr) {
    post({
      runId: "$runId",
      stdout: "",
      stderr: "Python runtime failed to load: " + setupErr,
      exitCode: 1
    });
  }
})();
</script>
</body>
</html>
''';
}
