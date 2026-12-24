# Third-Party Notices

OrcaTalk itself is released under the [MIT License](./LICENSE). The app name, app icon,
colour theme, sound effects (synthesised at runtime with the Web Audio API), sample world
"Starlight Café / 星見カフェ" with its characters and avatars were made for this project.

OrcaTalk is an independent project and is not affiliated with or endorsed by any game,
messenger service or other work. Users who install or write their own
World Packs are responsible for having the rights to the material in them.

## Bundled in this repository

### Feather Icons

Some inline SVG icons in `frontend/index.html` and `frontend/js/` (settings, bell, bolt, etc.)
use path data from [Feather](https://github.com/feathericons/feather).

> The MIT License (MIT)
>
> Copyright (c) 2013-2023 Cole Bemis
>
> Permission is hereby granted, free of charge, to any person obtaining a copy
> of this software and associated documentation files (the "Software"), to deal
> in the Software without restriction, including without limitation the rights
> to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
> copies of the Software, and to permit persons to whom the Software is
> furnished to do so, subject to the following conditions:
>
> The above copyright notice and this permission notice shall be included in all
> copies or substantial portions of the Software.
>
> THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
> IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
> FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
> AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
> LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
> OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
> SOFTWARE.

## Installed separately as dependencies (not bundled)

| Component | Licence |
| --- | --- |
| PySide6 / Qt | LGPL-3.0-only (or GPL) |
| FastAPI, Pydantic | MIT |
| Uvicorn, HTTPX, websockets | BSD-3-Clause |
| NumPy | BSD-3-Clause (and others for bundled parts) |
| Pillow | MIT-CMU |
| AndroidX, Jetpack Compose, Kotlin coroutines, OkHttp, ZXing | Apache-2.0 |

If you distribute a packaged desktop build (for example with PyInstaller), you must also meet
the LGPL terms for Qt/PySide6: include the licence texts and let users replace the Qt libraries.

## Optional external programs (not bundled)

llama.cpp (MIT), Ollama (MIT), cloudflared (Apache-2.0) and Tailscale are installed by the user.
Language models are not included either; each model has its own licence and usage terms.
