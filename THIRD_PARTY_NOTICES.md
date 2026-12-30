# Third-party notices

The original material in this repository is © 2026 Marian Sayegh, all rights reserved (see `LICENSE`). That notice does **not** cover third-party software.
No third-party source code is copied into this repository: the packages below are installed from their own registries (PyPI, npm, Docker Hub) by the
pinned lock files, and each remains under its own license and copyright, which you must follow if you install or redistribute it. This list is generated from the
lock files by `scripts/gen_third_party_notices.py`; the package metadata is the authority for the exact license text.

## Services and tools used (not redistributed)
| Component | License | Used for |
|---|---|---|
| PostgreSQL 16 (`pgvector/pgvector` image) and the pgvector extension | PostgreSQL License | database |
| n8n | Sustainable Use License (fair-code) | optional daily scheduling, run separately by the user |
| Ollama and the local models you choose | per Ollama / per model license | optional local inference, run separately by the user |
| OpenAlex, arXiv | open metadata services; their terms of use apply | free paper search (queried at run time; no records are included here) |
| gitleaks, actionlint | MIT | secret scan and CI linting (run from their own container images) |
| Mermaid (rendered by GitHub) | MIT | architecture diagrams |

## Notes on weak-copyleft dependencies
`psycopg` and `psycopg-binary` (LGPL-3.0) and `certifi` (MPL-2.0) are used unmodified, as separately installed packages; this project's own code is not derived from them and their licenses do not extend to it. Anyone redistributing a build that includes them must comply with those licenses (for LGPL: provide the license text and allow replacing the library).

## Python packages (37)
| Package | Version | License | Used as |
|---|---|---|---|
| annotated-doc | 0.0.7 | MIT | runtime |
| annotated-types | 0.9.0 | MIT | runtime |
| anthropic | 2.25.0 | Apache-2.0 | development/test |
| anyio | 4.17.0 | MIT | runtime |
| argon2-cffi | 25.1.0 | MIT | runtime |
| argon2-cffi-bindings | 26.2.0 | MIT | runtime |
| certifi | 2026.11.20 | MPL-2.0 | development/test |
| cffi | 2.1.1 | MIT-0 | runtime |
| click | 8.5.1 | BSD-3-Clause | runtime |
| colorama | 0.4.6 | BSD License | development/test |
| docstring_parser | 0.18.0 | MIT | development/test |
| fastapi | 0.170.7 | MIT | runtime |
| h11 | 0.16.0 | MIT | runtime |
| httpcore | 1.0.9 | BSD-3-Clause | development/test |
| httpcore2 | 2.18.4 | BSD-3-Clause | development/test |
| httpx | 0.29.0 | BSD-3-Clause | development/test |
| httpx2 | 2.18.4 | BSD-3-Clause AND MIT | development/test |
| idna | 3.22 | BSD-3-Clause | runtime |
| iniconfig | 2.3.1 | MIT | development/test |
| jiter | 0.21.0 | MIT | development/test |
| opentelemetry-api | 1.46.2 | Apache-2.0 | runtime |
| packaging | 26.4 | Apache-2.0 OR BSD-2-Clause | development/test |
| pluggy | 1.7.0 | MIT | development/test |
| psycopg | 3.3.11 | LGPL-3.0-only | runtime |
| psycopg-binary | 3.3.11 | LGPL-3.0-only | runtime |
| pycparser | 3.12 | BSD-3-Clause | runtime |
| pydantic | 2.14.4 | MIT | runtime |
| pydantic_core | 2.50.5 | MIT | runtime |
| Pygments | 2.21.1 | BSD-2-Clause | development/test |
| pytest | 9.2.0 | MIT | development/test |
| sniffio | 1.3.1 | MIT OR Apache-2.0 | development/test |
| starlette | 1.11.2 | BSD-3-Clause | runtime |
| truststore | 0.10.5 | MIT | development/test |
| typing-inspection | 0.4.5 | MIT | runtime |
| typing_extensions | 4.16.0 | PSF-2.0 | runtime |
| tzdata | 2026.6 | Apache-2.0 | runtime |
| uvicorn | 0.58.0 | BSD-3-Clause | runtime |

