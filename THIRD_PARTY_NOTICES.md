# Third-party notices

The BizRadar code is AGPL-3.0-only (`LICENSE`). The items below keep their own licenses.

## Copied into this repository

- `apps/web/src/components/ui/button.tsx` comes from [shadcn/ui](https://github.com/shadcn-ui/ui)
  (MIT), and may have been modified.
- `apps/web/public/*.svg` are the default `create-next-app` assets. The Next.js and Vercel
  logos are trademarks of their owner and are not covered by this repository's license.

```
MIT License

Copyright (c) 2023 shadcn

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## Dependencies (installed, not vendored)

Checked against package metadata on 2026-12-10. This is not legal advice. No GPL-2.0-only,
SSPL or proprietary dependency was found.

| Dependency | License | With AGPL-3.0 |
|---|---|---|
| most Python and npm packages | MIT, BSD, ISC, Apache-2.0, PSF, BlueOak, 0BSD, CC0 | compatible |
| `certifi`; `pathspec`, `lightningcss`, `axe-core` (development) | MPL-2.0 | compatible (MPL-2.0 section 3.3) |
| libvips binaries pulled in by `sharp` (optional, via Next.js) | LGPL-3.0-or-later | compatible; keep it replaceable when redistributing a build |
| `caniuse-lite` data | CC-BY-4.0 | one-way compatible with GPLv3; keep attribution |
| Pretendard font (`pretendard`, embedded in the web build) | OFL-1.1 | separate work; the font stays under OFL |

If you distribute a built image or bundle, include the license texts of what you ship.
