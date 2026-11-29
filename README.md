# MolderMedia decks

Four presentations, rebuilt from slides.com as self-contained reveal.js sites.

| Deck | Link |
|---|---|
| Video Portfolio | https://moldermedia.github.io/decks/video-portfolio/ |
| Photography Portfolio | https://moldermedia.github.io/decks/photography-portfolio/ |
| Sunshine Royale Motel | https://moldermedia.github.io/decks/sunshine-royale-motel/ |
| Raamzicht | https://moldermedia.github.io/decks/raamzicht/ |

## How it is put together

- `main` holds the build: `build.py`, `template.html` and the workflow.
- `gh-pages` holds the published site: one folder per deck with `index.html`, `assets/` (images and video) and `lib/` (reveal.js 6.0.2, fonts, stylesheet). GitHub Pages serves that branch.

## Editing a deck

Edit `index.html` of that deck on the `gh-pages` branch. Every block is absolutely positioned on a 1920 x 1080 canvas, so text, links and media paths can be changed in place.

## Do not re-run the build after slides.com is gone

`build.py` downloads the decks and their media from slides.com. It was meant for the one-time import. Once the slides.com account is closed the build has nothing to fetch; it will stop with an error and leave the published site untouched.
