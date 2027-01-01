"""Artifact document rendering (React sibling bundler, HTML, SVG, Mermaid, Markdown, Code)."""

import html
import json
import re
from typing import Any

from backend.routes.artifacts import (
    _BRACES_PATTERN,
    _DEFAULT_DECL_PATTERN,
    _DEFAULT_NAME_PATTERN,
    _EXPORT_PREFIX_PATTERN,
    _HOOK_NAMES,
    _IMPORT_MAPPED_PACKAGES,
    _IMPORT_STATEMENT_PATTERN,
    _MANUAL_HOOKS_PATTERN,
    PUBLIC_AI_STUB_SCRIPT,
    PUBLIC_STORAGE_SHIM_SCRIPT,
    _inject_public_shim,
    _normalize_kind,
)


def _is_import_mapped(specifier: str) -> bool:
    return any(
        specifier == pkg or specifier.startswith(pkg + "/")
        for pkg in _IMPORT_MAPPED_PACKAGES
    )


def _esm_url_for(specifier: str) -> str:
    # `external=react,react-dom` keeps the package on the import map's
    # single React copy — a second React instance would break hooks.
    return f"https://esm.sh/{specifier}?external=react,react-dom"


def _named_bindings(clause: str | None) -> set[str]:
    """Local names bound by an import clause's ``{ … }`` section,
    resolving ``name as alias`` to the alias (the name code uses)."""
    if clause is None:
        return set()
    braces = _BRACES_PATTERN.search(clause)
    if braces is None:
        return set()
    bindings = set()
    for part in braces.group(1).split(","):
        part = part.strip()
        if not part:
            continue
        if " as " in part:
            bindings.add(part.split(" as ")[-1].strip())
        else:
            bindings.add(part.replace("type ", "", 1).strip())
    return bindings


_SIBLING_EXTENSIONS = (".tsx", ".ts", ".jsx", ".js", ".css")


def _resolve_sibling(specifier: str, sibling_files: dict) -> str | None:
    """Resolve a relative specifier against sibling file names,
    trying the bare name plus known module extensions and index
    files — the Python mirror of resolveSiblingFileName in Dart."""
    base = specifier.removeprefix("./")
    candidates = [base]
    candidates += [base + ext for ext in _SIBLING_EXTENSIONS]
    candidates += [
        base + "/index" + ext for ext in _SIBLING_EXTENSIONS if ext != ".css"
    ]
    for candidate in candidates:
        if candidate in sibling_files:
            return candidate
    if specifier in sibling_files:
        return specifier
    return None


def _detect_circular_sibling_imports(
    modules: dict[str, str], errors: list[str]
) -> None:
    graph = {
        spec: [
            m.group(2)
            for m in _IMPORT_STATEMENT_PATTERN.finditer(src)
            if m.group(2).startswith(".") and not m.group(2).endswith(".css")
        ]
        for spec, src in modules.items()
    }
    visiting: set[str] = set()
    visited: set[str] = set()

    def dfs(node: str) -> None:
        if node in visited:
            return
        if node in visiting:
            errors.append(f"Circular sibling import involving {node}")
            return
        visiting.add(node)
        for dep in graph.get(node, []):
            if dep in graph:
                dfs(dep)
        visiting.discard(node)
        visited.add(node)

    for node in graph:
        dfs(node)