## npm packages (228)
| Package | Version | License | Used as |
|---|---|---|---|
| @acemir/cssom | 0.9.33 | MIT | development/build |
| @adobe/css-tools | 4.5.0 | MIT | development/build |
| @asamuzakjp/css-color | 4.1.2 | MIT | development/build |
| @asamuzakjp/dom-selector | 6.8.1 | MIT | development/build |
| @asamuzakjp/nwsapi | 2.3.9 | MIT | development/build |
| @babel/code-frame | 7.29.20 | MIT | development/build |
| @babel/compat-data | 7.29.17 | MIT | development/build |
| @babel/core | 7.29.21 | MIT | development/build |
| @babel/generator | 7.29.21 | MIT | development/build |
| @babel/helper-compilation-targets | 7.29.17 | MIT | development/build |
| @babel/helper-globals | 7.29.17 | MIT | development/build |
| @babel/helper-module-imports | 7.29.17 | MIT | development/build |
| @babel/helper-module-transforms | 7.29.20 | MIT | development/build |
| @babel/helper-plugin-utils | 7.29.17 | MIT | development/build |
| @babel/helper-string-parser | 7.29.20 | MIT | development/build |
| @babel/helper-validator-identifier | 7.29.20 | MIT | development/build |
| @babel/helper-validator-option | 7.29.17 | MIT | development/build |
| @babel/helpers | 7.29.20 | MIT | development/build |
| @babel/parser | 7.29.21 | MIT | development/build |
| @babel/plugin-transform-react-jsx-self | 7.29.7 | MIT | development/build |
| @babel/plugin-transform-react-jsx-source | 7.29.7 | MIT | development/build |
| @babel/runtime | 7.29.20 | MIT | development/build |
| @babel/template | 7.29.17 | MIT | development/build |
| @babel/traverse | 7.29.20 | MIT | development/build |
| @babel/types | 7.29.20 | MIT | development/build |
| @csstools/color-helpers | 6.1.3 | MIT-0 | development/build |
| @csstools/css-calc | 3.4.4 | MIT | development/build |
| @csstools/css-color-parser | 4.2.8 | MIT | development/build |
| @csstools/css-parser-algorithms | 4.0.3 | MIT | development/build |
| @csstools/css-syntax-patches-for-csstree | 1.1.17 | MIT-0 | development/build |
| @csstools/css-tokenizer | 4.0.3 | MIT | development/build |
| @esbuild/aix-ppc64 | 0.28.2 | MIT | development/build |
| @esbuild/android-arm | 0.28.2 | MIT | development/build |
| @esbuild/android-arm64 | 0.28.2 | MIT | development/build |
| @esbuild/android-x64 | 0.28.2 | MIT | development/build |
| @esbuild/darwin-arm64 | 0.28.2 | MIT | development/build |
| @esbuild/darwin-x64 | 0.28.2 | MIT | development/build |
| @esbuild/freebsd-arm64 | 0.28.2 | MIT | development/build |
| @esbuild/freebsd-x64 | 0.28.2 | MIT | development/build |
| @esbuild/linux-arm | 0.28.2 | MIT | development/build |
| @esbuild/linux-arm64 | 0.28.2 | MIT | development/build |
| @esbuild/linux-ia32 | 0.28.2 | MIT | development/build |
| @esbuild/linux-loong64 | 0.28.2 | MIT | development/build |
| @esbuild/linux-mips64el | 0.28.2 | MIT | development/build |
| @esbuild/linux-ppc64 | 0.28.2 | MIT | development/build |
| @esbuild/linux-riscv64 | 0.28.2 | MIT | development/build |
| @esbuild/linux-s390x | 0.28.2 | MIT | development/build |
| @esbuild/linux-x64 | 0.28.2 | MIT | development/build |
| @esbuild/netbsd-arm64 | 0.28.2 | MIT | development/build |
| @esbuild/netbsd-x64 | 0.28.2 | MIT | development/build |
| @esbuild/openbsd-arm64 | 0.28.2 | MIT | development/build |
| @esbuild/openbsd-x64 | 0.28.2 | MIT | development/build |
| @esbuild/openharmony-arm64 | 0.28.2 | MIT | development/build |
| @esbuild/sunos-x64 | 0.28.2 | MIT | development/build |
| @esbuild/win32-arm64 | 0.28.2 | MIT | development/build |
| @esbuild/win32-ia32 | 0.28.2 | MIT | development/build |
| @esbuild/win32-x64 | 0.28.2 | MIT | development/build |
| @exodus/bytes | 1.16.0 | MIT | development/build |
| @jridgewell/gen-mapping | 0.3.13 | MIT | development/build |
| @jridgewell/remapping | 2.3.5 | MIT | development/build |
| @jridgewell/resolve-uri | 3.1.3 | MIT | development/build |
| @jridgewell/sourcemap-codec | 1.6.0 | MIT | development/build |
| @jridgewell/trace-mapping | 0.3.31 | MIT | development/build |
| @playwright/test | 1.66.1 | Apache-2.0 | development/build |
| @redocly/ajv | 8.11.2 | MIT | development/build |
| @redocly/config | 0.22.0 | MIT | development/build |
| @redocly/openapi-core | 1.34.25 | MIT | development/build |
| @rolldown/pluginutils | 1.0.0-rc.3 | MIT | development/build |
| @rollup/rollup-android-arm-eabi | 4.71.1 | MIT | development/build |
| @rollup/rollup-android-arm64 | 4.71.1 | MIT | development/build |
| @rollup/rollup-android-x64 | 4.71.1 | MIT | development/build |
| @rollup/rollup-darwin-arm64 | 4.71.1 | MIT | development/build |
| @rollup/rollup-darwin-x64 | 4.71.1 | MIT | development/build |
| @rollup/rollup-freebsd-arm64 | 4.71.1 | MIT | development/build |
| @rollup/rollup-freebsd-x64 | 4.71.1 | MIT | development/build |
| @rollup/rollup-linux-arm-gnueabihf | 4.71.1 | MIT | development/build |
| @rollup/rollup-linux-arm-musleabihf | 4.71.1 | MIT | development/build |
| @rollup/rollup-linux-arm64-gnu | 4.71.1 | MIT | development/build |
| @rollup/rollup-linux-arm64-musl | 4.71.1 | MIT | development/build |
| @rollup/rollup-linux-loong64-gnu | 4.71.1 | MIT | development/build |
| @rollup/rollup-linux-loong64-musl | 4.71.1 | MIT | development/build |
| @rollup/rollup-linux-ppc64-gnu | 4.71.1 | MIT | development/build |
| @rollup/rollup-linux-ppc64-musl | 4.71.1 | MIT | development/build |
| @rollup/rollup-linux-riscv64-gnu | 4.71.1 | MIT | development/build |
| @rollup/rollup-linux-riscv64-musl | 4.71.1 | MIT | development/build |
| @rollup/rollup-linux-s390x-gnu | 4.71.1 | MIT | development/build |
| @rollup/rollup-linux-x64-gnu | 4.71.1 | MIT | development/build |
| @rollup/rollup-linux-x64-musl | 4.71.1 | MIT | development/build |
| @rollup/rollup-openbsd-x64 | 4.71.1 | MIT | development/build |
| @rollup/rollup-openharmony-arm64 | 4.71.1 | MIT | development/build |
| @rollup/rollup-win32-arm64-msvc | 4.71.1 | MIT | development/build |
| @rollup/rollup-win32-ia32-msvc | 4.71.1 | MIT | development/build |
| @rollup/rollup-win32-x64-gnu | 4.71.1 | MIT | development/build |
| @rollup/rollup-win32-x64-msvc | 4.71.1 | MIT | development/build |
| @testing-library/dom | 10.4.2 | MIT | development/build |
| @testing-library/jest-dom | 6.9.1 | MIT | development/build |
| @testing-library/react | 16.3.3 | MIT | development/build |
| @testing-library/user-event | 14.6.15 | MIT | development/build |
| @types/aria-query | 5.0.4 | MIT | development/build |
| @types/babel__core | 7.20.5 | MIT | development/build |
| @types/babel__generator | 7.27.1 | MIT | development/build |
| @types/babel__template | 7.4.4 | MIT | development/build |
| @types/babel__traverse | 7.28.0 | MIT | development/build |
| @types/chai | 5.2.3 | MIT | development/build |
| @types/deep-eql | 4.0.2 | MIT | development/build |
| @types/estree | 1.0.11 | MIT | development/build |
| @types/node | 22.20.8 | MIT | development/build |
| @types/prop-types | 15.7.15 | MIT | development/build |
| @types/react | 18.3.33 | MIT | development/build |
| @types/react-dom | 18.3.7 | MIT | development/build |
| @vitejs/plugin-react | 5.2.0 | MIT | development/build |
| @vitest/mocker | 5.1.2 | MIT | development/build |
| @vitest/spy | 5.1.2 | MIT | development/build |
| agent-base | 7.1.4 | MIT | development/build |
| ansi-colors | 4.1.3 | MIT | development/build |
| ansi-regex | 5.0.1 | MIT | development/build |
| ansi-styles | 5.2.0 | MIT | development/build |
| argparse | 2.0.1 | Python-2.0 | development/build |
| aria-query | 5.3.0 | Apache-2.0 | development/build |
| assertion-error | 2.0.1 | MIT | development/build |
| balanced-match | 1.0.2 | MIT | development/build |
| baseline-browser-mapping | 2.11.46 | Apache-2.0 | development/build |
| bidi-js | 1.1.0 | MIT | development/build |
| brace-expansion | 2.1.8 | MIT | development/build |
| browserslist | 4.30.0 | MIT | development/build |
| caniuse-lite | 1.0.30001835 | CC-BY-4.0 | development/build |
| chai | 6.3.0 | MIT | development/build |
| change-case | 5.4.4 | MIT | development/build |
| colorette | 1.4.0 | MIT | development/build |
| convert-source-map | 2.0.0 | MIT | development/build |
| css-tree | 3.2.1 | MIT | development/build |
| css.escape | 1.5.1 | MIT | development/build |
| cssstyle | 5.3.7 | MIT | development/build |
| csstype | 3.2.4 | MIT | development/build |
| data-urls | 6.0.1 | MIT | development/build |
| debug | 4.4.3 | MIT | development/build |
| decimal.js | 10.6.0 | MIT | development/build |
| dequal | 2.0.3 | MIT | development/build |
| dom-accessibility-api | 0.6.3 | MIT | development/build |
| dom-accessibility-api | 0.5.16 | MIT | development/build |
| electron-to-chromium | 1.5.515 | ISC | development/build |
| entities | 9.0.0 | BSD-2-Clause | development/build |
| es-module-lexer | 2.3.2 | MIT | development/build |
| esbuild | 0.28.2 | MIT | development/build |
| escalade | 3.2.0 | MIT | development/build |
| estree-walker | 3.0.3 | MIT | development/build |
| expect-type | 1.4.0 | Apache-2.0 | development/build |
| fast-deep-equal | 3.1.5 | MIT | development/build |
| fdir | 6.5.0 | MIT | development/build |
| fsevents | 2.3.3 | MIT | development/build |
| gensync | 1.0.0-beta.2 | MIT | development/build |
| html-encoding-sniffer | 6.0.0 | MIT | development/build |
| http-proxy-agent | 7.0.2 | MIT | development/build |
| https-proxy-agent | 7.0.6 | MIT | development/build |
| indent-string | 4.0.0 | MIT | development/build |
| index-to-position | 1.2.0 | MIT | development/build |
| is-potential-custom-element-name | 1.0.1 | MIT | development/build |
| js-levenshtein | 1.1.6 | MIT | development/build |
| js-tokens | 4.0.0 | MIT | runtime (bundled into the dashboard) |
| js-yaml | 4.3.3 | MIT | development/build |
| jsdom | 27.4.0 | MIT | development/build |
| jsesc | 3.1.0 | MIT | development/build |
| json-schema-traverse | 1.0.0 | MIT | development/build |
| json5 | 2.2.3 | MIT | development/build |
| loose-envify | 1.4.0 | MIT | runtime (bundled into the dashboard) |
| lru-cache | 5.1.1 | ISC | development/build |
| lru-cache | 11.6.8 | BlueOak-1.0.0 | development/build |
| lz-string | 1.5.0 | MIT | development/build |
| magic-string | 1.5.4 | MIT | development/build |
| mdn-data | 2.27.1 | CC0-1.0 | development/build |
| min-indent | 1.0.1 | MIT | development/build |
| minimatch | 5.1.9 | ISC | development/build |
| ms | 2.1.3 | MIT | development/build |
| nanoid | 3.3.20 | MIT | development/build |
| node-releases | 2.0.71 | MIT | development/build |
| obug | 3.0.0 | MIT | development/build |
| openapi-typescript | 7.13.0 | MIT | development/build |
| parse-json | 8.3.0 | MIT | development/build |
| parse5 | 8.1.1 | MIT | development/build |
| picocolors | 1.1.1 | ISC | development/build |
| picomatch | 4.0.7 | MIT | development/build |
| playwright | 1.66.1 | Apache-2.0 | development/build |
| playwright-core | 1.66.1 | Apache-2.0 | development/build |
| pluralize | 8.0.0 | MIT | development/build |
| postcss | 8.5.35 | MIT | development/build |
| pretty-format | 27.5.1 | MIT | development/build |
| punycode | 2.3.1 | MIT | development/build |
| react | 18.3.1 | MIT | runtime (bundled into the dashboard) |
| react-dom | 18.3.1 | MIT | runtime (bundled into the dashboard) |
| react-is | 17.0.2 | MIT | development/build |
| react-refresh | 0.18.0 | MIT | development/build |
| redent | 3.0.0 | MIT | development/build |
| require-from-string | 2.0.2 | MIT | development/build |
| rollup | 4.71.1 | MIT | development/build |
| saxes | 6.0.0 | ISC | development/build |
| scheduler | 0.23.2 | MIT | runtime (bundled into the dashboard) |
| semver | 6.3.2 | ISC | development/build |
| source-map-js | 1.3.0 | BSD-3-Clause | development/build |
| std-env | 4.3.0 | MIT | development/build |
| strip-indent | 3.0.0 | MIT | development/build |
| supports-color | 10.2.2 | MIT | development/build |
| symbol-tree | 3.2.4 | MIT | development/build |
| tinybench | 6.2.6 | MIT | development/build |
| tinyexec | 1.6.0 | MIT | development/build |
| tinyglobby | 0.2.17 | MIT | development/build |
| tldts | 7.6.10 | MIT | development/build |
| tldts-core | 7.6.10 | MIT | development/build |
| tough-cookie | 6.1.1 | BSD-3-Clause | development/build |
| tr46 | 6.0.0 | MIT | development/build |
| type-fest | 4.41.0 | (MIT OR CC0-1.0) | development/build |
| typescript | 5.9.3 | Apache-2.0 | development/build |
| undici-types | 6.21.0 | MIT | development/build |
| update-browserslist-db | 1.4.1 | MIT | development/build |
| uri-js-replace | 1.0.3 | MIT | development/build |
| vite | 7.3.8 | MIT | development/build |
| vitest | 5.1.2 | MIT | development/build |
| w3c-xmlserializer | 5.0.0 | MIT | development/build |
| webidl-conversions | 8.0.1 | BSD-2-Clause | development/build |
| whatwg-mimetype | 4.0.0 | MIT | development/build |
| whatwg-mimetype | 5.0.0 | MIT | development/build |
| whatwg-url | 15.1.0 | MIT | development/build |
| why-is-node-running | 3.2.1 | MIT | development/build |
| ws | 8.23.4 | MIT | development/build |
| xml-name-validator | 5.0.0 | Apache-2.0 | development/build |
| xmlchars | 2.2.0 | MIT | development/build |
| yallist | 3.1.1 | ISC | development/build |
| yaml-ast-parser | 0.0.43 | Apache-2.0 | development/build |
| yargs-parser | 21.1.1 | ISC | development/build |
