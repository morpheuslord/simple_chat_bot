# Simple Chat Bot brand: Margin

The mark is a speech bubble with a footnote number on its corner. Simple Chat
Bot answers only from the sources its owner gives it, so every answer can point
back to where it came from. The footnote says that: a chat that cites.

## Files

| File | Use it for |
| --- | --- |
| `mark.svg` | The main mark: outlined bubble, two text lines, footnote one. 32 px and up. |
| `mark-solid.svg` | Small sizes (16 to 31 px): filled bubble and the footnote dot, no lines or digit. |
| `app-icon.svg` | Favicons, app icons and avatars: white bubble and marker-yellow dot on an ultramarine tile. |
| `lockup-light.svg` | Mark and "Simple Chat Bot" wordmark on light backgrounds. |
| `lockup-dark.svg` | The same on dark backgrounds (paper-white lines and text). |

All files use a 64 x 64 grid for the mark. The paths are the reference; do not
redraw them.

The lockups set the wordmark as live text in Instrument Sans (weight about 640,
letter-spacing -0.02em), falling back to `system-ui`. They can't be outlined
here because the font files are not part of this repository. Where the
font is not installed (an email, a slide, a third-party site), export the
lockup to PNG from a machine that has Instrument Sans, or convert the text to
outlines in a vector editor first. Instrument Sans is an open-source font under
the SIL Open Font License.

## Palette

| Role | Colour |
| --- | --- |
| Paper (page background) | `#FAFAFC` |
| Surface | `#FFFFFF` |
| Sunken (bot replies, wells) | `#F3F4F8` |
| Line | `#E2E4EC` |
| Line, strong | `#CDD1DC` |
| Ink (text, the mark) | `#1C2030` |
| Muted text | `#5D6377` |
| Accent, ultramarine | `#3341D6` |
| Accent, hover | `#1F2AA8` |
| Accent, soft | `#ECEEFC` |
| Marker yellow | `#FFE27A` |

Status colours, as text / background / border:

| State | Text | Background | Border |
| --- | --- | --- | --- |
| OK | `#155B34` | `#F3FAF6` | `#DCEFE3` |
| Warning | `#5C4A00` | `#FFF8DB` | `#F2DE8A` |
| Problem | `#A12A1A` | `#FDF1EF` | `#F1C9C4` |

Marker yellow is only for the footnote dot on the app icon and for highlights.
Never set text in it.

## Clear space and minimum sizes

- Keep clear space around the mark equal to the footnote dot's radius at the
  size you use it (9 units on the 64-unit grid, about 14% of the mark's width).
  Around a lockup, use the same space measured from the mark.
- Use `mark.svg` at 32 px and larger. Between 16 and 31 px, use
  `mark-solid.svg` or `app-icon.svg`; the text lines and digit fill in below 32 px.
- Use the lockup at 120 px wide and larger. Below that, use the mark alone.
- The app icon works down to 16 px (favicon).

## Shape and type in the product

- Inputs and buttons: 9 to 10 px corner radius. Panels: 14 to 16 px. Chat
  bubbles: 16 px with a 4 px corner on the speaker's side.
- Hairline borders, no heavy shadows, no gradients.
- Dashboard type: Instrument Sans, self-hosted. Headings about weight 640 with
  -0.02em letter-spacing; body 15 px with 1.5 line height. The chat widget uses
  the visitor's system font stack so it loads nothing extra on customer sites.
- Copy in plain sentence case that says what happens: "Sign out everywhere
  else", "Save remote access". No ALL-CAPS labels and no emoji.

## Do

- Use the files as they are, in the colours given here.
- Put `mark.svg` on Paper or Surface. On a dark background, use `lockup-dark.svg`
  (paper-white lines) or the app icon; the ink-coloured mark disappears there.
- Use the solid mark or app icon when the outline would get muddy.

## Don't

- Don't recolour the footnote dot, rotate the mark or change the digit.
- Don't add shadows, gradients, outlines or effects to the mark.
- Don't stretch or squash it; scale it evenly.
- Don't put the outlined mark on a busy photo or on the accent colour; use the
  app icon there instead.
- Don't set the wordmark in another typeface next to the mark, apart from the
  system fallback described above.