def _react_sibling_bundle(source: str, sibling_files: dict) -> Any:
    """Compute (inlined_css, sibling_blocks_html, errors) for a
    React document with siblings — mirror of the Dart builder:
    imported sibling .css is inlined, resolved sibling modules ship
    as inert text blocks for the Blob bootstrap, and missing or
    circular imports become Preview errors."""
    inlined_css: list[str] = []
    modules: dict[str, str] = {}
    file_names: dict[str, str] = {}
    errors: list[str] = []

    def collect_css(text: str) -> None:
        for m in _IMPORT_STATEMENT_PATTERN.finditer(text):
            spec = m.group(2)
            if spec.endswith(".css"):
                resolved = _resolve_sibling(spec, sibling_files)
                if resolved and sibling_files[resolved] not in inlined_css:
                    inlined_css.append(sibling_files[resolved])

    collect_css(source)
    worklist = [source]
    seen_texts: set[int] = set()
    while worklist:
        text = worklist.pop()
        if id(text) in seen_texts:
            continue
        seen_texts.add(id(text))
        for m in _IMPORT_STATEMENT_PATTERN.finditer(text):
            spec = m.group(2)
            if not spec.startswith(".") or spec.endswith(".css"):
                continue
            resolved = _resolve_sibling(spec, sibling_files)
            if resolved is None:
                msg = f"Missing sibling module: {spec}"
                if msg not in errors:
                    errors.append(msg)
                continue
            if spec not in modules:
                modules[spec] = sibling_files[resolved]
                file_names[spec] = resolved
                collect_css(sibling_files[resolved])
                worklist.append(sibling_files[resolved])

    # Circular detection over the resolved graph.
    _detect_circular_sibling_imports(modules, errors)

    css_html = "\n".join(
        '  <style data-veraxi-sibling-css>\n'
        + css.replace("</style", "<\\/style")
        + "\n  </style>"
        for css in inlined_css
    )
    blocks_html = "\n".join(
        '  <script type="text/plain" class="veraxi-sibling-source" '
        f'data-spec="{spec}" data-name="{file_names[spec]}">\n'
        + re.sub(
            r"""import\s+(?:[\s\S]*?\s+from\s+)?['"][^'"]*\.css['"];?""",
            "",
            src,
        ).replace("</script", "<\\/script")
        + "\n  </script>"
        for spec, src in modules.items()
    )
    return css_html, blocks_html, errors, bool(modules or errors)


def prepare_react_artifact(source: str, sibling_files: dict | None = None) -> str:
    """Prepare React/JSX source to run as an ES module in the harness
    document, the way modern in-browser runners (import maps + esm.sh)
    do it:

    - Imports of ``react``, ``react-dom``, and the curated packages
      (recharts, lodash, lucide-react) — including subpaths — stay as
      written; the document's import map resolves them to pinned
      esm.sh builds that share one React copy.
    - Any other bare import is rewritten to its esm.sh URL with
      ``external=react,react-dom``, so arbitrary npm packages resolve
      too. Relative imports and stylesheet imports are dropped — a
      single-file frame has no sibling files.
    - ``export default function App …`` keeps the declaration and
      records ``App``; ``export default App;`` records ``App``; any
      other default export becomes ``const __VeraxiDefaultComponent``.
    - Remaining ``export`` prefixes on declarations are stripped.
    - Hooks the code uses but never imports (nor destructures from a
      React binding) get an ``import { … } from 'react'`` line.
    - ``</script>`` inside the source is escaped to ``<\\/script>`` so
      it cannot terminate the embedding script element early.
    - Unless the source mounts itself, a snippet is appended that
      mounts the default export — or a component named App / Component
      / Demo / Main — into ``#root`` with React 18's ``createRoot``.
    """
    imported_from_react: set[str] = set()

    def _rewrite_import(match: re.Match[str]) -> str:
        clause = match.group(1)
        specifier = match.group(2)
        if specifier.endswith(".css"):
            return ""
        if specifier.startswith((".", "/")):
            # With sibling files, a resolvable relative import stays:
            # the document builder ships the sibling as a Blob module
            # and the bootstrap rewrites the specifier to its URL.
            if sibling_files and _resolve_sibling(specifier, sibling_files):
                return match.group(0)
            if sibling_files:
                return match.group(0)
            return ""
        if specifier == "react":
            imported_from_react.update(_named_bindings(clause))
            return match.group(0)
        if _is_import_mapped(specifier):
            return match.group(0)
        url = _esm_url_for(specifier)
        if clause is None:
            return f"import '{url}';"
        return f"import {clause} from '{url}';"

    code = _IMPORT_STATEMENT_PATTERN.sub(_rewrite_import, source)

    component_name: str | None = None
    decl = _DEFAULT_DECL_PATTERN.search(code)
    if decl is not None:
        # `export default function App …` — keep the declaration, drop
        # the export prefix, remember the name.
        component_name = decl.group(2)
        code = _DEFAULT_DECL_PATTERN.sub(
            lambda m: f"{m.group(1)} {m.group(2)}", code
        )
    elif _DEFAULT_NAME_PATTERN.search(code) is not None:
        # `export default App;` as a standalone statement — remember
        # the name and drop the statement.
        component_name = _DEFAULT_NAME_PATTERN.search(code).group(1)  # type: ignore[union-attr]
        code = _DEFAULT_NAME_PATTERN.sub("", code)
    elif "export default" in code:
        # Any other default export is an expression (anonymous
        # component, arrow function, …): bind it to a constant we can
        # mount.
        component_name = "__VeraxiDefaultComponent"
        code = re.sub(
            r"export\s+default\s+",
            "const __VeraxiDefaultComponent = ",
            code,
            count=1,
        )

    code = _EXPORT_PREFIX_PATTERN.sub("", code)

    manually_bound: set[str] = set()
    for match in _MANUAL_HOOKS_PATTERN.finditer(code):
        manually_bound.update(_named_bindings("{" + match.group(1) + "}"))
    missing_hooks = [
        name
        for name in _HOOK_NAMES
        if name in code
        and name not in imported_from_react
        and name not in manually_bound
    ]
    if missing_hooks:
        code = f"import {{ {', '.join(missing_hooks)} }} from 'react';\n" + code

    should_auto_mount = "createRoot" not in code and "ReactDOM.render" not in code

    if should_auto_mount:
        candidates = [
            *([component_name] if component_name is not None else []),
            "App",
            "Component",
            "Demo",
            "Main",
        ]
        checks = " || ".join(
            f"(typeof {name} !== 'undefined' && {name})" for name in candidates
        )
        code = (
            "import __VeraxiReact from 'react';\n"
            "import { createRoot as __VeraxiCreateRoot } from 'react-dom/client';\n"
            + code
            + "\n;(function () {\n"
            + f"  var __VeraxiComponent = {checks} || null;\n"
            + "  var __VeraxiRootEl = document.getElementById('root');\n"
            + "  if (__VeraxiComponent) {\n"
            + "    __VeraxiCreateRoot(__VeraxiRootEl).render(\n"
            + "      __VeraxiReact.createElement(__VeraxiComponent)\n"
            + "    );\n"
            + "  } else {\n"
            + "    __VeraxiRootEl.innerHTML =\n"
            + "      '<pre style=\"color:#FCA5A5;white-space:pre-wrap\">No component found. ' +\n"
            + "      'Export a component by default, or name it App.</pre>';\n"
            + "  }\n"
            + "})();\n"
        )

    # Escape after all transforms: a literal closing script tag
    # anywhere in the source (string, JSX text, comment) would
    # otherwise end the embedding <script type="text/plain"> element
    # early and break out.
    return code.replace("</script", "<\\/script")


# The import map for the React harness document: React 18 and the
# curated library set pinned to free esm.sh builds. The `?external`
# pins keep every package on this one React copy (a second copy breaks
# hooks); the trailing-slash entries cover subpath imports
# (`react/jsx-runtime`, `lodash/debounce`, …).
_REACT_IMPORT_MAP = """
{
  "imports": {
    "react": "https://esm.sh/react@18.3.1",
    "react/": "https://esm.sh/react@18.3.1/",
    "react-dom": "https://esm.sh/react-dom@18.3.1",
    "react-dom/": "https://esm.sh/react-dom@18.3.1/",
    "recharts": "https://esm.sh/recharts@2.15.0?external=react,react-dom&bundle",
    "lodash": "https://esm.sh/lodash@4.17.21",
    "lucide-react": "https://esm.sh/lucide-react@0.469.0?external=react,react-dom&bundle"
  }
}
"""


# ---------------------------------------------------------------------------
# Inner document builders — server-side counterparts of the Dart
# builders in artifact_html_documents.dart. The public page runs the
# result inside a sandboxed srcdoc iframe, so the documents are built
# to the same recipe (same CDNs, same base styles). One difference:
# markdown renders natively in the app, so here it is rendered in the
# frame with the marked CDN; plain `code` gets a minimal dark page.
# ---------------------------------------------------------------------------

_BASE_STYLES = """    body {
      margin: 0;
      padding: 16px;
      background: #141416;
      color: #E2E8F0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    }
"""


def _build_html_document(code: str) -> str:
    # A full document (the author wrote <!DOCTYPE html> / <html>) is
    # already self-contained; wrapping it would nest documents. The
    # public storage shim is still injected.
    if "<html" in code.lower():
        return _inject_public_shim(code)
    return (
        "<!DOCTYPE html>\n"
        "<html>\n"
        "<head>\n"
        '  <meta charset="utf-8">\n'
        '  <meta name="viewport" content="width=device-width, initial-scale=1.0">\n'
        '  <script src="https://cdn.tailwindcss.com"></script>\n'
        + PUBLIC_STORAGE_SHIM_SCRIPT
        + PUBLIC_AI_STUB_SCRIPT
        + "\n  <style>\n"
        + _BASE_STYLES
        + "  </style>\n"
        "</head>\n"
        "<body>\n"
        + code
        + "\n</body>\n"
        "</html>\n"
    )


def _build_svg_document(code: str) -> str:
    return (
        "<!DOCTYPE html>\n"
        "<html>\n"
        "<head>\n"
        '  <meta charset="utf-8">\n'
        '  <meta name="viewport" content="width=device-width, initial-scale=1.0">\n'
        "  <style>\n"
        "    body {\n"
        "      margin: 0;\n"
        "      padding: 24px;\n"
        "      background: #141416;\n"
        "      color: #E2E8F0;\n"
        "      display: flex;\n"
        "      justify-content: center;\n"
        "      align-items: flex-start;\n"
        "      min-height: 85vh;\n"
        "      box-sizing: border-box;\n"
        "    }\n"
        "    svg { max-width: 100%; height: auto; }\n"
        "  </style>\n"
        "</head>\n"
        "<body>\n"
        + code
        + "\n</body>\n"
        "</html>\n"
    )


def _build_mermaid_document(code: str) -> str:
    escaped_code = html.escape(code, quote=False)
    return (
        "<!DOCTYPE html>\n"
        "<html>\n"
        "<head>\n"
        '  <meta charset="utf-8">\n'
        '  <script src="https://cdn.jsdelivr.net/npm/mermaid@10/dist/mermaid.min.js"></script>\n'
        "  <style>\n"
        "    body {\n"
        "      margin: 0;\n"
        "      padding: 24px;\n"
        "      background: #141416;\n"
        "      color: #E2E8F0;\n"
        "      display: flex;\n"
        "      justify-content: center;\n"
        "      align-items: center;\n"
        "      min-height: 85vh;\n"
        '      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;\n'
        "    }\n"
        "    .mermaid {\n"
        "      display: flex;\n"
        "      justify-content: center;\n"
        "      width: 100%;\n"
        "    }\n"
        "  </style>\n"
        "</head>\n"
        "<body>\n"
        '  <pre class="mermaid">\n'
        + escaped_code
        + "\n  </pre>\n"
        "  <script>\n"
        "    mermaid.initialize({\n"
        "      startOnLoad: true,\n"
        "      theme: 'dark',\n"
        "      securityLevel: 'loose'\n"
        "    });\n"
        "  </script>\n"
        "</body>\n"
        "</html>\n"
    )


_REACT_BOOTSTRAP = """  <script>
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
"""


def _sibling_bootstrap_script(errors: list) -> str:
    import json as _json

    errors_json = _json.dumps(errors)
    return (
        "  <script>\n"
        "    (function () {\n"
        f"      var siblingErrors = {errors_json};\n"
        "      function showError(err) {\n"
        "        document.getElementById('root').innerHTML =\n"
        "          '<pre style=\"color:#FCA5A5;white-space:pre-wrap\"></pre>';\n"
        "        document.querySelector('#root pre').textContent =\n"
        "          'Preview error: ' + (err && err.message ? err.message : err);\n"
        "      }\n"
        "      function transpile(src) {\n"
        "        return Babel.transform(src, {\n"
        "          sourceType: 'module',\n"
        "          presets: ['react', ['typescript', { isTSX: true, allExtensions: true }]]\n"
        "        }).code;\n"
        "      }\n"
        "      function rewriteSpecs(code, blobUrls) {\n"
        "        Object.keys(blobUrls).forEach(function (spec) {\n"
        "          code = code.split(\"'\" + spec + \"'\").join(\"'\" + blobUrls[spec] + \"'\");\n"
        "          code = code.split('\"\"\" + spec + \"\"\"').join('\"\"\" + blobUrls[spec] + \"\"\"');\n"
        "        });\n"
        "        return code;\n"
        "      }\n"
        "      function specsIn(code) {\n"
        "        var specs = []; var re = /(?:from\\s+|import\\s+)['\"](\\.[^'\"]+)['\"]/g; var m;\n"
        "        while ((m = re.exec(code)) !== null) specs.push(m[1]);\n"
        "        return specs;\n"
        "      }\n"
        "      try {\n"
        "        if (siblingErrors.length) { showError(siblingErrors.join('; ')); return; }\n"
        "        var blocks = document.querySelectorAll('.veraxi-sibling-source');\n"
        "        var pending = {};\n"
        "        blocks.forEach(function (b) { pending[b.getAttribute('data-spec')] = b.textContent; });\n"
        "        var blobUrls = {}; var progress = true;\n"
        "        while (progress && Object.keys(pending).length) {\n"
        "          progress = false;\n"
        "          Object.keys(pending).forEach(function (spec) {\n"
        "            var deps = specsIn(pending[spec]);\n"
        "            var ready = deps.every(function (d) { return blobUrls[d] || !pending[d]; });\n"
        "            if (!ready) return;\n"
        "            var out = rewriteSpecs(transpile(pending[spec]), blobUrls);\n"
        "            var blob = new Blob([out], { type: 'text/javascript' });\n"
        "            blobUrls[spec] = URL.createObjectURL(blob);\n"
        "            delete pending[spec]; progress = true;\n"
        "          });\n"
        "        }\n"
        "        if (Object.keys(pending).length) {\n"
        "          showError('Circular or missing sibling imports: ' + Object.keys(pending).join(', ')); return;\n"
        "        }\n"
        "        var src = document.getElementById('veraxi-react-source').textContent;\n"
        "        var out = rewriteSpecs(transpile(src), blobUrls);\n"
        "        var script = document.createElement('script');\n"
        "        script.type = 'module'; script.textContent = out;\n"
        "        document.body.appendChild(script);\n"
        "      } catch (err) { showError(err); }\n"
        "    })();\n"
        "  </script>\n"
    )


def _build_react_document(source: str, sibling_files: dict | None = None) -> str:
    prepared = prepare_react_artifact(source, sibling_files=sibling_files)
    css_html, sibling_blocks, sibling_errors, has_siblings = (
        _react_sibling_bundle(source, sibling_files)
        if sibling_files
        else ("", "", [], False)
    )
    bootstrap = (
        _sibling_bootstrap_script(sibling_errors) if has_siblings else _REACT_BOOTSTRAP
    )
    return (
        "<!DOCTYPE html>\n"
        "<html>\n"
        "<head>\n"
        '  <meta charset="utf-8">\n'
        '  <meta name="viewport" content="width=device-width, initial-scale=1.0">\n'
        '  <script src="https://cdn.tailwindcss.com"></script>\n'
        '  <script src="https://unpkg.com/@babel/standalone/babel.min.js"></script>\n'
        + PUBLIC_STORAGE_SHIM_SCRIPT
        + PUBLIC_AI_STUB_SCRIPT
        + '\n  <script type="importmap">\n'
        + _REACT_IMPORT_MAP
        + "  </script>\n"
        "  <style>\n"
        "    body {\n"
        "      margin: 0;\n"
        "      padding: 16px;\n"
        "      background: #141416;\n"
        "      color: #E2E8F0;\n"
        '      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;\n'
        "    }\n"
        "  </style>\n"
        + (css_html + "\n" if css_html else "")
        + "</head>\n"
        "<body>\n"
        '  <div id="root"></div>\n'
        '  <script type="text/plain" id="veraxi-react-source">\n'
        + prepared
        + "\n  </script>\n"
        + (sibling_blocks + "\n" if sibling_blocks else "")
        + bootstrap
        + "</body>\n"
        "</html>\n"
    )


def _build_markdown_document(code: str) -> str:
    # The source travels as an embedded JSON string; escaping "</"
    # keeps a literal "</script>" in the markdown from ending the
    # embedding script element early.
    source_json = json.dumps(code).replace("</", "<\\/")
    return (
        "<!DOCTYPE html>\n"
        "<html>\n"
        "<head>\n"
        '  <meta charset="utf-8">\n'
        '  <meta name="viewport" content="width=device-width, initial-scale=1.0">\n'
        '  <script src="https://cdn.jsdelivr.net/npm/marked/marked.min.js"></script>\n'
        "  <style>\n"
        + _BASE_STYLES
        + "    pre { background: #1F2430; padding: 12px; overflow-x: auto; }\n"
        + "    code { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }\n"
        + "    a { color: #93C5FD; }\n"
        + "  </style>\n"
        "</head>\n"
        "<body>\n"
        '  <div id="content"></div>\n'
        "  <script>\n"
        + f"    var source = {source_json};\n"
        + "    document.getElementById('content').innerHTML = marked.parse(source);\n"
        "  </script>\n"
        "</body>\n"
        "</html>\n"
    )


def _build_code_document(code: str) -> str:
    return (
        "<!DOCTYPE html>\n"
        "<html>\n"
        "<head>\n"
        '  <meta charset="utf-8">\n'
        '  <meta name="viewport" content="width=device-width, initial-scale=1.0">\n'
        "  <style>\n"
        + _BASE_STYLES
        + "    pre { margin: 0; white-space: pre-wrap; word-break: break-word; }\n"
        + "    code { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 13px; }\n"
        + "  </style>\n"
        "</head>\n"
        "<body>\n"
        + f"<pre><code>{html.escape(code)}</code></pre>\n"
        + "</body>\n"
        "</html>\n"
    )


def _build_artifact_document(
    kind: str, code: str, sibling_files: dict | None = None
) -> str:
    """Build the standalone inner document for a published artifact.
    Unknown kinds fall back to the HTML wrapper, like the Dart side."""
    if kind == "svg":
        return _inject_public_shim(_build_svg_document(code))
    if kind == "mermaid":
        return _inject_public_shim(_build_mermaid_document(code))
    if kind == "react":
        return _build_react_document(code, sibling_files=sibling_files)
    if kind == "markdown":
        return _inject_public_shim(_build_markdown_document(code))
    if kind == "code":
        return _inject_public_shim(_build_code_document(code))
    return _build_html_document(code)


def _render_public_page(artifact: dict) -> str:
    title = str(
        artifact.get("title") or artifact.get("file_name") or "Untitled artifact"
    )
    meta = " · ".join(
        part
        for part in [artifact.get("file_name") or "", artifact.get("language") or ""]
        if part
    )
    inner_document = _build_artifact_document(
        _normalize_kind(artifact.get("kind")), artifact.get("code") or ""
    )
    # The artifact runs in a sandboxed srcdoc iframe: allow-scripts
    # only (no allow-same-origin), so it executes in an opaque origin
    # with no access to this page, its cookies, or its storage. The
    # srcdoc value is attribute-escaped so the inner document cannot
    # break out of the attribute and inject markup into this page.
    return (
        "<!DOCTYPE html>\n"
        "<html>\n"
        "<head>\n"
        '  <meta charset="utf-8">\n'
        '  <meta name="viewport" content="width=device-width, initial-scale=1.0">\n'
        f"  <title>{html.escape(title)}</title>\n"
        "  <style>\n"
        "    body { margin: 0; background: #0B0B0D; color: #E2E8F0; "
        'font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }\n'
        "    .banner { display: flex; flex-wrap: wrap; align-items: baseline; "
        "gap: 8px 16px; padding: 12px 16px; background: #141416; "
        "border-bottom: 1px solid #26262B; }\n"
        "    .banner-title { font-weight: 600; }\n"
        "    .banner-meta { color: #94A3B8; font-size: 13px; }\n"
        "    .banner-badge { margin-left: auto; color: #FBBF24; "
        "border: 1px solid #92600A; border-radius: 999px; "
        "padding: 2px 10px; font-size: 12px; }\n"
        "    iframe { display: block; width: 100%; height: calc(100vh - 53px); "
        "border: 0; background: #141416; }\n"
        "  </style>\n"
        "</head>\n"
        "<body>\n"
        '  <header class="banner">\n'
        f'    <span class="banner-title">{html.escape(title)}</span>\n'
        f'    <span class="banner-meta">{html.escape(meta)}</span>\n'
        '    <span class="banner-badge">Content is user-generated and unverified</span>\n'
        "  </header>\n"
        f'  <iframe sandbox="allow-scripts" srcdoc="{html.escape(inner_document, quote=True)}"></iframe>\n'
        "</body>\n"
        "</html>\n"
    )


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


